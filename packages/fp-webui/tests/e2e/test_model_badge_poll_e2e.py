"""模型徽章 5s 轮询 e2e。

由来：diag-20261123-150415 —— 徽章只在三处改写（WS onopen 的 /api/health 快照、
reload_done、新建 Agent），模型经别的路径变化时没有任何事件可推 → 徽章停在旧值，
用户报「这个组件不能实时更新」。改法见 js/features/healthpoll.js。

判据：把徽章改脏（模拟「后端已变、前端没收到事件」），先确认**没有事件**在毫秒级
拉回它，再要求 6.5s 内自己回到 /api/health 的当前值 —— 5s 节拍 + 余量。
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

BADGE = "#modelBadge"
STALE = "stale-model-from-nowhere"


def test_28_model_badge_self_heals_via_5s_poll(page):
    real = page.evaluate("() => fetch('/api/health').then(r => r.json()).then(h => h.agent)")
    assert real, "后端 /api/health 未给出 agent（模型名），无从比对"

    page.evaluate(
        "([sel, v]) => { document.querySelector(sel).textContent = v; }",
        [BADGE, STALE],
    )
    assert page.locator(BADGE).inner_text() == STALE

    # 先给 1.2s：此刻必须还是脏的 —— 说明没有事件路径在顺手修它，
    # 后面的复原只能来自轮询，这条否则会假绿。
    page.wait_for_timeout(1200)
    assert page.locator(BADGE).inner_text() == STALE, "改脏后 1.2s 内就被拉回 → 存在事件推送，本用例的轮询判据失效"

    expect(page.locator(BADGE)).to_have_text(real, timeout=7000)
