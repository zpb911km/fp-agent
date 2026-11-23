"""会话卡片二级菜单的 pwd 行：`cwd` 字段经 /api/sessions 与 /api/sessions/search 下发。

契约分两层：
  1. 后端：``meta.cwd``（会话创建时的工作目录，fp-core 落盘）原样透传给前端，
     老会话没记 cwd → 空串（前端据此不渲染该行，不造数据）；
  2. 前端：sessions.js 把它渲染成 meta 首行 ``📁 <路径> pwd``，
     **长路径不截断**（.sim-row-pwd 覆盖 ellipsis，允许任意位置折行）。

此处只验第 1 层；第 2 层是 DOM/CSS，见 tests/e2e。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fp_webui import main


class _Sessions:
    def __init__(self, *, listed=None, results=None):
        self._listed = listed or {}
        self._results = results or []

    def list(self):
        return self._listed

    def search(self, query: str, *, limit: int = 30):
        return self._results


def _patch(monkeypatch, sessions, current="s_cur"):
    fake = SimpleNamespace(
        ctl=SimpleNamespace(sessions=sessions),
        run=SimpleNamespace(status=SimpleNamespace(session_id=current)),
    )
    monkeypatch.setattr(main, "portal", fake)

    async def _noop() -> None:
        return None

    monkeypatch.setattr(main, "ensure_agent", _noop)


_LONG_CWD = "/home/zpb/codes/AI/agent/packages/fp-webui/src/fp_webui/static/js/features"


def test_list_sessions_carries_cwd(monkeypatch):
    _patch(
        monkeypatch,
        _Sessions(
            listed={
                "s_1": {
                    "summary": "改 webui",
                    "message_count": 3,
                    "created": "2026-11-23 18:33:16",
                    "updated": "2026-11-23 18:40:00",
                    "cwd": _LONG_CWD,
                }
            }
        ),
    )
    out = asyncio.run(main.list_sessions())
    assert out["sessions"][0]["cwd"] == _LONG_CWD


def test_list_sessions_cwd_empty_when_missing(monkeypatch):
    """老会话（早期版本没记 cwd）→ 空串，前端不渲染该行。"""
    _patch(
        monkeypatch,
        _Sessions(listed={"s_old": {"summary": "老会话", "message_count": 5}}),
    )
    out = asyncio.run(main.list_sessions())
    assert out["sessions"][0]["cwd"] == ""


def test_search_sessions_carries_cwd(monkeypatch):
    """同一张卡片两种来源（列表/搜索），字段不许漂。"""
    _patch(
        monkeypatch,
        _Sessions(
            results=[
                {
                    "id": "s_1",
                    "meta": {"summary": "改 webui", "message_count": 3, "cwd": _LONG_CWD},
                    "updated": "2026-11-23 18:40:00",
                    "snippets": [],
                }
            ]
        ),
    )
    out = asyncio.run(main.search_sessions("webui"))
    assert out["results"][0]["cwd"] == _LONG_CWD
