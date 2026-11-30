/* ═══════════════════════════════════════════════════════════
   FP WebUI — Markdown 渲染
   marked/DOMPurify/katex/mermaid 容器组装
   文件引用气泡（[filehub:...] → 空心/填充/实心下载气泡）已拆到
   components/fileref.js；这里只 re-export，保持 messages.js 的
   import 面不变（避免为一个纯搬家改 3 处调用方）。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { escapeHtml } from './util.js';
import { renderFileRefs } from './fileref.js';

export { renderFileRefs };

// ── 消息渲染 ──

export function renderMarkdown(content) {
  return renderFileRefs(_renderMarkdownBase(content));
}

function _renderMarkdownBase(content) {
  if (!content) return '';
  if (typeof marked === 'undefined') {
    return escapeHtml(content).replace(/\n/g, '<br>');
  }
  try {
    var html = marked.parse(content, { breaks: true, gfm: true });
    // DOMPurify 清洗 HTML，移除恶意标签/属性
    if (typeof DOMPurify !== 'undefined') {
      html = DOMPurify.sanitize(html);
    } else {
      // DOMPurify 不可用时，降级到 escapeHtml（牺牲格式保安全）
      return escapeHtml(content).replace(/\n/g, '<br>');
    }
    // 包裹所有 <table> 使其可横向滚动
    html = html.replace(/<table>/g, '<div class="table-wrapper"><table>');
    html = html.replace(/<\/table>/g, '</table></div>');
    // mermaid 代码块 → 图形容器（交由 mermaid.js 渲染；src 已由 marked 转义，安全）
    html = html.replace(
      /<pre><code class="language-mermaid">([\s\S]*?)<\/code><\/pre>/g,
      function (_, src) { return '<div class="mermaid">' + src + '</div>'; }
    );
    return html;
  } catch (e) {
    return escapeHtml(content);
  }
}

export function renderMath(root) {
  if (typeof renderMathInElement === 'undefined') return;
  try {
    renderMathInElement(root || document, {
      delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '$', right: '$', display: false }
      ],
      throwOnError: false,
      macros: { '\\R': '\\mathbb{R}', '\\N': '\\mathbb{N}', '\\Z': '\\mathbb{Z}' }
    });
  } catch (e) {}
}
