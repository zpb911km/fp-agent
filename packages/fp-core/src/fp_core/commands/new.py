"""new 命令 — 新建一个空白会话（**薄壳**）

内核实现：``fp_core.core.session_ops.fork_new``（落盘当前 → 分配新 sid →
重建提示词 → 重置上下文 → 清空会话文件）。本命令只排版回执文本。

此前这里内联抄了一份同样的五步操作 —— 与内核那份已经漂移（内核补了
``refresh=True`` / cwd / sid 参数），故回收为薄壳。
"""

from fp_core.core.session_ops import fork_new
from fp_core.core.state import State

name = "new"
aliases = ["fresh"]
description = "新建一个空白会话（保存当前会话后创建全新会话）"


async def execute(state: State, arg: str) -> tuple[bool, str]:
    del arg
    old_sid = state.session_id
    info = fork_new(state)
    return (True, f"🆕 已创建新会话：`{info.session_id}`（旧会话 `{old_sid}` 已保存）")
