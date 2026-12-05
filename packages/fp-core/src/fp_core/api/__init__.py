"""fp_core.api — 唯一接口组（外界与核心交流的唯一通信面）

协议文档：docs/dev/唯一接口组协议.md

前端（terminal/acp/webui 及未来任何前端）只允许导入本包 + 三个纯工具模块
（fp_core.logger / fp_core.config / fp_core.platform_utils）；
违规导入由 packages/fp-core/tests/test_api_surface.py 强制检查。

    from fp_core.api import portal

    portal.ctl.bootstrap()          # 入口第一行
    await portal.ctl.open(...)      # 创建实例
    ...  portal.run.*               # 实例内的操作
          portal.ctl.sessions.*     # 控制实例：会话管理
          portal.subscribe(...)     # 出向事件流
    await portal.ctl.close(...)     # 终结
"""

from typing import TYPE_CHECKING

from fp_core.api.portal import ControlPlane, Portal, RunPlane, Subscription, ToolPlane, portal
from fp_core.api.types import (
    CommandInfo,
    ExitReason,
    InstanceNotOpenError,
    InstanceStatus,
    PortalError,
    ReloadDirective,
)
from fp_core.core.events import EVENT_TYPES, Event, EventBridge, EventBus
from fp_core.core.io import IOChannel, RestIO, WebSocketIO
from fp_core.core.lifecycle import HookContext, LifecycleHook, LifecycleManager
from fp_core.core.messages import Message, Response
from fp_core.core.session import SUMMARY_LIMIT
from fp_core.core.session_keywords import TOP_SHOW as KW_SHOW
from fp_core.core.session_ops import SessionInfo, SessionMeta
from fp_core.core.token_tracker import TokenUsage
from fp_core.plugins.base.plugin import Plugin

__all__ = [
    "EVENT_TYPES",
    "KW_SHOW",
    "SUMMARY_LIMIT",
    "CommandInfo",
    "ControlPlane",
    "Event",
    "EventBridge",
    "EventBus",
    "ExitReason",
    "HookContext",
    "IOChannel",
    "InstanceNotOpenError",
    "InstanceStatus",
    "LifecycleHook",
    "LifecycleManager",
    "Message",
    "Plugin",
    "Portal",
    "PortalError",
    "ReloadDirective",
    "Response",
    "RestIO",
    "RunPlane",
    "SessionInfo",
    "SessionMeta",
    "Subscription",
    "TokenUsage",
    "ToolPlane",
    "TurnBusyError",
    "WebSocketIO",
    "get_current_turn",
    "portal",
]

if TYPE_CHECKING:
    # 只给类型检查器看：运行时走下面的 __getattr__ 惰性导出（避免导入环，
    # 见其 docstring）。缺这条 pyright 会把 TurnBusyError 当成 object，
    # 前端写 `except TurnBusyError` 直接报 "object is not a valid exception class"。
    from fp_core.core.agent import TurnBusyError, get_current_turn


# 惰性导出表：名字 → 所在模块。这些符号住在 core.agent，但前端/插件只许碰
# fp_core.api（协议 §5），所以要在这里给出口。
_LAZY_FROM_AGENT = ("TurnBusyError", "get_current_turn")


def __getattr__(name: str) -> object:
    """惰性导出 core.agent 里的少数符号（``TurnBusyError`` / ``get_current_turn``）。

    不能在模块顶部 import 它们：那会提前把 ``fp_core.core.agent`` 拉进导入链，
    使 ``fp_core.commands`` 的目录扫描在「api 包半初始化」状态下运行 ——
    依赖 api 的命令模块 import 失败被静默吞掉，实测 ``/resume`` 直接从命令表
    消失（15 → 14）。惰性取属性绕开这条链。
    """
    if name in _LAZY_FROM_AGENT:
        from fp_core.core import agent as _agent_mod

        return getattr(_agent_mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
