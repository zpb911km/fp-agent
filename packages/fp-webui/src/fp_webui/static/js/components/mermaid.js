/* ═══════════════════════════════════════════════════════════
   FP WebUI — Mermaid 渲染（按需懒加载）
   任务图/内嵌图渲染（顶层挂 load 监听 + MutationObserver）
   从 ui.js 按职责拆分（组件模块化），2026-11-08

   2026-12-27 改为懒加载：mermaid.min.js 有 2.7MB，占前端全部渲染库体积的
   八成，而**只有页面里真的出现图**时才需要它。原先它是 index.html 里的
   <script defer>，会阻塞 DOMContentLoaded —— 境外 CDN 一慢，整个前端
   （type=module 天然 defer，要等 DCL）就卡在登录遮罩后面。实测 jsdelivr
   拉这个文件 150s 只到 188KB，e2e 的 page.goto(15s) 逐个超时。
   现在：无图不下载；有图才注入 <script>；加载失败静默降级为代码块。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { initMermaidZoom } from './mermaidzoom.js';

var VENDOR_SRC = '/static/vendor/mermaid.min.js';

var _inited = false; // 库已就绪且 initialize 过
var _loading = null; // 进行中的加载 Promise（并发去重）
var _failed = false; // 加载失败过：不再重试，一律降级
var _watching = false;
var _debounce = null;

/** 按需取库：已就绪→true；失败过→false；否则注入 script 等 onload/onerror。 */
function loadMermaid() {
  if (typeof mermaid !== 'undefined') return Promise.resolve(true);
  if (_failed) return Promise.resolve(false);
  if (_loading) return _loading;
  _loading = new Promise(function (resolve) {
    var s = document.createElement('script');
    s.src = VENDOR_SRC;
    s.onload = function () {
      resolve(typeof mermaid !== 'undefined');
    };
    s.onerror = function () {
      _failed = true; // 离线/文件缺失：降级，不反复重试
      resolve(false);
    };
    document.head.appendChild(s);
  });
  return _loading;
}

/** 降级：把 <div class="mermaid">src</div> 还原成代码块（textContent，不注入 HTML）。 */
function degrade(el) {
  var pre = document.createElement('pre');
  var code = document.createElement('code');
  code.className = 'language-mermaid';
  code.textContent = el.textContent;
  pre.appendChild(code);
  el.replaceWith(pre);
}

function ensureInit() {
  if (_inited) return;
  _inited = true;
  // strict: 标签内 HTML 被转义，防注入（任务描述来自 LLM/用户）
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'default' });
  initMermaidZoom(document.getElementById('messagesContainer') || document.body);
}

function runMermaid() {
  var nodes = document.querySelectorAll('.mermaid:not([data-processed])');
  if (!nodes.length) return; // 无图 → 绝不下载那 2.7MB
  loadMermaid().then(function (ok) {
    if (!ok) {
      nodes.forEach(degrade);
      return;
    }
    ensureInit();
    nodes.forEach(function (el) {
      try {
        mermaid.run({ nodes: [el] }).catch(function () {
          el.setAttribute('data-processed', 'error');
        });
      } catch (e) {
        el.setAttribute('data-processed', 'error');
      }
    });
  });
}

/** 只装观察器，不碰库——首屏没有图时全程零下载。 */
function watch() {
  if (_watching) return;
  _watching = true;
  var container = document.getElementById('messagesContainer') || document.body;
  new MutationObserver(function () {
    if (_debounce) clearTimeout(_debounce);
    _debounce = setTimeout(runMermaid, 60);
  }).observe(container, { childList: true, subtree: true });
  runMermaid();
}

window.addEventListener('load', watch);
if (document.readyState === 'complete') watch();