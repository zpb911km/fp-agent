"""历史渲染：role=system 的消息默认折叠，只占一行（点头部展开）。

背景（真实反馈）：消息列表里的 system 提示词（compact 摘要、原始 system prompt、
人格设定、repair 合成消息）**全展开**渲染，一条就上千字，把真正的问答挤出屏幕，
翻历史得先划过一整屏机器话。改成折叠卡片：折叠态只有一行
「▸ System + 预览 + 字数」，点击头部（或 Enter/Space）展开。

断言口径（每条都查 DOM 树本身，不查"元素存在"这种空壳条件）：
  · 默认折叠   → html 上有 .collapsed，且 .sys-body 真实不可见（to_be_hidden）
  · 预览       → 超过 SYS_PREVIEW_MAX 的正文被截断成 …（不能把全文塞进一行）
  · 交互       → 点击/键盘后可见，aria-expanded 同步；再点收起
零真实 LLM 调用：历史用假数据直接喂 renderHistoryMessages（与工具行嵌套用例同法）。
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

# 一条长 system（模拟 compact 摘要 / 人格设定）：远超预览上限
_SYS_BODY = "以下是压缩后的对话历史摘要（省略了 84 条早期消息）：" + "用户与助手讨论了 webui 的折叠交互。" * 40
_TAIL = "摘要结尾标记-END"


def _render_js():
    """把假历史画进消息容器（绕开网络：不需要真会话、不触 LLM）。"""
    return """async (messages) => {
        const mod = await import('/static/js/components/history.js');
        const c = document.getElementById('messagesContainer');
        c.innerHTML = '';
        mod.renderHistoryMessages('sid-probe', messages);
        return true;
    }"""


_HISTORY = [
    {"role": "system", "content": _SYS_BODY + _TAIL, "index": None},
    {"role": "user", "content": "开始吧", "index": 1},
    {"role": "assistant", "content": "好的。", "index": 2},
]


def _state(pg):
    return pg.evaluate(
        """() => {
            const card = document.querySelector('.sys-msg');
            if (!card) return null;
            const head = card.querySelector('.sys-head');
            const body = card.querySelector('.sys-body');
            const preview = card.querySelector('.sys-preview');
            return {
                collapsed: card.classList.contains('collapsed'),
                bodyVisible: !!(body && body.offsetParent !== null && body.getBoundingClientRect().height > 0),
                bodyText: body ? body.textContent : '',
                previewText: preview ? preview.textContent : '',
                countText: (card.querySelector('.sys-count') || {}).textContent || '',
                ariaExpanded: head ? head.getAttribute('aria-expanded') : null,
                // 折叠态整张卡片的高度：必须是一行量级（< 80px），否则"折叠"名存实亡
                cardHeight: card.getBoundingClientRect().height,
            };
        }"""
    )


def test_system_message_collapsed_by_default(page):
    """system 卡片默认折叠：正文不可见、只留一行摘要 + 字数。"""
    page.evaluate(_render_js(), _HISTORY)
    st = _state(page)
    assert st is not None, "没有渲染出 .sys-msg 卡片"
    assert st["collapsed"], "system 卡片默认不是折叠态"
    assert st["ariaExpanded"] == "false", f"折叠态的 aria-expanded 应为 false，实为 {st['ariaExpanded']}"
    assert not st["bodyVisible"], "折叠态下 .sys-body 仍然可见（CSS 折叠没生效）"
    assert st["cardHeight"] < 80, f"折叠态卡片高 {st['cardHeight']:.0f}px，不像一行"

    # 预览必须是截断后的单行，不能把全文塞进 header
    assert st["previewText"].endswith("…"), f"长正文的预览没有截断：{st['previewText'][:80]!r}"
    assert _TAIL not in st["previewText"], "预览里出现了正文结尾 —— 折叠态等于把全文漏了出来"
    assert len(st["previewText"]) <= 61, f"预览长度 {len(st['previewText'])} 超出单行上限"

    # 字数：直观告诉用户"这里面藏了多少东西"（长度口径 = 原文字符数）
    expect(page.locator(".sys-msg .sys-count")).to_have_text(f"{len(_SYS_BODY + _TAIL)} 字")


def test_system_message_expands_on_head_click(page):
    """点头部展开全文；再点收起（Enter/Space 等价）。"""
    page.evaluate(_render_js(), _HISTORY)
    head = page.locator(".sys-msg .sys-head")
    expect(head).to_be_visible()

    head.click()
    st = _state(page)
    assert not st["collapsed"], "点击后仍是折叠态"
    assert st["ariaExpanded"] == "true", "展开后 aria-expanded 应为 true"
    assert st["bodyVisible"], "展开后正文仍不可见"
    assert _TAIL in st["bodyText"], "展开后正文内容不完整"

    head.click()
    st = _state(page)
    assert st["collapsed"], "再次点击后没有收起"
    assert not st["bodyVisible"], "收起后正文仍然可见"

    # 键盘可达：role=button + tabindex 必须真的能用 Enter/Space 切换
    head.focus()
    page.keyboard.press("Enter")
    assert not _state(page)["collapsed"], "Enter 没能展开 system 卡片"
    page.keyboard.press(" ")
    assert _state(page)["collapsed"], "Space 没能收起 system 卡片"


def test_system_card_does_not_disturb_message_index(page):
    """折叠不参与 /back 索引：system 卡片无徽章、无回溯按钮，后续消息编号不变。"""
    page.evaluate(_render_js(), _HISTORY)
    assert page.locator(".sys-msg .msg-index-badge").count() == 0
    assert page.locator(".sys-msg .backtrack-btn").count() == 0
    badges = page.evaluate(
        """() => [...document.querySelectorAll('[data-fp-history] .msg-index-badge')]
                   .map(b => b.textContent)"""
    )
    assert badges == ["#1", "#2"], f"user/assistant 的编号被 system 卡片干扰了：{badges}"
