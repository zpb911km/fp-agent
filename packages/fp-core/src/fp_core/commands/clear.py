"""clear 命令 — 清空当前会话（**薄壳**）

内核实现：``fp_core.core.session_ops.clear``（重建提示词 + 重置上下文 +
清空会话文件）。此前这里内联了同样三行 —— 与内核重复，故回收。
"""

from fp_core.core.session_ops import clear
from fp_core.core.state import State

name = "clear"
aliases: list[str] = []
description = "清空当前会话"


async def execute(state: State, arg: str) -> tuple[bool, str]:
    del arg
    clear(state)
    return (True, "**🧹 当前会话已清空**")
