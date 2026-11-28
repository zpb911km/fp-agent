"""用户按下发送后，自己那条消息必须出现在消息列表里。

要锁住的不变量（用户 2026-11-28 报告的症状：按了发送，看不见自己发的消息）：
1. 空闲发送：后端 ``user_message`` 帧到达 → 气泡出现（前端**不**做乐观渲染，
   一切都由这一帧驱动，所以这一帧能不能落到 DOM 就是唯一判据）；
2. 忙时发送：后端 ``queued`` 回执 → ⏳ 气泡出现在末尾，并在随后的
   ``user_message`` 里就地转正（不重复、不消失）；
3. 发送后立刻发生「视图整体重建」（重连取在途快照 / 重写挂起后的收尾刷新）时，
   重建出来的列表里也必须有这条消息——它是「我的消息不见了」最可能的现场。

做法（与 `test_webui_busy_send_e2e.py` 同一套）：拦 ``WebSocket.prototype.send``
只记账不转交，然后用 ``window.__fp_dispatch`` 原样投递**真实后端会发的帧**。
这样既不消耗任何 LLM 调用，又能逐帧控制到达时机。
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


# 拦出站帧：记进 window.__sentFrames，不转交给真正的 socket。
_SPY = """() => {
    window.__sentFrames = [];
    WebSocket.prototype.send = function (d) { window.__sentFrames.push(String(d)); };
    return true;
}"""

_SENT = """() => (window.__sentFrames || []).map(s => JSON.parse(s)).filter(f => f.type === 'message')"""


def _dispatch(pg, event):
    pg.evaluate("e => window.__fp_dispatch(e)", event)


def _user_texts(pg):
    return [t.strip() for t in pg.locator(".user-msg .msg-content").all_inner_texts() if t.strip()]


def _send(pg, text):
    """走真实输入路径：填框 → Enter（桌面态）。"""
    pg.fill("#inputField", text)
    pg.click("#sendBtn")


def test_30_idle_send_shows_own_message(page):
    """空闲发送：user_message 帧到达 → 我的那句话出现在列表里。"""
    page.evaluate(_SPY)
    _send(page, "空闲发送的一句话")

    # 前端出站帧正确（发送意图成立）
    assert [f["content"] for f in page.evaluate(_SENT)] == ["空闲发送的一句话"]

    # 后端随之广播 user_message（本文件不真发，手工投递同一形状的帧）
    _dispatch(page, {"type": "user_message", "content": "空闲发送的一句话"})
    expect(page.locator(".user-msg .msg-content").last).to_have_text("空闲发送的一句话")
    assert _user_texts(page) == ["空闲发送的一句话"]


def test_31_busy_send_queues_then_promotes(page):
    """忙时发送：⏳ 排队气泡出现在末尾，消费时就地转正（不重复）。"""
    page.evaluate(_SPY)
    _dispatch(page, {"type": "connected", "processing": True})  # 切忙态（真实事件路径）
    _send(page, "排队中的一句话")

    _dispatch(page, {"type": "queued", "content": "排队中的一句话"})
    bubble = page.locator(".user-msg").last
    expect(bubble).to_contain_text("排队中的一句话")
    expect(bubble.locator(".queued-flag")).to_be_visible()

    # 消费：ON_CTX_APPEND 的正式 user_message 到达 → 同一气泡转正，不新建
    _dispatch(page, {"type": "user_message", "content": "排队中的一句话"})
    assert _user_texts(page) == ["排队中的一句话"]
    expect(page.locator(".user-msg").last.locator(".queued-flag")).to_have_count(0)


def test_32_message_survives_snapshot_rebuild(page):
    """发送后立刻整体重建（重连取在途快照）：重建后的列表里仍有我的消息。"""
    page.evaluate(_SPY)
    _send(page, "重建后仍在的一句话")
    _dispatch(page, {"type": "user_message", "content": "重建后仍在的一句话"})
    expect(page.locator(".user-msg .msg-content").last).to_have_text("重建后仍在的一句话")

    # 在途快照：形状与 /messages?include_live=1 完全一致（含本轮未落盘条目）
    snap = {
        "session_id": "s_test",
        "total": 1,
        "non_system_count": 1,
        "messages": [
            {"index": 1, "role": "user", "content": "重建后仍在的一句话"},
        ],
        "live": {"seq": 10, "processing": True, "streaming": None, "queued": []},
    }
    page.route(
        "**/api/sessions/*/messages?*include_live=1*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(snap)),
    )
    _dispatch(
        page,
        {
            "type": "connected",
            "resync": False,
            "processing": True,
            "run_id": "r2",
            "seq": 10,
            "live": True,
            "session_id": "s_test",
        },
    )
    page.wait_for_timeout(1200)
    assert _user_texts(page) == ["重建后仍在的一句话"]


def test_33_message_sent_during_rebuild_window_survives(page):
    """发送撞上「视图整体重建」的空窗：我的消息不得被 clearUI 抹掉。

    现场（用户报告的那一类的机制）：`history_changed`（上下文被重写——/back、
    /sc、命令改写、插件退化历史块…）到达时 turn 已收尾 → 前端 `clearUI()`
    立刻清空，然后 **100ms 之后**才发出快照请求。这 100ms 里到达的实时帧会
    渲染进 DOM，随即被快照落地的 `clearUI()` 抹掉；而它们的 seq 已被去重器
    消费，不会重放 → 那条消息**永久不可见**（刷新页面才回来）。

    用户视角：上一轮刚结束（done），我马上按发送 → 我说的话不见了。
    """
    page.evaluate(_SPY)

    # 快照桩：重建出来的列表里**没有**我这一秒刚发的那条（它还在服务端路上），
    # 游标也停在它之前——这正是「补放增量」该把它接上的场景。
    snap = {
        "session_id": "s_test",
        "total": 1,
        "non_system_count": 1,
        "messages": [{"index": 1, "role": "user", "content": "上一轮的话"}],
        "live": {"seq": 5, "processing": False, "streaming": None, "queued": []},
    }
    page.route(
        "**/api/sessions/*/messages?*include_live=1*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(snap)),
    )

    # 上下文被重写 → 前端 clearUI + 100ms 后才取快照（这里就是那个空窗）。
    # 用户消息必须在**同一个 tick** 里紧跟其后到达，才落在空窗内——真实链路
    # 是「按下发送 → 后端 append → 广播」，往返几十 ms，正好撞得进这 100ms。
    # 注入走 __fp_frame（经 onRaw：与真实 WS 帧同路，受快照闸门约束）。
    # 不能用 __fp_dispatch —— 它跳过闸门，测的就不是真实链路了。
    page.evaluate(
        """() => {
            window.__fp_frame({type: 'history_changed', msg_count: 3});
            window.__fp_frame({type: 'user_message', content: '空窗里发出的那句话'});
        }"""
    )
    page.fill("#inputField", "空窗里发出的那句话")

    page.wait_for_timeout(1500)
    assert "空窗里发出的那句话" in _user_texts(page), f"发送撞上重建窗口时消息丢了：实际列表 = {_user_texts(page)}"
