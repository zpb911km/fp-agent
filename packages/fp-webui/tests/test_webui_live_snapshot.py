"""在途快照（live snapshot）：忙时重连不再重演事件流，改取一份同构消息快照。

## 被锁住的缺陷

忙（本轮尚未落盘）时重连，旧协议只有两条路，**两条都会错**：

  1. ``seq > 0`` 只补 ``seq > lastSeq`` 的尾巴 → 断线期间被背压丢弃的帧落在
     序号中间，那个洞永远补不上，且前端只判「是否旧帧」从不判「是否连号」，
     于是错配全程静默；
  2. ``seq == 0`` / resync 整轮重演增量命令 → 前端残留状态（累积正文、工具
     映射、轮次序号）与重演内容打架 → 双渲染 / 正文接在旧文本后面 / 编号偏移。

## 修法的三个支点

  · **同一形状**：``/api/sessions/{id}/messages?include_live=1`` 返回
    「落盘历史 + 未落盘本轮 + 在途正文」的**消息列表**（不是事件），字段与
    文件行一致 → 前端用同一个 ``renderHistoryMessages`` 画一遍；
  · **同一编号**：index 由后端算（非 system 1-based；在途那条取 count+1 且
    不计入 ``non_system_count``），前端不再自增；
  · **一个游标**：``live.seq`` = 取快照那一刻的总线序号。前端把 lastSeq 对齐
    它，快照之后到达的帧才接得上（≤ 它的帧都已被包含）。配套
    ``chunk/thinking_content`` 带 ``ofs``，前端裁掉快照已包含的前缀。

## 边界（为什么不连真实 LLM / 不起服务器）

全部用假 socket + 假 portal 直接驱动真实代码路径（真 SessionRuntime / 真
EventBus / 真 WebSocketIO / 真 endpoint 函数），不发网络请求、不碰模型 API。
前端 JS 无运行时（无打包器/无 node 依赖），故前端侧用**源码契约断言**：
被锁的是「这些拼接点在代码里存在且接线正确」，与 test_protocol_contract 同法。
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.websockets import WebSocketDisconnect

from fp_core.api import EventBus
from fp_core.core.io import WebSocketIO
from fp_webui import main

_JS = Path(__file__).resolve().parents[1] / "src" / "fp_webui" / "static" / "js"


# ══════════════════════════════════════════════════════════
# 1. io：本轮「已发布」的流式累计（快照的唯一数据来源）
# ══════════════════════════════════════════════════════════


def test_io_live_published_accumulates_with_offsets() -> None:
    """已发布的批次必须被累计，且每批带上自己的 ofs（快照与增量的拼接缝）。

    不变量：
      · content / thinking 各自独立累计；
      · 每批 ofs == 该批之前的累计长度（前端 trimByOffset 直接依赖它）；
      · 未发布缓冲**不计入**（它随后会作为普通事件带着 ofs 到达，否则重复）。
    """

    async def _run() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        bus = EventBus()
        io = WebSocketIO(bus)
        _sub_id, q = bus.subscribe()
        seen: list[dict[str, Any]] = []

        io.stream_think("想")
        io.stream_think("法")
        io.stream_write("ab")
        io._flush_all()  # 无事件循环兜底也会走它；此处显式冲刷
        snap1 = io.live_stream_published()

        io.stream_write("cd")
        io._flush_all()
        # 未发布尾巴：不该出现在快照里
        io.stream_write("TAIL")
        snap2 = io.live_stream_published()
        io.stream_reset()  # 作废悬挂的批量定时器（快照已取，收尾而已）
        # _pub 是 fire-and-forget（登记在 _pending_pubs），给它几拍真正入队
        for _ in range(5):
            await asyncio.sleep(0)
        while not q.empty():
            seen.append(q.get_nowait())
        return {"snap1": snap1, "snap2": snap2}, seen

    snaps, seen = asyncio.run(_run())

    assert snaps["snap1"]["thinking"] == "想法"
    assert snaps["snap1"]["content"] == "ab"
    assert snaps["snap2"]["content"] == "abcd", "已发布批次必须累计成全文"
    assert snaps["snap2"]["content_ofs"] == 4
    assert snaps["snap2"]["think_ofs"] == 2
    assert "TAIL" not in snaps["snap2"]["content"], (
        "未发布尾巴不能进快照——它随后会作为 chunk 事件带着 ofs 到达，算进去就是重复"
    )

    chunks = [e for e in seen if e.get("type") == "chunk"]
    # TAIL 只进了缓冲、随即被 stream_reset 清掉，故不会成事件——断言它是干净的
    assert [c["content"] for c in chunks] == ["ab", "cd"], (
        f"只有已发布批次成事件，实测 {[c.get('content') for c in chunks]}"
    )
    assert [c["ofs"] for c in chunks] == [0, 2], (
        f"每批 ofs 必须是它之前的累计长度，实测 {[c.get('ofs') for c in chunks]}"
    )


def test_io_stream_end_keeps_accumulators_until_commit() -> None:
    """收尾≠可作废：stream_end 到 add_assistant_message 之间还有窗，期间正文
    既不在 transcript 也不在累计里 → 重连快照会整段丢失。故只有
    round_committed（正文确实入库）才清。"""

    async def _run() -> tuple[tuple[str, int], tuple[str, int]]:
        bus = EventBus()
        io = WebSocketIO(bus)
        io.stream_write("hello")
        io._flush_all()
        io.stream_end()
        before = io.live_stream_published()  # 收尾后、入库前：必须还看得见
        io.round_committed()  # 正文进 transcript
        after = io.live_stream_published()
        return (before["content"], before["content_ofs"]), (after["content"], after["content_ofs"])

    before, after = asyncio.run(_run())
    assert before == ("hello", 5), f"stream_end 后仍须保留累计（否则入库前的快照窗口里正文消失），实测 {before}"
    assert after == ("", 0), f"round_committed 后必须归零（否则快照算两遍），实测 {after}"


def test_io_new_message_resets_stale_accumulator() -> None:
    """异常结束（正文永远进不了 transcript）留下的残累计：下一条消息的边界
    （thinking_start）到达时必须让位，否则快照会多出一张幽灵「还在写」卡。"""

    async def _run() -> str:
        bus = EventBus()
        io = WebSocketIO(bus)
        io.stream_write("半截")  # 假设这一轮 LLM 报错、没有 commit
        io._flush_all()
        await io.thinking_start(streaming=True)  # 下一条消息的边界
        io.stream_write("新一轮")
        io._flush_all()
        return io.live_stream_published()["content"]

    assert asyncio.run(_run()) == "新一轮", "新消息边界必须清掉上一条的残累计"


# ══════════════════════════════════════════════════════════
# 2. endpoint：include_live 快照的形状与编号
# ══════════════════════════════════════════════════════════


def _fake_io(content: str = "", thinking: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        live_stream_published=lambda: {
            "content": content,
            "thinking": thinking,
            "content_ofs": len(content),
            "think_ofs": len(thinking),
        }
    )


@pytest.fixture()
def snap_env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """隔离的 bus + portal（transcript 用真实形状的 dict 列表）"""
    bus = EventBus()
    transcript: list[dict[str, Any]] = [
        {"role": "system", "content": "原始 system prompt"},
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": "第一答"},
        {"role": "user", "content": "第二问"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_2", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
            ],
        },
    ]
    run = SimpleNamespace(
        transcript=transcript,
        status=SimpleNamespace(session_id="sess-live", is_run_active=True),
        active_io=_fake_io(content="正在生成的正文", thinking="正在想的"),
        pending_human_inputs=["排队中的一句话"],
    )
    fake_portal = SimpleNamespace(
        events=bus,
        is_open=True,
        run=run,
        ctl=SimpleNamespace(sessions=SimpleNamespace(path=lambda _sid: "/nonexistent/session.jsonl")),
    )
    monkeypatch.setattr(main, "event_bus", bus)
    monkeypatch.setattr(main, "portal", fake_portal)
    return SimpleNamespace(bus=bus, run=run, portal=fake_portal, transcript=transcript)


def test_live_snapshot_shape_and_numbering(snap_env: SimpleNamespace) -> None:
    """快照 = 落盘历史 + 未落盘本轮 + 在途正文，一份列表一套编号。"""
    bus = snap_env.bus

    async def _advance() -> None:
        for i in range(3):
            await bus.publish({"type": "chunk", "content": f"x{i}", "ofs": i})

    asyncio.run(_advance())
    payload = asyncio.run(main.get_session_messages("sess-live", include_live=1))

    msgs = payload["messages"]
    # system prompt 不编号、不计入（/back 索引体系）
    assert msgs[0]["index"] is None
    # 非 system 共 6 条（两条 user / 三条 assistant / 一条 tool）
    assert [m["index"] for m in msgs[1:7]] == [1, 2, 3, 4, 5, 6]

    # 在途正文那条：取 count+1，且标记 streaming
    tail = msgs[-1]
    assert tail["streaming"] is True
    assert tail["index"] == 7, "在途条目应接在最后一条已落定消息之后"
    assert tail["content"] == "正在生成的正文"
    assert tail["reasoning_content"] == "正在想的"

    assert payload["non_system_count"] == 6, "non_system_count 不含在途那条（它还没落盘）"

    live = payload["live"]
    assert live["seq"] > 0, "游标必须是当下总线序号，前端据此对齐 lastSeq"
    assert live["processing"] is True
    assert live["streaming"] == {
        "index": 7,
        "content_ofs": len("正在生成的正文"),
        "think_ofs": len("正在想的"),
    }
    # 排队中的人类消息：两头都不在（不在 transcript，`queued` 事件也在旧连接上），
    # 只能靠快照带回来 —— 否则重连后用户看不到自己排的队。
    assert live["queued"] == ["排队中的一句话"]
    assert payload["total"] == len(msgs)


def test_live_snapshot_marks_unfinished_tools(snap_env: SimpleNamespace) -> None:
    """有 tool_call 无 role=tool 结果 = 还在跑：前端据此建「运行中」行并登记。

    这条不靠额外字段，靠**列表本身**表达（缺结果即未完成）——号也由此推出：
    call_1 已有结果，call_2 没有。
    """
    payload = asyncio.run(main.get_session_messages("sess-live", include_live=1))
    msgs = payload["messages"]
    resolved = {m.get("tool_call_id") for m in msgs if m.get("role") == "tool"}
    pending = [tc["id"] for m in msgs for tc in (m.get("tool_calls") or []) if tc["id"] not in resolved]
    assert resolved == {"call_1"}
    assert pending == ["call_2"]


def test_live_snapshot_idle_and_foreign_session(snap_env: SimpleNamespace) -> None:
    """空闲（无在途流式）时本轮段为空 + 别的会话不走内存（不给假快照）。"""
    snap_env.run.active_io = None
    idle = asyncio.run(main.get_session_messages("sess-live", include_live=1))
    assert idle["live"]["streaming"] is None
    assert idle["non_system_count"] == 6
    assert len(idle["messages"]) == 7, "无在途正文则不加流式条目（7 = 1 system + 6 条消息）"

    # 非当前会话：退回读文件（此处文件不存在 → 空列表），但仍带恒定形状的 live 块
    foreign = asyncio.run(main.get_session_messages("sess-other", include_live=1))
    assert foreign["messages"] == []
    assert foreign["live"]["streaming"] is None
    assert foreign["live"]["processing"] is True  # 仍如实报告「有一轮在跑」

    # 不带 include_live：形状与旧版完全一致（无 live 键）
    plain = asyncio.run(main.get_session_messages("sess-live"))
    assert "live" not in plain


def test_live_snapshot_processing_uses_authoritative_flag(
    snap_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """processing 取 portal.run.status.is_run_active（含唤醒轮），不是 WebUI 自己的 task。

    旧口径只认 SessionRuntime 登记的轮：唤醒轮（后台任务终态 / 邻居消息 / 排队
    消费）由 portal 内部起，is_running 恒 False → 真忙时答「空闲」→ 前端清屏
    重拉 → 本轮未落盘 → 凭空消失。
    """
    runtime = main.SessionRuntime()  # 干净运行时：没有任何 active_task
    monkeypatch.setattr(main, "session_runtime", runtime)
    snap = runtime.snapshot()
    assert snap["processing"] is True, "portal 说有一轮在跑，就必须报 processing"
    assert snap["is_run_active"] is True


# ══════════════════════════════════════════════════════════
# 3. WS 协商：live=1 声明后服务端不再重放（前端自己取快照）
# ══════════════════════════════════════════════════════════

_DISCONNECT = object()


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.inbound: asyncio.Queue[Any] = asyncio.Queue()
        self.client = SimpleNamespace(host="127.0.0.1")
        self.closed_code: int | None = None

    async def accept(self) -> None:
        return None

    async def send_json(self, data: Any) -> None:
        self.sent.append(data)

    async def receive_text(self) -> str:
        item = await self.inbound.get()
        if item is _DISCONNECT:
            raise WebSocketDisconnect(1000)
        return item  # type: ignore[return-value]

    async def close(self, code: int = 1000) -> None:
        self.closed_code = code

    def disconnect(self) -> None:
        self.inbound.put_nowait(_DISCONNECT)


@pytest.fixture()
def ws_env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    bus = EventBus()
    runtime = main.SessionRuntime()
    run = SimpleNamespace(
        transcript=[{"role": "user", "content": "你好"}],
        status=SimpleNamespace(session_id="sess-live", is_run_active=True),
        active_io=_fake_io(content="t0t1t2"),
    )
    fake_portal = SimpleNamespace(events=bus, is_open=True, run=run, ctl=SimpleNamespace(open=None))

    async def _noop() -> None:
        return None

    monkeypatch.setattr(main, "event_bus", bus)
    monkeypatch.setattr(main, "session_runtime", runtime)
    monkeypatch.setattr(main, "portal", fake_portal)
    monkeypatch.setattr(main, "ensure_agent", _noop)
    return SimpleNamespace(bus=bus, runtime=runtime, run=run, portal=fake_portal)


async def _settle(n: int = 6) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


async def _connect(env: SimpleNamespace, seq: int = 0, live: int = 0) -> tuple[_FakeWS, Any]:
    ws = _FakeWS()
    task = asyncio.create_task(main.websocket_chat(ws, token=main._WEBUI_TOKEN, seq=seq, run_id="", live=live))
    await _settle()
    return ws, task


async def _stop(ws: _FakeWS, task: Any) -> None:
    ws.disconnect()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect):
        await task


async def _busy_turn(env: SimpleNamespace) -> int:
    """造一轮「在跑但未落盘」：登记运行时 + 往总线上发几条本轮事件"""
    blocker = asyncio.Event()
    env.runtime.start(WebSocketIO(env.bus), blocker.wait())  # 永不完成 → is_running
    base = env.bus.current_seq
    await env.bus.publish({"type": "user_message", "content": "你好"})
    await env.bus.publish({"type": "llm_start"})
    for i in range(3):
        await env.bus.publish({"type": "chunk", "content": f"t{i}", "ofs": i})
    return base


def test_live_connect_suppresses_replay(ws_env: SimpleNamespace) -> None:
    """live=1：忙时重连**不发任何重放**，只回 connected 让前端去取快照。"""

    async def _case() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
        await _busy_turn(ws_env)

        ws_live, task_live = await _connect(ws_env, seq=0, live=1)
        conn_live = ws_live.sent[0]
        after_live = ws_live.sent[1:]
        await _stop(ws_live, task_live)

        # 对照：旧前端（不带 live）在同一时刻仍拿到整轮重放
        ws_old, task_old = await _connect(ws_env, seq=0, live=0)
        conn_old = ws_old.sent[0]
        after_old = ws_old.sent[1:]
        await _stop(ws_old, task_old)
        return conn_live, after_live, conn_old, after_old

    conn_live, after_live, conn_old, after_old = asyncio.run(_case())

    assert conn_live["live"] is True
    assert conn_live["processing"] is True
    assert conn_live["replay_base"] is None, "live 模式下不发本轮重放，不该出现 replay_base"
    assert after_live == [], f"live 模式下服务端不该发任何重放帧，实测 {[f.get('type') for f in after_live]}"

    # 旧协议照旧：这是向后兼容的回归锁
    assert conn_old["live"] is False
    assert conn_old["replay_base"] is not None
    assert [f["type"] for f in after_old] == ["user_message", "llm_start", "chunk", "chunk", "chunk"]


def test_snapshot_endpoint_agrees_with_cursor(ws_env: SimpleNamespace) -> None:
    """快照游标 == 取快照那一刻的总线序号（前端对齐 lastSeq 的唯一依据）。"""

    async def _case() -> tuple[int, int]:
        await _busy_turn(ws_env)
        payload = await main.get_session_messages("sess-live", include_live=1)
        seq_at_snapshot = ws_env.bus.current_seq
        # 快照之后又来了条事件：它必须 > 快照游标，前端才会补放它
        await ws_env.bus.publish({"type": "chunk", "content": "晚", "ofs": 6})
        return payload["live"]["seq"], seq_at_snapshot

    cursor, seq_at_snapshot = asyncio.run(_case())
    assert cursor == seq_at_snapshot == ws_env.bus.current_seq - 1


# ══════════════════════════════════════════════════════════
# 4. 前端契约（源码断言：无 JS 运行时，锁的是拼接点存在且接线正确）
# ══════════════════════════════════════════════════════════


def _src(rel: str) -> str:
    return (_JS / rel).read_text(encoding="utf-8")


def test_frontend_builds_snapshot_url_and_aligns_cursor() -> None:
    ws = _src("features/ws.js")
    assert "&live=1" in ws, "重连必须声明 live=1，否则服务端继续走增量重放"

    hist = _src("features/history.js")
    assert "include_live=1" in hist, "快照入口必须是 messages?include_live=1"
    assert "conn.lastSeq" in hist, "快照落地后必须把 lastSeq 对齐 live.seq"
    assert "resetStreamEpoch" in hist, (
        "快照重建必须连**累积文本**一起作废（detachStreamDom 会保留它 → 下一批 chunk 接在旧文后面）"
    )
    assert "adoptStreamCard" in hist, "在途那条要接管为当前流式卡，否则后续 chunk 另建一张卡（同一条回复裂成两张）"


def test_frontend_detects_seq_gap() -> None:
    ws = _src("features/ws.js")
    assert "conn.lastSeq + 1" in ws, "必须检查 seq 是否连号（旧实现只判「是否旧帧」，丢帧全程静默）"
    assert "live_resync" in ws, "断档要 dispatch 本地事件去重取快照"
    assert "conn.baseline" in ws, "首帧/快照前不参与 gap 判断，否则一建连就误报丢帧"
    wire = _src("features/wire.js")
    assert "fetchLiveSnapshot" in wire, "live_resync 的消费者必须重取快照"


def test_frontend_trims_by_offset() -> None:
    stream = _src("components/stream.js")
    assert "trimByOffset" in stream
    # 两条流各自裁剪（正文与思考的偏移互不相干）
    assert stream.count("trimByOffset(") >= 3, "trimByOffset 需有定义 + 正文/思考两处调用"
    wire = _src("features/wire.js")
    assert "streamContentChunk(data.content || '', data.ofs)" in wire
    assert "streamThinkToken(data.token || '', data.ofs)" in wire


def test_snapshot_gate_exists() -> None:
    """取快照期间的实时帧必须被压住（否则被随后的 clearUI 抹掉、seq 却已消费）。"""
    gate = _src("core/snapgate.js")
    assert "beginSnapGate" in gate and "endSnapGate" in gate
    ws = _src("features/ws.js")
    assert "snapGate.on" in ws and "pushSnapFrame" in ws
    assert "snapshot_applied" in ws, "快照落地要经事件开闸，避免 history → ws 的模块环"


def test_snapshot_entries_render_running_tools() -> None:
    """快照里的「有调用无结果」必须建出运行中的工具行并登记进 toolCardMap。"""
    tools = _src("components/tools.js")
    assert "appendRunningToolRow" in tools
    assert "toolCardMap[tool_call_id] = row" in tools, "不登记则后续 tool_result 找不到宿主（结果永远不显示）"
    hist = _src("components/history.js")
    assert "resolvedIds" in hist and "appendRunningToolRow" in hist


def test_done_does_not_replay_content_already_in_snapshot() -> None:
    """快照已画过的终稿，done 不得再画一次（忙时重连后「答案出现两张」的第二条路径）。

    可达性：快照正好落在「末轮助手消息已进 transcript、done 尚未发出」这段窗口里
    （其间还有生命周期门、journal 落盘等若干 await，窗口不短）。此时视图里已经有
    这条答案，但它是**历史卡片**：本连接手上没有流式轮（resetStreamEpoch 已把
    _stream 作废），也不可能有 _finalContentAlreadyShown（那一轮的 llm_end 早于
    快照，本连接根本没收到）→ 旧去重条件全部落空 → addAssistantMessage 再画一张。
    症状是「历史消息重复/错配」，刷新页面即消失（文件里一条、DOM 里两条），
    正因为如此，它是最容易被误判成"前端瞎搞"的一类。

    判据：快照与 done 携带同一口径的 non_system_count（已落定的非 system 消息数）。
    快照覆盖位 >= done 的计数 ⇒ 这条终稿在快照里已经画过。
    """
    hist = _src("features/history.js")
    assert "export function snapshotCovers" in hist
    assert "export function clearSnapshotCoverage" in hist
    # 两条落地路径都必须建立覆盖位——退回 history-only 的那条最容易被漏，
    # 而它恰好是弱网/切后台（快照取不到）时唯一会走到的地方。
    assert "if (typeof data.non_system_count === 'number') _snapCoveredCount = data.non_system_count;" in hist, (
        "REST 历史落地也要记覆盖位（快照失败时的退路同样会被 done 重复补画）"
    )
    assert "(typeof data.non_system_count === 'number') ? data.non_system_count : -1" in hist, "快照落地同样要记覆盖位"
    # 请求一发出就作废：落地之前视图不许宣称"已覆盖任何计数"
    assert hist.count("_snapCoveredCount = -1;") >= 3, (
        "声明处 + 两条请求入口都要先清零（否则上一次的覆盖位会替本轮背书）"
    )

    wire = _src("features/wire.js")
    assert "snapshotCovers" in wire and "clearSnapshotCoverage" in wire
    assert "!data.from_command && snapshotCovers(data.non_system_count)" in wire, (
        "命令输出不落盘、不计 non_system_count，覆盖位对它无意义"
    )
    assert "!streamedDone && !covered" in wire, "覆盖位必须参与 done 的去重条件"
    i_covered = wire.index("var covered = ")
    i_add = wire.index("!streamedDone && !covered")
    i_clear = wire.index("clearSnapshotCoverage();")
    assert i_covered < i_add < i_clear, (
        "顺序不变量：先算覆盖位 → 再决定是否补卡 → 最后失效（失效在补卡之前就成了空判据）"
    )


def test_view_rebuild_has_single_entry() -> None:
    """「整体重建视图」只允许一个数据源：在途快照（history-only 只准当退路）。

    history-only 读落盘文件，而落盘发生在**轮次结束之后**。任何在窗口内重建的
    调用方都会被它骗：cancelled/error 时本轮部分正文根本没提交（clearUI 之后
    输出凭空消失）；done 之后环顶已消费排队消息起了下一轮（新轮不在文件里，
    而它已发布帧的 seq 都在快照点之下，不会被重放）→ 界面停在一份旧视图上。

    因此锁死调用点集合：
      · features/history.js 里 fetchSessionHistory 只准出现在「定义 + 快照失败退路」
      · features/wire.js   里只准出现在「非 live 的后端兼容分支」
      · 其余一切重建入口（history_changed / 回溯 / 重写挂起收尾 / 重连）走快照
    """
    hist = _src("features/history.js")
    wire = _src("features/wire.js")

    # ① 收尾刷新（回溯 + turn 中被重写两类挂起请求）必须走快照
    i = hist.index("export function flushPendingHistoryRefresh")
    body = hist[i : hist.index("// 历史请求代次")]
    assert "fetchLiveSnapshot(sid)" in body, "收尾刷新掉了排队起的新一轮 → 界面停在旧视图"
    assert "fetchSessionHistory(" not in body, "history-only 拿不到未落盘的本轮"

    # ② history_changed 的立即刷新分支同样走快照
    j = wire.index("on('history_changed'")
    hb = wire[j : wire.index("on('queue_error'")]
    assert "fetchLiveSnapshot(sessionId)" in hb
    assert "fetchSessionHistory(" not in hb

    # ③ 退路仍在：快照失败必须能落到 history-only（否则弱网直接空白）
    assert hist.count("fetchSessionHistory(") == 2, "features/history.js 里应只剩「定义 + 快照失败退路」两处"
    assert wire.count("fetchSessionHistory(") == 1, "features/wire.js 里应只剩「非 live 后端兼容」一处"


def test_snapshot_watchdog_releases_gate() -> None:
    """快照请求悬死时必须能自救：否则 snapGate 永关，界面静默停更到下次重连。

    snapGate 的设计前提是「快照总会落地（成功或失败）」。弱网 / 移动端切后台被
    系统挂起 / 代理吞连接时 fetch 可能长期不 settle —— 此时所有实时帧只进缓冲区
    不渲染，用户看到的是「消息不来了」，而没有任何报错。故必须有硬超时：abort →
    catch → fallback（回落序号锚点 + history-only）。
    反面做法：定时"直接开闸"——先渲染再被 clearUI 抹掉的那批帧 seq 已被消费，
    正是本改要消灭的静默洞，故必须 abort 而不是开闸。
    """
    hist = _src("features/history.js")
    i = hist.index("export function fetchLiveSnapshot")
    body = hist[i:]
    assert "new AbortController()" in body
    assert "signal: _wdCtrl.signal" in body, "abort 必须真的作用到请求上"
    assert "_wdCtrl.abort()" in body, "超时动作是 abort，不是开闸"
    # 各条出口都要停表：成功 / 失败 / 被取代
    assert body.count("stopWatchdog()") >= 3, "成功、失败、被取代三条出口都要停表（否则旧表会 abort 掉新请求）"
    j = body.index(".catch(function(err)")
    assert body.index("stopWatchdog()", j) > j
    assert body.index("fallback(err)", j) > body.index("stopWatchdog()", j), (
        "abort 引发的 AbortError 要走 fallback，链路不能断"
    )
