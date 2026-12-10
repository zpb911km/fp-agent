"""服务端工具（server-side tools）主循环消费测试

测试策略（不依赖真实 LLM）:
  1. mock agent._invoke_llm → 返回带 server_tool_calls 的 assistant 消息
  2. 断言：本地执行器零触发（ON_TOOL_CALL 不发）、无客户端 tool_calls 执行
  3. 断言：**不合成** role=tool 消息（服务端工具不是工具调用，合成即孤儿消息 → 端点 400）
  4. 断言：纯服务端轮正常终答（ON_TURN_END），不悬挂
  5. 混合轮：server_tool_calls + 客户端 tool_calls 并存 → 只有客户端产生 tool 消息
  6. 断言：server_tool_calls / annotations 进入 save_context 的载荷（落盘通路）
"""

import os

import pytest

os.environ.setdefault("LLM_API_KEY", "sk-test-key-for-server-tools")


def _make_clean_agent():
    from fp_core.core.agent import Agent
    from fp_core.core.lifecycle import LifecycleHook

    agent = Agent(enable_log=False)
    agent.lifecycle.unregister(LifecycleHook.ON_TOOL_CALL, "tool_audit_on_tool_call")
    return agent


SERVER_STC = [
    {
        "index": 0,
        "calls": [
            {
                "id": "srvtoolu_s_00_test01",
                "type": "deepseek_web_search",
                "kind": "search",
                "action": {"type": "search", "queries": ["测试查询A", "测试查询B"]},
                "status": "completed",
                "sources": [
                    {
                        "type": "url",
                        "url": "https://example.com/a",
                        "title": "来源A标题",
                        "snippet": "来源A摘要内容",
                    },
                    {
                        "type": "url",
                        "url": "https://example.com/b",
                        "title": "来源B标题",
                        "snippet": "来源B摘要内容",
                    },
                ],
            }
        ],
    }
]


class TestServerToolConsumption:
    """主循环对 server_tool_calls 的消费"""

    @pytest.mark.asyncio
    async def test_server_tool_skips_local_executor(self):
        """纯服务端轮：不触本地执行器、不合成 tool 消息、展示事件成对发射"""
        agent = _make_clean_agent()
        tool_calls_seen = []

        async def on_tool_call(ctx, **kwargs):
            tool_calls_seen.append(kwargs.get("tool_name"))
            return ctx

        from fp_core.core.lifecycle import LifecycleHook

        agent.lifecycle.register(LifecycleHook.ON_TOOL_CALL, on_tool_call)

        # 展示层事件（服务端工具唯一的可见通道）
        shown: list[tuple[str, object]] = []
        agent.io.server_tool_call = lambda q: shown.append(("call", list(q)))
        agent.io.server_tool_result = lambda s: shown.append(("result", list(s)))

        calls = {"n": 0}

        async def _mock_invoke(context, silent=False):
            calls["n"] += 1
            if calls["n"] == 1:
                return (
                    {
                        "role": "assistant",
                        "content": "基于搜索的最终回答",
                        "server_tool_calls": SERVER_STC,
                        "annotations": [{"type": "url_citation", "url_citation": {"url": "https://example.com/a"}}],
                    },
                    None,
                )
            return ({"role": "assistant", "content": "重复回答不应出现"}, None)

        agent._invoke_llm = _mock_invoke

        response = await agent.process("触发服务端搜索")
        assert response.content == "基于搜索的最终回答"
        # 本地执行器零触发
        assert tool_calls_seen == []
        # 关键不变式：服务端工具**不**合成 role=tool 消息（无对应 tool_calls → 孤儿消息）
        tool_msgs = [m for m in agent._conv.messages if m.get("role") == "tool"]
        assert tool_msgs == []
        # 展示事件先查询后来源
        assert shown and shown[0][0] == "call" and shown[0][1] == ["测试查询A", "测试查询B"]
        assert shown[-1][0] == "result" and len(shown[-1][1]) == 2  # type: ignore[arg-type]
        # assistant 消息保留 server_tool_calls（跨轮回传 + 落盘用）
        asst = [m for m in agent._conv.messages if m.get("role") == "assistant"][-1]
        assert asst.get("server_tool_calls") == SERVER_STC
        assert asst.get("annotations")

    @pytest.mark.asyncio
    async def test_mixed_server_and_client_tools(self):
        """混合轮：服务端调用跳过本地执行，客户端调用照常执行"""
        agent = _make_clean_agent()

        from fp_core.tools import ToolRegistry

        registry = ToolRegistry()
        registry.register_tool(
            "echo_tool",
            {
                "type": "function",
                "function": {
                    "name": "echo_tool",
                    "description": "回声工具",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            executor=lambda params: "echo-result",
        )
        agent._tool_exec = type(agent._tool_exec)(registry)

        calls = {"n": 0}

        async def _mock_invoke(context, silent=False):
            calls["n"] += 1
            if calls["n"] == 1:
                return (
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "call_1", "type": "function", "function": {"name": "echo_tool", "arguments": "{}"}}
                        ],
                        "server_tool_calls": SERVER_STC,
                    },
                    None,
                )
            return ({"role": "assistant", "content": "echo-result"}, None)

        agent._invoke_llm = _mock_invoke

        response = await agent.process("混合轮")
        assert response.content == "echo-result"
        # 只有客户端调用产生 tool 消息；服务端调用不合成
        tool_msgs = [m for m in agent._conv.messages if m.get("role") == "tool"]
        ids = [m.get("tool_call_id") for m in tool_msgs]
        assert ids == ["call_1"]
        assert "srvtoolu_s_00_test01" not in ids

    @pytest.mark.asyncio
    async def test_no_server_tools_unchanged(self):
        """无 server_tool_calls 的普通消息：行为字节级不变（回归保护）"""
        agent = _make_clean_agent()
        calls = {"n": 0}

        async def _mock_invoke(context, silent=False):
            calls["n"] += 1
            if calls["n"] == 1:
                return (
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "call_1", "type": "function", "function": {"name": "noop", "arguments": "{}"}}
                        ],
                    },
                    None,
                )
            return ({"role": "assistant", "content": "终答"}, None)

        agent._invoke_llm = _mock_invoke
        # noop 未注册 → 工具执行失败路径，但不应影响流程形状
        response = await agent.process("回归")
        tool_msgs = [m for m in agent._conv.messages if m.get("role") == "tool"]
        assert all("srvtoolu" not in (m.get("tool_call_id") or "") for m in tool_msgs)
        assert response is not None

    @pytest.mark.asyncio
    async def test_server_tool_fields_reach_save_payload(self):
        """落盘通路：server_tool_calls / annotations 必须出现在 save_context 的载荷里

        锁的是「刷新就丢搜索记录」的**写侧**：``to_serializable`` 的白名单里两者
        都在，但前提是它们真的存在于 conversation 的 assistant 消息上 —— 曾经
        ``_invoke_llm`` 重建消息时只复制 content/reasoning_content/tool_calls，
        于是这两个字段在写盘前就没了（磁盘上永远查不到，读侧再怎么透出也白搭）。
        故在 save_context 这个唯一落盘缝上取证。
        """
        agent = _make_clean_agent()
        captured: dict[str, list[dict[str, object]]] = {}

        def _spy(context, meta_updates=None):
            captured["ctx"] = [dict(m) for m in context]

        agent.session.save_context = _spy  # type: ignore[method-assign]

        async def _mock_invoke(context, silent=False):
            return (
                {
                    "role": "assistant",
                    "content": "搜到了",
                    "server_tool_calls": SERVER_STC,
                    "annotations": [{"type": "url_citation", "url_citation": {"url": "https://example.com/a"}}],
                },
                None,
            )

        agent._invoke_llm = _mock_invoke
        await agent.process("落盘取证")

        asst = [m for m in captured["ctx"] if m.get("role") == "assistant"][-1]
        assert asst.get("server_tool_calls") == SERVER_STC
        assert asst.get("annotations") == [{"type": "url_citation", "url_citation": {"url": "https://example.com/a"}}]
