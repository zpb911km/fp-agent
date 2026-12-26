"""
ConversationState — 上下文状态的唯一所有者

职责：
- 持有对话消息列表 _messages（含 system prompt）
- 提供所有消息操作：添加、删除、回退、fork、修复、压缩
- 不处理 IO、不处理持久化、不处理 LLM 调用
- 不持有 SessionManager 引用

所有权清晰：
  ConversationState._messages  ← 唯一的事实源
  Agent 通过 ConvState 操作消息
  SessionStore 只做持久化（不持有状态）
"""

from typing import Any

# 仅供本进程消费、**不得出网**的消息键。
#   server_tool_calls / annotations —— 服务端工具产物：落盘保留（to_serializable
#   要它们画历史卡片与引用面板），但请求载荷里必须剔除。模型不需要它们：搜索
#   结果已内嵌在它自己那一轮的响应里，每轮回传一份同构 JSON 复本只是白烧 token
#   并破坏前缀缓存（这些键还可能被端点判为未知字段）。
_NOT_SENT_TO_LLM: frozenset[str] = frozenset({"server_tool_calls", "annotations"})

# assistant(tool_calls) 有 id 拿不到对应 tool 消息时补的合成应答文本。
# 为什么必须有（回归现场 s_261222_112946732879）：进程在工具在飞时被杀
# （IDE 重启 / 崩溃 / reload 竞态），落盘会话尾就停在 assistant(tool_calls)，
# 该 id 永远等不到 tool 消息 → 之后**每一次**请求都被端点判 400
# "An assistant message with 'tool_calls' must be followed by tool messages
# responding to each 'tool_call_id'" → 会话永久卡死，只能人工 /back。
# 序列合法性是请求面的硬约束，不能寄望于「中断一定会补齐」（那只覆盖
# reload 一条路径，见 handoff.perform_exec_reload）。
_MISSING_TOOL_RESULT_TEXT = (
    "⏹ 该工具调用没有返回结果——进程在它执行期间中断/重启，结果已丢失。不要假设它成功；若仍需该信息请重新调用。"
)


def _fill_missing_tool_results(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """给「有 tool_calls 但缺 tool 应答」的 id 就地补合成 tool 消息。

    纯增量：只**插入** tool 消息，不改写、不删除任何已有消息（幂等——
    补过的列表再跑一次不会再补）。扫描全表而非只看尾部：一旦某个 user 消息
    已经追加在断裂的 assistant 之后，断裂点就不在尾上了。

    Returns: (补齐后的列表, 本次补齐的 tool_call_id 列表)
    """
    out: list[dict[str, Any]] = []
    filled: list[str] = []
    i = 0
    n = len(messages)
    while i < n:
        m = messages[i]
        out.append(m)
        tcs = m.get("tool_calls") if m.get("role") == "assistant" else None
        if not tcs:
            i += 1
            continue
        ids = [tc.get("id") for tc in tcs if tc.get("id")]
        if not ids:
            i += 1
            continue
        # 紧跟在 assistant 之后的连续 tool 消息 = 这一轮的应答段
        answered: set[str] = set()
        j = i + 1
        while j < n and messages[j].get("role") == "tool":
            out.append(messages[j])
            tid = messages[j].get("tool_call_id")
            if tid:
                answered.add(tid)
            j += 1
        for tid in ids:
            if tid not in answered:
                out.append({
                    "role": "tool",
                    "tool_call_id": tid,
                    "content": _MISSING_TOOL_RESULT_TEXT,
                })
                filled.append(tid)
        i = j
    return out, filled


class ConversationState:
    """上下文状态的唯一所有者"""

    def __init__(self, system_prompt: str = ""):
        self._messages: list[dict[str, Any]] = []
        if system_prompt:
            self._messages.append({"role": "system", "content": system_prompt})

    # ── 只读属性 ─────────────────────────────────────

    @property
    def messages(self) -> list[dict[str, Any]]:
        """返回消息列表的防御性拷贝"""
        return list(self._messages)

    @property
    def system_prompt(self) -> str:
        if self._messages and self._messages[0].get("role") == "system":
            return self._messages[0].get("content", "")
        return ""

    def __len__(self) -> int:
        return len(self._messages)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self._messages[idx]

    # ── 写操作 ───────────────────────────────────────

    def set_system_prompt(self, prompt: str):
        """设置或替换 system prompt（始终在第一条）"""
        if self._messages and self._messages[0].get("role") == "system":
            self._messages[0]["content"] = prompt
        else:
            self._messages.insert(0, {"role": "system", "content": prompt})

    def set_messages(self, system_prompt: str, non_system_messages: list[dict[str, Any]]):
        """「大通道」批量替换 — 一次性替换全部消息

        fork/back/switch 等需要批量操作的场景使用此方法，
        避免调用方直接操作私有属性 _messages。

        Args:
            system_prompt: 新的 system prompt
            non_system_messages: 非 system 消息列表（每条 dict，会被拷贝）
        """
        # 防御性过滤：防止误传入的 system 消息污染上下文
        cleaned = [m for m in non_system_messages if m.get("role") != "system"]
        self._messages = [{"role": "system", "content": system_prompt}] + [dict(m) for m in cleaned]

    def append(self, message: dict[str, Any]):
        """追加一条消息"""
        self._messages.append(message)

    def extend(self, messages: list[dict[str, Any]]):
        """批量追加消息"""
        self._messages.extend(messages)

    def replace_all(self, messages: list[dict[str, Any]]):
        """替换整个消息列表"""
        self._messages = list(messages)

    def insert(self, index: int, message: dict[str, Any]):
        """在指定位置插入消息"""
        self._messages.insert(index, message)

    def clear(self):
        """清空所有消息"""
        self._messages.clear()

    def reset(self, system_prompt: str):
        """重置为只有 system prompt"""
        self._messages.clear()
        self._messages.append({"role": "system", "content": system_prompt})

    # ── 便捷添加方法 ─────────────────────────────────

    def add_user_message(self, content: str) -> dict[str, Any]:
        msg = {"role": "user", "content": content}
        self._messages.append(msg)
        return msg

    def add_assistant_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        msg = dict(msg)
        self._messages.append(msg)
        return msg

    def add_tool_message(self, tool_call_id: str, content: str) -> dict[str, Any]:
        msg = {"role": "tool", "tool_call_id": tool_call_id, "content": content}
        self._messages.append(msg)
        return msg

    def append_tail_to_last_tool(self, text: str) -> dict[str, Any] | None:
        """把 text 并入末条 tool 消息的 content 尾部（忙时系统事件尾随 tool 注入）。

        仅当末条是 tool 角色才并入；否则返回 None（调用方走环顶 user 注入）。

        缓存安全不变式：末条是 tool ⇒ 自该 tool append 后无 assistant 落地 ⇒
        它尚未随任何 LLM 调用发送 ⇒ 并入内容属首次发送，前缀零损失。

        Returns:
            被修改的 tool 消息 dict（与 _messages 共享引用），或 None。
        """
        if not text:
            return None
        if not self._messages or self._messages[-1].get("role") != "tool":
            return None
        msg = self._messages[-1]
        existing = msg.get("content") or ""
        if isinstance(existing, list):
            # 多模态 tool 结果（parts 列表）：追加一个 text part，别被 f-string 展成 repr
            msg["content"] = [*existing, {"type": "text", "text": text}]
            return msg
        msg["content"] = f"{existing}\n\n{text}" if existing else text
        return msg

    # ── 查询方法 ─────────────────────────────────────

    def get_non_system_messages(self) -> list[dict[str, Any]]:
        """返回所有非 system 消息"""
        return [m for m in self._messages if m["role"] != "system"]

    def get_non_system_count(self) -> int:
        return sum(1 for m in self._messages if m["role"] != "system")

    def get_system_count(self) -> int:
        return sum(1 for m in self._messages if m["role"] == "system")

    def get_messages_for_llm(self, with_tools: bool = True) -> list[dict[str, Any]]:
        """返回传给 LLM 的消息（含 tool ordering 修复）

        reasoning_content 回传策略（思考模型跨轮上下文）：
        - with_tools=True：保留历史 assistant 消息的 reasoning_content。
          DeepSeek v4 / DashScope 带 tools 的请求要求把各轮思维链回传并拼入上下文。
        - with_tools=False：剥离 reasoning_content。不带 tools 时 API 会忽略
          这些字段，回传纯属浪费 token。

        server_tool_calls / annotations 任何情况都不出网（见 _NOT_SENT_TO_LLM）：
        它们的用途是展示层画搜索卡片与引用面板，落盘保留（to_serializable），
        但模型不需要 —— sources 已内嵌在它自己那一轮的响应里，回传只是把同一份
        几十 KB 的 JSON 复本每轮重发，白烧 token 并破坏前缀缓存。
        """
        msgs = list(self._messages)
        if len(msgs) <= 1:
            return msgs
        system = msgs[0]
        repaired = self._repair_ordering(msgs[1:])
        # 下划线前缀 = 进程内协议标记（如 _drained 忙时注入标记），不得出网
        result = [system] + [
            {k: v for k, v in m.items() if not k.startswith("_") and k not in _NOT_SENT_TO_LLM} for m in repaired
        ]
        if not with_tools:
            result = [{k: v for k, v in m.items() if k != "reasoning_content"} for m in result]
        return result

    def get_last_assistant_message(self) -> dict[str, Any] | None:
        """获取最后一条 assistant 消息"""
        for m in reversed(self._messages):
            if m["role"] == "assistant":
                return m
        return None

    def get_last_content(self) -> str:
        """获取最后一条 assistant 消息的 content"""
        msg = self.get_last_assistant_message()
        return msg.get("content", "") if msg else ""

    # ── 工具消息顺序修复 ────────────────────────────

    @staticmethod
    def _repair_ordering(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        修复 tool 消息顺序 — 不丢弃信息，转为合成消息保留。

        当 tool_call 和 tool_result 不成对时（例如中断导致），
        将孤立的 tool 消息转为 system 消息保留信息。

        两个方向都要修（端点两条都会判 400）：
          - 有 tool 消息却无对应 tool_call → 转 system 保留信息（下方 buffer）；
          - 有 tool_call 却无 tool 应答 → 先补合成 tool 消息（_fill_missing_tool_results）。
        """
        messages, _filled = _fill_missing_tool_results(messages)
        result: list[dict[str, Any]] = []
        buffer: list[dict[str, Any]] = []
        active_tool_ids: set[str] = set()

        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                tc_ids = {tc["id"] for tc in m["tool_calls"] if tc.get("id")}
                if buffer:
                    result.extend(buffer)
                    buffer = []
                active_tool_ids = tc_ids
                result.append(m)

            elif m["role"] == "tool":
                tid = m.get("tool_call_id", "")
                if tid in active_tool_ids:
                    if buffer:
                        result.extend(buffer)
                        buffer = []
                    result.append(m)
                    active_tool_ids.discard(tid)
                else:
                    buffer.append(m)

            else:
                if buffer:
                    result.extend(buffer)
                    buffer = []
                result.append(m)

        # 剩余的孤儿 tool 消息 → 合成 system 消息
        if buffer:
            combined = "以下工具返回结果（未被 LLM 处理）:\n"
            for bm in buffer:
                combined += f"- {bm.get('tool_call_id', '?')}: {bm.get('content', '')[:200]}\n"
            result.append({"role": "system", "content": combined.strip()})

        return result

    def heal_dangling_tool_calls(self) -> list[str]:
        """把「assistant(tool_calls) 缺 tool 应答」的断裂**写回**消息表（幂等）。

        与 ``_repair_ordering`` 的分工：后者只修**请求副本**（不碰磁盘历史），
        本方法修**事实源**——断裂留在 _messages 里的话，每轮都要靠请求副本
        兜底，且历史/展示视图仍是非法序列（一次中断就永久带病）。

        Returns: 本次补齐的 tool_call_id 列表（空 = 本来就合法）。
        """
        if len(self._messages) <= 1:
            return []
        head, body = self._messages[0], self._messages[1:]
        healed, filled = _fill_missing_tool_results(body)
        if filled:
            self._messages = [head] + healed
        return filled

    def repair_tool_ordering(self) -> int:
        """修复当前消息列表的 tool 顺序，返回修复/转换的消息数"""
        if len(self._messages) <= 1:
            return 0
        original = list(self._messages[1:])
        repaired = self._repair_ordering(original)
        changed = sum(1 for i, m in enumerate(original) if i < len(repaired) and m != repaired[i])
        if changed > 0:
            self._messages = [self._messages[0]] + repaired
        return changed

    def get_history_for_display(self) -> list[dict[str, Any]]:
        """获取用于显示的历史消息"""
        return self.get_non_system_messages()

    # ── 序列化 ───────────────────────────────────────

    def to_serializable(self) -> list[dict[str, Any]]:
        """返回可序列化的消息列表（用于持久化，跳过首条 system）"""
        result: list[dict[str, Any]] = []
        for i, msg in enumerate(self._messages):
            if msg.get("role") == "system" and i == 0:
                continue  # system prompt 由 SessionStore 重新加载
            save_msg = {"role": msg["role"], "content": msg.get("content", "")}
            for k in ("tool_calls", "tool_call_id", "reasoning_content", "server_tool_calls", "annotations"):
                if msg.get(k):
                    save_msg[k] = msg[k]
            result.append(save_msg)
        return result

    @classmethod
    def from_serialized(cls, system_prompt: str, serialized: list[dict[str, Any]]) -> "ConversationState":
        """从持久化数据恢复上下文"""
        state = cls(system_prompt)
        for msg in serialized:
            state._messages.append(msg)
        return state

    # ── Shortcircuit / scan 已迁移至 plugins/shortcircuit/core.py（/sc 命令由插件注入） ──
