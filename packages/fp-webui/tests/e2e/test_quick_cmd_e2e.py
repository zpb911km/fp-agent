"""客户端插件 quick-cmd e2e：侧边栏「⚡ 快速命令」+ 命令浮层（Ctrl+/）。

这个用例的主要价值是**回归防线**：它盯的是用户报的那个现场
（diag-20261125-145252-syyj：`button#cmdBtn` 点了没反应，errors 为空）。
真因是「同一次点击里开 → 冒泡到 document → 被宿主的『点 .input-area 之外就关』
处理器关掉」。所以 n1 断言的不是「浮层存在」，而是**一次点击之后它仍然开着**，
并且列表真的被 /api/commands 填上了。浮层若被同帧关掉，这里必失败。

分层：
  n1 开合 —— 点按钮打开且保持打开、位置（侧边栏底部 / .input-area 内）
  n2 交互 —— 选中填进输入框 + 键盘（Ctrl+/ ↑↓ Enter Esc）+ 点外部关闭
  n3 生命周期 —— 🧩 关掉插件后 DOM/<style>/接缝一点不剩，再开复原
  n4 包内无残留 —— 宿主静态资源里不该再有任何 cmdpalette 痕迹（无需浏览器）

插件来自本机真实数据目录（quick-cmd 本来就是这个机器上的插件），e2e 用隔离
数据目录起服务，所以缺席时 skip 而不是假绿——与 test_price_indicator_e2e.py 同一取舍。
"""

from __future__ import annotations

import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

PLUGIN = "quick-cmd"
MANAGER = "protocol-draft"

BTN = "#fpQcBtn"
PALETTE = "#fpQcPalette"
LIST = "#fpQcList"
ITEM = ".fp-qc-item"
STYLE = "#fp-qc-style"
INPUT = "#inputField"


def _real_addons_dir() -> Path:
    """本机真实插件目录。FP_TEST_REAL_DATA_DIR 优先，否则按 HOME 推（根 conftest 只钉 XDG_*）。"""
    explicit = os.environ.get("FP_TEST_REAL_DATA_DIR", "")
    if explicit:
        return Path(explicit) / "private" / "addons"
    return Path.home() / ".local" / "share" / "fp" / "private" / "addons"


def _isolated_addons_dir() -> Path:
    return Path(os.environ["XDG_DATA_HOME"]) / "fp" / "private" / "addons"


@pytest.fixture()
def addons_installed(server):  # noqa: ARG001 —— 只要服务起来了，env 就一定是隔离那份
    """把本机真实的 quick-cmd（含引导插件）复制进隔离数据目录。

    必须在 `server` 之后（同 price 用例）：服务按同一份 env 算插件目录路径，
    清单每次请求现扫，页面加载时插件已在盘上即可。
    """
    src_root = _real_addons_dir()
    dst_root = _isolated_addons_dir()
    copied: list[str] = []
    for name in (PLUGIN, MANAGER):
        src = src_root / name
        if not (src / "index.js").is_file():
            continue
        shutil.copytree(src, dst_root / name, dirs_exist_ok=True)
        copied.append(name)

    if PLUGIN not in copied:
        pytest.skip(f"本机未安装插件 {PLUGIN}（{src_root / PLUGIN}）")
    yield copied
    for name in copied:
        shutil.rmtree(dst_root / name, ignore_errors=True)


def _wait_ready(page: Page) -> None:
    page.wait_for_function(
        "() => !!(window.__fp_quickcmd && window.__fp_quickcmd.state.on)",
        timeout=25000,
    )


def _commands(page: Page) -> list[dict[str, str]]:
    """直接问接口要一份真相：列表渲染对不对，以它为准而不是以 DOM 文案猜。"""
    return page.evaluate(
        """async () => {
             const r = await fetch('/api/commands', {
               headers: { Authorization: 'Bearer ' + sessionStorage.getItem('webui_token') },
             });
             const d = await r.json();
             return d.commands || [];
           }"""
    )


# ── n1 开合（用户报的 bug 的回归防线）────────────────────────


def test_click_button_opens_palette_and_keeps_it_open(addons_installed, page):  # noqa: ARG001
    _wait_ready(page)

    # 挂载位置：侧边栏底部（自己建的 .fp-qc-foot），不是输入栏
    assert page.evaluate("() => !!document.querySelector('#sidebar .fp-qc-foot > #fpQcBtn')"), (
        "按钮必须挂在 #sidebar 的 .fp-qc-foot 里"
    )

    # 浮层落位：插在 .input-area 内、.input-hint 之前（原 #cmdPalette 的位置）
    assert page.evaluate(
        """() => {
             const p = document.getElementById('fpQcPalette');
             return !!p && p.parentElement.classList.contains('input-area')
                    && p.nextElementSibling && p.nextElementSibling.classList.contains('input-hint');
           }"""
    ), "浮层必须在 .input-area 内、.input-hint 之前"

    expect(page.locator(PALETTE)).to_be_hidden()  # 初始收起

    page.locator(BTN).click()

    # ★ 核心断言：这一次点击之后浮层必须**还开着**（旧实现就是在这里被同帧关掉）
    expect(page.locator(PALETTE)).to_be_visible()
    assert page.evaluate("() => window.__fp_quickcmd.isOpen()") is True

    # 列表内容与 /api/commands 一致
    cmds = _commands(page)
    assert cmds, "命令注册表为空，无法验证选区（视为环境问题）"
    expect(page.locator(ITEM)).to_have_count(len(cmds))
    names = page.evaluate("() => Array.from(document.querySelectorAll('#fpQcList .fp-qc-key')).map(e => e.textContent)")
    assert names == [c["name"] for c in cmds], f"列表与接口不一致: {names[:3]} vs {[c['name'] for c in cmds[:3]]}"

    # 鼠标与键盘共用同一个高亮（state.hi）：hover 第二行 → 只有它 highlighted
    page.locator(ITEM).nth(1).hover()
    hl = page.evaluate(
        "() => Array.from(document.querySelectorAll('.fp-qc-item'))"
        ".map((e, i) => e.classList.contains('highlighted') ? i : -1).filter(i => i >= 0)"
    )
    assert hl == [1], f"hover 高亮应唯一且在第 2 行，实得 {hl}"

    # 再点一次 = 收起（同一个按钮 toggle）
    page.locator(BTN).click()
    expect(page.locator(PALETTE)).to_be_hidden()


# ── n2 交互：选中 / 键盘 / 点外部关闭 ───────────────────────


def test_select_and_keyboard(addons_installed, page):  # noqa: ARG001
    _wait_ready(page)
    cmds = _commands(page)
    assert cmds, "命令注册表为空"

    # ① 点列表项 → 命令名填进输入框、浮层收、输入框聚焦、input 事件已触发（宿主 autoResize 跑过）
    page.locator(BTN).click()
    expect(page.locator(ITEM)).to_have_count(len(cmds))
    page.evaluate("() => window.__fp_quickcmd.select(0)")
    assert page.input_value(INPUT) == cmds[0]["name"] + " ", page.input_value(INPUT)
    expect(page.locator(PALETTE)).to_be_hidden()
    assert page.evaluate("() => document.activeElement && document.activeElement.id") == "inputField"
    page.fill(INPUT, "")

    # ② Ctrl+/ 打开（焦点在输入框里也要生效：捕获阶段挂 document）
    #    先把光标挪到左上角再按：面板展开会把 .input-area 顶上去（底部锚定），
    #    光标若停在输入区上方，新出现的列表行会正好落到光标底下，mouseover 把
    #    state.hi 挪过去（设计如此——鼠标与键盘共用一个 hi），键盘起点就不确定了。
    page.locator(INPUT).click()
    page.mouse.move(2, 2)
    page.keyboard.press("Control+/")
    expect(page.locator(PALETTE)).to_be_visible()

    # ③ ↓ 高亮第一条，Enter 选中；且这次 Enter 不能变成「发送消息」
    page.keyboard.press("ArrowDown")
    assert page.evaluate("() => window.__fp_quickcmd.state.hi") == 0
    assert page.locator(ITEM).first.get_attribute("class").find("highlighted") >= 0
    page.keyboard.press("Enter")
    expect(page.locator(PALETTE)).to_be_hidden()
    assert page.input_value(INPUT) == cmds[0]["name"] + " ", "Enter 必须选中而不是发送"
    page.fill(INPUT, "")

    # ④ Esc 关闭（开着时）
    page.keyboard.press("Control+/")
    expect(page.locator(PALETTE)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(PALETTE)).to_be_hidden()

    # ⑤ 点面板外（消息区）关闭
    page.keyboard.press("Control+/")
    expect(page.locator(PALETTE)).to_be_visible()
    page.locator("#messagesContainer").click(position={"x": 5, "y": 5})
    expect(page.locator(PALETTE)).to_be_hidden()


# ── n3 生命周期（关掉必须一点不剩）──────────────────────────


def test_toggle_off_removes_everything(addons_installed, page):  # noqa: ARG001
    if MANAGER not in addons_installed:
        pytest.skip(f"本机未安装引导插件 {MANAGER}，无菜单可点")
    _wait_ready(page)
    expect(page.locator(BTN)).to_be_visible()
    expect(page.locator(STYLE)).to_have_count(1)

    btn = page.locator("#fpAddonBtn")
    expect(btn).to_be_visible(timeout=20000)
    btn.click()
    row = page.locator(".fp-addon-row", has_text="快速命令")
    expect(row).to_be_visible()
    sw = row.locator(".fp-addon-switch")
    assert sw.get_attribute("aria-checked") == "true"

    sw.click()  # 关：deactivate 立即生效
    expect(page.locator(BTN)).to_have_count(0)
    expect(page.locator(PALETTE)).to_have_count(0)
    expect(page.locator(STYLE)).to_have_count(0)
    assert page.evaluate("() => typeof window.__fp_quickcmd") == "undefined", "接缝也要删掉"
    # 关掉插件后 Ctrl+/ 不能留下半截行为（没有浮层可开）
    page.keyboard.press("Control+/")
    expect(page.locator(PALETTE)).to_have_count(0)

    sw.click()  # 再开：activate 重跑，可逆
    expect(page.locator(BTN)).to_be_visible()
    expect(page.locator(STYLE)).to_have_count(1)
    page.locator(BTN).click()
    expect(page.locator(PALETTE)).to_be_visible()


# ── n4 包内无残留（纯 HTTP，不需要浏览器）────────────────────


def _get(base: str, path: str) -> tuple[int, str]:
    req = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read().decode("utf-8", "replace")


def test_package_has_no_leftovers(server):
    """组件整块归插件后，宿主包里不该再有任何它的痕迹。"""
    base = server.base_url

    status, html = _get(base, "/")
    assert status == 200
    for stale in ("cmdPalette", "cmdBtn", "cmdList", "cmd-palette", "sidebar-foot", "toggleCmdPalette"):
        assert stale not in html, f"index.html 仍残留 {stale!r}（组件应已迁到插件 quick-cmd）"

    # 旧组件文件必须已经不在了（404 = 删干净；200 说明只是改了引用没删文件）
    status, _ = _get(base, "/static/js/components/cmdpalette.js")
    assert status == 404, f"包内仍可访问 cmdpalette.js（HTTP {status}）"

    # ui.js 不再 re-export 它（否则 import 会 404 把整页拖挂）
    status, ui = _get(base, "/static/js/ui.js")
    assert status == 200
    assert "cmdpalette" not in ui

    # 命令面板整块 CSS 也已随组件迁出
    status, css = _get(base, "/static/css/components.css")
    assert status == 200
    assert ".cmd-palette" not in css, "components.css 仍残留命令面板样式"
