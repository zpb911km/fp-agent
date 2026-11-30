"""e2e：文件集散通道的**气泡进度** UI（上传填充 + 发送闸门；下载空心→填充→实心、重播）。

为什么必须 e2e：这一版改的全是「时间轴上的观感」——
  · 上传：气泡在**选中那一刻**就出现，背景随进度铺满，跑满之前发不出消息；
  · 下载：未下载=空心，点击后按进度填充，完成=实心；已下载再点会**完整重下并重播动画**。
这些都不是"某个函数返回什么"，而是 DOM 在几百毫秒内的变化，
只有真浏览器 + 真网络（CDP 限速造出可观测的时长）才能验。

CDP 限速是关键道具：本地回环上传几百 KB 只要几十毫秒，闸门/填充根本来不及看。
限速后 800KB ≈ 4s，才有稳定的观察窗口（否则用例变成"碰运气"）。
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

UP_KBPS = 200  # 上传限速（KB/s）
DOWN_KBPS = 200  # 下载限速（KB/s）
UPLOAD_BYTES = 800 * 1024
DOWNLOAD_BYTES = 400 * 1024


def _login(browser, server):
    ctx = browser.new_context(accept_downloads=True)
    pg = ctx.new_page()
    pg.set_default_timeout(25000)
    pg.goto(server.base_url + "/", wait_until="domcontentloaded")
    pg.fill("#authInput", server.token)
    pg.click("#authBtn")
    expect(pg.locator("#authOverlay")).to_be_hidden()
    # 视图重建窗口内注入的东西会被 clearUI 抹掉 → 等「核对完毕」再动手
    expect(pg.locator('html[data-fp-restore="done"]')).to_have_count(1)
    return ctx, pg


def _throttle(pg, up_kbps=UP_KBPS, down_kbps=DOWN_KBPS):
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Network.enable")
    cdp.send(
        "Network.emulateNetworkConditions",
        {
            "offline": False,
            "latency": 10,
            "downloadThroughput": down_kbps * 1024,
            "uploadThroughput": up_kbps * 1024,
        },
    )
    return cdp


def _wait_class(pg, selector, cls, timeout=30000):
    """等价于「等到元素带上某个类」：to_have_class 只吃字符串/正则，不能给谓词。"""
    pg.wait_for_function(
        "([sel, c]) => { const e = document.querySelector(sel); return !!e && e.classList.contains(c); }",
        arg=[selector, cls],
        timeout=timeout,
    )


def _pct(pg, selector):
    """气泡当前的填充进度（读自定义属性 --p，去掉 ' %'）。"""
    v = pg.evaluate(
        "(sel) => { const e = document.querySelector(sel); "
        "return e ? getComputedStyle(e).getPropertyValue('--p') : null; }",
        selector,
    )
    assert v is not None, f"{selector} 不存在"
    return float(str(v).replace("%", "").strip() or 0)


def _fill_width(pg, selector):
    """填充层（::before）的实际像素宽度——断言"背景真的在跑满"，不只是变量在动。"""
    return pg.evaluate(
        "(sel) => { const e = document.querySelector(sel); "
        "const w = e && getComputedStyle(e, '::before').width; "
        "return w ? parseFloat(w) : 0; }",
        selector,
    )


def test_upload_bubble_fills_and_blocks_send(browser, server):
    ctx, pg = _login(browser, server)
    try:
        _throttle(pg)
        name = f"e2e_up_{int(time.time())}.bin"
        pg.set_input_files(
            "#fileInput",
            files=[
                {
                    "name": name,
                    "mimeType": "application/octet-stream",
                    "buffer": bytes(UPLOAD_BYTES),
                }
            ],
        )

        # ① 选中即出气泡（不等服务端），且此刻发不出消息
        bubble = pg.locator("#pendingFiles .pending-file")
        expect(bubble).to_have_count(1)
        expect(pg.locator("#inputField")).to_be_visible()
        expect(pg.locator("#sendBtn")).to_be_disabled()

        # ② 背景随进度长：两个时间点的 --p 递增，且 ::before 真的画出了宽度
        pg.wait_for_function(
            "() => parseFloat(getComputedStyle(document.querySelector('.pending-file')).getPropertyValue('--p')) > 0",
            timeout=15000,
        )
        early = _pct(pg, ".pending-file")
        pg.wait_for_timeout(700)
        later = _pct(pg, ".pending-file")
        assert later > early, f"进度没往前走：{early}% → {later}%"
        assert later < 100, f"限速下不该已经跑满（{later}%）"
        assert _fill_width(pg, ".pending-file") > 0, "填充层没有实际宽度"

        # ③ 闸门：Enter 也发不出去（sendMessage 一处封死），正文原样留在输入框
        #    ⚠️ 判据用「相对基线」，不吃绝对 0：服务器在用例间复用，别的用例
        #    发过的消息会在登录后被视图重建拉回来（本仓 e2e 的既有污染模式）。
        base_msgs = pg.locator("#messagesContainer .user-msg").count()
        pg.fill("#inputField", "上传中不该发出去")
        pg.press("#inputField", "Enter")
        pg.wait_for_timeout(500)  # 给"若真发出去"留出落 DOM 的窗口
        assert pg.locator("#messagesContainer .user-msg").count() == base_msgs, "上传未完成时消息不该发出去"
        expect(pg.locator("#inputField")).to_have_value("上传中不该发出去")

        # ④ 跑满 = 实心就绪，闸门打开、文案回到「发送」
        _wait_class(pg, "#pendingFiles .pending-file", "is-ready")
        expect(pg.locator("#sendBtn")).to_be_enabled()
        expect(pg.locator("#sendBtn")).not_to_have_attribute("aria-label", "文件上传中，暂不可发送")
        assert _pct(pg, ".pending-file") == 100
        assert pg.locator(".pending-file .pf-pct").inner_text() == ""

        # ⑤ × 移除：气泡消失，闸门不残留（否则用户被永久锁死）
        pg.click(".pending-file-x")
        expect(pg.locator("#pendingFiles .pending-file")).to_have_count(0)
        expect(pg.locator("#pendingFiles")).to_be_hidden()
        expect(pg.locator("#sendBtn")).to_be_enabled()
    finally:
        ctx.close()


def test_download_bubble_hollow_fill_solid_and_replay(browser, server):
    """下载气泡三态 + 重播。

    不依赖 agent：先真上传一个文件（拿到 inbox 里的实体），再用
    ``__fp_dispatch`` 注入一条带引用的用户消息来触发渲染（与真实 ws 帧同一条
    渲染路径）。省掉一轮 LLM 往返，判据全部落在气泡本身。
    """
    ctx, pg = _login(browser, server)
    name = f"e2e_dl_{int(time.time())}.bin"
    try:
        # 造一个真实存在的 inbox 文件（上传不放限速：只要结果，不要过程）
        pg.set_input_files(
            "#fileInput",
            files=[
                {
                    "name": name,
                    "mimeType": "application/octet-stream",
                    "buffer": os.urandom(DOWNLOAD_BYTES),
                }
            ],
        )
        _wait_class(pg, "#pendingFiles .pending-file", "is-ready")
        pg.click(".pending-file-x")
        expect(pg.locator("#pendingFiles .pending-file")).to_have_count(0)

        pg.evaluate(
            "(ref) => window.__fp_dispatch({type: 'user_message', content: ref, ts: Date.now()/1000})",
            f"[filehub:inbox/{name}]",
        )
        ref = pg.locator("a.file-ref").first
        expect(ref).to_have_count(1)
        # ① 未下载 = 空心：无实心类、填充宽度 0、底色透明
        assert "file-ref-done" not in (ref.get_attribute("class") or "")
        assert _pct(pg, "a.file-ref") == 0
        assert _fill_width(pg, "a.file-ref") == 0
        assert (
            pg.evaluate("() => getComputedStyle(document.querySelector('a.file-ref')).backgroundColor")
            == "rgba(0, 0, 0, 0)"
        )

        # ② 点击 → 按进度填充（限速让过程可见）
        _throttle(pg)
        ref.click()
        _wait_class(pg, "a.file-ref", "file-ref-filling", timeout=20000)
        early = _pct(pg, "a.file-ref")
        pg.wait_for_timeout(600)
        later = _pct(pg, "a.file-ref")
        assert later > early, f"下载填充没往前走：{early}% → {later}%"
        assert later < 100

        # ③ 完成 = 实心（内存态）
        #    注意别用"立刻取一次背景色"判实心：.file-ref 上有 background-color 的
        #    0.2s 过渡，类刚落地时取到的是中间值（实测 0.114，会误判成"没变实心"）。
        #    判据放在"稳定到 token 色"上。
        _wait_class(pg, "a.file-ref", "file-ref-done")
        assert _pct(pg, "a.file-ref") == 100
        pg.wait_for_function(
            "() => { const c = getComputedStyle(document.querySelector('a.file-ref'))"
            ".backgroundColor;"
            " return c.startsWith('rgba(74, 107, 74') && parseFloat(c.split(',').pop()) > 0.1; }",
            timeout=5000,
        )

        # ④ 已下载再点：完整重下 + 动画重播（填充从低位重新涨起来）
        ref.click()
        _wait_class(pg, "a.file-ref", "file-ref-filling", timeout=20000)
        replay_early = _pct(pg, "a.file-ref")
        assert replay_early < 100, f"重播应当从低位开始（{replay_early}%）"
        pg.wait_for_timeout(500)
        assert _pct(pg, "a.file-ref") > replay_early
        _wait_class(pg, "a.file-ref", "file-ref-done")

        # ⑤ 再渲染（注入同一条引用）= 仍是实心：状态在内存集合里，不挂在 DOM 上
        pg.evaluate(
            "(ref) => window.__fp_dispatch({type: 'user_message', content: ref, ts: Date.now()/1000})",
            f"[filehub:inbox/{name}]",
        )
        expect(pg.locator("a.file-ref")).to_have_count(2)
        pg.wait_for_function("() => document.querySelectorAll('a.file-ref.file-ref-done').length === 2", timeout=5000)
    finally:
        ctx.close()
        # 集散点是哑管道：自己造的副本自己收拾
        with_purge = os.path.join(tempfile.gettempdir(), "fp_inbox", name)
        with contextlib.suppress(OSError):
            os.remove(with_purge)
