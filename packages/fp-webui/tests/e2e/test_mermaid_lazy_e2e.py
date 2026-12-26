"""回归：mermaid 按需懒加载——无图不下载，有图才渲染，拿不到就降级为代码块。

由来（2026-12-27）：mermaid.min.js 2.7MB，原先是 index.html 里的 `<script defer>`，
**阻塞 DOMContentLoaded** → 前端 module 全体等它 → CDN 一慢整个页面卡在登录遮罩后。
改懒加载后必须同时钉住三件事，少一件这次修复就会悄悄退化：

1. 普通对话（绝大多数）**一次都不请求**那 2.7MB；
2. 真出现 ```mermaid 代码块时图能渲染出来（别为了快把功能改没了）；
3. 脚本拿不到（离线/文件缺失）时**静默降级为代码块**，不报错、不空白。

只测「有没有发请求」是不够的：那不区分「懒加载」和「功能被删」。故三条一起。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.e2e

_MERMAID_MD = "看图：\n\n```mermaid\ngraph TD;\nA[起点]-->B[终点];\n```\n\n完毕。"


def _isolate(page):
    """打空历史桩 + 清容器：断言与「服务器里恰好有什么会话」无关。"""
    page.route(
        "**/api/sessions/*/messages*",
        lambda route: route.fulfill(status=200, content_type="application/json", body='{"messages": []}'),
    )
    page.wait_for_timeout(800)
    page.evaluate("() => { const el = document.getElementById('messagesContainer'); if (el) el.innerHTML = ''; }")


def _say(page, text):
    for ev in (
        {"type": "llm_start"},
        {"type": "chunk", "content": text},
        {"type": "llm_end", "content": text},
        {"type": "done", "final_content": text, "non_system_count": 2},
    ):
        page.evaluate("e => window.__fp_dispatch(e)", ev)
        page.wait_for_timeout(60)


def _mermaid_requests(page):
    seen: list[str] = []
    page.on("request", lambda r: seen.append(r.url) if "mermaid.min.js" in r.url else None)
    return seen


def test_plain_message_never_downloads_mermaid(page):
    seen = _mermaid_requests(page)
    _isolate(page)
    _say(page, "就是一段普通回复，没有任何图。")
    page.wait_for_timeout(900)  # 超过 mermaid.js 的 60ms 去抖 + 余量
    assert page.locator(".assistant-msg .msg-content").count() >= 1
    assert seen == [], f"没有图却下载了 2.7MB 的 mermaid：{seen}"


def test_mermaid_block_renders_svg(page):
    seen = _mermaid_requests(page)
    _isolate(page)
    _say(page, _MERMAID_MD)
    svg = page.locator(".mermaid svg")
    svg.first.wait_for(state="visible", timeout=15000)
    assert seen, "有图却没去取 mermaid 库——懒加载把功能改没了"


def test_mermaid_unavailable_degrades_to_code_block(page, errlog):
    """离线：拦掉 vendor 脚本 → 原样退回代码块，不留空 div、不抛未捕获异常。"""
    page.route("**/static/vendor/mermaid.min.js", lambda route: route.abort())
    _isolate(page)
    _say(page, _MERMAID_MD)
    code = page.locator(".assistant-msg pre code.language-mermaid")
    code.first.wait_for(state="attached", timeout=15000)
    assert "graph TD" in code.first.inner_text()
    assert page.locator(".mermaid").count() == 0, "降级后仍留着空的 .mermaid 容器"
    assert errlog["pageerror"] == [], f"降级路径抛了未捕获异常：{errlog['pageerror']}"
