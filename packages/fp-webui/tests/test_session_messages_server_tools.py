"""历史回看：服务端工具产物（搜索卡片 + 参考来源）必须随消息一起返回

## 被锁住的缺陷

``/api/sessions/{id}/messages`` 的条目形状由 ``_entries_from_raw`` 决定。它原本
只挑 role/content/tool_calls/tool_call_id/reasoning_content 五个键，于是
**磁盘上有的字段在页面上没有**：

  · ``server_tool_calls`` → ``history.js`` 的 🔍 搜索行（queries + sources）；
  · ``annotations``       → ``buildCitationsEl(extractCitations(...))`` 引用面板。

实时轮里这两块走的是另一条路（``io.server_tool_call/result`` 与 ``llm_end``
的 annotations），所以现象是「当场看得见、一刷新就没了」——不是没落盘，
是读侧把字段裁掉了。``to_serializable`` 的白名单里两者都在（见
``fp_core/core/conversation.py``），故本测试直接从**落盘文件形状**驱动端点。

## 测试策略

用假 portal 指向 tmp 里的真 jsonl（形状与 ``save_context`` 写出的完全一致），
直接调用真端点函数 —— 不起服务器、不碰模型。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fp_webui import main

SERVER_STC: list[dict[str, Any]] = [
    {
        "index": 0,
        "calls": [
            {
                "id": "srvtoolu_s_hist_01",
                "type": "deepseek_web_search",
                "kind": "search",
                "action": {"type": "search", "queries": ["github 今日趋势"]},
                "status": "completed",
                "sources": [
                    {
                        "type": "url",
                        "url": "https://example.com/trend",
                        "title": "趋势榜",
                        "snippet": "今日 star 增量",
                    }
                ],
            }
        ],
    }
]

ANNOTATIONS: list[dict[str, Any]] = [
    {
        "type": "url_citation",
        "url_citation": {"url": "https://example.com/trend", "title": "趋势榜", "start_index": 0, "end_index": 9},
    }
]


def _patch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, messages: list[dict[str, Any]]) -> Path:
    """桩化 portal（只提供 sessions.path）+ ensure_agent，返回会话文件路径。"""
    sid = "s_hist"
    path = tmp_path / f"{sid}.jsonl"
    lines = [json.dumps({"__meta__": {"message_count": len(messages)}}, ensure_ascii=False)]
    lines += [json.dumps(m, ensure_ascii=False) for m in messages]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    fake = SimpleNamespace(
        ctl=SimpleNamespace(sessions=SimpleNamespace(path=lambda s: str(path))),
        run=SimpleNamespace(status=SimpleNamespace(session_id="s_other")),
    )
    monkeypatch.setattr(main, "portal", fake)

    async def _noop() -> None:
        return None

    monkeypatch.setattr(main, "ensure_agent", _noop)
    return path


def _messages(**asst: Any) -> list[dict[str, Any]]:
    msg: dict[str, Any] = {"role": "assistant", "content": "搜到了"}
    msg.update(asst)
    return [{"role": "user", "content": "今天榜一是什么"}, msg]


def test_server_tool_calls_survive_history_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """落盘的 server_tool_calls 必须出现在 history 条目的同名字段里"""
    _patch(monkeypatch, tmp_path, _messages(server_tool_calls=SERVER_STC))
    out = asyncio.run(main.get_session_messages("s_hist"))

    asst = [m for m in out["messages"] if m["role"] == "assistant"][-1]
    assert asst["server_tool_calls"] == SERVER_STC
    # 前端读的具体位置（history.js: st.calls[].action.queries / c.sources）
    calls = asst["server_tool_calls"][0]["calls"][0]
    assert calls["action"]["queries"] == ["github 今日趋势"]
    assert calls["sources"][0]["url"] == "https://example.com/trend"


def test_annotations_survive_history_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """落盘的 annotations 必须出现在 history 条目的同名字段里（引用面板数据源）"""
    _patch(monkeypatch, tmp_path, _messages(annotations=ANNOTATIONS))
    out = asyncio.run(main.get_session_messages("s_hist"))

    asst = [m for m in out["messages"] if m["role"] == "assistant"][-1]
    assert asst["annotations"] == ANNOTATIONS
    assert asst["annotations"][0]["type"] == "url_citation"


def test_absent_fields_are_none_not_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """无服务端工具的普通消息：字段存在且为 None（形状恒定，前端不必判 key）"""
    _patch(monkeypatch, tmp_path, _messages())
    out = asyncio.run(main.get_session_messages("s_hist"))

    asst = [m for m in out["messages"] if m["role"] == "assistant"][-1]
    assert asst["server_tool_calls"] is None
    assert asst["annotations"] is None


def test_index_numbering_unaffected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """新增字段不得影响编号规则（非 system 1-based，system 为 None）"""
    msgs = [{"role": "system", "content": "摘要"}] + _messages(server_tool_calls=SERVER_STC, annotations=ANNOTATIONS)
    _patch(monkeypatch, tmp_path, msgs)
    out = asyncio.run(main.get_session_messages("s_hist"))

    assert [m["index"] for m in out["messages"]] == [None, 1, 2]
    assert out["non_system_count"] == 2
