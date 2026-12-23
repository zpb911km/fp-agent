"""Portal — 唯一接口组（外界 ↔ 核心 的唯一通信面）

协议文档：docs/dev/唯一接口组协议.md

两域分离（判据：实例不存在时该操作是否还有意义）：
    portal.run.* — 实例内的操作（对话流/命令/ask/只读状态），须先 ctl.open()
    portal.ctl.* — 控制实例的操作（生杀/热重启/会话管理/扩展注册），bootstrap() 无需实例
    portal.subscribe() — 出向事件流的唯一订阅点

设计约束：
    - 前端不得触碰 state/conversation/session 内部；跨边界只传协议数据类型
    - 会话重建、reload 续接消费、插件注入重放等样板在本层收编为用例 API

pyright: reportPrivateUsage=false —— run/ctl/sessions 等平面类是 Portal 的
实现细节（同模块内协作，共享 _agent/_active_io/_require）；对外边界是
「前端只导入 fp_core.api」，由 test_api_surface.py 的导入白名单强制。
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import asyncio
import contextlib
import inspect
import os
from collections.abc import Awaitable, Callable, Generator, Sequence
from contextvars import Token
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from fp_core.api.types import (
    CommandInfo,
    Event,
    ExitReason,
    InstanceNotOpenError,
    InstanceStatus,
    PortalError,
    ReloadDirective,
    SessionInfo,
    SessionMeta,
)
from fp_core.core.cwd import cwd_bound, reset_cwd, set_cwd
from fp_core.core.events import EventBridge, EventBus
from fp_core.core.io import IOChannel
from fp_core.core.messages import Response

if TYPE_CHECKING:
    from fp_core.core.agent import Agent
    from fp_core.core.lifecycle import LifecycleHook
    from fp_core.plugins.base.plugin import Plugin
    from fp_core.tools.core import OpenAISchema

__all__ = ["Portal", "Subscription", "ToolPlane", "portal"]


# ══════════════════════════════════════════════════════════════
# 事件订阅句柄
# ══════════════════════════════════════════════════════════════


@dataclass
class Subscription:
    """portal.subscribe() 返回的订阅句柄（cancel() 退订并停泵）"""

    sub_id: str
    _bus: EventBus
    _pump_task: asyncio.Task[None] | None = field(default=None, repr=False)

    def cancel(self) -> None:
        self._bus.unsubscribe(self.sub_id)
        if self._pump_task is not None:
            self._pump_task.cancel()
            self._pump_task = None


# ══════════════════════════════════════════════════════════════
# 工具面（run 域）— 插件/前端执行工具与改写工具 schema 的正规出口
# ══════════════════════════════════════════════════════════════


class ToolPlane:
    """工具面 — 前置条件：portal.ctl.open() 已完成

    两个能力（MCP 热点退化等插件的正规落点）：
      1. execute — 按名执行任意已注册工具（含被 schema 面退化的冷工具）
      2. add_definition_filter — 改写/裁剪发给 LLM 的工具 schema 列表
         （钩子 ON_BEFORE_LLM_CALL 的 tools 不被 _invoke_llm 消费，
           改写工具表必须走此过滤链）
    """

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    async def execute(self, name: str, params: dict[str, Any]) -> str:
        """执行一个已注册工具（等价一次 LLM 工具调用，不落对话消息）

        与 LLM 路径共用 ToolExecutor.execute —— background/SELF_MANAGED
        语义一致。工具不存在时由 ToolRegistry 抛 KeyError。
        """
        import json as _json

        tool_call = {
            "id": f"portal_{id(self)}_{name}",
            "type": "function",
            "function": {"name": name, "arguments": _json.dumps(params, ensure_ascii=False)},
        }
        return await self._portal._require()._tool_exec.execute(tool_call)  # pyright: ignore[reportPrivateUsage]

    def definitions(self) -> list[OpenAISchema]:
        """当前工具 schema 列表（含过滤链应用结果）"""
        return self._portal._require()._tool_exec.get_definitions()  # pyright: ignore[reportPrivateUsage]

    def add_definition_filter(self, fn: Callable[[list[Any]], list[Any]]) -> None:
        """注册工具表过滤器（fn: defs → defs；插件卸载时应配对 remove）"""
        self._portal._require()._tool_exec.add_definition_filter(fn)  # pyright: ignore[reportPrivateUsage]

    def remove_definition_filter(self, fn: Callable[[list[Any]], list[Any]]) -> None:
        """移除工具表过滤器（幂等）"""
        self._portal._require()._tool_exec.remove_definition_filter(fn)  # pyright: ignore[reportPrivateUsage]


# ══════════════════════════════════════════════════════════════
# 实例内操作（run 域）
# ══════════════════════════════════════════════════════════════


class RunPlane:
    """实例内的操作 — 前置条件：portal.ctl.open() 已完成"""

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    # ── 对话流 ────────────────────────────────────────────────

    async def send(self, text: str, io: IOChannel | None = None) -> Response:
        """处理一轮用户输入（原 agent.process）"""
        agent = self._portal._require()
        if io is not None:
            self._portal._active_io = io  # 登记活跃通道，供 reply() 转发 ask 应答
        with self._portal._turn_cwd():
            return await agent.process(text, io=io)

    async def continue_(self, io: IOChannel | None = None) -> Response:
        """续接上一轮未完成对话（仅供 reload handoff，契约见 ctl.take_reload）

        完成后内部清空 state._pending_continue —— 前端不再触碰该私有字段。
        """
        agent = self._portal._require()
        if io is not None:
            self._portal._active_io = io
        try:
            with self._portal._turn_cwd():
                return await agent.continue_conversation(io=io)
        finally:
            agent.state._pending_continue = None  # pyright: ignore[reportPrivateUsage] 核内协议，由本层消化

    def cancel(self, force: bool = False) -> bool:
        """打断当前处理 —— 覆盖在跑的任何轮（含唤醒轮）。返回是否命中。

        默认 ``force=False`` = 纯协作式（只置中断标记，行为与旧版一致）。
        传 ``force=True`` 时同时取消在跑轮的 Task —— 前端想「立即停住」时用：
        唤醒轮由空闲泵**内联**起，前端手里没有它的 task 引用，不打这一下
        用户点"停止"就打不中它（回归现场：发"停止"后泵轮继续跑到产出下一条
        assistant 消息）。详见 ``Agent.cancel``。
        """
        return self._portal._require().cancel(force=force)

    # ── 斜杠命令 ──────────────────────────────────────────────

    async def command(self, line: str) -> tuple[bool, str]:
        """执行一条斜杠命令（原 agent.handle_command）"""
        with self._portal._turn_cwd():
            return await self._portal._require().handle_command(line)

    # ── 模型（进程级状态） ─────────────────────────────────────

    def models(self) -> list[dict[str, Any]]:
        """模型目录（有序展平）→ ``[{i, kid, provider, model, note}]``，i 从 1 起。

        壳（ACP / webui addon / 命令）取目录都从这里走，不再各自展平一份配置表。
        """
        from fp_core import config

        return config.list_models()

    async def set_model(self, kid: str) -> dict[str, Any]:
        """把运行中的模型切到 ``kid``（``provider/model``，如 ``deepseek/deepseek-flash``）。

        换芯 + 落盘 + 同步内存态 + 广播 ``model_changed`` 全在内核
        （``fp_core.core.model_ops.switch_model``）；本方法是唯一公开入口，
        壳不再拼 ``/model <kid>`` 命令文本、也不必靠比对 status 猜成败。

        返回（不抛异常，调用方按 ok 判定）::

            {"ok": True, "kid", "provider", "model", "base_url",
             "temperature", "max_tokens", "extra_body", "persisted", "persist_error"}
            {"ok": False, "error": "..."}
        """
        from fp_core import config
        from fp_core.core.model_ops import switch_model

        kid_s = str(kid or "").strip()
        if not kid_s:
            return {"ok": False, "error": "kid 为空：要传 provider/model"}
        entry = config.find_model(kid_s)
        if entry is None:
            return {"ok": False, "error": f"未知模型：{kid_s}（表内没有这一条）"}

        status = self.status
        if status.is_run_active:
            # 与斜杠命令同口径：命令不排队，轮次在跑时换芯会把在途请求的 client 抽掉
            return {"ok": False, "error": "本轮还在跑 —— 切模型要等这一轮结束（命令不排队）"}

        active = config.resolve_active_llm() or {}
        cur_kid = f"{active.get('provider')}/{active.get('model')}" if active.get("provider") else ""
        if cur_kid == kid_s and self._portal._require().state.llm.model == entry["model"]:
            return {
                "ok": True,
                "kid": kid_s,
                "provider": entry["provider"],
                "model": entry["model"],
                "unchanged": True,
            }

        try:
            return await switch_model(self._portal._require().state, entry["provider"], entry["model"])
        except (ValueError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    async def compact(self, keep: int = 4) -> dict[str, Any]:
        """压缩上下文（内核 ``fp_core.core.compaction.compact_context`` 的公开入口）。

        返回 ``{ok, compacted, kept, skipped, error}``；``skipped`` ∈ {"short","nothing"}。
        壳（webui / ACP）想压一次上下文调这个，不必拼 ``/compact`` 命令文本。
        """
        from fp_core.core.compaction import compact_context

        return await compact_context(self._portal._require().state, keep=keep)

    # ── ask 带内应答 ─────────────────────────────────────────

    def reply(self, text: str, ask_id: str | None = None) -> bool:
        """注入 ask 回答（原 WebSocketIO.feed_reply 上提）。

        经当前活跃 IO 通道转发；无 pending ask / 无通道 → False
        （调用方按普通消息处理，语义与原 feed_reply 一致）。
        """
        io = self._portal._active_io
        if io is None:
            return False
        return io.reply(text, ask_id)

    # ── 只读状态 ──────────────────────────────────────────────

    @property
    def active_io(self) -> IOChannel | None:
        """当前活跃 IO 通道（只读；无则在跑 → None）

        谁登记：``run.send`` / ``run.continue_`` / ``run.submit`` 在起轮时登记，
        实例 shutdown 时清空。用途：前端需要「本轮在途输出」的快照时，得先
        找到正在产出的那个通道——它可能是 WebUI 自己起的轮，也可能是唤醒轮
        （后台任务终态 / 邻居消息），后者的通道前端根本没持有引用。
        """
        return self._portal._active_io

    @property
    def status(self) -> InstanceStatus:
        """实例状态只读快照（替代前端散落读 agent.state.*）"""
        agent = self._portal._require()
        return InstanceStatus(
            model=agent.model,
            session_id=agent.session.session_id,
            is_processing=agent.is_processing,
            cancelled=agent.cancelled_by_user,
            is_run_active=agent.is_run_active,
        )

    @property
    def transcript(self) -> list[dict[str, Any]]:
        """当前会话消息只读快照（原 state.conversation.messages）"""
        return self._portal._require().state.conversation.messages

    @property
    def pending_human_inputs(self) -> list[str]:
        """排队中、尚未被环顶消费的**人类**消息正文（只读）

        用途：重连时重建 ⏳ 气泡。它们既不在 transcript 里（还没消费），也不在
        事件流里（`queued` 事件早在旧连接上发过了）——不单独给出，前端重连后
        就再也看不到自己排的队。只取**人类话语**：按注入身份协议判定
        （``is_injected`` 的 ``⁂[`` 标头），机械注入（后台任务终态等）不该在
        界面上冒充「用户说了这句话」。
        """
        from fp_core.core import jobs as _jobs

        try:
            return [it.content for it in list(_jobs.pending_inject) if not _jobs.is_injected(it.content)]
        except Exception:
            return []

    @property
    def commands(self) -> dict[str, str]:
        """命令目录 {name: desc}（原 get_all_commands，无 '/' 前缀）"""
        from fp_core.commands import get_all_commands

        return get_all_commands()

    @property
    def command_catalog(self) -> list[CommandInfo]:
        """完整命令目录（名/描述/别名/docstring），按命令名排序。

        ``commands`` 只够做「名字 + 一句话」的场景；需要在一屏里同时给出别名与
        用法正文（TUI 的补全浮层）时用它。docstring **原样**下发——怎么呈现
        （抽「用法:」小节、折行、限行）是前端的事，core 不掺和展示策略。
        """
        from fp_core.commands import get_all_commands, get_command

        out: list[CommandInfo] = []
        for name, desc in sorted(get_all_commands().items()):
            aliases: tuple[str, ...] = ()
            doc = ""
            mod = get_command(name)
            if mod is not None:
                try:
                    aliases = tuple(str(a) for a in (getattr(mod, "aliases", ()) or ()) if str(a) and str(a) != name)
                    doc = inspect.getdoc(mod) or ""
                except Exception:  # noqa: BLE001 — 插件模块属性异构，坏一个不影响整张目录
                    aliases, doc = (), ""
            out.append(CommandInfo(name=name, desc=desc or "", aliases=aliases, doc=doc))
        return out

    def reset_cancelled(self) -> None:
        """复位用户打断标记（原 agent.reset_cancelled）"""
        self._portal._require().reset_cancelled()

    # ── 唤醒 ─────────────────────────────────────────────────

    async def wake(self, io: IOChannel | None = None) -> Response | None:
        """唤醒实例消费待唤醒注入（如邻居铃声）——幂等、非阻塞。

        实例空闲且有 ``wake`` 级待注入事件时，起一轮消费它（不追加用户输入，
        环顶 drain 把注入作为 user 角色落入对话）；忙碌或无待唤醒事件则返回
        ``None``（不打断——人类优先）。空闲泵（portal 内部）与下游均可调用。
        """
        if not self._portal.is_open:
            return None
        agent = self._portal._require()
        from fp_core.core.jobs import has_pending_wake

        if agent.is_run_active or not has_pending_wake():
            return None
        return await agent.process_wakeup(io=io)

    # ── 人类话语入队（数据面第二入口，与 send 并存不替代） ──────

    async def submit(self, text: str, io: IOChannel | None = None) -> str:
        """把人类话语入队（运行中穿插 / 空闲立即消费）——非阻塞。

        与 ``send`` 的分工（数据面单写者，控制面另有旁路，协议 §2）：
            - 空闲且走完整交互 → ``send``（完整钩子链：ON_INPUT/命令/过滤）
            - 运行中补充输入 → ``submit``（入队，环顶 drain 以 user 角色
              **同轮穿插**；若恰逢轮末则主动唤醒立即起轮消费）
            - 斜杠命令永不入队（运行中禁用——会话状态竞态）；空闲时走 ``send``

        身份协议（引擎.md「注入消息身份协议」）：``human=True`` → 裸文本不打
        ``⁂[kind]`` 标头，shortcircuit 视为真正的人类轮次；注入路径沿用
        ask_user 先例——不经 ON_INPUT/命令/过滤钩子，环顶 drain 落盘时发
        ON_CTX_APPEND(op=user)。空闲时由 submit 主动起的消费轮同此形状。

        超时语义：无。入队即返回 ``"queued"``，消费时机 = 下一环顶（忙碌）
        或毫秒级唤醒轮（空闲，0.25s 泵 tick 降为兜底）。

        Returns:
            ``"queued"``           已入队（消费路径见上）
            ``"rejected_command"`` 斜杠命令不入队（运行中禁用/空闲应走 send）
            ``"rejected_empty"``   空文本
            ``"not_open"``         实例未开启
        """
        if not self._portal.is_open:
            return "not_open"
        if io is not None:
            self._portal._active_io = io
        if not text.strip():
            return "rejected_empty"
        if text.strip().startswith("/"):
            return "rejected_command"
        from fp_core.core.jobs import inject_event

        inject_event("user_input", text, wake=True, human=True)
        self._portal._kick_wake()
        return "queued"


# ══════════════════════════════════════════════════════════════
# 控制实例操作（ctl 域）
# ══════════════════════════════════════════════════════════════


class ControlPlane:
    """控制实例的操作 — bootstrap() 无需实例，其余须实例已开启"""

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    # ── 生命周期 ──────────────────────────────────────────────

    def bootstrap(self) -> None:
        """入口第一行调用：捕获启动命令（原 handoff.capture_launch_command）"""
        from fp_core.core.handoff import capture_launch_command

        capture_launch_command()

    async def open(
        self,
        *,
        resume: str | None = None,
        session_id: str | None = None,
        io: IOChannel | None = None,
        role: Any | None = None,
        on_shutdown: Callable[..., Any] | None = None,
        plugins: Sequence[Plugin] = (),
        enable_log: bool = False,
    ) -> None:
        """创建并初始化实例（原 Agent(...) + 注册插件 + ensure_initialized 一体）

        Args:
            resume: 恢复指定会话（常用 os.environ.get("FP_RELOAD_SID")）
            session_id: 预分配会话 ID（subagent 用）
            io: 实例默认输出通道（前端实现的 IOChannel 子类）
            role: 角色定义（覆盖 system prompt/模型）
            on_shutdown: 关闭面板回调（终端用于渲染退出面板）
            plugins: 初始化前注册的扩展（须在 ON_INIT 前注册）
        """
        if self._portal._agent is not None:
            raise PortalError("实例已开启：请先 ctl.close() 再重新 open()")

        # 本地 re-import：确保热重载后拿到最新 Agent 类（热重启契约，勿提为模块级 import）
        from fp_core.core.agent import Agent as _AgentClass

        agent = _AgentClass(
            enable_log=enable_log,
            resume=resume,
            session_id=session_id,
            io=io,
            role=role,
            on_shutdown=on_shutdown,
        )
        # core 内建：lifecycle → 事件总线桥（原各前端自写桥接插件，归核统一）
        agent.plugins.register(EventBridge(self._portal.events))
        for plugin in plugins:
            agent.plugins.register(plugin)
        await agent.ensure_initialized()
        self._portal._agent = agent
        self._portal._start_wake_pump()

    async def close(self, *, reason: ExitReason = ExitReason.FINAL) -> None:
        """关闭实例（幂等：未开启时直接返回）

        reason 取代原 silent_shutdown/nuclear_exit 散落布尔：
            FINAL   — 保存+摘要+退出提示（正常退出）
            RECYCLE — 保存+摘要，静默（热切换：reload/重建旧实例）
            DISCARD — 不保存、删除会话文件，静默（不留痕退出）
        """
        agent = self._portal._agent
        if agent is None:
            return
        st = agent.state
        if reason is ExitReason.RECYCLE:
            st.silent_shutdown = True
        elif reason is ExitReason.DISCARD:
            st.nuclear_exit = True
            st.silent_shutdown = True
        try:
            await agent.shutdown()
        finally:
            await self._portal._stop_wake_pump()
            self._portal._agent = None
            self._portal._active_io = None

    # ── 热重启协议 ────────────────────────────────────────────

    def take_reload(self) -> ReloadDirective:
        """消费 reload handoff（原三份前端样板收编）

        内部消化 _reload_notice/_pending_continue 私有字段，返回结构化指令：
            d = portal.ctl.take_reload()
            if d.notice: 前端渲染 d.notice
            if d.should_continue: resp = await portal.run.continue_(io=...)

        前置：ctl.open() 已完成（handoff 消费需实例就绪）。
        """
        agent = self._portal._require()
        from fp_core.core.handoff import consume_reload_handoff

        should_continue = consume_reload_handoff(agent)
        st = agent.state
        notice = st._reload_notice  # pyright: ignore[reportPrivateUsage] 核内协议，由本层消化
        st._reload_notice = None  # pyright: ignore[reportPrivateUsage]
        return ReloadDirective(notice=notice, should_continue=should_continue)

    # ── 会话管理（原 8 处手写重建样板收编） ────────────────────

    @property
    def sessions(self) -> SessionCtl:
        return SessionCtl(self._portal)

    # ── 扩展点 ────────────────────────────────────────────────

    @property
    def hooks(self) -> HookCtl:
        return HookCtl(self._portal)

    @property
    def plugins(self) -> PluginCtl:
        return PluginCtl(self._portal)


# ══════════════════════════════════════════════════════════════
# ctl 子面：会话管理
# ══════════════════════════════════════════════════════════════


class SessionCtl:
    """会话操作（用例级：内部统一重建上下文 + 重放插件注入）"""

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    def new(self, cwd: str | None = None, sid: str | None = None) -> SessionInfo:
        """新建空白会话（落盘当前 → 分配新 sid → 重建上下文）

        Args:
            cwd: 新会话的工作目录（会话根）；None → 进程当前目录。
                 ACP 多会话场景必须显式传，否则会话 meta 会记错目录。
            sid: 预分配的会话 ID（由 `generate_sid()` 取得）。多会话前端要先
                 把 id 发给客户端、稍后才真正建档，所以这个参数不能省：父层
                 得先说得出「这条会话属于哪个目录」，才轮到在合适时机进入它
                 （ACP 的 `session/new` 即如此）。None → 现场生成。
        """
        from fp_core.core.session_ops import fork_new

        # 兜底绑定：`/new` 无参时「继承当前 cwd」的前提是**当前基准是对的**。
        # WebUI 的这次请求是新 Task、收不到切换时的 set_cwd，不兜就会把「进程
        # 启动目录」当成父会话的根，新会话从此钉在错误目录上。
        with self._portal._turn_cwd():
            return fork_new(self._portal._require().state, cwd=cwd, sid=sid)

    def generate_sid(self) -> str:
        """生成一个尚未占用的会话 ID（不改变任何会话状态）。

        能力公开化：前端要「先告诉客户端 sessionId、稍后才建档」就得先拿到
        sid（ACP 的 session/new 只登记不切 core，见 fp-acp 的 _enter_session）。
        """
        from fp_core.core.session import generate_sid

        return generate_sid()

    def load(self, sid: str) -> SessionInfo | None:
        """切换到历史会话；目标不存在返回 None（前端决定 404 或自动新建）

        `SessionInfo.previous_cwd` 要在**正确的基准**上取：跨 Task 的新请求里
        上下文是空的，不兜底的话 `previous_cwd` 会退化成进程启动目录，
        前端据此判断「目录是否变了」就会误报/漏报。
        """
        from fp_core.core.session_ops import switch_to

        with self._portal._turn_cwd():
            return switch_to(self._portal._require().state, sid)

    def clear(self) -> None:
        """清空当前会话文件并重建上下文"""
        from fp_core.core.session_ops import clear

        clear(self._portal._require().state)

    def list(self) -> dict[str, SessionMeta]:
        """全部会话元数据 {sid: meta}"""
        return self._portal._require().state.session.list_sessions()

    def search(self, query: str, *, limit: int = 30) -> list[dict[str, Any]]:
        """按**正文内容**搜索会话（含命中片段；正文无命中但标题/关键词命中的也返回）

        前端（webui）不允许直接 import 核内模块，检索能力经本方法暴露，
        与终端 ``/resume -f`` 共用同一套 ``core.session_search`` 实现。
        """
        from fp_core.core.session_search import search_sessions
        from fp_core.core.session_view import matches

        terms = [t for t in query.split() if t]
        if not terms:
            return []

        sessions = self._portal._require().state.session.list_sessions()
        body_hits: dict[str, dict[str, Any]] = {
            str(r["sid"]): r for r in search_sessions(terms, limit=len(sessions) + 1)
        }

        results: list[dict[str, Any]] = []
        for sid, info in sessions.items():
            hit = body_hits.get(sid)
            snippets = cast("list[dict[str, str]]", hit["snippets"]) if hit else []
            if not snippets and not matches(info, terms, sid):
                continue
            results.append({
                "id": sid,
                "meta": info,
                "snippets": snippets,
                "updated": info.get("updated", ""),
            })
        results.sort(key=lambda r: str(r["updated"]), reverse=True)
        return results[:limit]

    def delete(self, sid: str) -> bool:
        """删除指定会话文件"""
        return self._portal._require().state.session.delete_session(sid)

    def update_meta(
        self,
        sid: str | None = None,
        *,
        create: bool = True,
        touch_updated: bool = True,
        **kwargs: Any,
    ) -> None:
        """更新会话 meta（sid 缺省 = 当前会话）

        `create=False` → 文件不存在时只改内存 meta、不落盘：标记类写入
        （subagent source、token_usage）不该给空会话凭空造 0 长度会话文件。

        `touch_updated=False` → 不刷新 ``updated``：**补全类**写入（如 ACP
        给老会话回填 ``cwd``）不该让它在会话列表里跳到最前面。
        """
        self._portal._require().state.session.update_meta(sid, create=create, touch_updated=touch_updated, **kwargs)

    def path(self, sid: str) -> str:
        """会话文件路径（供前端只读文件端点；文件不存在也返回路径）"""
        from fp_core.core.session import session_file_path

        return session_file_path(sid)

    def rename(self, sid: str, summary: str) -> str | None:
        """**人工重命名**任意会话，返回生效文本（会话不存在/写盘失败 → None）

        语义见 ``SessionManager.set_summary``：写入即锁定（``summary_locked``），
        后续自动派生不再覆盖用户起的名字；空串 = 撤销，回到自动派生；
        不动 ``updated``（改名不改排序位置）、不创建会话文件。
        前端（webui 侧栏）不允许直连核内 session 模块，能力经本方法暴露。
        """
        return self._portal._require().state.session.set_summary(sid, summary)

    def read_messages(self, sid: str) -> list[dict[str, Any]] | None:
        """只读解析会话消息（含 system；文件不存在 → None）"""
        from fp_core.core.session_ops import read_messages

        return read_messages(sid)

    def meta_of(self, sid: str) -> dict[str, Any]:
        """读取**任意会话**的 meta（只读；会话不存在 → 空字典）

        与 ``list()`` 的区别：那个要扫描并**回填**全部会话文件，用在「每轮结束
        读一下本轮标题」这种高频只读路径上代价过大、还有写副作用。前端（ACP
        每轮推 session_info_update）不允许直连核内 session 模块，能力经此暴露。
        """
        return self._portal._require().state.session.meta_of(sid)

    def refresh_keywords(self, sid: str) -> list[str]:
        """重算指定会话的 ``meta.kw`` 关键词并返回新值（纯本地 KL 统计，零 LLM 调用）

        与 ``search`` 同一纪律：会话关键词的算法在 ``core.session_keywords``，
        前端不允许直接 import 核内模块，能力经本方法暴露。
        文件不存在 / 无消息 / 写盘失败 → 返回空列表（关键词是增强，不拖垮主流程）。
        """
        from fp_core.core.session import session_file_path
        from fp_core.core.session_keywords import update_session

        return update_session(sid, session_file_path(sid)) or []


# ══════════════════════════════════════════════════════════════
# ctl 子面：扩展注册
# ══════════════════════════════════════════════════════════════


class HookCtl:
    """生命周期钩子注册（原前端直拿 agent.lifecycle 的收编面）"""

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    def register(
        self,
        hook: LifecycleHook,
        fn: Callable[..., Any],
        *,
        name: str,
        priority: int = 100,
    ) -> None:
        self._portal._require().lifecycle.register(hook, fn, priority=priority, name=name)

    def unregister(self, hook: LifecycleHook, name: str) -> bool:
        return self._portal._require().lifecycle.unregister(hook, name)


class PluginCtl:
    """插件注册（open(plugins=...) 为初始化前推荐路径；此面供运行期增删）"""

    def __init__(self, portal: Portal) -> None:
        self._portal = portal

    def register(self, plugin: Plugin) -> Plugin:
        return self._portal._require().plugins.register(plugin)

    def unregister(self, name: str) -> bool:
        return self._portal._require().plugins.unregister(name) is not None

    def get(self, name: str) -> Plugin | None:
        return self._portal._require().plugins.get(name)


# ══════════════════════════════════════════════════════════════
# Portal 根
# ══════════════════════════════════════════════════════════════


class Portal:
    """唯一接口组根对象（进程级单例，见 fp_core.api.portal）

    前端生命周期四步：
        portal.ctl.bootstrap()          # 入口第一行
        await portal.ctl.open(...)      # 创建实例
        ... portal.run.* / portal.ctl.sessions.* / portal.subscribe(...) ...
        await portal.ctl.close(...)     # 终结
    """

    def __init__(self) -> None:
        self.run = RunPlane(self)
        self.ctl = ControlPlane(self)
        self.tools = ToolPlane(self)
        self.events = EventBus()
        self._agent: Agent | None = None
        self._active_io: IOChannel | None = None
        # 空闲泵：实例空闲且有 wake 级注入时自动起一轮（见 run.wake）
        self._wake_pump_task: asyncio.Task[None] | None = None
        self._wake_pump_interval: float = 0.25
        # 主动唤醒任务（run.submit 入队后立即触发，不等泵 tick）；持有引用防 GC
        self._wake_kick_task: asyncio.Task[None] | None = None
        # 在跑的唤醒轮（**独立子 Task**，见 _run_wake_round）；持有引用防 GC
        self._wake_round_task: asyncio.Task[Any] | None = None

    # ── 状态 ──────────────────────────────────────────────────

    @property
    def is_open(self) -> bool:
        """实例是否已开启"""
        return self._agent is not None

    def _require(self) -> Agent:
        if self._agent is None:
            raise InstanceNotOpenError()
        return self._agent

    # ── 会话 cwd 的 turn 级兜底 ───────────────────────────────

    @contextlib.contextmanager
    def _turn_cwd(self) -> Generator[None, None, None]:
        """本轮相对路径基准的**最后一道保险**：上下文没指定就用当前会话根。

        为什么需要它（否则 WebUI 静默落在启动目录里）：cwd 用 ContextVar 承载
        （`fp_core.core.cwd`），按 Task 隔离——WebUI 切会话发生在 `/switch` 请求
        Task 里，用户下一条消息是**另一个**请求 Task，根本收不到那次 `set_cwd`。
        于是「切到另一个项目的会话」在 WebUI 里表现为：提示一切正常，工具却仍在
        启动目录里读写；没有异常、没有日志。CLI 不受影响（同一上下文），ACP 自己
        在 turn Task 里设过（客户端声明的 cwd 优先）故也不会被覆盖。

        判据是 `cwd_bound()`（真的设过 vs 回落进程目录），不是「值相不相等」：
        后者会把「兜底」和「显式指定」混为一谈，ACP 的客户端优先语义会被打掉。
        """
        token: Token[str | None] | None = None
        if not cwd_bound():
            root = self._require().state.session.session_root()
            if root and os.path.isdir(root):
                token = set_cwd(root)
        try:
            yield
        finally:
            if token is not None:
                reset_cwd(token)

    # ── 空闲泵（唤醒调度） ────────────────────────────────────

    def _start_wake_pump(self) -> None:
        """启动空闲泵（ctl.open 时）。幂等：已有存活泵则不重复起。"""
        if self._wake_pump_task is None or self._wake_pump_task.done():
            self._wake_pump_task = asyncio.create_task(self._wake_pump())

    async def _stop_wake_pump(self) -> None:
        """停止空闲泵（ctl.close 时）——连同在跑的唤醒轮一起停。"""
        task = self._wake_pump_task
        self._wake_pump_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        # 泵已停 → 在跑的唤醒轮没有别的调度者，关停时一并取消（否则实例关了它还在写）
        round_task = self._wake_round_task
        self._wake_round_task = None
        if round_task is not None and not round_task.done():
            round_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await round_task

    async def _run_wake_round(self, log: Any) -> None:
        """起一次唤醒轮（**独立子 Task**）并等它结束。

        为什么必须独立 Task：唤醒轮整轮可能长达十几分钟（一次慢的 LLM 调用）。
        若在泵 Task 里**内联** await（旧实现），``cancel(force=True)``（用户点
        "停止"）打中的就是泵本身 → 泵 Task 当场死亡，此后注入再也无人消费：
        静默失效，比"停不下来"更难查。子 Task 把「停这一轮」与「停调度」解耦，
        cancel 打的是子 Task，泵只看到自己等的那一轮被打断。

        本方法自身不区分忙碌/无待唤醒 —— ``run.wake()`` 已经做了让位判断。
        """
        alive = self._wake_round_task
        if alive is not None and not alive.done():
            return  # 已有一轮在飞（泵 tick 与 kick 撞车时）
        if not self.is_open:
            return
        task = asyncio.create_task(self.run.wake(), name="portal_wake_round")
        self._wake_round_task = task
        try:
            await task
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if me is not None and me.cancelling() > 0:
                raise  # 关停（ctl.close / 泵被取消）—— 跟随取消
            # 唤醒轮被 cancel(force=True) 打断：调度必须继续活着
            log.info("[wake] 本轮被中断，调度继续")
        except Exception as e:  # noqa: BLE001 — 单次失败不得让调度死掉
            log.warning(f"[wake] 本轮异常（忽略，下次重试）: {e}")
        finally:
            if self._wake_round_task is task:
                self._wake_round_task = None

    def _kick_wake(self) -> None:
        """主动唤醒（run.submit 入队后调用）——不等 0.25s 泵 tick。

        幂等：已有在飞的 kick 则复用；wake() 自身忙碌/无待处理返回 None，
        故空闲时立即消费、忙碌时零成本让位（人类优先不变）。
        泵 tick 仍保留为兜底（kick 异常丢失/纯 sleep 间隙的事件）。
        """
        if self._wake_kick_task is not None and not self._wake_kick_task.done():
            return

        async def _kick() -> None:
            from fp_core.logger import get_logger

            await self._run_wake_round(get_logger())

        self._wake_kick_task = asyncio.create_task(_kick())

    async def _wake_pump(self) -> None:
        """空闲泵循环：周期检查待唤醒注入，空闲即消费（人类优先：忙碌跳过）。"""
        from fp_core.logger import get_logger

        log = get_logger()
        while True:
            await asyncio.sleep(self._wake_pump_interval)
            await self._run_wake_round(log)

    # ── 事件订阅 ──────────────────────────────────────────────

    def subscribe(self, handler: Callable[[Event], Awaitable[None]]) -> Subscription:
        """订阅出向事件流（唯一订阅点）

        handler 逐事件被 await；cancel() 退订并停止泵任务。
        需要 seq/断连续传语义的传输层（webui ws）可直接使用 portal.events 的
        events_since/run_id/subscribe(queue) API。
        """
        sub_id, queue = self.events.subscribe()

        async def _pump() -> None:
            while True:
                event = await queue.get()
                await handler(event)

        task = asyncio.create_task(_pump(), name=f"portal_evt_{sub_id}")
        return Subscription(sub_id=sub_id, _bus=self.events, _pump_task=task)


# 进程级单例 —— 唯一接口组实例
portal = Portal()
