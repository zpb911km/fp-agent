"""e2e：指认式报障（core/diag + core/diagui）。

验的是三件互相独立、缺一不可的事：

1. **环在跑**：帧/交互/容器子节点数真的被记下来（没记 = 事后没证据）。
2. **长按真的冻结**，且**超时长按不会误提交**（回归：原按时间窗挡抬指，
   长按超过 1.75s 松手会把状态栏那一点当成指认提交上去）。
3. **指认 → filehub 文件**：点一下目标元素，json 落进 inbox 并自动挂进
   待发标记（用户按 ➤ 即发）。这断言的是用户侧的完整闭环，不是内部函数。

归属显示（顶部条实时写出「这一块属于哪个组件」）单独断言——那是"不知道
错在哪个部分"这条需求的正解，不能只靠事后读 json 反推。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

# 探针卡片：固定定位，避免消息区滚动导致坐标点空；class 与真实助手卡一致，
# 这样能顺带验证 COMP_MAP 的映射（归属必须是 components/messages.js）。
PROBE = """() => {
  const c = document.getElementById('messagesContainer');
  const d = document.createElement('div');
  d.id = 'diagProbe';
  d.className = 'msg assistant-msg';
  d.textContent = '探针卡片';
  Object.assign(d.style, { position: 'fixed', left: '16px', top: '140px',
                           width: '280px', height: '64px', zIndex: '60',
                           background: '#2b3138' });
  c.appendChild(d);
  const r = d.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
}"""


def _probe(page):
    """挂一张探针卡片并返回可点中心；探针被重渲染抹掉时重挂。

    探针是挂在活容器里的临时节点，历史渲染/整轮重绘会把它清掉——那时坐标点
    落到了容器外面（宽屏左侧是常驻侧边栏），报错会变成"归属映射错"的假象。
    """
    hit = None
    for _ in range(3):
        pos = page.evaluate(PROBE)
        hit = page.evaluate(
            "([x, y]) => { const e = document.elementFromPoint(x, y); return e && (e.id || e.className); }",
            [pos["x"], pos["y"]],
        )
        if hit == "diagProbe":
            return pos
        page.wait_for_timeout(150)
    raise AssertionError(f"探针卡片没落在可点位置（命中 {hit!r}）")


def _handle_center(page) -> tuple[float, float]:
    """右下角入口热区的中心点（16×16，`opacity:0` 的纯热区）。"""
    box = page.locator("#fp-diag-handle").bounding_box()
    assert box, "入口热区 #fp-diag-handle 不在视口内，长按入口无法命中"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _long_press_at(page, x: float, y: float, ms: int) -> None:
    page.mouse.move(x, y)
    page.mouse.down()
    page.wait_for_timeout(ms)
    page.mouse.up()


def _long_press(page, ms: int) -> None:
    """在右下角热区上按住 ms 毫秒再松手——真机长按路径（同一 pointer 序列）。"""
    x, y = _handle_center(page)
    _long_press_at(page, x, y, ms)


def _inbox_json(server, name: str) -> dict:
    url = f"{server.base_url}/api/files/download?box=inbox&name={name}"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + server.token})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 —— 测试内固定地址
        return json.loads(r.read().decode())


def test_ring_is_recording(page):
    """环在登录后即开始记：没有证据就谈不上定位。"""
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")
    kinds = page.evaluate("() => window.__fp_diag.ring().map(e => e[1])")
    assert "I" in kinds  # init 记录，证明 install 走到末尾
    assert "C" in kinds  # 连接事件（open），证明 ws.js 的 connEvent 已接上
    assert kinds.count("W") > 0, f"WS 帧未被记录：{kinds[:20]}"


def test_long_press_freezes_without_false_commit(page):
    """长按 2.0s（越过 1.5s 阈值后继续按住）→ 冻结成立，且松手不算一次指认。"""
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")
    _long_press(page, 2000)

    expect(page.locator("html[data-diag-frozen='1']")).to_have_count(1)
    expect(page.locator(".fp-diag-mask")).to_have_count(1)
    # 误提交回归：这一抬指没有对应的按下（按下点在状态栏），不得产生待发文件。
    # 断言落到"有没有诊断条目"而非容器可见性——容器可见性先前被 CSS 的
    # .pending-files{display:flex} 污染过（[hidden] 被作者样式压掉），
    # 那种假阳性会把真正的误提交一起放过。
    page.wait_for_timeout(300)
    assert page.locator("#pendingFiles .pending-file").count() == 0, "超时长按松手被误当成指认提交了"

    # 退出后解冻，页面回到可交互
    page.keyboard.press("Escape")
    expect(page.locator("html[data-diag-frozen='1']")).to_have_count(0)
    expect(page.locator(".fp-diag-mask")).to_have_count(0)


def test_pick_lands_json_in_filehub(page, server):
    """指认一个不报错的元素 → json 落 inbox → 自动进待发标记。"""
    pos = _probe(page)
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")

    _long_press(page, 1700)
    expect(page.locator(".fp-diag-mask")).to_have_count(1)

    # ① 归属实时显示：指到哪，顶部条就写出它属于哪个组件
    page.mouse.move(pos["x"], pos["y"])
    page.wait_for_function("() => /messages\\.js/.test(document.querySelector('.fp-diag-bar .w').textContent)")

    # ② 点一下 = 立即记录（无确认卡、无必填项）
    page.mouse.click(pos["x"], pos["y"])

    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    expect(page.locator("html[data-diag-frozen='1']")).to_have_count(0)
    expect(page.locator("#pendingFiles")).to_be_visible()

    label = page.locator("#pendingFiles .pending-file").first.inner_text()
    m = re.search(r"diag-[\w.-]+\.json", label)
    assert m, f"待发标记里没有诊断文件：{label!r}"

    rep = _inbox_json(server, m.group(0))
    assert rep["kind"] == "mark"
    assert "messages.js" in rep["where"]["comp"], rep["where"]["comp"]
    assert rep["where"]["tag"] == "div"
    assert rep["where"]["counts"]["children"] >= 1
    # 时间轴锚在「按下那一刻」：负偏移在前，0 附近是按下
    assert rep["timeline"], "时间轴为空——环里没东西，事后无法定位"
    assert min(e[0] for e in rep["timeline"]) < 0, "时间轴没有负偏移，说明锚点不是按下瞬间"
    # 冻结信息必须随报告走：我据此知道"这一屏是静止的"还是"边变边指"
    assert rep["env"]["frozen"] is True


def test_diag_can_be_disabled(page, server):
    """?diag=0 一键关闭（移动端没有控制台，这是唯一可用的关闭入口）。"""
    page.goto(server.base_url + "/?diag=0", wait_until="domcontentloaded")
    page.wait_for_timeout(600)
    assert page.evaluate("() => typeof window.__fp_diag") == "undefined"
    expect(page.locator(".status-bar")).to_be_visible()
    # 关闭后连入口热区都不建：不留一个"点了没反应"的 16px 盲区
    assert page.locator("#fp-diag-handle").count() == 0
    # 也不许给业务按钮 🧩 留下入口用样式（touch-action/callout 那条规则在这个 <style> 里）
    assert page.locator("#fp-diag-style").count() == 0


# ── 两个被质疑过的点，各钉一条 ────────────────────────────────────────
# ① 「长按那 1.5 秒里 bug 跑了怎么办」→ 冻结提前到 pointerdown，阈值只管误触。
# ② 「事故不等手势」→ 异常抛出即上闸，屏幕停在出事那一屏，用户再从容指。
# ③ 「不是只支持移动端」→ 桌面 Alt+点击 也是一条完备路径。


def test_freeze_starts_on_pointerdown(page):
    """按下即冻：120ms 时（远小于 600ms 阈值）就该是冻结态。"""
    page.wait_for_function("() => window.__fp_diag")
    x, y = _handle_center(page)
    page.mouse.move(x, y)
    page.mouse.down()
    page.wait_for_timeout(120)
    assert page.evaluate("() => window.__fp_diag.frozen()") is True, "按下 120ms 还没冻——又回到「和 bug 赛跑」了"

    page.mouse.up()
    page.wait_for_timeout(100)
    assert page.evaluate("() => window.__fp_diag.frozen()") is False
    assert page.evaluate("() => window.__fp_diag.stashCount()") == 0, "回滚没把暂存帧放回去"
    # 静默回滚不留痕：普通点按不该在时间轴里留下 F 记录
    fs = page.evaluate("() => window.__fp_diag.ring().filter(e => e[1] === 'F').length")
    assert fs == 0, f"普通点按污染时间轴（{fs} 条 freeze 记录）"


def test_trigger_reachable_while_drawer_is_open(page):
    """窄屏抽屉展开时入口仍可点——这是把触发点从状态栏挪到右下角热区的全部理由。

    回归：原来绑在 `.status-bar` 上，而窄屏抽屉是 `fixed; z-index:120` + 全屏
    scrim(110)，整条状态栏被盖死；而「抽屉开着的这一屏」很可能正是要报的状态。
    现存 UI 里没有任何元素两个状态都可达（抽屉开 = {抽屉 ∪ scrim}，抽屉关时
    scrim 是 display:none，交集为空），所以入口由 diag 自带。
    """
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => window.__fp_diag")
    page.click("#sidebarToggle")
    expect(page.locator(".sidebar.open")).to_have_count(1)
    expect(page.locator("#sidebarScrim")).to_be_visible()

    x, y = _handle_center(page)
    hit = page.evaluate(
        "([x, y]) => { const e = document.elementFromPoint(x, y); return e && (e.id || e.className); }",
        [x, y],
    )
    assert hit == "fp-diag-handle", f"抽屉展开时热区被盖住了，命中 {hit!r}"

    _long_press_at(page, x, y, 900)
    expect(page.locator(".fp-diag-mask")).to_have_count(1)
    assert page.evaluate("() => window.__fp_diag.frozen()") is True
    # 抽屉必须保持打开：要报的就是这一屏，抽走它等于把证据抽走
    expect(page.locator(".sidebar.open")).to_have_count(1)

    page.locator(".fp-diag-bar button.x").click()  # 不用 Esc：Esc 是全局「关抽屉」快捷键
    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    expect(page.locator(".sidebar.open")).to_have_count(1), "退出模式把抽屉也带走了"


def test_handle_tap_is_inert(page):
    """热区短按什么都不做：不切抽屉、不进模式、不留噪声。

    它是 debug 入口、没有任何业务语义，所以误碰代价必须为零——否则「每屏都
    可达」就成了新的误触源。哨兵放在抽屉上：热区在 scrim 之上，短按若漏到
    scrim 就会把抽屉关掉。
    """
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => window.__fp_diag")
    page.click("#sidebarToggle")
    expect(page.locator(".sidebar.open")).to_have_count(1)

    x, y = _handle_center(page)
    page.mouse.click(x, y)
    page.wait_for_timeout(200)

    assert page.evaluate("() => window.__fp_diag.frozen()") is False
    assert page.locator(".fp-diag-mask").count() == 0
    expect(page.locator(".sidebar.open")).to_have_count(1), "短按热区把抽屉捎带关掉了"
    fs = page.evaluate("() => window.__fp_diag.ring().filter(e => e[1] === 'F').length")
    assert fs == 0, f"短按热区污染了时间轴（{fs} 条 freeze 记录）"


@pytest.fixture()
def addon_btn(server):  # noqa: ARG001 —— 只要服务起来了，env 就一定是隔离那份
    """主入口 #fpAddonBtn（顶栏 🧩）由 protocol-draft 引导插件注入——没装就 skip。

    与 test_price_indicator_e2e.py 同一取舍：插件缺席是合法状态，不是页面 JS 问题。
    必须在 page 之前实例化（签名顺序即装载顺序）：main.js 顶层静态 import
    引导插件，页面加载那一刻它就得在位。
    """
    src_root = (
        Path(os.environ.get("FP_TEST_REAL_DATA_DIR", "") or str(Path.home() / ".local" / "share" / "fp"))
        / "private"
        / "addons"
    )
    src = src_root / "protocol-draft"
    if not (src / "index.js").is_file():
        pytest.skip(f"本机未安装引导插件 protocol-draft（{src}），主入口无按钮可钉")
    dst_root = Path(os.environ["XDG_DATA_HOME"]) / "fp" / "private" / "addons"
    shutil.copytree(src, dst_root / "protocol-draft", dirs_exist_ok=True)
    yield
    shutil.rmtree(dst_root / "protocol-draft", ignore_errors=True)


# ── 主入口：顶栏 🧩（38×44，手指按得准）──────────────────────────
# 角热区 16×16 隐蔽但抠手指，所以主入口换成顶栏那颗 🧩；角热区留着兜底
# （窄屏抽屉展开时顶栏被 scrim/抽屉盖死，那时只有它可达）。


def _addon_center(page) -> tuple[float, float]:
    """顶栏 🧩（主入口）的中心点。"""
    box = page.locator("#fpAddonBtn").bounding_box()
    assert box, "#fpAddonBtn 不在视口内，主入口无法命中"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _panel_open(page) -> bool:
    # 面板元素在 addon init 时即创建（hidden），故判据是 hidden 状态而非存在性
    return page.evaluate("() => { const p = document.querySelector('.fp-addon-panel'); return !!p && !p.hidden; }")


def test_long_press_addon_btn_enters_without_opening_panel(addon_btn, page):  # noqa: ARG001
    """长按 🧩 → 冻结 + 进指认；**顺手把插件面板打开**就是这条的回归点。

    🧩 本来是纯业务按钮（togglePanel）。长按成立后若不吞掉紧随的那次 click，
    用户「想报障」的代价是面板弹开（连带一次面板动画与开关状态写入）。
    """
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")
    x, y = _addon_center(page)
    _long_press_at(page, x, y, 900)

    expect(page.locator(".fp-diag-mask")).to_have_count(1)
    assert page.evaluate("() => window.__fp_diag.frozen()") is True, "长按 🧩 没冻住这一屏"
    assert not _panel_open(page), "长按 🧩 顺手把插件面板打开了（业务被入口吞掉）"
    fs = page.evaluate("() => window.__fp_diag.ring().filter(e => e[1] === 'F').length")
    assert fs >= 1, "长按成立却没在时间轴留 F 记录——事后无法判断这一屏是不是静止的"

    # 触屏浏览器补发的那次 click 会落在**按下时**的元素上（不是后出现的 mask），
    # 桌面鼠标路径走不到这里。直接补一次：不吞掉它，面板就在这一刻弹开。
    page.eval_on_selector("#fpAddonBtn", "el => el.click()")
    page.wait_for_timeout(100)
    assert not _panel_open(page), "长按后补发的 click 没被吞：面板弹开了"

    page.locator(".fp-diag-bar button.x").click()  # 退出（Esc 也行，这里显式点按钮）
    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    assert page.evaluate("() => window.__fp_diag.frozen()") is False
    assert not _panel_open(page), "退出模式时把面板一并打开了"


def test_tap_addon_btn_still_opens_panel(addon_btn, page):  # noqa: ARG001
    """短按 🧩 仍走业务：面板开合、不进模式、时间轴不留 freeze 噪声。

    这是"把入口挂到业务按钮上"必须付的账：短按的语义一点都不能被长按吃掉。
    """
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")
    x, y = _addon_center(page)
    page.mouse.click(x, y)
    page.wait_for_timeout(300)

    assert _panel_open(page), "短按 🧩 没开面板——长按入口把业务吞了"
    assert page.locator(".fp-diag-mask").count() == 0, "短按被误判成长按了"
    assert page.evaluate("() => window.__fp_diag.frozen()") is False
    fs = page.evaluate("() => window.__fp_diag.ring().filter(e => e[1] === 'F').length")
    assert fs == 0, f"短按 🧩 污染了时间轴（{fs} 条 freeze 记录）"

    page.mouse.click(x, y)  # 复原，别把面板开着留给后面的用例
    page.wait_for_timeout(200)


def test_error_autolatches_then_pick(page, server):
    """异常抛出即刻上闸 → 小条浮出 → 直接指认，报告里留下 frozen_by=auto。"""
    pos = _probe(page)
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")

    page.evaluate("() => setTimeout(() => { throw new Error('boom-autolatch') }, 0)")
    expect(page.locator(".fp-diag-pill")).to_be_visible(timeout=3000)
    assert page.evaluate("() => window.__fp_diag.frozen()") is True
    assert page.evaluate("() => window.__fp_diag.autoReason()") == "js-error"

    page.locator(".fp-diag-pill button").first.click()  # 指认
    expect(page.locator(".fp-diag-mask")).to_have_count(1)
    page.mouse.click(pos["x"], pos["y"])

    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    label = page.locator("#pendingFiles .pending-file").first.inner_text()
    m = re.search(r"diag-[\w.-]+\.json", label)
    assert m, f"待发标记里没有诊断文件：{label!r}"

    rep = _inbox_json(server, m.group(0))
    assert rep["env"]["frozen"] is True
    assert str(rep["env"]["frozen_by"]).startswith("auto:"), rep["env"]["frozen_by"]
    assert any(e[1] == "E" for e in rep["timeline"]), "时间轴里没有那条异常"


def test_ws_disconnect_does_not_autolatch(page):
    """断线**不得**自动上闸：手机切后台/锁屏必然掉 WS，那是常态不是事故。

    回归：曾把 close/error/half-open 一并当事故源，于是用户每次切个 App 回来
    都看到「⏸ 已自动冻结」+ 屏幕被冻住 8 秒——纯噪音，还把正常重连当成了 bug。
    断线仍要进时间轴（`C close` 是定位「界面卡住/丢帧」的关键证据），所以这条
    测试同时断言两件事：事件记下了、闸没动。
    """
    page.wait_for_function("() => window.__fp_diag && window.__fp_diag.ring().length > 0")
    page.evaluate("() => window.__fp_test.closeSocket()")
    # 等到 close 真的进了环再断言，否则断言可能跑在事件之前（假绿）
    page.wait_for_function(
        "() => window.__fp_diag.ring().some(e => e[1] === 'C' && e[2] === 'close')",
        timeout=5000,
    )
    assert page.evaluate("() => window.__fp_diag.frozen()") is False, "断线把屏幕冻住了"
    assert page.evaluate("() => window.__fp_diag.autoReason()") is None
    assert page.locator(".fp-diag-pill").count() == 0, "断线后浮出了自动冻结小条"


def test_alt_click_records_without_entering_mode(page, server):
    """桌面快捷：Alt+点击 一个元素直接记录，不进模式、不出遮罩。"""
    pos = _probe(page)
    page.wait_for_function("() => window.__fp_diag")
    page.keyboard.down("Alt")
    page.mouse.click(pos["x"], pos["y"])
    page.keyboard.up("Alt")

    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    label = page.locator("#pendingFiles .pending-file").first.inner_text()
    m = re.search(r"diag-[\w.-]+\.json", label)
    assert m, f"Alt+点击 没产生诊断文件：{label!r}"
    rep = _inbox_json(server, m.group(0))
    assert "messages.js" in rep["where"]["comp"]
    assert rep.get("note", {}).get("via") == "alt-click"


def test_bar_is_floating_and_draggable(page):
    """悬浮菜单：不压住任何可交互控件，且能拖走。

    回归：原来是一条贴顶通栏横幅，盖住状态栏/头部——**报障工具挡住证据**，
    用户想指的东西可能就在被盖住的那一屏里。
    """
    page.evaluate(PROBE)
    page.wait_for_function("() => window.__fp_diag")
    _long_press(page, 900)

    bar = page.locator(".fp-diag-bar")
    expect(bar).to_have_count(1)

    # ① 与所有可见的按钮/链接/输入框都不相交
    clash = page.evaluate("""() => {
      const b = document.querySelector('.fp-diag-bar').getBoundingClientRect();
      const sel = 'button,a,input,textarea,[contenteditable="true"]';
      return [...document.querySelectorAll(sel)]
        .filter(n => !n.closest('.fp-diag-bar,.fp-diag-pill,.fp-diag-toast'))
        .filter(n => { const r = n.getBoundingClientRect();
          return r.width && r.height &&
                 b.left < r.right && b.right > r.left &&
                 b.top < r.bottom && b.bottom > r.top; })
        .map(n => n.id || n.className || n.tagName);
    }""")
    assert clash == [], f"悬浮菜单压住了控件：{clash}"

    # ② 拖得动（位置不合适时用户自己解决，不必求我改代码）
    r0 = bar.bounding_box()
    page.mouse.move(r0["x"] + 24, r0["y"] + 8)
    page.mouse.down()
    page.mouse.move(r0["x"] - 100, r0["y"] - 140, steps=8)
    page.mouse.up()
    r1 = bar.bounding_box()
    assert abs(r1["x"] - r0["x"]) > 20 or abs(r1["y"] - r0["y"]) > 20, f"拖不动：{r0} → {r1}"

    page.keyboard.press("Escape")
    expect(page.locator(".fp-diag-mask")).to_have_count(0)


def test_bar_avoids_controls_on_mobile_viewport(page):
    """手机视口（390x844）同样不压控件——用户主要在手机上用。"""
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload(wait_until="domcontentloaded")
    page.evaluate(PROBE)
    page.wait_for_function("() => window.__fp_diag")
    _long_press(page, 900)
    expect(page.locator(".fp-diag-bar")).to_have_count(1)
    info = page.evaluate("""() => {
      const b = document.querySelector('.fp-diag-bar').getBoundingClientRect();
      const sel = 'button,a,input,textarea,[contenteditable="true"]';
      const clash = [...document.querySelectorAll(sel)]
        .filter(n => !n.closest('.fp-diag-bar,.fp-diag-pill,.fp-diag-toast'))
        .filter(n => { const r = n.getBoundingClientRect();
          return r.width && r.height &&
                 b.left < r.right && b.right > r.left &&
                 b.top < r.bottom && b.bottom > r.top; })
        .map(n => n.id || n.className || n.tagName);
      return { box: {x: Math.round(b.left), y: Math.round(b.top),
                     w: Math.round(b.width), h: Math.round(b.height)},
               vw: innerWidth, vh: innerHeight, clash };
    }""")
    assert info["clash"] == [], f"手机视口压住控件：{info}"
    assert info["box"]["w"] <= info["vw"], f"菜单超出屏幕宽度：{info}"


# ── 触屏：没有 hover，所以"点"只算选中，「确定」才落盘 ────────────────
# 需求原话：「手机没有hover，所以我希望click变成预览，然后悬浮窗内显示
# 确定按钮，实现选中」。分流看**这次输入的 pointerType**，不看设备类型——
# 触屏笔记本接鼠标时照样一点即记，不会因为"这台机器是触屏"就多一步确认。


@pytest.fixture()
def touch_page(server, browser):
    """触屏上下文（has_touch=True）+ 已登录。只有它能让 touchscreen.tap 生效。"""
    ctx = browser.new_context(has_touch=True, viewport={"width": 390, "height": 844}, device_scale_factor=3)
    pg = ctx.new_page()
    pg.set_default_timeout(15000)
    pg.goto(server.base_url + "/", wait_until="domcontentloaded")
    pg.fill("#authInput", server.token)
    pg.click("#authBtn")
    expect(pg.locator("#authOverlay")).to_be_hidden(timeout=20000)
    yield pg
    ctx.close()


def _move_bar_away(page, pt: dict) -> None:
    """浮窗若正压在目标点上，先拖到左上角——否则那一下会点到浮窗自己。
    用真实拖动（不是改样式），顺带再验一次拖动可用。"""
    b = page.locator(".fp-diag-bar").bounding_box()
    if not b:
        return
    inside = b["x"] <= pt["x"] <= b["x"] + b["width"] and b["y"] <= pt["y"] <= b["y"] + b["height"]
    if not inside:
        return
    page.mouse.move(b["x"] + 24, b["y"] + 8)
    page.mouse.down()
    page.mouse.move(8, 8, steps=6)
    page.mouse.up()


def test_touch_tap_previews_without_commit(touch_page):
    """触摸点一下 = 选中预览，**不**落盘：浮窗出「确定/重选」，归属已写出。"""
    pg = touch_page
    pos = _probe(pg)
    pg.wait_for_function("() => window.__fp_diag")
    _long_press(pg, 900)
    expect(pg.locator(".fp-diag-mask")).to_have_count(1)
    _move_bar_away(pg, pos)

    pg.touchscreen.tap(pos["x"], pos["y"])

    # 预览态的两个可观测特征：浮窗亮出动作区 + 元素被绿实线框锁定
    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(1)
    expect(pg.locator(".fp-diag-hl.sel")).to_have_count(1)
    # 但**没有**提交：模式还在、仍冻结、待发标记仍是空的
    expect(pg.locator(".fp-diag-mask")).to_have_count(1)
    assert pg.evaluate("() => window.__fp_diag.frozen()") is True, "预览期间不该解冻"
    assert pg.locator("#pendingFiles .pending-file").count() == 0, (
        "触摸点一下就直接提交了——手机上没有 hover，用户还没看见自己指了啥"
    )
    # 归属必须已经写在浮窗上（这就是"能确认指对了"的唯一依据）
    txt = pg.locator(".fp-diag-bar .w").inner_text()
    assert "messages.js" in txt, f"预览没写出归属：{txt!r}"


def test_touch_confirm_commits(touch_page, server):
    """点「确定」才落盘，且报告里记的是按下那一刻的快照。"""
    pg = touch_page
    pos = _probe(pg)
    pg.wait_for_function("() => window.__fp_diag")
    _long_press(pg, 900)
    _move_bar_away(pg, pos)
    pg.touchscreen.tap(pos["x"], pos["y"])
    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(1)

    pg.locator(".fp-diag-bar button.ok").click()

    expect(pg.locator(".fp-diag-mask")).to_have_count(0)
    expect(pg.locator("html[data-diag-frozen='1']")).to_have_count(0)
    label = pg.locator("#pendingFiles .pending-file").first.inner_text()
    m = re.search(r"diag-[\w.-]+\.json", label)
    assert m, f"确定后没有诊断文件：{label!r}"

    rep = _inbox_json(server, m.group(0))
    assert rep["kind"] == "mark"
    assert "messages.js" in rep["where"]["comp"], rep["where"]["comp"]
    assert rep["env"]["frozen"] is True
    assert rep["timeline"], "时间轴为空"


def test_touch_reselect_returns_to_picking(touch_page):
    """「重选」退回点选态：模式不退、冻结不断、也没留下任何提交。"""
    pg = touch_page
    pos = _probe(pg)
    pg.wait_for_function("() => window.__fp_diag")
    _long_press(pg, 900)
    _move_bar_away(pg, pos)
    pg.touchscreen.tap(pos["x"], pos["y"])
    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(1)

    pg.locator(".fp-diag-bar button.rt").click()

    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(0)
    expect(pg.locator(".fp-diag-hl.sel")).to_have_count(0)
    expect(pg.locator(".fp-diag-mask")).to_have_count(1)  # 仍在模式里
    assert pg.evaluate("() => window.__fp_diag.frozen()") is True
    assert pg.locator("#pendingFiles .pending-file").count() == 0

    # 重选之后还能再选一次（状态没卡死）
    pg.touchscreen.tap(pos["x"], pos["y"])
    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(1)


def test_mouse_still_commits_in_touch_device(touch_page, server):
    """同一台触屏设备接上鼠标 → 仍有 hover，一点即记，不弹「确定」。
    这条钉的是"按事件源分流"，防将来有人图省事改成按设备类型一刀切。"""
    pg = touch_page
    pos = _probe(pg)
    pg.wait_for_function("() => window.__fp_diag")
    _long_press(pg, 900)
    _move_bar_away(pg, pos)

    pg.mouse.click(pos["x"], pos["y"])

    expect(pg.locator(".fp-diag-mask")).to_have_count(0)
    expect(pg.locator(".fp-diag-bar.pick")).to_have_count(0)
    assert pg.locator("#pendingFiles .pending-file").count() >= 1, "触屏设备上用鼠标，反而被强制走预览了"


def test_no_toast_after_pick(page):
    """选中之后不许弹底部通知：它正好压住输入框，而待发标记本身就是回执。

    回归：原实现在 pick() 成功后 toast('✅ 已记录 …')，稳稳定定挡在输入框上——
    用户报障之后紧接着就要打字描述问题，这时候被自己刚触发的提示挡住。
    """
    pos = _probe(page)
    page.wait_for_function("() => window.__fp_diag")
    _long_press(page, 900)

    page.mouse.click(pos["x"], pos["y"])

    expect(page.locator(".fp-diag-mask")).to_have_count(0)
    expect(page.locator("#pendingFiles")).to_be_visible()  # 回执在待发标记里
    assert page.locator(".fp-diag-toast").count() == 0, "选中后又弹了悬浮通知（挡输入框）"
    assert page.locator("#pendingFiles .pending-file").count() >= 1


def test_bar_hides_internal_stash_counter(page):
    """浮窗只写「❄ 已冻结」，不暴露暂存帧数。

    回归：原来显示「❄ 已冻结 · N 帧暂存」。那个 N 是我确认"帧门真的在拦帧"用的
    内部计数，对用户没有意义，而且每涨一次都像在报"你的消息被吞了"。真溢出
    （丢过帧、补放还原不全）才该报警，那条由 stashDropped() 单独负责。
    """
    page.wait_for_function("() => window.__fp_diag")
    _long_press(page, 900)
    expect(page.locator(".fp-diag-bar")).to_have_count(1)

    txt = page.locator(".fp-diag-bar .t").inner_text()
    assert txt.strip() == "❄ 已冻结", f"浮窗暴露了内部计数：{txt!r}"
    assert "帧" not in txt, f"浮窗出现了「帧」字样：{txt!r}"

    page.keyboard.press("Escape")
    expect(page.locator(".fp-diag-mask")).to_have_count(0)
