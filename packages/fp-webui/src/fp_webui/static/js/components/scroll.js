/* ═══════════════════════════════════════════════════════════
   FP WebUI — 视口
   跟随式滚底 + 输入框自适应（顶层挂 messagesEl scroll 监听）
   从 ui.js 按职责拆分（组件模块化），2026-11-08
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { messagesEl } from './state.js';

// ── 跟随式滚底 ──
// 只有当用户本就贴近底部时才自动跟随（距底 <80px 视为贴底）；
// 上滑阅读历史即解除跟随，下滑回贴底部自动恢复。
// 「视图重置」类场景（加载历史/切会话/回溯/发送消息/启动）传 force=true 强制滚。
var FOLLOW_THRESHOLD_PX = 80;
var _followBottom = true;

function _isNearBottom() {
  return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < FOLLOW_THRESHOLD_PX;
}

messagesEl.addEventListener('scroll', function() {
  _followBottom = _isNearBottom();
});

export function scrollToBottom(force) {
  if (!force && !_followBottom) return;
  requestAnimationFrame(function() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  });
}

/* ── 输入框自适应高度 ────────────────────────────────────────
   · 上限只由 CSS max-height（.input-field）决定：JS 不再自己算一遍
     上限。旧实现 `parseFloat(getComputedStyle(el).maxHeight)` 在
     max-height 写成 `min(240px, 40dvh)`（或 any 非纯 px 值）时拿到
     NaN，被静默兜成 160，于是"框多高"和"是否溢出"各有一套真相，
     判断失真。现在 height 直接写内容真实高度，封顶交给浏览器。
   · 是否溢出只看渲染结果 scrollHeight > clientHeight，不看自算值。
   · 已封顶时立刻返回、不碰 scrollTop：用户滚到哪儿就停在哪儿，
     不再每敲一个字贴底一次（移动端表现为"一滚就弹回"）。 */
export function autoResize(el) {
  var prevTop = el.scrollTop;
  var wasAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 2;

  el.style.height = 'auto';                 // 先塌陷，量的才是内容真实高度
  el.style.height = el.scrollHeight + 'px'; // 封顶交给 CSS max-height（见上）

  // 塌陷这一步必然把 scrollTop 夹回 0：贴底就跟随光标贴底，
  // 否则还原用户拖到的位置（不还原=长草稿里一敲字就弹回顶部）。
  if (el.scrollHeight > el.clientHeight + 1) {
    el.scrollTop = wasAtBottom ? el.scrollHeight : prevTop;
  }
}

/* ── 安卓：聚焦输入框的竖向拖动被"编辑手势"抢走 ──────────────
   症状：草稿行数多到框装了不下，手指在框内上下拖，内容纹丝不动。
   原因是 Chromium 的手势仲裁：textarea 一旦聚焦就进入编辑态，落在
   文字上的竖拖被判成"拖光标/扩选区"，原生滚动压根不启动；
   touch-action: pan-y 只表示"允许 pan"，不参与这个优先级仲裁，所以
   改 CSS 治不好。
   兜底：只在内容确实溢出时启用，且**先看浏览器有没有滚**——
   · 浏览器滚了（快速甩动时仲裁可能判成 pan）→ 不插手；
   · 浏览器没滚（scrollTop 纹丝不动）→ 认定编辑手势赢了：把 readOnly
     打开让元素退出编辑态，按手指位移自己写 scrollTop，松手还原
     readOnly 与选区。点按（位移 < 6px）全程不作干预，定位光标不受影响。 */
export function bindTouchScroll(el) {
  if (!el || el.__fpTouchScroll) return;
  el.__fpTouchScroll = true;

  var startY = 0, startTop = 0, mode = null;   // null | 'undecided' | 'native' | 'manual'
  var selS = 0, selE = 0, hadReadOnly = false;

  function overflowing() { return el.scrollHeight > el.clientHeight + 1; }

  function onStart(ev) {
    mode = null;
    if (ev.touches.length !== 1 || !overflowing()) return;
    startY = ev.touches[0].clientY;
    startTop = el.scrollTop;
    selS = el.selectionStart;
    selE = el.selectionEnd;
    hadReadOnly = el.readOnly;
    mode = 'undecided';
  }

  function onMove(ev) {
    if (!mode || mode === 'native') return;
    var y = ev.touches[0].clientY;

    if (mode === 'undecided') {
      if (Math.abs(y - startY) < 6) return;        // 还可能是点按
      if (el.scrollTop !== startTop) { mode = 'native'; return; }  // 浏览器接管了
      mode = 'manual';                             // 编辑手势赢了 → 自己接管
      if (!hadReadOnly) el.readOnly = true;        // 退出编辑态，拖动才不被重画光标
    }
    el.scrollTop = startTop - (y - startY);
  }

  function onEnd() {
    if (mode === 'manual') {
      if (!hadReadOnly) el.readOnly = false;
      try {
        if (document.activeElement === el) el.setSelectionRange(selS, selE);
      } catch (e) { /* 元素已失焦，忽略 */ }
    }
    mode = null;
  }

  el.addEventListener('touchstart', onStart, { passive: true });
  el.addEventListener('touchmove', onMove, { passive: true });
  el.addEventListener('touchend', onEnd, { passive: true });
  el.addEventListener('touchcancel', onEnd, { passive: true });
}

// iOS 输入框 focus 时不自动缩放（已在 meta 中 user-scalable=no）
export function handleInputFocus() {
  // 某些 Android 浏览器需要额外处理
}

