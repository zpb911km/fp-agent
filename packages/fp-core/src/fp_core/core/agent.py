"""
Agent 主干类（全异步版本 — 重构版）

职责收敛为"编排层"：
- 持有注入的服务（ConversationState, LLMService, ToolExecutor, PromptBuilder, SessionManager）
- 主循环 _process_inner 只做流程控制，具体操作委托给服务
- 生命周期 emit() 返回值被实际消费，插件可修改数据、守卫（guard）流程（所有钩子均为执行钩子）
- 不直接持有 _context — ConversationState 是唯一的事实源
"""

import asyncio
import contextlib
import contextvars
import json
import os
import time
import types
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, cast

from fp_core import (
    config,  # only for shutdown_panel (CLI-specific)
)
from fp_core.commands import execute as execute_command
from fp_core.commands import get_all_commands
from fp_core.core import session
from fp_core.core.conversation import ConversationState
from fp_core.core.io import IOChannel
from fp_core.core.jobs import is_injected
from fp_core.core.lifecycle import HookContext, LifecycleHook, LifecycleManager
from fp_core.core.llm_service import LLMConfig, LLMService
from fp_core.core.prompt_builder import PromptBuilder
from fp_core.core.state import State, current_state
from fp_core.core.token_tracker import TokenTracker
from fp_core.core.tool_executor import ToolExecutor
from fp_core.logger import get_logger
from fp_core.plugins.base.plugin import PluginRegistry
from fp_core.spawn import QUIET_ENV, SILENT_ENV

# ── 上下文 local IO 通道（防并发竞态） ─────────────────
# ⚠️  contextvars 在 asyncio 中跨 Task 不会自动传播。
#     如果在 _process_inner() 内部通过 asyncio.create_task() 启动了新的子 Task，
#     该子 Task 访问 _current_io.get() 将返回 None（fallback 到 self._default_io）。
#
#     如需在子 Task 中正确传播 IO 通道，使用 copy_context().run() 包装：
#       ctx = contextvars.copy_context()
#       asyncio.create_task(ctx.run(main_coro()))
#
#     或 Python 3.12+：
#       asyncio.create_task(coro, context=contextvars.copy_context())
_current_io: contextvars.ContextVar["IOChannel | None"] = contextvars.ContextVar("_current_io", default=None)


# ── 上下文 local 轮标识（单实例单轮不变量的观察面） ─────────────
# 值 = (turn_id, kind)，turn_id 形如 "u7"/"w3"（kind 首字母 + 实例内自增号）。
# 用途：① journal 每行标注所属轮——此前并发两轮在日志里无法区分，只能靠
# latency 反推发起时刻；② 诊断「同一实例两条轮并行」。
_current_turn: contextvars.ContextVar["tuple[str, str] | None"] = contextvars.ContextVar("_current_turn", default=None)

# kind → turn_id 前缀
_TURN_KIND_CHAR = {"user": "u", "wakeup": "w", "continue": "c", "command": "k"}

# 单轮内「连续服务端工具轮」上限（只防死循环，不是产出判据）。
# 正常情形 1~2 轮即收敛：模型搜完就在下一轮把答案写出来。取 6 是给
# 「多轮深搜」留余量，同时保证模型反复说「我再搜一下」时必然终止。
_SRV_ROUND_LIMIT = 6


class TurnBusyError(RuntimeError):
    """实例已有轮在跑时又尝试起轮 —— 单实例单轮不变量被打破。

    正常情况下调用方应按 ``portal.run.status.is_run_active`` /
    ``is_chat_round_active`` 让位（泵）或入队（submit）；本异常是**最后一道
    断言**：宁可让调用方看见明确错误，也不允许两条轮在同一实例上并行。

    为什么必须硬拦（回归现场 s_261204_151527570029）：唤醒轮（泵内联起）与
    WS 直发轮同时在飞 → 21:11 前后两条 LLM 调用并发 → 会话里 assistant 终答
    之后紧跟一条 assistant(tool_calls)（上下文序列非法）→ 用户发"停止"不会
    打断在跑的轮，而是**再起一轮**（"无法停止"的观感来源）。
    """

    def __init__(self, kind: str, running: dict[str, str]) -> None:
        self.kind = kind
        self.running = dict(running)
        who = ", ".join(f"{tid}={k}" for tid, k in self.running.items())
        super().__init__(f"实例正有一轮在跑（{who}），拒绝再起 {kind} 轮")


def get_current_turn() -> dict[str, str] | None:
    """获取当前 asyncio Task 所属的轮标识（插件用）→ ``{"id": "u7", "kind": "user"}``

    典型用途：journal 每行写入 ``turn`` 字段，使并发/串行、轮边界在日志里可辨。
    无轮上下文时返回 None。
    """
    t = _current_turn.get()
    return {"id": t[0], "kind": t[1]} if t else None


def get_current_io() -> IOChannel | None:
    """获取当前 asyncio Task 的 IO 通道（插件用）

    生命周期钩子函数中调用此方法获取当前环境的 IO 通道：
      - 终端      → CLIIO（使用 input() + display）
      - WebUI      → WebSocketIO（推送到前端）
      - ACP/IDE    → ACPIO（返回 "q"）
      - REST API   → RestIO（返回 ""）

    返回值在 process() 调用期间有效，之后恢复为 None。
    """
    return _current_io.get()


def _drain_background_injects() -> list[dict[str, str]]:
    """取走后台任务完成/ask_user 回答的待注入消息（环顶调用，惰性导入防循环依赖）。

    插件未加载（测试/最小环境）时安全返回空 —— drain 是增强路径而非主链。
    """
    try:
        from fp_core.core.jobs import drain_ready

        return drain_ready()
    except Exception:  # noqa: BLE001 — drain 失败不得阻断主循环
        return []


# Message/Response 定义已下沉至 core/messages.py（轻量模块，供 api 层稳定导出）；
# 此处 re-export 保持 `from fp_core.core.agent import Message, Response` 兼容。
from fp_core.core.messages import Message as Message  # noqa: E402,F401  (历史路径再导出)
from fp_core.core.messages import Response  # noqa: E402


class Agent:
    """
    完整 Agent 实现（全异步 — 服务化重构）

    职责：编排主循环 + 触发生命周期
    委托：ConversationState / LLMService / ToolExecutor / PromptBuilder / SessionManager

    特性：
    - 生命周期驱动的插件系统（emit 返回值被消费）
    - 会话管理（持久化通过 SessionStore）
    - 技能系统（已迁移到 memory，通过 memory_read 按需检索）
    - 工具调用（循环执行通过 ToolExecutor）
    - 死循环检测
    - 上下文压缩
    """

    def __init__(
        self,
        enable_log: bool = False,
        resume: str | None = None,
        session_id: str | None = None,
        io: IOChannel | None = None,
        tool_executor: ToolExecutor | None = None,
        prompt_builder: PromptBuilder | None = None,
        role: Any | None = None,  # 🆕 角色定义（AgentRole duck-typed，不引入包依赖）
        on_shutdown: Any | None = None,  # shutdown 回调 fn(**data)，终端用于渲染退出面板
    ):
        self.enable_log = enable_log

        # IO 通道（默认静默）
        self._default_io = io or IOChannel()
        self._shutdown_callback = on_shutdown

        # 检查配置
        if not config.check_llm_config():
            raise ValueError("LLM API 配置不完整")

        # ── 创建 LLM client ──
        from fp_core.core.llm_client import Client

        self.client = Client(
            api_key=config.LLM_API_KEY,
            base_url=config.LLM_API_BASE_URL,
            timeout=config.LLM_TIMEOUT,
        )

        # ── 注入服务 ─────────────────────────────────

        # PromptBuilder：系统提示词构建（技能已迁移到 memory）
        self._prompter = prompt_builder or PromptBuilder()

        # LLMService：纯 LLM 调用
        llm_config = LLMConfig(
            model=config.LLM_MODEL,
            temperature=config.LLM_TEMPERATURE,
            max_tokens=config.LLM_MAX_TOKENS,
            extra_body=config.LLM_EXTRA_BODY,
            retry_count=config.LLM_RETRY_COUNT,
        )
        self._llm = LLMService(self.client, llm_config, on_usage=self._record_aux_usage, on_retry=self._log_llm_retry)

        # ToolExecutor：工具执行
        # 不传参数 → ToolExecutor 自动创建独立的 ToolRegistry（不再使用全局单例）
        self._tool_exec = tool_executor or ToolExecutor()

        # ── 会话：先建立，其 meta 里可能固化了 system prompt（见下） ──
        # 顺序很关键：system prompt 位于请求序列最前端，prompt 缓存按 token 前缀
        # 匹配，它一变后面整段历史全废。所以 resume（含 reload 续接）必须复用
        # 会话里固化过的原文，而不是重新构建一份"此刻的最新状态"。
        # session_id 非空时使用预置 sid（subagent 场景：父进程预生成，便于兜底补写）
        self.session = session.SessionManager(resume=resume, new_sid=session_id)
        os.makedirs(config.SESSIONS_DIR, exist_ok=True)
        self._pinned_prompt: str | None = self.session.get_system_prompt()

        # ── 角色系统：覆盖 system prompt / 工具集 / LLM 配置 ──
        self._role = role

        if role is not None:
            # 角色模式：使用角色的 system prompt（会话固化版本优先）
            initial_prompt = self._pinned_prompt or getattr(role, "system_prompt", self._prompter.build_system_prompt())

            # 角色覆盖模型配置
            model_override = getattr(role, "llm_model", None)
            if model_override:
                self._llm = LLMService(
                    self.client,
                    LLMConfig(
                        model=model_override,
                        temperature=getattr(role, "temperature", None) or config.LLM_TEMPERATURE,
                        max_tokens=config.LLM_MAX_TOKENS,
                        extra_body=config.LLM_EXTRA_BODY,
                        retry_count=config.LLM_RETRY_COUNT,
                    ),
                    on_usage=self._record_aux_usage,
                    on_retry=self._log_llm_retry,
                )

            # 角色工具白名单过滤
            allowed_tools = getattr(role, "allowed_tools", None)
            if allowed_tools:
                allowed_set = set(allowed_tools)
                _orig_get_defs: Callable[[], list[dict[str, Any]]] = cast(
                    "Callable[[], list[dict[str, Any]]]",
                    self._tool_exec.get_definitions,  # type: ignore[reportUnknownMemberType]
                )
                self._tool_exec.get_definitions = lambda: [  # type: ignore[reportUnknownMemberType]
                    d for d in _orig_get_defs() if d["function"]["name"] in allowed_set
                ]
        else:
            # 超级个体模式：使用标准 system prompt（会话固化版本优先）
            initial_prompt = self._pinned_prompt or self._prompter.build_system_prompt()

        # ConversationState：上下文状态的唯一所有者
        self._conv = ConversationState(initial_prompt)

        if not os.environ.get(QUIET_ENV):
            self.io.info(f"📂 新会话：{self.session.session_id}")

        # 从会话文件恢复历史
        saved = self.session.load_context(initial_prompt)
        if saved:
            self._conv.set_messages(initial_prompt, saved)

        # ── Token 消耗跟踪 ───────────────────────────
        # 构造后立刻 bind：SessionManager 负责在**每次会话切换**时把 tracker
        # 对齐到目标会话的 meta（无用量 → 归零，有则 resume）。bind 内部即从
        # 当前会话 meta 恢复，故不需在此另写 from_dict。
        self._token_tracker = TokenTracker()
        self.session.bind_token_tracker(self._token_tracker)

        # 生命周期管理器
        self.lifecycle = LifecycleManager(enable_log=enable_log)

        # 插件注册表
        _builtin_plugin_dir = os.path.join(os.path.dirname(__file__), "..", "plugins")
        self.plugins = PluginRegistry(
            self.lifecycle,
            plugin_dir=os.path.normpath(_builtin_plugin_dir),
        )

        # 三来源用户插件目录（fetched → public → private，后扫描覆盖先扫描 + 警告）
        # 优先级：private > public > fetched（PluginRegistry.scan 内同名覆盖会打警告）
        from fp_core.config import user_dirs

        for _user_plugin_dir in user_dirs("plugins"):
            if os.path.isdir(_user_plugin_dir):
                self.plugins.scan(_user_plugin_dir)

        # ── 核心状态访问接口（命令/插件的「大通道」，公开） ──
        self.state = State(
            conversation=self._conv,
            session=self.session,
            llm=self._llm,
            lifecycle=self.lifecycle,
            plugins=self.plugins,
            tool_exec=self._tool_exec,
            io=self._default_io,
            token_tracker=self._token_tracker,
        )
        self.state.agent = self  # 命令通过此回引访问 Agent 实例

        # 中断标记
        self._interrupted = False
        self._processing = False
        self._cancelled_by_user = False
        # 整轮是否在进行中（覆盖工具执行期；_processing 仅覆盖 LLM 调用期）。
        # 空闲泵据此判断"能否唤醒"——必须是覆盖整轮的可靠忙碌信号。
        #
        # ⚠️ 不要再用普通 bool 存这个状态：并发两轮时先结束的一方会把 bool 写成
        # False，此后所有忙碌判断集体失真（回归现场：同一时刻 core 答"正在处理"
        # 而 webui 答"空闲"）。现在唯一事实源是 _active_turns，_run_active 与
        # _chat_rounds 都是它的**派生视图**（见下方 property）。
        self._active_turns: dict[str, str] = {}  # turn_id -> kind
        self._turn_tasks: dict[str, asyncio.Task[Any] | None] = {}  # turn_id -> 该轮 Task
        self._turn_seq = 0

        # 初始化锁（防竞态）
        self._init_lock = asyncio.Lock()
        self._initialized: bool = False

        # 内置钩子
        self._register_builtin_hooks()

        # 触发初始化生命周期
        # （init 在 ensure_initialized 中触发）

    @property
    def _system_prompt(self) -> str:
        return self._conv.system_prompt

    @property
    def io(self) -> "IOChannel":
        """获取当前异步上下文的 IO 通道（context-local，防并发竞态）

        1. 优先返回 process() 的 context var 覆盖值（如 WebSocketIO）
        2. 无覆盖时退回到 __init__ 注入的默认通道

        ⚠️  跨 asyncio.Task 隔离：
           contextvars 绑定到创建它的 Task，不会自动传播到子 Task。
           如果在子 Task 中访问此属性且父 Task 设置了 context var，
           将返回 None → fallback 到默认通道（而非预期通道）。
           见 _current_io 定义处的传播方案。
        """
        ctx_io: IOChannel | None = _current_io.get()
        return ctx_io if ctx_io is not None else self._default_io

    # ── 公共属性 ─────────────────────────────────────

    @property
    def is_processing(self) -> bool:
        """是否正在处理请求"""
        return self._processing

    @property
    def is_run_active(self) -> bool:
        """是否有一轮对话正在进行（process/continue/wakeup 全程）。

        与 ``is_processing`` 的区别：后者只覆盖 LLM 调用期，工具执行期间为 False；
        本属性覆盖整轮（含工具执行），是空闲泵判断"能否唤醒"的可靠依据。

        事实源是 ``_active_turns``（轮 id → kind 的字典），而非 bool 标志：
        bool 在并发两轮下会被先结束的一方写坏，字典不会。
        """
        return bool(self._active_turns)

    @property
    def is_chat_round_active(self) -> bool:
        """是否有**非命令轮**（真正进 LLM 循环的轮次，含工具执行）在途。

        与 ``is_run_active`` 的区别：后者把命令轮也算在内（命令执行期间
        ``_run_active`` 同样为 True，空闲泵据此让位）。命令内部的门卫
        （如 ``/reload``）必须问"有没有**别的**轮在跑"——判 ``is_run_active``
        会把自己这一轮也算进去，导致空闲时也永远拒绝。
        """
        return any(k != "command" for k in self._active_turns.values())

    # ── 兼容视图：老代码/测试直接读写这两个名字（生产路径走 _enter_turn/_exit_turn） ──
    @property
    def _run_active(self) -> bool:  # pyright: ignore[reportPrivateUsage]
        return bool(self._active_turns)

    @_run_active.setter
    def _run_active(self, value: bool) -> None:
        if value:
            self._active_turns.setdefault("sim", "sim")
        else:
            self._active_turns.pop("sim", None)

    @property
    def _chat_rounds(self) -> int:  # pyright: ignore[reportPrivateUsage]
        return sum(1 for k in self._active_turns.values() if k != "command")

    @_chat_rounds.setter
    def _chat_rounds(self, value: int) -> None:
        for tid in [t for t, k in self._active_turns.items() if k == "sim"]:
            del self._active_turns[tid]
        for i in range(max(0, int(value))):
            self._active_turns[f"sim{i}"] = "sim"

    @property
    def current_turn(self) -> dict[str, str] | None:
        """在跑轮的描述（``{"id","kind"}``；多轮并存时取最早进入的那轮）。

        无轮 → None。诊断/日志用；轮号在同名 journal 行的 ``turn`` 字段里可见。
        """
        for tid, kind in self._active_turns.items():
            return {"id": tid, "kind": kind}
        return None

    def current_turn_task(self) -> asyncio.Task[Any] | None:
        """在跑轮所在 asyncio.Task（无轮 → None）。供 cancel 精确打击。"""
        for tid in self._active_turns:
            return self._turn_tasks.get(tid)
        return None

    # ── 轮闸门（单实例单轮不变量） ──────────────────────────────

    def _enter_turn(self, kind: str) -> tuple[str, contextvars.Token[Any]]:
        """进入一轮：占位 + 绑定 contextvar；已有轮在跑 → ``TurnBusyError``。

        三条入口（process / continue_conversation / process_wakeup）共用，因此
        **无论前端判据是否正确，并发两轮在 core 层都不可能发生**——这正是本次
        修复的关键：把不变量放进 core，而不是交给每个前端各自自觉。

        不做排队：排队会把用户消息卡在当前轮背后（唤醒轮可能跑十几分钟），
        忙时的正确处理由调用方按语义决定——泵让位（返回 None）、人类话语入队
        （``portal.run.submit``）、其余报明确错误。
        """
        if self._active_turns:
            raise TurnBusyError(kind, self._active_turns)
        self._turn_seq += 1
        tid = f"{_TURN_KIND_CHAR.get(kind, 'x')}{self._turn_seq}"
        self._active_turns[tid] = kind
        # 无事件循环时（同步单元测试 / 非 asyncio 调用方直接驱动闸门）登记 None：
        # 「记下 task」只为 cancel 精确打击，缺它不该让轮起不来。
        try:
            self._turn_tasks[tid] = asyncio.current_task()
        except RuntimeError:
            self._turn_tasks[tid] = None
        return tid, _current_turn.set((tid, kind))

    def _exit_turn(self, tid: str, token: contextvars.Token[Any]) -> None:
        """退出一轮：释放占位 + 复位 contextvar（异常路径由 finally 保证调用）。"""
        self._active_turns.pop(tid, None)
        self._turn_tasks.pop(tid, None)
        with contextlib.suppress(ValueError):
            _current_turn.reset(token)

    @property
    def cancelled_by_user(self) -> bool:
        """是否被用户主动取消"""
        return self._cancelled_by_user

    def reset_cancelled(self):
        """复位全部打断标记（用户取消 + 中断 + 处理中）

        前端在取消路径的清理点调用（原 acp 直触 _interrupted/_processing 私有
        字段、webui 调 reset_cancelled —— 统一收编于此，保证下次 prompt 正常）。
        """
        self._cancelled_by_user = False
        self._interrupted = False
        self._processing = False

    @property
    def model(self) -> str:
        """当前模型名称"""
        return self._llm.model

    def _token_meta(self) -> dict[str, Any] | None:
        """把累计 token 用量打成 meta 片段，供落盘时与正文一起写入。

        返回 None 表示「一次 LLM 调用都没有」——此时不写 token_usage，
        免得 meta 里出现 0 值噪声（与旧的 create=False 行为同口径：无用量
        就不产生该键）。有值时是**累计快照**（不是本轮增量），每轮落盘
        幂等覆盖，resume 时由 ``TokenTracker.restore`` 读回继续累加。
        """
        return self._token_tracker.meta_fragment()

    # ── 内置钩子 ─────────────────────────────────────

    def _register_builtin_hooks(self) -> None:
        self.lifecycle.register(LifecycleHook.ON_INIT, self._on_init, priority=0, name="builtin_init")
        self.lifecycle.register(
            LifecycleHook.ON_SHUTDOWN, self._builtin_shutdown, priority=999, name="builtin_shutdown"
        )

    async def _on_init(self, ctx: HookContext, **kwargs: Any) -> HookContext:
        if self.enable_log:
            get_logger().info("[Agent] Initializing...")
        ctx.data["initialized"] = True
        return ctx

    async def _builtin_shutdown(self, ctx: HookContext, **kwargs: Any) -> HookContext:
        """关闭钩子 — 生成会话摘要 + 保存上下文 + 显示退出面板"""
        # ── 后台任务退出清算（不变量 I1：独立于 LLM，进程退出不留活任务） ──
        try:
            from fp_core.core.jobs import shutdown_all

            shutdown_all("会话退出")
        except Exception:  # noqa: BLE001 — 清算失败不得阻断保存/摘要
            pass

        # 热重载时不显示关闭面板
        if getattr(self.state, "silent_shutdown", False):
            return ctx

        summary = ""
        if not self.state.nuclear_exit:
            # 统一入口：保存上下文 + 生成摘要（token 用量与正文同一次写入）
            messages = self._conv.to_serializable()
            summary = self.session.save_and_summarize(messages, meta_updates=self._token_meta())

        # 触发 shutdown 回调（终端用于渲染退出面板）
        if self._shutdown_callback and not getattr(self.state, "silent_shutdown", False):
            info = self.session.list_sessions().get(self.session.session_id, {})
            msg_count = info.get("message_count", 0)
            created = info.get("created", "?")
            duration = ""
            try:
                delta = datetime.now() - datetime.strptime(created, "%Y-%m-%d %H:%M:%S")
                h, r = divmod(int(delta.total_seconds()), 3600)
                m, s = divmod(r, 60)
                duration = f"{h}:{m:02d}:{s:02d}"
            except Exception:
                pass

            self._shutdown_callback(
                summary=summary or session.EMPTY_SESSION_LABEL,  # 空会话不留空"总结:"行
                file=f"{self.session.session_id}.jsonl",
                model=self.model,
                msg_count=msg_count,
                created=created,
                duration=duration,
                token_usage=self._token_tracker.total,
            )

        if self.enable_log:
            get_logger().info("[Agent] Shutting down...")
        return ctx

    # ============ 中断机制 ============

    def cancel(self, force: bool = False) -> bool:
        """请求中断当前处理 —— 覆盖**任意**在跑的轮（含唤醒轮）。返回是否命中。

        两道闸：
          ① 协作式：置 ``_interrupted``，在下一循环检查点生效（LLM 请求会先
             跑完再停）；
          ② force=True：同时 ``cancel()`` 在跑轮所在 Task。唤醒轮由空闲泵
             **内联** await 起（见 ``portal._wake_pump``），前端手里根本没有它的
             task 引用 —— 不在这里打，用户点"停止"就打不中它（回归现场的直接
             成因：用户发"停止"，泵轮继续跑到产出下一条 assistant 消息）。

        自我保护：若调用方就是那一轮的 Task（CLI 在同 Task 内 await process，
        Ctrl-C 信号处理器回调），跳过 ② 退化为协作式——不能自己 cancel 自己。

        **② 命中时不置 ① 标记**：``CancelledError`` 已从 Task 里抛出，协作标记
        就是多余的了；留着它反而有毒——被取消的轮在 ``finally`` 退出时标记还在，
        下一轮（可能是一次无关的空闲泵唤醒）在第一个检查点就自杀，产出空回复。
        回归现场：用户"停止"后，泵的下一轮直接空转。

        跨线程安全（GIL 保护原子赋值）。
        """
        hit = bool(self._active_turns)
        task: asyncio.Task[Any] | None = None
        if force:
            task = self.current_turn_task()
            if task is not None and (task.done() or task is asyncio.current_task()):
                task = None
        if task is not None:
            task.cancel()  # ② 硬打断，标记不必再置（见 docstring）
        else:
            self._interrupted = True  # ① 协作式：无 Task 可打（CLI 同 Task / 空闲态）
        return hit

    def _check_interrupted(self) -> None:
        """检查中断标记（纯实例方案）

        信号处理器通过 agent.cancel() 设置 self._interrupted，
        也可直接调用 cancel() 中断正在进行的处理。
        """
        if self._interrupted:
            self._interrupted = False
            self._processing = False
            raise asyncio.CancelledError("用户中断")

    # ============ LLM 调用（含 IO 展示） ============

    def _server_tool_decls(self) -> list[dict[str, Any]]:
        """当前激活 LLM 的服务端工具声明（provider 级开关 server_tools）。

        config LLM_PROVIDERS.<provider>.server_tools = ["deepseek_web_search", ...]
        → [{"type": "deepseek_web_search"}, ...]。未配置 / provider 不明 →
        空列表（请求字节级不变）。实测：硅基流动等 provider 对未知 tools
        type 直接 400，故注入必须按 provider 硬隔离，绝不全局透传。
        """
        from fp_core import config as _cfg

        provider = _cfg.get_active_provider_name()
        if not provider:
            return []
        entry = _cfg.get_llm_providers().get(provider) or {}
        raw = entry.get("server_tools")
        if not isinstance(raw, list):
            return []
        decls: list[dict[str, Any]] = []
        for t in cast("list[Any]", raw):
            if isinstance(t, dict):
                decls.append(cast("dict[str, Any]", t))
            else:
                decls.append({"type": str(t)})
        return decls

    @staticmethod
    def _format_server_tool_result(sc: dict[str, Any]) -> tuple[str, str]:
        """把一条服务端工具调用（server_tool_calls 元素）格式化为 tool message。

        Returns:
            (tool_call_id, 文本)：id 取内嵌 calls 的 id（缺省按 index 合成，
            保证 tool message 与 assistant 的服务端调用可对账）；文本为
            查询词 + sources（标题/URL/摘要），供模型多轮回读与审计。
        """
        calls = cast("list[dict[str, Any]]", sc.get("calls") or [])
        parts: list[str] = []
        used_id = ""
        for i, c in enumerate(calls):
            cid = str(c.get("id") or f"srvtoolu_s_{sc.get('index', 0)}_{i}")
            used_id = used_id or cid
            action = cast("dict[str, Any]", c.get("action") or {})
            queries = cast("list[str]", action.get("queries") or [])
            if queries:
                parts.append(f"[服务端搜索] 查询: {'; '.join(queries)}")
            else:
                parts.append("[服务端搜索]")
            for s in cast("list[dict[str, Any]]", c.get("sources") or []):
                title = str(s.get("title") or s.get("url") or "").strip()
                url = str(s.get("url") or "")
                snippet = str(s.get("snippet") or "").strip().replace("\n", " ")
                line = f"- {title} — {url}" if title or url else "- (无来源)"
                if snippet:
                    line += f"\n  {snippet[:300]}"
                parts.append(line)
        if not parts:
            parts.append("[服务端工具]（无内嵌结果）")
        return used_id, "\n".join(parts)

    async def _invoke_llm(
        self, context: list[dict[str, Any]], silent: bool = False
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """发起流式聊天请求（逐 token 展示）

        实际 LLM 调用委托给 LLMService.chat_stream()。
        可流式（默认）→ 不显示 spinner，token 随到随显；
        chat() 被覆写时（如测试 mock）→ 显示 spinner，降级为非流式。

        Returns:
            (assistant_msg, usage)
            assistant_msg: {"role", "content", "tool_calls"?}
            usage: {"prompt_tokens", "completion_tokens", "total_tokens"} | None
        """
        io = self.io

        # ── 判断是否为真正的流式（而非测试 mock 降级） ──
        _chat = self._llm.chat
        _can_stream = isinstance(_chat, types.MethodType) and _chat.__func__ is LLMService.chat

        if not silent:
            await io.thinking_start(streaming=_can_stream)

        _llm_exc: BaseException | None = None
        usage: dict[str, Any] | None = None
        assistant_msg: dict[str, Any] | None = None
        # 服务端工具声明按 provider 注入（config LLM_PROVIDERS.<p>.server_tools）；
        # 未声明的 provider 保持原样——请求字节级不变。
        _srv_decls = self._server_tool_decls()
        # 实测：混装（function 工具 + 服务端工具）时端点不报错，但模型几乎
        # 从不选服务端工具（会退化成 bash/curl 反复抓页面）。故提供一条
        # 纯服务端通道：仅声明服务端工具时模型必然使用它。默认关闭。
        if _srv_decls and os.environ.get("FP_SERVER_ONLY") == "1":
            _tools = _srv_decls
        else:
            _tools = self._tool_exec.get_definitions() + _srv_decls

        try:
            async for event in self._llm.chat_stream(
                context,
                tools=cast("list[dict[str, Any]] | None", _tools),  # type: ignore[reportUnknownMemberType]
            ):
                if event.type == "content":
                    if not silent:
                        io.stream_write(event.text)
                elif event.type == "reasoning":
                    if not silent:
                        io.stream_think(event.text)
                elif event.type == "usage":
                    usage = event.data
                elif event.type == "done":
                    assistant_msg = event.data
        except asyncio.CancelledError:
            self._cancelled_by_user = True
            msg = {"role": "assistant", "content": "", "_interrupted": True}
            return msg, None
        except Exception as e:
            _llm_exc = e
            raise
        finally:
            if not silent:
                try:
                    await io.thinking_stop()
                except Exception:
                    if _llm_exc is None:
                        raise
                # 无论异常与否都结束流
                with contextlib.suppress(Exception):
                    io.stream_end()
                    # 把已排队的 token/stream_end 真正发完再交棒：紧随其后的
                    # ON_AFTER_LLM_CALL → EventBridge(llm_end) 是同步落地的，
                    # 不等就会越过它们先到前端（真机帧序曾是 llm_end → done
                    # → chunk → stream_end；前端只能把迟到正文并进"当前轮"，
                    # 跨轮时同一条回复显示两次）。
                    await io.drain()

        if assistant_msg is None:
            # 流结束但没拿到 done 事件（异常分支）
            msg = {"role": "assistant", "content": "", "_interrupted": True}
            return msg, usage

        # 诊断字段（finish_reason / 帧计数 / 工具声明面）：从 done 的 msg 里取出，
        # 不进 rebuilt msg → 不落盘、不回传端点，只喂 ON_AFTER_LLM_CALL 观察面。
        _diag: dict[str, Any] = dict(assistant_msg.get("_diag") or {})
        msg = {"role": "assistant", "content": assistant_msg.get("content", "")}
        if assistant_msg.get("reasoning_content"):
            msg["reasoning_content"] = assistant_msg["reasoning_content"]
        if assistant_msg.get("tool_calls"):
            msg["tool_calls"] = assistant_msg["tool_calls"]
        # 服务端工具（DeepSeek deepseek_web_search 等）：结果内嵌在本次响应里，
        # 必须透传到主循环，否则 server_tool_call/server_tool_result 永不发射
        # （之前这里是静默丢弃 → 前端永远看不到来源，且模型搜完就空回复）。
        if assistant_msg.get("server_tool_calls"):
            msg["server_tool_calls"] = assistant_msg["server_tool_calls"]
        if assistant_msg.get("annotations"):
            msg["annotations"] = assistant_msg["annotations"]
        msg["_interrupted"] = False

        # 请求侧工具声明面（判断「这轮到底声明了服务端工具没有」的直接证据）
        _diag["tools_decl"] = {
            "functions": max(0, len(_tools or []) - len(_srv_decls or [])),
            "server": len(_srv_decls or []),
            "server_only": bool(_srv_decls) and _tools is _srv_decls,
        }
        self._last_llm_diag = _diag

        return msg, usage

    # ============ 工具展示 ============

    async def _execute_tool(self, tc: dict[str, Any], silent: bool = False) -> str:
        """执行工具（异常逃逸到 _execute_one_tool，由 ON_TOOL_ERROR 生命周期处理）"""
        name = tc["function"]["name"]
        args = json.loads(tc["function"]["arguments"])

        io = self.io
        if not silent:
            io.tool_call(name, args)

        result = await cast("Callable[[dict[str, Any]], Awaitable[str]]", self._tool_exec.execute)(tc)  # type: ignore[reportUnknownMemberType]

        if not silent:
            io.tool_result(result)

        return result

    async def _result_gate(
        self,
        tool_name: str,
        tool_call_id: str,
        result: str,
        latency_ms: float = 0.0,
        is_error: bool = False,
    ) -> str:
        """RESULT 门（#35 ON_TOOL_RESULT + #39 ON_RESULT_MUTATED）

        四条路径（插件拒绝 / 错误抑制 / 执行异常 / 执行成功）统一走本门 —
        修复缺陷①（抑制路径原绕门）、缺陷②（异常路径原绕门，只能靠 io.error
        兜底展示，把工具级失败当成会话级错误，前端 on('error') 会终结整轮）。

        Args:
            latency_ms: 该工具实际执行耗时；插件拒绝路径无执行，保持 0.0。
            is_error: 本次结果是否代表失败（异常 / 被守卫拦截）。
                随 ON_TOOL_RESULT 透传给前端，让**工具行自己**渲染失败态；
                禁止为此另发 io.error —— 一个事实只走一个通道。
        """
        ctx = await self.lifecycle.emit(
            LifecycleHook.ON_TOOL_RESULT,
            tool_name=tool_name,
            result=result[:5000],
            tool_call_id=tool_call_id,
            latency_ms=latency_ms,
            is_error=is_error,
        )
        blocked = bool(ctx.data.get("blocked"))
        if blocked:
            # 不在此另发 warning：工具行已渲染 block_reason（一个事实一个通道）。
            # 插件干预的审计价值由 ON_RESULT_MUTATED / ON_TOOL_SUPPRESSED 事件留存。
            result = ctx.data.get("block_reason", "结果被插件过滤")
        modified_result = ctx.data.get("modified_result")
        has_modified = modified_result is not None
        if has_modified:
            result = modified_result
        # ── #39 blocked/modified_result 消费后（post） ──
        if blocked or has_modified:
            await self.lifecycle.emit(
                LifecycleHook.ON_RESULT_MUTATED,
                tool_name=tool_name,
                blocked=blocked,
                has_modified=has_modified,
                tool_call_id=tool_call_id,
            )
        return result

    async def _append_tool_message(self, tool_call_id: str, content: str) -> None:
        """tool 消息入库 + #42 ON_CTX_APPEND（op=tool — journal 的 ctx-after 行）"""
        msg = self._conv.add_tool_message(tool_call_id, content)
        await self.lifecycle.emit(
            LifecycleHook.ON_CTX_APPEND,
            op="tool",
            message=msg,
            msg_count=len(self._conv.messages),
            messages=self._conv.messages,
        )

    async def _execute_one_tool(self, tc: dict[str, Any], silent: bool = False) -> tuple[str, str]:
        """并行工具执行单元 — 封装单个工具的完整生命周期

        包含：
          1. ON_TOOL_CALL（插件可拒绝/修改参数）→ 拒绝走 #33 ON_TOOL_REJECTED + RESULT 门
          2. 执行工具（#34 ON_TOOL_EXEC — 参数定稿后）
          3. RESULT 门（`_result_gate`）— 拒绝/抑制/成功三路统一
          4. ON_TOOL_ERROR（异常时）→ #37 抑制 / #38 传播

        Returns:
            (tool_call_id, result_string)

        Raises:
            asyncio.CancelledError / KeyboardInterrupt: 用户中断
            Exception: 未被插件抑制的工具执行异常
        """
        tool_name = tc["function"]["name"]

        # ── ON_TOOL_CALL ──
        ctx = await self.lifecycle.emit(
            LifecycleHook.ON_TOOL_CALL,
            tool_name=tool_name,
            tool_args=tc["function"]["arguments"][:5000],
            tool_call_id=tc["id"],
        )

        # 插件拒绝
        if ctx.data.get("cancelled"):
            reason = ctx.data.get("cancel_reason", "工具被插件拒绝")
            # 拒绝理由**只**走 tool 通道：_result_gate → ON_TOOL_RESULT → EventBridge
            # 发 tool_result(tool_call_id) → 前端按 id 更新工具行，用户已能看到原因。
            # 此处禁止再发 io.info —— 前端把 info 渲染成 addAssistantMessage（助手气泡），
            # 会多出一张空正文的假助手卡（2026-12 修复）。
            # ── #33 拒绝生效（post）→ 仍过 RESULT 门（保持行为一致） ──
            await self.lifecycle.emit(
                LifecycleHook.ON_TOOL_REJECTED,
                tool_name=tool_name,
                tool_call_id=tc["id"],
                reason=reason,
            )
            result = await self._result_gate(tool_name, tc["id"], f"被插件拒绝: {reason}", is_error=True)
            return (tc["id"], result)

        # 插件修改参数
        modified_args = ctx.data.get("modified_tool_args")
        if modified_args is not None:
            tc["function"]["arguments"] = modified_args

        # ── #34 参数定稿后、真正执行前（pre） ──
        await self.lifecycle.emit(
            LifecycleHook.ON_TOOL_EXEC,
            tool_name=tool_name,
            tool_args=tc["function"]["arguments"][:5000],
            tool_call_id=tc["id"],
        )

        # 执行工具（计时：F3 — latency_ms 随 RESULT/ERROR 门出口）
        _tool_t0 = time.perf_counter()
        try:
            result = await self._execute_tool(tc, silent=silent)
        except (KeyboardInterrupt, asyncio.CancelledError):
            raise  # 中断→外部 gather 统一处理
        except Exception as e:
            _tool_latency_ms = (time.perf_counter() - _tool_t0) * 1000.0
            # 工具异常 → 通知插件，看是否可抑制
            # 此处**禁止** io.error：工具级失败不是会话级错误（前端 on('error')
            # 会 setProcessing(false) + 终结整轮），且下方异常路径统一过 RESULT 门
            # 由工具行承载（2026-12 修复：同一异常曾被展示三次、终结整轮两次）。
            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_TOOL_ERROR,
                tool_name=tool_name,
                error=str(e),
                tool_call_id=tc["id"],
                latency_ms=_tool_latency_ms,
            )
            if ctx.data.get("suppressed"):
                reason = ctx.data.get("suppress_reason", "插件已抑制错误")
                # 不另发 warning：抑制后的 result 已过 RESULT 门，工具行自带原因文案。
                # ── #37 抑制生效（post）— 修复缺陷①：抑制结果同样过 RESULT 门 ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_TOOL_SUPPRESSED,
                    tool_name=tool_name,
                    error=str(e),
                    suppress_reason=reason,
                    tool_call_id=tc["id"],
                    latency_ms=_tool_latency_ms,
                )
                result = await self._result_gate(
                    tool_name, tc["id"], f"错误已被抑制：{reason}", latency_ms=_tool_latency_ms
                )
                return (tc["id"], result)
            # ── #38 未抑制 → 异常传播（post，由 gather return_exceptions 收集） ──
            await self.lifecycle.emit(
                LifecycleHook.ON_TOOL_ERROR_PROPAGATED,
                tool_name=tool_name,
                error=str(e),
                tool_call_id=tc["id"],
                latency_ms=_tool_latency_ms,
            )
            raise

        # ── #35/#39 RESULT 门（成功路径） ──
        result = await self._result_gate(
            tool_name, tc["id"], result, latency_ms=(time.perf_counter() - _tool_t0) * 1000.0
        )
        return (tc["id"], result)

    # ============ 命令处理 ============

    @property
    def commands(self):
        cmds = get_all_commands()
        return {f"/{name}": desc for name, desc in cmds.items()}

    async def handle_command(self, cmd_line: str) -> tuple[bool, str]:
        """处理斜杠命令

        返回三态（契约见 fp_core.commands.execute）：
          (True,  out)  命令成功，out 为回显
          (False, out)  未知命令名 / 命令执行失败，out 为给用户的报错
          (False, "")   非命令输入（不以 "/" 开头）
        """
        if not cmd_line.strip().startswith("/"):
            return (False, "")

        parts = cmd_line.strip().split(maxsplit=1)
        cmd = parts[0].lstrip("/").lower()
        arg = parts[1] if len(parts) > 1 else ""

        return await execute_command(self.state, cmd, arg)

    # ============ 主处理流程（全异步） ============

    async def process(self, user_input: str, io: IOChannel | None = None) -> Response:
        """
        处理用户输入（全异步）

        io: 可选 IO 通道覆盖。WebUI 模式传入 WebSocketIO
           io=None → 使用 self._default_io（默认静默 IO）

        context var 生命周期：
          _current_io.set(io or self._default_io) 在此方法入口调用 → 绑定到当前 asyncio.Task
          _current_io.reset(token) 在 finally 块中恢复 → 保证不泄漏

          注意：_current_io 只对当前 Task 可见。
          如果在 _process_inner 内部创建子 Task，需手动传播 context，
          见 _current_io 定义处的说明。
        """
        # 命令轮（/xxx 输入）不计入非命令轮计数——命令自己就是靠 _run_active
        # 挡住空闲泵的，门卫要判的是"有没有别的轮"（见 is_chat_round_active）
        is_command_round = user_input.strip().startswith("/")
        try:
            tid, _turn_tok = self._enter_turn("command" if is_command_round else "user")
        except TurnBusyError as e:
            # 命令轮不抛异常：它是用户主动敲的一行，抛出去会变成 CLI traceback /
            # WS 连接错误。回一句拒绝提示即可 —— 运行中斜杠命令本就该被禁
            # （数据面入口 portal.run.submit 对命令返回 "rejected_command"）。
            if is_command_round:
                return Response(content=f"⚠️ 正在处理请求，命令需在当前轮结束后执行（{e}）")
            raise
        try:
            await self.ensure_initialized()

            if not user_input.strip():
                await self.lifecycle.emit(
                    LifecycleHook.ON_EMPTY,
                    content=user_input,
                    messages=self._conv.messages,
                )
                return Response(content="")

            # 使用 contextvars 设置 IO 通道（不修改实例变量，防并发竞态）
            # io=None → fallback 到 self._default_io，保证 get_current_io() 始终返回有效值
            token = _current_io.set(io or self._default_io)
            _current_io_ref = _current_io  # 锁住旧引用：防止热重载后 _current_io 指向新 contextvar
            _state_ref = current_state  # 锁旧引用：同上，防热重载后指向新 contextvar
            _state_token = _state_ref.set(self.state)
            try:
                return await self._process_inner(user_input)
            finally:
                _current_io_ref.reset(token)
                _state_ref.reset(_state_token)
                # #49/#50 contextvar 已复位（正常返回与异常路径均走此 finally）
                await self.lifecycle.emit(LifecycleHook.ON_CONTEXT_RESTORE, entry="process")
        finally:
            self._exit_turn(tid, _turn_tok)

    async def continue_conversation(self, io: IOChannel | None = None) -> Response:
        """续接模式入口：会话尾部已含未应答的 assistant(tool_calls)/tool 消息时，
        不追加用户消息、不走消息过滤，直接进入 LLM 循环继续对话。

        仅供 reload handoff 使用（契约见 fp_core/core/handoff.py）：
        各入口在启动时消费 handoff 后调用本方法，渲染返回的 Response，
        然后将 state._pending_continue 置回 None。
        """
        tid, _turn_tok = self._enter_turn("continue")
        try:
            await self.ensure_initialized()

            token = _current_io.set(io or self._default_io)
            _current_io_ref = _current_io  # 锁住旧引用：防止热重载后 _current_io 指向新 contextvar
            _state_ref = current_state  # 锁旧引用：同上，防热重载后指向新 contextvar
            _state_token = _state_ref.set(self.state)
            try:
                return await self._process_inner("", continuation=True)
            finally:
                _current_io_ref.reset(token)
                _state_ref.reset(_state_token)
                # #49/#50 同 process：contextvar 复位后观察（异常路径同样触发）
                await self.lifecycle.emit(LifecycleHook.ON_CONTEXT_RESTORE, entry="continue")
        finally:
            self._exit_turn(tid, _turn_tok)

    async def process_wakeup(self, io: IOChannel | None = None) -> Response:
        """唤醒轮入口：不追加用户输入，直接进循环消费环顶注入（如邻居铃声）。

        形状同 ``continue_conversation``（``continuation=True``：跳过命令检查/
        消息过滤/用户消息追加），但语义独立——供空闲泵在实例空闲且有 ``wake``
        注入时调用（见 ``portal.run.wake``）。环顶 drain 会把唤醒消息以 user 角色
        落入对话，模型据此自行决定如何响应。
        """
        try:
            tid, _turn_tok = self._enter_turn("wakeup")
        except TurnBusyError:
            # 泵先判 is_run_active 才调本方法，这里兜住「判完 → 起轮」之间的
            # 竞态窗口：唤醒轮必须无条件让位人类轮，绝不并发。
            return Response(content="")
        try:
            await self.ensure_initialized()

            token = _current_io.set(io or self._default_io)
            _current_io_ref = _current_io  # 锁住旧引用：防止热重载后 _current_io 指向新 contextvar
            _state_ref = current_state  # 锁旧引用：同上，防热重载后指向新 contextvar
            _state_token = _state_ref.set(self.state)
            try:
                return await self._process_inner("", continuation=True)
            finally:
                _current_io_ref.reset(token)
                _state_ref.reset(_state_token)
                await self.lifecycle.emit(LifecycleHook.ON_CONTEXT_RESTORE, entry="wakeup")
        finally:
            self._exit_turn(tid, _turn_tok)

    async def _process_inner(self, user_input: str, continuation: bool = False) -> Response:
        """处理用户输入的核心逻辑

        continuation=True（reload 续接专用）：跳过命令检查/消息过滤/用户消息追加，
        直接进入 LLM 调用循环——让模型看到自己的 tool 返回后继续对话。
        """

        self._cancelled_by_user = False

        # ── 轮首自愈：上下文序列断裂（assistant.tool_calls 缺应答）──
        # 谁都能留下这种断裂：进程被 IDE 重启/崩溃杀掉、reload 竞态、/back 落在
        # 工具轮中间。它是**粘性**的——端点每次 400，会话就此无法使用，只能人工
        # /back（回归现场 s_261222_112946732879：Zed 12:02 重启，把在飞的唤醒轮
        # 连工具结果一起带走，之后每条消息都 400）。请求面已有兜底（_repair_ordering），
        # 这里把断裂在事实源里就地补好，让会话自己爬起来。
        _healed = self._conv.heal_dangling_tool_calls()
        if _healed:
            self.io.warning(
                f"⚠️ 会话序列断裂已自愈：{len(_healed)} 个工具调用没有结果"
                f"（{', '.join(_healed[:3])}{'…' if len(_healed) > 3 else ''}），"
                "已补「结果丢失」合成应答"
            )

        if not continuation:
            # ── #4 输入到达（journal 的 input 行之一） ──
            await self.lifecycle.emit(
                LifecycleHook.ON_INPUT,
                content=user_input,
                messages=self._conv.messages,
            )

            # ── 检查命令 ──
            if user_input.strip().startswith("/"):
                # ── #5 命令开始执行（pre，可阻断/改写） ──
                parts = user_input.strip().split(maxsplit=1)
                cmd_name = parts[0]
                cmd_arg = parts[1] if len(parts) > 1 else ""
                bc_ctx = await self.lifecycle.emit(
                    LifecycleHook.ON_BEFORE_COMMAND,
                    name=cmd_name,
                    arg=cmd_arg,
                    messages=self._conv.messages,
                )
                if bc_ctx.data.get("blocked"):
                    block_reason = bc_ctx.data.get("block_reason", "命令被插件阻断")
                    # ── #6b 命令被阻断（post — 守卫分支的出口，与 ON_MESSAGE_BLOCKED 对称） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_COMMAND_BLOCKED,
                        name=cmd_name,
                        arg=cmd_arg,
                        block_reason=block_reason,
                        messages=self._conv.messages,
                    )
                    return Response(
                        content=block_reason,
                        metadata={"from_command": True},
                    )

                t0 = time.monotonic()
                handled, output = await self.handle_command(user_input)
                latency_ms = (time.monotonic() - t0) * 1000.0

                # ── #6 命令输出返回（post，journal 必需：纯读命令唯一观察点） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_COMMAND,
                    name=cmd_name,
                    arg=cmd_arg,
                    output=output,
                    handled=handled,
                    latency_ms=latency_ms,
                    messages=self._conv.messages,
                )

                if handled:
                    # 命令输出走单一通路：Response.content
                    # 不再额外 emit ON_BEFORE_RESPONSE（前端从 done.final_content 消费）
                    return Response(content=output, metadata={"from_command": True})

                if output:
                    # ── 命令未成功但**有话要说**：未知命令名 / 命令执行失败 ──
                    # 报错直接回给用户，绝不把 "/xxx ..." 当普通消息喂给 LLM
                    # （否则模型收到半截斜杠指令，既跑不到命令也答非所问）
                    return Response(
                        content=output,
                        metadata={"from_command": True, "command_error": True},
                    )

                # ── #7 命令显式让渡（execute 返回 (False, "")）才降级为消息 ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_FALLTHROUGH,
                    content=user_input,
                    messages=self._conv.messages,
                )
            else:
                # ── #8 非命令进入消息处理 ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_MSG_ENTER,
                    content=user_input,
                    messages=self._conv.messages,
                )

            # ── 生命周期：MESSAGE_FILTER（插件可修改/拒绝） ──
            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_MESSAGE_FILTER,
                content=user_input,
                messages=self._conv.messages,
            )
            if ctx.data.get("blocked"):
                # ── #9 消息被插件拦截（source=filter） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_MESSAGE_BLOCKED,
                    content=user_input,
                    block_reason=ctx.data.get("block_reason", "消息被插件过滤"),
                    source="filter",
                    messages=self._conv.messages,
                )
                # 同上：#9 拦截同理——原因不是模型产出，不得占用 assistant 正文
                # （否则插件文案落进 transcript，冒充模型说话）。走 warning → 系统消息通道。
                self.io.warning(f"⏹️ 消息被插件拦截: {ctx.data.get('block_reason', '消息被插件过滤')}")
                return Response(content="")
            filtered_input = ctx.data.get("filtered_content", user_input)

            # ── 生命周期：消息已接收（提交前最终裁定，插件可修改/拦截） ──
            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_MESSAGE_RECEIVED,
                content=filtered_input,
                messages=self._conv.messages,
            )
            if ctx.data.get("blocked"):
                # ── #9 消息被插件拦截（source=received） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_MESSAGE_BLOCKED,
                    content=filtered_input,
                    block_reason=ctx.data.get("block_reason", "消息被插件拦截"),
                    source="received",
                    messages=self._conv.messages,
                )
                # 同 #9(filter)：原因走系统消息通道，正文留空
                self.io.warning(f"⏹️ 消息被插件拦截: {ctx.data.get('block_reason', '消息被插件拦截')}")
                return Response(content="")
            filtered_input = ctx.data.get("modified_content", filtered_input)

            # ── 添加用户消息 + post 观察（journal 的 ctx-after 行） ──
            user_msg = self._conv.add_user_message(filtered_input)
            await self.lifecycle.emit(
                LifecycleHook.ON_CTX_APPEND,
                op="user",
                message=user_msg,
                msg_count=len(self._conv.messages),
                messages=self._conv.messages,
            )
        else:
            # ── #12 handoff 续接入口（跳过 filter/append） ──
            await self.lifecycle.emit(
                LifecycleHook.ON_RESUME,
                messages=self._conv.messages,
            )

        # ── 子 agent 静默模式：抑制 spinner / LLM 流等 UI 输出 ──
        _silent = os.environ.get(SILENT_ENV) == "1"
        # 服务端工具轮的回环计数（语义见下方 server_calls 块）：
        # 数的是「本轮连续第几次服务端工具轮」，只用来防死循环。
        _srv_rounds = 0

        while True:
            # ── 中断检查（支持 signal handler 和 cancel() 两种途径） ──
            # ── #13 环顶中断即将抛出（pre — raise 前给插件观察机会） ──
            if self._interrupted:
                await self.lifecycle.emit(
                    LifecycleHook.ON_INTERRUPT,
                    reason="用户中断",
                    location="loop_top",
                )
            try:
                self._check_interrupted()
            except asyncio.CancelledError:
                # ── #13b 环顶中断实际抛出（post — 与 LLM 侧 ON_CANCEL 对称的取消事实记录） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_CANCEL,
                    reason="用户中断",
                    stage="loop_top",
                )
                raise

            # ── 后台任务完成/ask_user 回答 的惰性注入（环顶串行 drain — 无锁竞态） ──
            # 环顶惰性注入（见 docs/dev/引擎.md「环顶惰性注入与退出清算」）：完成回调只入 pending 队列，
            # 注入统一发生在环顶（无并发轮次），身份由注入协议携带（系统事件 ⁂[kind]
            # 标头 / 人类回答裸文本）。双路径分流：
            #   · 忙时自动消息（有末条 tool 可尾随）→ 并入该 tool 的 content 尾部，与 tool 同批发给
            #     LLM（缓存安全不变式见 append_tail_to_last_tool；msg_count 不变 → 不发
            #     ON_CTX_APPEND，否则 bridge 按 is_append=True 误判断裂）；
            #   · 人类消息恒走环顶 user（裸文本 + _drained 标记，人类话语恒保留）；
            #   · 末条非 tool（闲时唤醒轮 / 终答后）→ 自动消息也走环顶 user（带 ⁂ 标头，
            #     已闭合块内可由短路作噪声剪除 I2/I3，引擎.md「注入消息身份协议」）。
            for _inject_msg in _drain_background_injects():
                _content = _inject_msg["content"]
                if is_injected(_content) and self._conv.append_tail_to_last_tool(_content) is not None:
                    continue  # 已并入末条 tool：不新增消息、不发观察事件
                _inj = self._conv.add_user_message(_content)
                # 忙时标记：裸文本注入 = 忙时被排空的人类话语（submit 排队 / ask_user 回答）。
                # shortcircuit 据此不把它当块边界（它属于当前 run），且压缩时恒保留。
                # 系统事件（⁂[kind] 标头）靠标头识别，无需标记。
                if not is_injected(_content):
                    _inj["_drained"] = True
                await self.lifecycle.emit(
                    LifecycleHook.ON_CTX_APPEND,
                    op="user",
                    message=_inj,
                    msg_count=len(self._conv.messages),
                    messages=self._conv.messages,
                )

            # ── #14 修复 tool ordering（post — 静默 mutation 观察点，仅修复发生时触发） ──
            repaired = self._conv.repair_tool_ordering()
            if repaired:
                await self.lifecycle.emit(
                    LifecycleHook.ON_CTX_REPAIR,
                    repaired=repaired,
                    messages=self._conv.messages,
                )

            # ── 生命周期：BEFORE_LLM_CALL（插件可修改 messages / 取消） ──
            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_BEFORE_LLM_CALL,
                messages=self._conv.messages,
                tools=cast("list[dict[str, Any]]", self._tool_exec.get_definitions()),  # type: ignore[reportUnknownMemberType]
            )
            if ctx.data.get("cancelled"):
                # ── #15 插件取消本轮 LLM 调用，早退（post — 注意：不落盘，已知弱点保持原状） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_EARLY_EXIT,
                    reason=ctx.data.get("cancel_reason", "插件取消"),
                    stage="before_llm_call",
                )
                # 插件取消**不是模型产出**：正文必须留空，否则插件文案会被当作一条
                # assistant 消息写进 transcript（污染上下文 + 冒充模型说话）。
                # 原因改走 warning → 前端 addSystemMessage（系统消息通道）。
                self.io.warning(f"⏹️ 本轮 LLM 调用被插件取消: {ctx.data.get('cancel_reason', '插件取消')}")
                return Response(content="")

            # 插件改写：整体替换并**写回 _conv**（唯一事实源）。
            # 落盘由轮末 to_serializable() / shutdown 自动完成，不单独触发——
            # 写 _conv 与工具结果入库走同一生命周期，天然随轮保存。
            # 契约（写回后是永久的，勿当 request-only 用）：
            #   ① 改动应是「末条 append」型（尾随 hint/注解）——改写历史消息
            #      = 打掉已固化的缓存前缀，下一轮整段退化为未命中；
            #   ② replace_all 是整表替换：删减列表 = 改写磁盘历史。
            # 与 ON_CONTEXT_UPDATE(下方) 同款判据，保持一致。
            _modified_messages = ctx.data.get("modified_messages")
            if _modified_messages is not None:
                self._conv.replace_all(_modified_messages)
            # 统一从 _conv 取，不再被 modified_messages 绕过——
            # 让 _repair_ordering、_ 下划线协议标记剥离（如忙时注入的 _drained
            # 不得出网）、reasoning_content 剥离三者对该轮同样生效。
            messages_for_llm = self._conv.get_messages_for_llm(
                # 本轮请求是否携带 tools —— 决定 reasoning_content 回传策略：
                # DeepSeek v4 官方要求带 tools 时回传历史思维链；不带 tools 时
                # 回传会被忽略，直接剥离省 token
                with_tools=bool(self._tool_exec.get_definitions()),  # type: ignore[reportUnknownMemberType]
            )

            self._processing = True
            _llm_t0 = time.perf_counter()
            _usage: dict[str, Any] | None = None
            try:
                assistant_msg, _usage = await self._invoke_llm(messages_for_llm, silent=_silent)
                if _usage:
                    self._token_tracker.accumulate(_usage, model=self.model)
            except (asyncio.CancelledError, KeyboardInterrupt):
                self._processing = False
                # ── #19 调用中断直抛 process（post — 无钩子的异常传播路径） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_CANCEL,
                    reason="LLM 调用被中断/取消",
                    stage="llm_call",
                    latency_ms=(time.perf_counter() - _llm_t0) * 1000.0,
                )
                raise
            except Exception as e:
                self._processing = False
                err_ctx = await self.lifecycle.emit(LifecycleHook.ON_ERROR, error=str(e))
                if err_ctx.data.get("handled"):
                    # 插件声明已处理该错误 → 恢复主循环（环顶仍有 interrupt 检查兜底）
                    self.io.warning(f"♻️ 错误已被插件处理，恢复主循环: {err_ctx.data.get('handled_reason') or e}")
                    continue
                self.io.error(f"API/LLM 错误: {err_ctx.data.get('modified_error') or e}")
                err_str = str(e)
                if "'tool'" in err_str and "preceding" in err_str:
                    self.io.warning("  🔧 检测到 tool 顺序错误，二次修复...")
                    self._conv.repair_tool_ordering()
                    # ── #20 修复后二次调用（pre — 不重过 ON_BEFORE_LLM_CALL 门） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_LLM_RETRY,
                        error=err_str,
                        stage="repair_then_retry",
                    )
                    _retry_t0 = time.perf_counter()
                    try:
                        self._processing = True
                        assistant_msg, _usage2 = await self._invoke_llm(self._conv.messages, silent=_silent)
                        if _usage2:
                            self._token_tracker.accumulate(_usage2, model=self.model)
                        _usage = _usage2  # 重试成功后与主路径对齐，供 AFTER 门 usage 字段消费
                    except (asyncio.CancelledError, KeyboardInterrupt):
                        self._processing = False
                        await self.lifecycle.emit(
                            LifecycleHook.ON_CANCEL,
                            reason="LLM 重试被中断/取消",
                            stage="llm_retry",
                            latency_ms=(time.perf_counter() - _retry_t0) * 1000.0,
                        )
                        raise
                    except Exception as e2:
                        self._processing = False
                        self.io.error(f"  ❌ 修复后仍失败: {e2}")
                        # ── #22 重试仍失败 → break（post） ──
                        await self.lifecycle.emit(
                            LifecycleHook.ON_LLM_FATAL,
                            error=str(e2),
                            stage="retry_failed",
                        )
                        break
                    # ── #21 重试成功 fall-through 至 AFTER 门（post） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_LLM_RETRY_OK,
                        error=err_str,
                        latency_ms=(time.perf_counter() - _retry_t0) * 1000.0,
                    )
                else:
                    # ── #23 非 tool 错误 break（post — 本轮无新响应） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_LLM_FATAL,
                        error=err_str,
                        stage="unrecoverable",
                    )
                    break
            _llm_latency_ms = (time.perf_counter() - _llm_t0) * 1000.0
            self._processing = False

            # ── 生命周期：AFTER_LLM_CALL（插件可修改回复 / 拦截工具执行） ──
            # ── #17 post(LLM)/pre(append)：usage/model/latency 字段补强（F1） ──
            tc_names = [tc["function"]["name"] for tc in assistant_msg.get("tool_calls", [])]
            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_AFTER_LLM_CALL,
                response=assistant_msg,
                has_tool_calls=bool(tc_names),
                tool_names=tc_names,
                content=assistant_msg.get("content", ""),
                usage=_usage,
                model=self.model,
                latency_ms=_llm_latency_ms,
                # 流终态 + 请求侧工具声明面（journal 等观察面消费；不参与决策）
                stream_diag=getattr(self, "_last_llm_diag", None) or {},
            )
            if ctx.data.get("modified_response"):
                assistant_msg = ctx.data["modified_response"]
            _tool_blocked = bool(ctx.data.get("block_tool_execution"))
            if _tool_blocked:
                # ── #25 block_tool_execution 守卫生效（post） ──
                _blocked_names = [tc["function"]["name"] for tc in assistant_msg.get("tool_calls", [])]
                assistant_msg.pop("tool_calls", None)
                await self.lifecycle.emit(
                    LifecycleHook.ON_TOOL_BLOCKED,
                    tool_names=_blocked_names,
                )

            # 流式中断处理
            _stripped = False
            interrupted = assistant_msg.pop("_interrupted", False)
            if interrupted and "tool_calls" in assistant_msg:
                tc_names = [tc["function"]["name"] for tc in assistant_msg["tool_calls"]]
                content = assistant_msg.get("content", "")
                note = f"\n\n[用户中断 — 计划调用的工具: {', '.join(tc_names)}，请求已被用户打断]"
                assistant_msg["content"] = (content + note) if content else note.strip()
                del assistant_msg["tool_calls"]
                _stripped = True
            if _stripped:
                # ── #24 interrupted 剥离 tool_calls + 注记后（post） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_STREAM_STRIP,
                    tool_names=tc_names,
                )
            if not _tool_blocked and not _stripped:
                # ── #26 守卫通过（含 modified_response 后） → 正常入库（post） ──
                # 与 #24/#25 互斥：三者是"响应后处理 → assistant入库"同一转移的替代结果
                await self.lifecycle.emit(
                    LifecycleHook.ON_LLM_PASS,
                    response=assistant_msg,
                )

            assistant_msg = self._conv.add_assistant_message(assistant_msg)
            # 正文已进 transcript → 通道可作废自己的「在途累计」。时机很关键：
            # 早于这一步（比如 stream_end 里）会留下一个窗口，期间正文既不在
            # transcript 也不在累计里，重连快照就整段丢失。
            self.io.round_committed()

            # ── #27 assistant 消息入库后（post — journal 关键缺口，原为零钩子） ──
            await self.lifecycle.emit(
                LifecycleHook.ON_CTX_APPEND,
                op="assistant",
                message=assistant_msg,
                msg_count=len(self._conv.messages),
                messages=self._conv.messages,
            )

            if interrupted:
                self.io.info("⏹️ 已中断（保留了已生成的内容）")
                # ── #28 流式中断 break（post — 本轮已入库 assistant） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_STREAM_INTERRUPT,
                    content=assistant_msg.get("content", ""),
                )
                break

            # ── 处理工具调用 ──
            tool_calls = assistant_msg.get("tool_calls", [])
            tool_interrupted = False

            # ── 服务端工具调用（DeepSeek 服务端搜索等）：服务端已执行，
            #    跳过本地执行器与 ON_TOOL_* 生命周期，直接消费响应内嵌的
            #    sources 合成 tool message（保持对话序列合法）。纯服务端轮
            #    无客户端 tool_calls → 自然落入下方终答 break；若同轮还有
            #    客户端工具调用，其处理块继续照常执行。──
            server_calls = cast("list[dict[str, Any]]", assistant_msg.get("server_tool_calls") or [])
            if server_calls:
                for sc in server_calls:
                    # 展示事件：先查询（server_tool_call）后来源（server_tool_result），
                    # 与本地工具 tool_call→tool_result 的可见顺序对齐；服务端工具
                    # 不走 ON_TOOL_* 生命周期（避免插件误拦截服务端调用）。
                    _queries: list[str] = []
                    _sources: list[dict[str, Any]] = []
                    for c in cast("list[dict[str, Any]]", sc.get("calls") or []):
                        _action = cast("dict[str, Any]", c.get("action") or {})
                        _queries.extend(cast("list[str]", _action.get("queries") or []))
                        _sources.extend(cast("list[dict[str, Any]]", c.get("sources") or []))
                    if _queries:
                        self.io.server_tool_call(_queries)
                    if _sources:
                        self.io.server_tool_result(_sources)
                # 服务端工具**不是**工具调用：结果已内嵌在本次响应中。
                # 绝不合成 role=tool 消息 —— 它没有对应的 tool_calls，
                # 下一轮会被端点判为孤儿消息（400），且污染对话序列。
                #
                # ── 回环判据的语义 = 「本轮是不是终答」，由端点声明，不由正文猜 ──
                # 服务端工具与本地工具的回环理由不同：本地工具存在「信息缺口」
                # （结果不在模型手里，必须回送）；服务端工具的 sources 已内嵌在
                # 它自己这一轮的响应里，信息不缺 —— 回环只为了让它把答案写出来。
                # 所以判据不看正文有没有（模型常先写「我搜一下」再搜，正文非空
                # 但并没说完整），只看端点给的 finish_reason：
                #   "tool_calls" → 模型自述本轮是工具轮、没说完 → 回环作答
                #   "stop"       → 本轮已交付（含「边搜边答完」同帧的情形）
                #                  → 落到下方终答 break
                # finish_reason 缺失（非流式 / 未覆盖的 provider）→ 保守回环：
                # 宁可多跑一轮也不吞掉答案，由 _SRV_ROUND_LIMIT 封顶。
                _diag_now: dict[str, Any] = getattr(self, "_last_llm_diag", None) or {}
                _fin: str | None = _diag_now.get("finish_reason")
                _srv_open: bool = _fin == "tool_calls" or _fin is None
                if not tool_calls and _srv_open and _srv_rounds < _SRV_ROUND_LIMIT:
                    _srv_rounds += 1
                    # 不注入假 user 消息：序列末尾留 assistant（sources 已在它
                    # 本轮上下文里），再调一次即为「把话说完」。注入会在会话
                    # 历史里留下一条用户从未说过的消息，而且会被落盘。
                    await self.lifecycle.emit(
                        LifecycleHook.ON_ITERATION,
                        tools_executed=0,
                        msg_count=len(self._conv.messages),
                    )
                    continue
                if _srv_open and _srv_rounds >= _SRV_ROUND_LIMIT:
                    # 撞上限仍未收敛：必须留痕，否则「为什么没作答」无从判断。
                    self.io.warning(f"⚠️ 服务端工具连续 {_srv_rounds} 轮未收敛，强制收尾")

            if tool_calls:
                sel_tool_names = [tc["function"]["name"] for tc in tool_calls]
                ctx = await self.lifecycle.emit(LifecycleHook.ON_TOOL_SELECT, tools=sel_tool_names)
                if ctx.data.get("cancelled"):
                    select_reason = ctx.data.get("cancel_reason", "无原因")
                    self.io.warning(f"⏹️ 工具执行被插件拦截: {select_reason}")
                    # 修复缺陷②：全部跳过时为每个 tool_call 补写占位结果，避免悬挂
                    for tc in tool_calls:
                        await self._append_tool_message(tc["id"], f"被插件拦截（未执行）: {select_reason}")
                    # ── #31 SELECT 拦截生效（post） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_TOOL_CANCELLED,
                        tools=sel_tool_names,
                        cancel_reason=select_reason,
                        placeholder_written=True,
                        msg_count=len(self._conv.messages),
                    )
                    break
                # 如果插件修改了工具列表，按新列表过滤
                modified_tools = ctx.data.get("modified_tools")
                if modified_tools is not None:
                    skipped = [
                        tc["function"]["name"] for tc in tool_calls if tc["function"]["name"] not in modified_tools
                    ]
                    if skipped:
                        # 被过滤的工具从未 emit tool_call，没有工具行承载这条信息，
                        # 系统消息通道是唯一出口（不能走 info=助手气泡）。
                        self.io.warning(f"🔧 插件过滤了工具: {', '.join(skipped)}")
                    tool_calls = [tc for tc in tool_calls if tc["function"]["name"] in modified_tools]

                # ═══════════════════════════════════════════════════════════
                # 并行执行所有工具（asyncio.gather + return_exceptions）
                #   - 每个工具独立触发 ON_TOOL_CALL → 执行 → ON_TOOL_RESULT
                #   - 结果列表保持与 tool_calls 相同的顺序
                # ═══════════════════════════════════════════════════════════
                try:
                    raw_results: list[tuple[str, str] | BaseException] = await asyncio.gather(
                        *[self._execute_one_tool(tc, silent=_silent) for tc in tool_calls],
                        return_exceptions=True,
                    )
                except (asyncio.CancelledError, KeyboardInterrupt):
                    # gather 自身被取消（如 signal handler 中断）→ 标记全部中断
                    self._interrupted = False
                    self._cancelled_by_user = True
                    for tc in tool_calls:
                        await self._append_tool_message(tc["id"], "工具调用失败：用户中断")
                    # ── #41 gather 整体被取消，全量补记完成（post） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_TOOL_ABORT,
                        count=len(tool_calls),
                        reason="gather cancelled",
                    )
                    self.io.info("⏹️ 已中断（上下文已保留工具调用信息）")
                    break

                # ── #40 gather 全部返回、按序消费前（pre） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_TOOL_RESULTS_READY,
                    results=raw_results,
                    count=len(raw_results),
                )

                # ── 按序处理结果（保持与 LLM 返回顺序一致） ──
                for tc, result_or_exc in zip(tool_calls, raw_results, strict=True):
                    if isinstance(result_or_exc, (asyncio.CancelledError, KeyboardInterrupt)):
                        # 用户中断 — 此工具及其后的工具均未完成
                        self._interrupted = False
                        self._cancelled_by_user = True
                        await self._append_tool_message(tc["id"], "工具调用失败：用户中断")
                        tool_interrupted = True
                        break
                    elif isinstance(result_or_exc, Exception):
                        # 工具异常（未被插件抑制）→ 不中断其他工具、不终结本轮。
                        # 错误**只**走 tool 通道：工具行（tool_result 事件带
                        # is_error=True）承载给前端，CLI 走 io.tool_result 直显
                        # （webui 的 WebSocketIO.tool_result 无 tool_call_id，前端自行跳过）。
                        # 禁止 io.error —— 那是会话级错误通道，前端 on('error') 会
                        # setProcessing(false) + endStreamTurn，把本轮回复腰斩。
                        _err_tool = tc["function"]["name"]
                        err_msg = f"工具执行失败 ({_err_tool}): {result_or_exc}"
                        if not _silent:
                            self.io.tool_result(err_msg)
                        err_result = await self._result_gate(_err_tool, tc["id"], err_msg, is_error=True)
                        await self._append_tool_message(tc["id"], err_result)
                    else:
                        assert isinstance(result_or_exc, tuple), f"预期 tuple，实际 {type(result_or_exc)}"
                        tid, result = result_or_exc
                        await self._append_tool_message(tid, result)

                if tool_interrupted:
                    # 补全未处理工具的中断记录（for break 后剩余的 tool_calls）
                    break_out_idx = next(
                        (
                            i
                            for i, r in enumerate(raw_results)
                            if isinstance(r, (asyncio.CancelledError, KeyboardInterrupt))
                        ),
                        len(tool_calls),
                    )
                    for remaining in tool_calls[break_out_idx + 1 :]:
                        await self._append_tool_message(remaining["id"], "未执行（工具调用失败：用户中断）")
                    # ── #43 已记 1 + 补记剩余完成（post） ──
                    await self.lifecycle.emit(
                        LifecycleHook.ON_TOOL_PARTIAL,
                        recorded=break_out_idx + 1,
                        remaining=len(tool_calls) - break_out_idx - 1,
                    )
                    self.io.info("⏹️ 已中断（上下文已保留工具调用信息）")
                    break
                # ── #44 工具轮完成、回环顶再次调 LLM（post） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_ITERATION,
                    tools_executed=len(tool_calls),
                    msg_count=len(self._conv.messages),
                )
                continue  # 工具全部完成 → 回到 while 循环（再次调用 LLM）
            else:
                # ── #29 无 tool_calls 正常终答 break（post） ──
                await self.lifecycle.emit(
                    LifecycleHook.ON_TURN_END,
                    content=assistant_msg.get("content", ""),
                    msg_count=len(self._conv.messages),
                )
                break  # 无工具调用 → 跳出 while 循环

        # ── 生命周期：上下文已更新（插件可修改本轮消息，保存前生效） ──
        ctx = await self.lifecycle.emit(
            LifecycleHook.ON_CONTEXT_UPDATE,
            msg_count=len(self._conv),
            messages=self._conv.messages,
        )
        modified_messages = ctx.data.get("modified_messages")
        if modified_messages is not None:
            self._conv.replace_all(modified_messages)

        # 保存上下文 — #46 覆写磁盘前发出 SESSION_SAVE（journal 状态存档点：
        # 本行 messages=覆写后的最终状态，journal 上一行即被剪枝前状态）
        _to_save = self._conv.to_serializable()
        await self.lifecycle.emit(
            LifecycleHook.ON_SESSION_SAVE,
            session_id=self.session.session_id,
            path=self.session.get_session_path(),
            msg_count=len(_to_save),
            messages=_to_save,
        )
        # token 用量随本轮正文同一次写入 meta（每轮增量、幂等覆盖为累计快照）
        self.session.save_context(_to_save, meta_updates=self._token_meta())

        # 提取最终回复
        final_content = self._conv.get_last_content()

        # 清理中断标志
        self._interrupted = False
        self._processing = False

        # ── 生命周期：返回响应前（插件可修改最终回复） ──
        ctx = await self.lifecycle.emit(
            LifecycleHook.ON_BEFORE_RESPONSE,
            content=final_content,
            session_id=self.session.session_id,
        )
        final_content = ctx.data.get("modified_content", final_content)

        return Response(content=final_content)

    # ── #53 面外隐性调用的 usage 回流（summarize 等不经主循环，此前 usage 被丢弃）──
    def _record_aux_usage(self, usage: dict[str, Any] | None, model: str) -> None:
        """LLMService.on_usage 回调：把隐性 LLM 调用的 usage 并入 TokenTracker 聚合统计"""
        self._token_tracker.accumulate(usage, model=model)

    # ── #55 LLM 瞬时错误重试的可见性外抛（LLMService.on_retry 回调）──
    def _log_llm_retry(self, attempt: int, max_retries: int, exc: BaseException, delay: float) -> None:
        """重试发生时的告警（无人值守时便于事后定位抖动；子 agent 静默模式不刷屏）"""
        if os.environ.get(SILENT_ENV) == "1":
            return
        with contextlib.suppress(Exception):
            self.io.warning(f"↻ LLM 调用失败，{delay:.1f}s 后重试（第 {attempt}/{max_retries} 次）: {exc}")

    # ============ 生命周期管理 ============

    async def ensure_initialized(self) -> None:
        """确保已触发初始化钩子（线程安全，asyncio.Lock 保护）

        向 ON_INIT 传递 tool_registry，供插件注册工具。
        插件可通过 context.data.system_prompt_append 返回要附加到 system prompt 的文本
        （单个 str = 向后兼容覆盖式；list[str] = 多插件收集，见 apply_system_prompt_append）。
        """
        async with self._init_lock:
            if hasattr(self, "_initialized") and self._initialized:
                await self.lifecycle.emit(LifecycleHook.ON_INITIALIZED, first_time=False)
                return
            self._initialized = True

            ctx = await self.lifecycle.emit(
                LifecycleHook.ON_INIT,
                tool_registry=self._tool_exec.registry,
                state=self.state,
            )

            # 插件可通过 system_prompt_append 追加内容到 system prompt
            # （统一交给 helper：归一化 str/list、过滤空白段、空行拼接）
            from fp_core.prompts import apply_system_prompt_append, normalize_prompt_append

            raw_append = ctx.data.get("system_prompt_append")
            # 会话已固化 system prompt 时不重放插件段：那份原文里已经含过一遍，
            # 再 append 一次会重复注入，而且必然改写前缀（缓存全废）。
            if getattr(self, "_pinned_prompt", None) is None:
                apply_system_prompt_append(self._conv, raw_append)
            # 缓存归一化后的注入段：会话重建（rebuild_system_prompt）时重放，
            # 保证插件注入跨 /clear /new /resume 与 api 会话操作不丢失。
            _st = getattr(self, "state", None)
            if _st is not None:  # 兼容测试桩（object.__new__ 跳过 __init__）
                _st.prompt_appends = normalize_prompt_append(raw_append)
            # 固化：会话首次定型时把 system prompt 原文写进会话 meta。
            # 此后同会话（含跨进程 resume / reload 续接）只读这一份，
            # 前缀永不改写——这是「reload 不再全额重算上下文」的关键。
            _sess = getattr(self, "session", None)
            if _sess is not None:
                _sess.pin_system_prompt(self._conv.system_prompt)
            await self.lifecycle.emit(LifecycleHook.ON_INITIALIZED, first_time=True)

    async def shutdown(self) -> None:
        """关闭 Agent（清理生命周期钩子 + 释放连接池）"""
        await self.lifecycle.emit(LifecycleHook.ON_SHUTDOWN)
        await self.lifecycle.emit(LifecycleHook.ON_CLEANUP)

        # 清理所有生命周期钩子（防止热重载后旧钩子残留）
        self.lifecycle.clear()

        # 关闭 LLM client 连接池（httpx.AsyncClient）
        with contextlib.suppress(Exception):
            await self.client.close()

        # _on_shutdown 钩子已保存上下文，此处只需处理核弹模式
        if self.state.nuclear_exit:
            self.session.delete_session(self.session.session_id, force=True)
            self.io.info("💥 核弹模式：当前会话已删除，不留痕迹")

        if not getattr(self.state, "silent_shutdown", False):
            self.io.info("👋 Agent 已关闭")
