"""compact 命令 — 压缩对话历史（**薄壳**）

内核实现：``fp_core.core.compaction.compact_context``（保留尾部 N 条 +
早期消息摘要 + 重写上下文 + 落盘）。本命令只把结果排成回执文本。

此前整套压缩策略只写在命令里 —— 别的壳想压一次上下文只能拼 `/compact`
命令文本。现已回收为内核能力（公开入口 ``portal.run.compact()``）。
"""

from fp_core.core.compaction import compact_context
from fp_core.core.state import State

name = "compact"
aliases: list[str] = []
description = "压缩对话历史"


async def execute(state: State, arg: str) -> tuple[bool, str]:
    del arg
    res = await compact_context(state)
    if not res["ok"]:
        return (False, f"压缩失败: {res['error']}")
    if res["skipped"] == "short":
        return (True, "对话历史较短，无需压缩")
    if res["skipped"] == "nothing":
        return (True, "无需压缩")
    return (True, "**📦 历史已压缩**")
