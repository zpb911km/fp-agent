"""session_ops — 会话用例核心实现（api.ctl.sessions 与命令层共用）

样板归核：原「PromptBuilder 重建 + reset + load_context + replace_all」样板
在 webui(5 处)/acp(3 处) 重复手写，且各自遗漏插件注入重放；
统一收敛到本模块，重建一律经 State.rebuild_system_prompt（内置注入重放）。

SessionInfo 定义于此（core 层），由 fp_core.api.types 再导出 —— 依赖方向 api→core。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from fp_core.core.cwd import current_cwd

if TYPE_CHECKING:
    from fp_core.core.state import State

__all__ = ["SessionInfo", "SessionMeta", "clear", "fork_new", "read_messages", "switch_to"]

# 会话元数据形状与 SessionManager.list_sessions() 一致（sid → meta dict）
SessionMeta = dict[str, Any]


@dataclass(frozen=True)
class SessionInfo:
    """会话操作结果（fork_new / switch_to 返回）

    `cwd` 是**操作完成后生效的**相对路径基准（即该会话自己的工作目录）。
    前端必须读它来做提示：切换会话会**带着目录一起切**，若目标会话的 cwd
    与原来不同，用户的相对路径语义就此改变 —— 不告知就是静默跳目录
    （文件会写进另一个项目，且不报错）。
    """

    session_id: str
    previous_sid: str | None = None
    summary: str = ""
    cwd: str = ""
    previous_cwd: str = ""


def _save_current(state: State) -> str:
    """落盘当前会话（save_and_summarize 统一入口）

    空会话摘要回填（`empty_session`）已下沉进 save_and_summarize，且只在
    **文件已在盘上**时才写——这里不再额外调 `update_meta`：此前的兜底回填
    会给一个从未落盘的空会话凭空造出 0 长度会话文件。
    """
    old_sid = state.session_id
    return state.session.save_and_summarize(state.conversation.to_serializable(), old_sid)


def fork_new(state: State, cwd: str | None = None, sid: str | None = None) -> SessionInfo:
    """新建空白会话：落盘当前 → 分配新 sid → 重建上下文（含插件注入重放）

    语义对齐原 commands/new.py，补 webui 的空会话摘要回填。

    Args:
        cwd: 新会话的工作目录（会话根）；None → 进程当前目录。ACP 多会话
             场景必须显式传（会话根不再等价于进程 cwd）。
        sid: 预分配的会话 ID；None → 现场生成。多会话前端需要先把 sid 发给
             客户端、稍后才真正建档（见 fp-acp 的 _enter_session）。
    """
    old_sid = state.session_id
    prev_cwd = current_cwd()
    summary = _save_current(state)
    new_sid = state.session.create_session(sid=sid, cwd=cwd)
    # 新会话无历史可续，天然要付一次前缀 → 直接取最新构建的提示词
    state.rebuild_system_prompt(refresh=True)
    state.conversation.reset(state.conversation.system_prompt)
    # 元信息已由 create_session 落盘（会话根 cwd 属于身份，不能只放内存——
    # 切走即丢，切回来只能按当前基准瞎猜）。这里只把正文清空：
    # `clear_session_file` 对已存在文件重写首行 meta（保留 cwd/system prompt），
    # 之后正文仍惰性，0 长度会话的**列表可见性**由 `list_sessions()` 过滤。
    state.session.clear_session_file()
    return SessionInfo(
        session_id=new_sid,
        previous_sid=old_sid,
        summary=summary,
        cwd=current_cwd(),
        previous_cwd=prev_cwd,
    )


def switch_to(state: State, sid: str) -> SessionInfo | None:
    """切换到历史会话：落盘当前 → switch → 重建并加载目标上下文

    Returns:
        SessionInfo；目标会话不存在时返回 None（由前端决定 404 或自动新建）。

    修复原分散实现的两处缺陷：
      - acp 用 replace_all(saved) 丢 system prompt（saved 不含 system 消息）
      - webui/acp 在目标为空会话时残留旧会话消息（set_messages 统一覆盖，空即清空）
    """
    old_sid = state.session_id
    prev_cwd = current_cwd()
    summary = _save_current(state)
    if not state.session.switch_session(sid):
        return None
    state.rebuild_system_prompt()
    prompt = state.conversation.system_prompt
    saved = state.session.load_context(prompt)
    state.conversation.set_messages(prompt, saved)  # 空 saved → 仅剩 system prompt
    # 落盘新会话：上面刚把【旧】会话的 updated 刷成当前时刻，启动时按 updated 取
    # 「最新会话」会回退到旧会话 —— 不落盘，崩溃窗口内重启本次切换就静默失效。
    state.session.save_context(state.conversation.to_serializable())
    return SessionInfo(
        session_id=sid,
        previous_sid=old_sid,
        summary=summary,
        cwd=current_cwd(),
        previous_cwd=prev_cwd,
    )


def clear(state: State) -> None:
    """清空当前会话文件并重建上下文（语义对齐 commands/clear.py）"""
    state.rebuild_system_prompt(refresh=True)
    state.conversation.reset(state.conversation.system_prompt)
    state.session.clear_session_file()


def rewind(state: State, index: int) -> int:
    """回退到第 ``index`` 条非 system 消息（保留前 index 条，删后续）并落盘。

    Raises:
        ValueError: index 越界（有效范围 1..len(history)）

    Returns:
        保留的消息条数
    """
    history = state.conversation.get_non_system_messages()
    if index < 1 or index > len(history):
        raise ValueError(f"无效索引：{index}，有效范围 1~{len(history)}")
    kept = history[:index]
    state.conversation.set_messages(state.conversation.system_prompt, kept)
    state.session.save_context(state.conversation.to_serializable())
    return len(kept)


def read_messages(sid: str) -> list[dict[str, Any]] | None:
    """只读解析会话文件为消息列表（跳过 meta 行/坏行，含 system 消息）

    Returns:
        消息列表；文件不存在返回 None。不修改实例状态。
    """
    from fp_core.core.session import session_file_path

    path = session_file_path(sid)
    if not os.path.exists(path):
        return None
    messages: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                d = cast("dict[str, Any]", parsed)
                if not d.get("__meta__"):
                    messages.append(d)
    return messages
