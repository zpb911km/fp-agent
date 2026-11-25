"""范例插件 deepseek-price e2e：徽章右侧的峰谷价指示器。

三层断言：
  n1 跟随徽章 —— 非 deepseek 隐藏、deepseek 出现、位置紧贴徽章右侧
  n2 峰谷判定 —— 冻结时钟到北京 09:30 / 13:00 / 国庆 10:00，看指示器翻转
  n3 生命周期 —— 🧩 菜单关掉后元素与自注入 <style> 一起消失，再开复原

n2 为什么要冻结时钟：判定依赖 `new Date()`，真跑只能撞运气（一天里 8 小时是峰价）。
playwright 的 clock 冻结后页面定时器不跑，所以这里**不依赖**自动等待与 30s 定时器，
一律显式调 `window.__fp_price.tick()` 再直接读 DOM（node 侧超时不受冻结影响）。

插件来自本机真实数据目录（范例插件本来就是给本机用的），e2e 用隔离数据目录起服务，
所以缺席时 skip 而不是假绿——与 test_addons_e2e.py 同一取舍。
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

BADGE = "#modelBadge"
IND = "#fpDspBadge"
STYLE = "#fp-dsp-style"
PLUGIN = "deepseek-price"
MANAGER = "protocol-draft"
TZ8 = timezone(timedelta(hours=8))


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
    """把本机真实的范例插件（及引导插件）复制进隔离数据目录。"""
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
        pytest.skip(f"本机未安装范例插件 {PLUGIN}（{src_root / PLUGIN}）")
    yield copied
    for name in copied:
        shutil.rmtree(dst_root / name, ignore_errors=True)


def _wait_ready(page: Page) -> None:
    """等引导插件把范例插件拉起来、且节假日表已加载（否则节假日判据会假绿）。"""
    page.wait_for_function(
        "() => !!(window.__fp_price && window.__fp_price.state.on && window.__fp_price.state.holidays)",
        timeout=25000,
    )


def _set_badge(page: Page, text: str) -> None:
    page.evaluate("t => { document.getElementById('modelBadge').textContent = t; }", text)
    page.evaluate("() => window.__fp_price.tick()")


def _ind(page: Page) -> dict[str, object]:
    return page.evaluate(
        """() => {
             const el = document.getElementById('fpDspBadge');
             if (!el) return { exists: false };
             return {
               exists: true, hidden: el.hidden, text: el.textContent,
               peak: el.dataset.peak, title: el.title,
               rightOfBadge: el.previousElementSibling === document.getElementById('modelBadge'),
             };
           }"""
    )


# ── n1 跟随徽章 ─────────────────────────────────────────────


def test_indicator_only_for_deepseek_right_of_badge(addons_installed, page):  # noqa: ARG001
    _wait_ready(page)

    _set_badge(page, "gpt-4o")
    assert _ind(page)["hidden"] is True, "非 deepseek 模型必须隐藏指示器（不留空位）"

    _set_badge(page, "—")
    assert _ind(page)["hidden"] is True, "未连接（—）也必须隐藏"

    for model in ("deepseek-flash", "deepseek-v4-pro", "DeepSeek-Reasoner"):
        _set_badge(page, model)
        d = _ind(page)
        assert d["exists"] and d["hidden"] is False, f"{model} 应显示指示器"
        assert d["rightOfBadge"] is True, "指示器必须紧贴在 #modelBadge 右侧（previousElementSibling 是徽章）"
        assert d["text"] in ("⚡ 峰价", "🌙 谷价"), f"{model} 文案异常: {d['text']!r}"
        assert "北京" in str(d["title"]), "tooltip 应带北京时间"
        assert "09:00-12:00" in str(d["title"]), "tooltip 应写明峰价时段"

    # 模型切走再切回：靠 MutationObserver 自动跟随，不需要手动 tick
    page.evaluate("() => { document.getElementById('modelBadge').textContent = 'gpt-4o'; }")
    expect(page.locator(IND)).to_be_hidden()
    page.evaluate("() => { document.getElementById('modelBadge').textContent = 'deepseek-flash'; }")
    expect(page.locator(IND)).to_be_visible()


# ── n2 峰谷判定（冻结时钟）──────────────────────────────────

# 同一页面里逐点改时钟，**刻意不拆成 9 个用例**：每个用例都是一次全新 context、
# 一次真实登录，而 /api/auth 按 IP 限频（10s 内 5 次）——拆开跑会在整套里撞限频，
# 失败现象是「登录失败」而不是断言不符（实测：12 个用例连跑撞过 2 次）。
CLOCK_CASES = [
    (datetime(2026, 11, 25, 9, 30, tzinfo=TZ8), "⚡ 峰价"),  # 周三上午窗口内
    (datetime(2026, 11, 25, 11, 59, tzinfo=TZ8), "⚡ 峰价"),  # 窗口右边界前一刻
    (datetime(2026, 11, 25, 12, 0, tzinfo=TZ8), "🌙 谷价"),  # 午间空档（左闭右开）
    (datetime(2026, 11, 25, 14, 0, tzinfo=TZ8), "⚡ 峰价"),  # 下午窗口起点
    (datetime(2026, 11, 25, 18, 0, tzinfo=TZ8), "🌙 谷价"),  # 下午窗口终点
    (datetime(2026, 11, 25, 3, 0, tzinfo=TZ8), "🌙 谷价"),  # 凌晨
    (datetime(2026, 11, 28, 10, 0, tzinfo=TZ8), "🌙 谷价"),  # 周六（周末全天谷）
    (datetime(2026, 10, 1, 10, 0, tzinfo=TZ8), "🌙 谷价"),  # 国庆（周四 + 法定节假日）
    (datetime(2026, 10, 8, 10, 0, tzinfo=TZ8), "⚡ 峰价"),  # 节后同星期同时刻 → 回峰
]


def test_peak_valley_flips_with_clock(addons_installed, page):  # noqa: ARG001
    _wait_ready(page)
    _set_badge(page, "deepseek-flash")

    page.clock.install()
    wrong: list[str] = []
    for when, want in CLOCK_CASES:
        page.clock.set_fixed_time(when)
        page.evaluate("() => window.__fp_price.tick()")  # 时钟冻结 → 30s 定时器不跑，显式触发
        got = _ind(page)
        if got["text"] != want or got["peak"] != ("1" if want == "⚡ 峰价" else "0"):
            wrong.append(f"{when.isoformat()} 期望 {want} 实得 {got['text']!r}(peak={got['peak']})")
    assert not wrong, "峰谷判定不符：\n" + "\n".join(wrong)


def test_indicator_reports_missing_holiday_year(addons_installed, page):  # noqa: ARG001
    """缺年份不静默：tooltip 必须显式告警（范例插件的降级约定）。"""
    _wait_ready(page)
    _set_badge(page, "deepseek-flash")
    page.clock.install()
    page.clock.set_fixed_time(datetime(2031, 3, 5, 10, 0, tzinfo=TZ8))  # 2031 无节假日表
    page.evaluate("() => window.__fp_price.tick()")
    title = str(_ind(page)["title"])
    assert "缺 2031 年节假日表" in title, title


# ── n3 生命周期（关掉必须一点不剩）──────────────────────────


def test_toggle_off_removes_indicator_and_style(addons_installed, page):  # noqa: ARG001
    if MANAGER not in addons_installed:
        pytest.skip(f"本机未安装引导插件 {MANAGER}，无菜单可点")
    _wait_ready(page)
    _set_badge(page, "deepseek-flash")
    expect(page.locator(IND)).to_be_visible()
    expect(page.locator(STYLE)).to_have_count(1)

    btn = page.locator("#fpAddonBtn")
    expect(btn).to_be_visible(timeout=20000)
    btn.click()
    row = page.locator(".fp-addon-row", has_text="DeepSeek 峰谷价")
    expect(row).to_be_visible()
    sw = row.locator(".fp-addon-switch")
    assert sw.get_attribute("aria-checked") == "true"

    sw.click()  # 关：deactivate 立即生效
    expect(page.locator(IND)).to_have_count(0)
    expect(page.locator(STYLE)).to_have_count(0)
    assert page.evaluate("() => typeof window.__fp_price") == "undefined", "接缝也要删掉"
    assert page.evaluate("() => localStorage.getItem('fp_addons_enabled')").find('"deepseek-price":false') >= 0

    sw.click()  # 再开：activate 重跑
    expect(page.locator(IND)).to_be_visible()
    expect(page.locator(STYLE)).to_have_count(1)
    assert _ind(page)["rightOfBadge"] is True
