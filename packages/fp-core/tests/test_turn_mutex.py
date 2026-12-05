"""单实例单轮不变量 —— 轮闸门（TurnBusyError）+ 派生视图 + 轮标识。

回归现场（会话 s_261204_151527570029）：webui 的忙判据只认自己登记的轮，
而唤醒轮由空闲泵**内联**起的，于是「泵轮跑到一半 + 用户 WS 直发」两条轮同屏
并行：两条 LLM 调用同时在飞（journal 里靠 latency_ms 反推才看出来），会话里
assistant 终答之后紧跟一条 assistant(tool_calls)（上下文序列非法），用户发
"停止"不会打断在跑的轮、而是再起一轮 —— 这就是"无法停止"的观感来源。

本文件锁三条不变量：
  1. 同一 Agent 实例任何时刻只有一轮：三入口（process / continue_conversation /
     process_wakeup）共用一把闸门，第二条一律拒绝（TurnBusyError）或让位。
  2. ``_run_active`` / ``_chat_rounds`` 只是 ``_active_turns`` 的派生视图 ——
     并发场景下不会被"先结束的一方"写坏（旧实现是裸 bool，会）。
  3. 轮标识经 contextvar 可见（journal ``turn`` 字段的来源）。
"""

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

import fp_core.config as cfg
import fp_core.core.session as session_mod
from fp_core.core import jobs
from fp_core.core.agent import Agent, TurnBusyError, get_current_turn
from fp_core.core.llm_service import LLMResult
from fp_core.core.messages import Response

os.environ.setdefault("LLM_API_KEY", "sk-test-key-for-turn-mutex")


def loop_time() -> float:
    """当前事件循环的单调时钟（测量"是否立刻停住"用，不依赖墙钟）。"""
    return asyncio.get_running_loop().time()


@pytest.fixture(autouse=True)
def _clean_injects():
    jobs.pending_inject.clear()
    yield
    jobs.pending_inject.clear()


@pytest.fixture
def make_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """真实 Agent + mock LLM + 隔离 session 目录（同 test_wake 策略）。

    返回 ``(agent, state)``，state["entered"] 在 LLM 调用真正开始时 set，
    state["slow"] 控制该次调用睡多久（让测试能稳定制造"轮在跑"的窗口）。
    """

    def _make(slow: float = 0.2) -> tuple[Agent, dict[str, Any]]:
        sessions = tmp_path / "sessions"
        sessions.mkdir(exist_ok=True)
        monkeypatch.setattr(cfg, "SESSIONS_DIR", str(sessions))
        monkeypatch.setattr(session_mod, "SESSIONS_DIR", str(sessions))

        agent = Agent(enable_log=False)
        state: dict[str, Any] = {"entered": asyncio.Event(), "slow": slow, "calls": 0}

        async def mock_chat(messages: Any, tools: Any = None, **kw: Any) -> LLMResult:
            state["calls"] += 1
            state["entered"].set()
            if state["slow"]:
                await asyncio.sleep(state["slow"])
            return LLMResult(message={"role": "assistant", "content": "ok"}, usage=None)

        agent._llm.chat = mock_chat
        return agent, state

    return _make


# ── 1. 三入口共用闸门 ────────────────────────────────────


@pytest.mark.asyncio
async def test_process_rejects_second_round(make_agent):
    """一轮在跑时再起人类轮 → TurnBusyError（不再静默并行）。"""
    agent, st = make_agent(slow=0.3)
    first = asyncio.create_task(agent.process("第一条"))
    await asyncio.wait_for(st["entered"].wait(), timeout=5)

    with pytest.raises(TurnBusyError) as ei:
        await agent.process("第二条")
    assert "拒绝再起 user 轮" in str(ei.value)
    assert st["calls"] == 1, "被拒的轮不得触碰 LLM"

    await first
    assert agent.is_run_active is False


@pytest.mark.asyncio
async def test_two_processes_concurrently_only_one_runs(make_agent):
    """并发 gather 两条人类轮 → 恰好一条进入 LLM，另一条被闸门拒绝。"""
    agent, st = make_agent(slow=0.2)

    async def one(text: str) -> str:
        try:
            await agent.process(text)
            return "ok"
        except TurnBusyError:
            return "busy"

    results = await asyncio.gather(one("A"), one("B"))
    assert sorted(results) == ["busy", "ok"], f"必须恰好一条被拒，实际 {results}"
    assert st["calls"] == 1, "同一实例只允许一次 LLM 调用在飞"


@pytest.mark.asyncio
async def test_wakeup_yields_when_human_round_running(make_agent):
    """唤醒轮遇到在跑的人类轮 → 静默让位（返回空 Response，不抛不跑）。"""
    agent, st = make_agent(slow=0.3)

    first = asyncio.create_task(agent.process("人类在说话"))
    await asyncio.wait_for(st["entered"].wait(), timeout=5)
    # 注入要放在人类轮**已过环顶 drain** 之后：否则它会被人类轮环顶正常消费
    # （既有语义，与本闸门无关），"让位未消费"这条断言就测不到了。
    jobs.inject_event("peer_ring", "【铃声】有人找你", wake=True)

    resp = await agent.process_wakeup()
    assert isinstance(resp, Response)
    assert resp.content == "", "让位时返回空响应，不产出任何内容"
    assert st["calls"] == 1, "唤醒轮让位期间不得调 LLM"

    await first
    assert jobs.has_pending_wake() is True, "让位不消费注入，留给下一轮"


@pytest.mark.asyncio
async def test_command_round_gives_hint_when_busy(make_agent):
    """命令轮遇忙 → 回一句提示而不是抛异常（命令是用户敲的一行，不该炸栈）。"""
    agent, st = make_agent(slow=0.3)
    first = asyncio.create_task(agent.process("占住实例"))
    await asyncio.wait_for(st["entered"].wait(), timeout=5)

    resp = await agent.process("/help")
    assert "正在处理请求" in resp.content, f"应有明确拒绝提示，实际 {resp.content!r}"

    await first


# ── 2. 派生视图不被写坏 ──────────────────────────────────


@pytest.mark.asyncio
async def test_run_state_resets_after_round(make_agent):
    """轮结束（正常返回）后：占位清空、两个派生视图都归 False。"""
    agent, _ = make_agent(slow=0)
    await agent.process("你好")
    assert agent.is_run_active is False
    assert agent.is_chat_round_active is False
    assert agent._active_turns == {}  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
async def test_run_state_resets_after_exception(make_agent):
    """轮中途抛异常时 finally 仍要释放占位（否则实例永久卡在"忙"）。"""
    agent, _ = make_agent(slow=0)

    async def boom(*_a: Any, **_kw: Any) -> Response:
        raise RuntimeError("流程挂了")

    agent._process_inner = boom  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(RuntimeError):
        await agent.process("会失败")
    assert agent.is_run_active is False, "异常路径必须释放轮占位"


def test_derived_views_track_active_turns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """命令轮不让 is_chat_round_active 为真（门卫语义），但 is_run_active 为真。"""
    sessions = tmp_path / "sessions"
    sessions.mkdir(exist_ok=True)
    monkeypatch.setattr(cfg, "SESSIONS_DIR", str(sessions))
    monkeypatch.setattr(session_mod, "SESSIONS_DIR", str(sessions))
    agent = Agent(enable_log=False)

    assert agent.is_run_active is False and agent.is_chat_round_active is False
    tid, tok = agent._enter_turn("command")  # pyright: ignore[reportPrivateUsage]
    try:
        assert agent.is_run_active is True, "命令轮也要挡住空闲泵"
        assert agent.is_chat_round_active is False, "命令轮不算「别的轮」"
    finally:
        agent._exit_turn(tid, tok)  # pyright: ignore[reportPrivateUsage]
    assert agent.is_run_active is False


# ── 3. 轮标识可见（journal turn 字段来源） ────────────────


@pytest.mark.asyncio
async def test_turn_id_visible_inside_round(make_agent):
    """轮内 ``get_current_turn()`` 给出 id+kind；轮外为 None。"""
    agent, st = make_agent(slow=0)
    assert get_current_turn() is None

    seen: list[dict[str, str] | None] = []

    async def spy(messages: Any, tools: Any = None, **kw: Any) -> LLMResult:
        seen.append(get_current_turn())
        return LLMResult(message={"role": "assistant", "content": "ok"}, usage=None)

    agent._llm.chat = spy
    await agent.process("看轮号")

    assert seen and seen[0] is not None
    assert seen[0]["kind"] == "user"
    assert seen[0]["id"].startswith("u"), f"人类轮 id 应以 u 开头，实际 {seen[0]}"
    assert get_current_turn() is None, "轮结束后 contextvar 必须复位"


# ── 4. cancel 能打到在跑的轮（含泵内联起的唤醒轮） ────────


@pytest.mark.asyncio
async def test_cancel_force_hits_running_wakeup_turn(make_agent):
    """force=True 的 cancel 必须能停住**不是调用方起的**轮（唤醒轮场景）。

    webui 侧只持有自己登记的 active_task；唤醒轮由空闲泵内联 await，
    前端没有它的引用 —— 只有 core 自己记着 task 才停得下来。

    注意核心的中断语义是**优雅收尾**：``_invoke_llm`` 捕获 CancelledError 后
    返回带 ``_interrupted`` 标记的 assistant 消息，本轮正常返回 Response（保留
    已生成内容）而不是把 CancelledError 抛给前端。所以断言改成「立刻停」——
    轮耗时远小于 mock 的 5s，且占位被释放。
    """
    agent, st = make_agent(slow=5)  # 长轮，够时间打
    jobs.inject_event("peer_ring", "【铃声】", wake=True)

    turn = asyncio.create_task(agent.process_wakeup())
    await asyncio.wait_for(st["entered"].wait(), timeout=5)
    assert agent.is_run_active is True

    t0 = loop_time()
    hit = agent.cancel(force=True)
    assert hit is True, "应命中在跑轮"

    resp = await asyncio.wait_for(turn, timeout=3)
    elapsed = loop_time() - t0
    assert isinstance(resp, Response)
    assert elapsed < 3, f"cancel 必须立刻停住唤醒轮（实际多等了 {elapsed:.2f}s）"
    assert agent.is_run_active is False, "被 cancel 后占位必须释放"


@pytest.mark.asyncio
async def test_cancel_inside_own_round_degrades_to_cooperative(make_agent):
    """调用方就是那一轮的 Task 时不得 self-cancel（CLI Ctrl-C 走信号处理器）。

    自 cancel 会打断 finally 里的清理（contextvar 复位 / 占位释放），所以这里
    只置协作式标记：由循环检查点在下一环顶生效。判据 —— 轮内 cancel 之后
    ``Task.cancelling()`` 必须仍为 0，且本轮能正常收尾。
    """
    agent, _ = make_agent(slow=0)
    hits: list[bool] = []
    cancelling: list[int] = []

    async def spy(messages: Any, tools: Any = None, **kw: Any) -> LLMResult:
        hits.append(agent.cancel(force=True))  # 当前 Task 就是轮 Task
        await asyncio.sleep(0)  # 若被 self-cancel，这里会立刻抛 CancelledError
        task = asyncio.current_task()
        cancelling.append(task.cancelling() if task is not None else -1)
        return LLMResult(message={"role": "assistant", "content": "ok"}, usage=None)

    agent._llm.chat = spy
    resp = await agent.process("在轮内取消")

    assert hits == [True], "应命中在跑轮（自己）"
    assert cancelling == [0], "不得 self-cancel（Task.cancelling() 必须为 0）"
    assert isinstance(resp, Response)
    assert agent.is_run_active is False, "self-cancel 退化路径同样要释放占位"


@pytest.mark.asyncio
async def test_force_cancel_does_not_poison_next_round(make_agent):
    """``cancel(force=True)`` 打断一轮后，**下一轮不得被残留标记毒死**。

    坑：旧实现无条件 ``self._interrupted = True``。若同时用 ``Task.cancel()``
    硬打断，被取消的轮退场时标记还在 → 下一轮（很可能是无关的空闲泵唤醒）
    在第一个检查点就 ``break``，产出空回复。webui 侧表现为"停止之后下一个
    回复是空的"，很难和"轮本身失败"区分。

    断言两层：下一轮真的跑完（内容为 mock 的 ok），
    且 ``cancelled_by_user`` 不残留（否则前端会把正常回复渲染成"已取消"）。
    """
    agent, st = make_agent(slow=5)
    jobs.inject_event("peer_ring", "【铃声】", wake=True)

    turn = asyncio.create_task(agent.process_wakeup())
    await asyncio.wait_for(st["entered"].wait(), timeout=5)
    assert agent.cancel(force=True) is True
    await asyncio.wait_for(turn, timeout=3)
    assert agent.is_run_active is False

    st["slow"] = 0  # 下一轮快速返回
    resp = await agent.process("打断之后的下一条")
    assert isinstance(resp, Response)
    assert resp.content == "ok", "残留中断标记会让下一轮在检查点自杀（空回复）"
    assert agent.cancelled_by_user is False, "取消标记只属于被打断的那一轮"
