"""compaction — 上下文压缩的内核能力（策略 + 摘要 + 重写上下文 + 落盘）

此前这套策略只写在 ``commands/compact.py`` 这个壳里：任何别的壳（webui 按钮、
ACP）想压一次上下文都只能 ``portal.run.command("/compact")`` 拼人话命令行。
现在内核给出 ``compact_context(state)``；命令退化成「调内核 + 排版回执」。

策略（保持与原命令一致，改策略改这里）：
  · 保留尾部 ``keep`` 条 user/assistant 消息（默认 4）
  · 其前的早期消息格式化后交 ``state.llm.summarize()`` 生成摘要
  · 摘要以 system 角色插到保留段之前，整体 ``set_messages`` 重写上下文
  · 落盘（改 ctx 者自落盘）
"""

from __future__ import annotations

from typing import Any

from fp_core.core.content_text import plain_text
from fp_core.core.state import State
from fp_core.logger import get_logger

__all__ = ["compact_context", "DEFAULT_KEEP"]

DEFAULT_KEEP = 4  # 保留的有意义（user/assistant）消息数


def _find_split(history: list[dict[str, Any]], keep: int) -> int | None:
    """从尾部向前扫描，找到第 keep 条 user/assistant 消息的位置。"""
    meaningful_found = 0
    for i in range(len(history) - 1, -1, -1):
        if history[i]["role"] in ("user", "assistant"):
            meaningful_found += 1
            if meaningful_found == keep:
                return i
    return None


def _format_for_summary(messages: list[dict[str, Any]]) -> str:
    """把待压缩消息格式化为摘要输入文本（策略点：模板/截断/角色标签）。"""
    parts: list[str] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            label = "User"
        elif role == "assistant":
            label = "Assistant"
        else:
            label = "Tool"
        content = plain_text(m.get("content"))[:300]
        parts.append(f"[{label}]: {content}")
    return "\n\n".join(parts)


async def compact_context(state: State, *, keep: int = DEFAULT_KEEP) -> dict[str, Any]:
    """压缩当前会话的早期历史为一条 system 摘要。

    Returns:
        ``{"ok": bool, "compacted": int, "kept": int, "skipped": str, "error": str}``
        · ``skipped``：``"short"``（历史太短无需压）/ ``"nothing"``（没东西可压）
        · ``ok=False`` 时 ``error`` 给原因，上下文**未被改动**
    """
    conv = state.conversation
    history = conv.get_non_system_messages()
    if len(history) <= keep:
        return {"ok": True, "compacted": 0, "kept": len(history), "skipped": "short", "error": ""}

    split_idx = _find_split(history, keep)
    if split_idx is None:
        return {"ok": True, "compacted": 0, "kept": len(history), "skipped": "short", "error": ""}

    to_compact = history[:split_idx]
    recent = history[split_idx:]
    if not to_compact:
        return {"ok": True, "compacted": 0, "kept": len(recent), "skipped": "nothing", "error": ""}

    get_logger().info("🔄 正在压缩对话历史...")
    try:
        summary = await state.llm.summarize(_format_for_summary(to_compact))
        summary = (summary or "").strip()
    except Exception as e:  # noqa: BLE001 — 摘要失败不该炸掉调用方
        get_logger().error(f"  压缩失败: {e}")
        return {"ok": False, "compacted": 0, "kept": len(history), "skipped": "", "error": str(e)}
    if not summary:
        return {"ok": False, "compacted": 0, "kept": len(history), "skipped": "", "error": "摘要为空"}

    summary_message = {
        "role": "system",
        "content": f"以下是压缩后的对话历史摘要（省略了 {len(to_compact)} 条早期消息）：\n{summary}",
    }
    conv.set_messages(conv.system_prompt, [summary_message, *recent])
    state.session.save_context(conv.to_serializable())
    get_logger().info(f" ✅\n📦 已压缩 {len(to_compact)} 条早期消息为摘要，保留 {len(recent)} 条")
    return {"ok": True, "compacted": len(to_compact), "kept": len(recent), "skipped": "", "error": ""}
