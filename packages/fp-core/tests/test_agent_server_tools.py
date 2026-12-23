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
    # task_system 会在 ON_BEFORE_LLM_CALL 往末条 user 消息追加 `[task] …` 提醒；
    # 本文件断言「用户消息原文」，跑测试的机器上若真有活跃任务就会红 ——
    # 那不是回归而是别处的真实状态，故这里把它摘掉（测试要 hermetic）。
    agent.lifecycle.unregister(LifecycleHook.ON_BEFORE_LLM_CALL, "task_system_before_call")
    return agent


def _mock_llm(agent, responses):
    """按序返回 responses，并同步 ``_last_llm_diag``。

    responses 每项 = (msg, finish_reason)。finish_reason 必须显式给：主循环的
    服务端工具回环判据读的就是它（真实路径由 ``_invoke_llm`` 写入，mock 绕过
    了那一步，不补就会落到「字段缺失 → 保守回环」的兜底分支）。
    返回的 list 记录调用次数，供断言。
    """
    seq = list(responses)
    calls: list[int] = []

    async def _invoke(context, silent=False):
        calls.append(1)
        msg, finish_reason = seq[min(len(calls) - 1, len(seq) - 1)]
        agent._last_llm_diag = {"finish_reason": finish_reason}
        return (msg, None)

    agent._invoke_llm = _invoke
    return calls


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

        annot = [{"type": "url_citation", "url_citation": {"url": "https://example.com/a"}}]
        calls = _mock_llm(
            agent,
            [
                # ① 搜索轮：只有一句前言，finish=tool_calls → 模型自述没说完
                (
                    {
                        "role": "assistant",
                        "content": "我搜一下：",
                        "server_tool_calls": SERVER_STC,
                        "annotations": annot,
                    },
                    "tool_calls",
                ),
                # ② 作答轮：基于已得 sources 给出终答
                ({"role": "assistant", "content": "基于搜索的最终回答"}, "stop"),
            ],
        )

        response = await agent.process("触发服务端搜索")
        # 判据不看正文：正文非空（"我搜一下："）也必须回环，否则这句前言会被
        # 当成终答、搜索结果是死的 —— 这正是「纯服务端轮不继续」的原始故障。
        assert len(calls) == 2
        assert response.content == "基于搜索的最终回答"
        # 本地执行器零触发
        assert tool_calls_seen == []
        # 关键不变式：服务端工具**不**合成 role=tool 消息（无对应 tool_calls → 孤儿消息）
        tool_msgs = [m for m in agent._conv.messages if m.get("role") == "tool"]
        assert tool_msgs == []
        # 且不注入假 user 消息：会话历史里不得出现用户没说过的话
        user_msgs = [m.get("content") for m in agent._conv.messages if m.get("role") == "user"]
        assert user_msgs == ["触发服务端搜索"]
        # 展示事件先查询后来源
        assert shown and shown[0][0] == "call" and shown[0][1] == ["测试查询A", "测试查询B"]
        assert shown[-1][0] == "result" and len(shown[-1][1]) == 2  # type: ignore[arg-type]
        # assistant 消息保留 server_tool_calls（落盘用；出网由 get_messages_for_llm 剥）
        asst = [m for m in agent._conv.messages if m.get("role") == "assistant"][0]
        assert asst.get("server_tool_calls") == SERVER_STC
        assert asst.get("annotations") == annot

    @pytest.mark.asyncio
    async def test_server_round_stops_when_finish_is_stop(self):
        """finish=stop 同帧答完：不回环，一次调用即终答

        反例来自 journal 实测（seq 917）：模型在一帧里既发起搜索又给出完整
        正文。此时再回环一次会让它「接着自己已写完的答案继续说」，可能输出空
        或重复 —— 回环判据必须能识别这种已交付的轮。
        """
        agent = _make_clean_agent()
        shown: list[tuple[str, object]] = []
        agent.io.server_tool_call = lambda q: shown.append(("call", list(q)))
        agent.io.server_tool_result = lambda s: shown.append(("result", list(s)))

        calls = _mock_llm(
            agent,
            [
                (
                    {
                        "role": "assistant",
                        "content": "搜到了，直接答：榜一是 orca。",
                        "server_tool_calls": SERVER_STC,
                    },
                    "stop",
                ),
                ({"role": "assistant", "content": "不该出现"}, "stop"),
            ],
        )

        response = await agent.process("边搜边答")
        assert len(calls) == 1
        assert "orca" in response.content
        assert shown  # 卡片照发

    @pytest.mark.asyncio
    async def test_server_round_limit_terminates(self):
        """模型反复只搜不作答：撞上限后强制收尾，不死循环"""
        from fp_core.core.agent import _SRV_ROUND_LIMIT

        agent = _make_clean_agent()
        agent.io.server_tool_call = lambda q: None
        agent.io.server_tool_result = lambda s: None

        calls = _mock_llm(
            agent,
            [({"role": "assistant", "content": "", "server_tool_calls": SERVER_STC}, "tool_calls")],
        )

        response = await agent.process("无限搜索")
        # 首次调用 + 上限次回环
        assert len(calls) == _SRV_ROUND_LIMIT + 1
        assert response is not None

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

        _mock_llm(
            agent,
            [
                (
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "call_1", "type": "function", "function": {"name": "echo_tool", "arguments": "{}"}}
                        ],
                        "server_tool_calls": SERVER_STC,
                    },
                    "tool_calls",
                ),
                ({"role": "assistant", "content": "echo-result"}, "stop"),
            ],
        )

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

        annot = [{"type": "url_citation", "url_citation": {"url": "https://example.com/a"}}]
        _mock_llm(
            agent,
            [
                (
                    {"role": "assistant", "content": "搜到了", "server_tool_calls": SERVER_STC, "annotations": annot},
                    "stop",
                )
            ],
        )
        await agent.process("落盘取证")

        asst = [m for m in captured["ctx"] if m.get("role") == "assistant"][-1]
        assert asst.get("server_tool_calls") == SERVER_STC
        assert asst.get("annotations") == annot

        # 同一份消息的出网视图必须相反：落盘留、出网剥。
        # 这两条断言成对存在才有判别力 —— 只锁一边会出现「能落盘但每轮白传
        # 几十 KB 来源 JSON」或「不传但也存不下」的隐性偏斜。
        for m in agent._conv.get_messages_for_llm():
            assert "server_tool_calls" not in m
            assert "annotations" not in m
