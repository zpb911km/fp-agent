"""WebUI 会话卡片新交互 e2e：卡身点开合 / 「↗ 打开会话」切会话 / pwd meta 行。

被这套用例钉住的三条设计（都是用户明确要求的行为契约）：

  1. **`⋯` 按钮已删除** —— 卡片右上角不再有「更多操作」，开合入口只剩卡身
     （点击 / Enter / Space）。断言既查 DOM 里没有该元素，也查点卡身能开合。
  2. **点卡身不再切换会话** —— 原来「点一下卡片就跳过去」的隐式行为取消，
     改为菜单里显式的「↗ 打开会话」。故点开卡片后当前会话必须**没变**。
  3. **pwd 行不可省略** —— meta 首行是 `📁 <会话 cwd> pwd`，长路径必须完整
     可见（.sim-row-pwd 覆盖了 .sim-v 的 nowrap/ellipsis）。

隔离：自造独立会话文件（不调 LLM、不动既有会话），用例结束删除；真实切换
只在自起服务时做（``server.external`` 为真时跳过——那会把用户当前会话切走）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

_LONG_CWD = "/home/zpb/codes/AI/agent/packages/fp-webui/src/fp_webui/static/js/features"

_DIR_VARS = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "APPDATA", "LOCALAPPDATA")

_SESSIONS_DIR: Path | None = None


@pytest.fixture(autouse=True)
def _pin_sessions_dir(server):
    global _SESSIONS_DIR
    _SESSIONS_DIR = _compute_sessions_dir(external=server.external)
    try:
        yield
    finally:
        _SESSIONS_DIR = None


def _compute_sessions_dir(*, external: bool) -> Path:
    from fp_core.config import get_data_dir

    if external:
        saved = {k: os.environ.pop(k, None) for k in _DIR_VARS}
        try:
            d = Path(get_data_dir()) / "sessions"
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
    else:
        d = Path(get_data_dir()) / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sessions_dir() -> Path:
    assert _SESSIONS_DIR is not None, "_pin_sessions_dir 夹具未生效"
    return _SESSIONS_DIR


def _make_session(tmp_title: str, cwd: str | None = _LONG_CWD) -> str:
    from datetime import datetime

    sid = datetime.now().strftime("s_%y%m%d_%H%M%S%f")
    meta: dict = {
        "__meta__": True,
        "id": sid,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "summary": tmp_title,
        "message_count": 2,
    }
    if cwd is not None:
        meta["cwd"] = cwd
    lines = [
        json.dumps(meta, ensure_ascii=False),
        json.dumps({"role": "user", "content": "卡片交互 e2e 的原始消息"}, ensure_ascii=False),
        json.dumps({"role": "assistant", "content": "ok"}, ensure_ascii=False),
    ]
    (_sessions_dir() / f"{sid}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sid


def _drop_session(sid: str) -> None:
    for p in (_sessions_dir() / f"{sid}.jsonl", _sessions_dir() / f"{sid}.jsonl.metatmp"):
        if p.exists():
            p.unlink()


def _api(server, path: str, method: str = "GET") -> dict:
    req = urllib.request.Request(
        server.base_url + path,
        headers={"Authorization": "Bearer " + server.token},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)


def _current_sid(server) -> str:
    for s in _api(server, "/api/sessions")["sessions"]:
        if s["is_current"]:
            return s["id"]
    return ""


def _open_list(page) -> None:
    """确保侧栏展开（窄屏默认收起，否则卡片不可见）。"""
    toggle = page.locator("#sidebarToggle")
    if toggle.count():
        sidebar = page.locator("#sidebar")
        if "collapsed" in (sidebar.get_attribute("class") or ""):
            toggle.click()
    page.wait_for_selector("#sessionsList .session-item", timeout=15000)


def test_card_body_toggles_menu_without_switching(server, page):
    """点卡身 = 开合菜单；当前会话必须没变（切换已收进菜单按钮）。"""
    sid = _make_session("e2e 卡片开合")
    before = _current_sid(server)
    try:
        page.reload(wait_until="domcontentloaded")
        expect(page.locator("#authOverlay")).to_be_hidden(timeout=20000)
        _open_list(page)

        card = page.locator(f'.session-item[data-sid="{sid}"]')
        expect(card).to_be_visible(timeout=15000)

        # ① 「⋯」按钮已从 DOM 消失
        assert page.locator(".session-more-btn").count() == 0, "⋯ 按钮应已删除"

        # ② 默认收起
        expect(card).to_have_attribute("aria-expanded", "false")
        expect(card.locator(".session-item-menu")).to_be_hidden()

        # ③ 点卡身（信息区）→ 展开，且**没有切会话**
        card.locator(".session-item-info").click()
        expect(card).to_have_attribute("aria-expanded", "true")
        expect(card.locator(".session-item-menu")).to_be_visible()
        assert _current_sid(server) == before, "点卡身不应再切换会话"

        # ④ 再点 → 收起（toggle）
        #    必须点信息区：展开后卡片几何中心落在菜单里，而菜单内部空白
        #    （meta/路径区）按设计不响应开合——否则用户想选中复制路径就会被收起。
        card.locator(".session-item-info").click()
        expect(card).to_have_attribute("aria-expanded", "false")
        expect(card.locator(".session-item-menu")).to_be_hidden()

        # ⑤ 键盘等价：Enter 开合
        card.focus()
        card.press("Enter")
        expect(card).to_have_attribute("aria-expanded", "true")
        expect(card.locator(".session-item-menu")).to_be_visible()
    finally:
        _drop_session(sid)


def test_pwd_row_is_complete_and_wraps(server, page):
    """meta 首行 pwd：完整路径（不省略）+ 允许折行。"""
    sid = _make_session("e2e pwd 行")
    try:
        page.reload(wait_until="domcontentloaded")
        expect(page.locator("#authOverlay")).to_be_hidden(timeout=20000)
        _open_list(page)

        card = page.locator(f'.session-item[data-sid="{sid}"]')
        expect(card).to_be_visible(timeout=15000)
        card.locator(".session-item-info").click()

        row = card.locator(".session-item-meta .sim-row-pwd")
        expect(row).to_be_visible()
        # 首行：pwd 排在最前（定位信息先于日期/用量）
        first = card.locator(".session-item-meta .sim-row").first
        expect(first).to_have_class("sim-row sim-row-pwd")

        value = row.locator(".sim-v")
        expect(value).to_have_text(_LONG_CWD)  # 完整，不含省略号
        expect(row.locator(".sim-l")).to_have_text("pwd")

        # 不可省略的 CSS 契约：不 nowrap、不 ellipsis、允许任意位置断行
        css = value.evaluate(
            "el => { const s = getComputedStyle(el);"
            " return {ws: s.whiteSpace, to: s.textOverflow, ov: s.overflow,"
            " ow: s.overflowWrap, wb: s.wordBreak}; }"
        )
        assert css["ws"] == "normal", css
        assert css["to"] == "clip", css
        assert css["ov"] == "visible", css
        assert css["ow"] in ("anywhere", "break-word"), css
        assert css["wb"] in ("break-all", "break-word"), css
    finally:
        _drop_session(sid)


def test_open_session_button_switches(server, page):
    """菜单里的「↗ 打开会话」承担原「点卡即切换」的职责。"""
    if server.external:
        pytest.skip("复用外部服务时不动用户当前会话（切换有副作用：cwd 会跟着换）")
    sid = _make_session("e2e 打开会话")
    before = _current_sid(server)
    try:
        page.reload(wait_until="domcontentloaded")
        expect(page.locator("#authOverlay")).to_be_hidden(timeout=20000)
        _open_list(page)

        card = page.locator(f'.session-item[data-sid="{sid}"]')
        expect(card).to_be_visible(timeout=15000)
        card.locator(".session-item-info").click()

        btn = card.locator(".session-load-btn")
        expect(btn).to_be_visible()
        expect(btn).to_have_text("↗ 打开会话")
        btn.click()

        # 后端当前会话变成本例造的会话（轮询等 WS/接口落定）
        deadline = time.time() + 15
        while time.time() < deadline:
            if _current_sid(server) == sid:
                break
            time.sleep(0.3)
        assert _current_sid(server) == sid, "「↗ 打开会话」应把当前会话切到目标"
    finally:
        # 收尾：把服务的「当前会话/cwd 基准」还原，别把后续用例留在本用例目录里。
        # 原位会话若是内存新会话（盘上没文件），切回会 404 → 改清空当前会话。
        try:
            ids = {s["id"] for s in _api(server, "/api/sessions")["sessions"]}
            if before and before in ids:
                _api(server, f"/api/sessions/{before}/switch", method="POST")
            else:
                _api(server, "/api/sessions/clear", method="POST")
        except Exception:  # 还原失败不该掩盖断言结论，但也不该让测试红
            pass
        _drop_session(sid)
