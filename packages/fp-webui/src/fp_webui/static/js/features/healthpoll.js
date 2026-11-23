/* ═══════════════════════════════════════════════════════════
   FP WebUI — 模型徽章轮询（GET /api/health · 5s）
   ───────────────────────────────────────────────────────────
   徽章原本只有三条改写路径：WS onopen 的 /api/health 快照、
   reload_done 事件、新建 Agent 的响应。模型若经别的路径变了
   （/model 命令、插件切模型、agent 热重启而页面恰好没重连），
   就没有任何事件可推 —— 徽章停在旧值，用户报的「不实时」
   （diag-20261123-150415）指的正是这个。
   改法：登录后前台每 5s 拉一次 /api/health（白名单端点、免鉴权），
   值变了才写 DOM；页面隐藏即停表（手机端省电、后台定时器本就会被
   浏览器节流），回前台立即补拉一次再恢复计时。
   会话号不在这里改写：它已有权威路径（onopen 快照 + 切会话/reload
   事件），同一事实只留一个出口，避免两处抢写。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { modelBadge } from '../ui.js';

var POLL_MS = 5000;

var _active = false;    // initApp 置真 / stopHealthPoll 置假：登录页不空转
var _timer = null;      // interval 句柄，null = 当前没在轮询
var _inflight = false;  // 上一次 /api/health 还没回来就不再发（后端忙时防堆积）

function pollOnce() {
  if (_inflight) return;
  _inflight = true;
  fetch('/api/health')
    .then(function (r) { return r.json(); })
    .then(function (h) {
      var next = (h && h.agent) || '—';
      if (modelBadge && modelBadge.textContent !== next) {
        modelBadge.textContent = next;
      }
    })
    // 断网/后端重启交给 WS 重连那条路兜底，这里不刷屏
    .catch(function () {})
    .finally(function () { _inflight = false; });
}

function startTimer() {
  if (_timer || !_active || document.hidden) return;
  _timer = setInterval(pollOnce, POLL_MS);
}

function stopTimer() {
  if (!_timer) return;
  clearInterval(_timer);
  _timer = null;
}

/* 去后台停表、回前台补拉（模块只被求值一次，监听器不会重复挂） */
document.addEventListener('visibilitychange', function () {
  if (!_active) return;
  if (document.hidden) { stopTimer(); return; }
  pollOnce();
  startTimer();
});

/** 登录成功后启动：先对一次账（onopen 那次快照可能已过去很久），再进 5s 节拍。 */
export function startHealthPoll() {
  _active = true;
  pollOnce();
  startTimer();
}

/** 登录页/401 后停表：徽章此刻没有可信值可更新，不必再打后端。 */
export function stopHealthPoll() {
  _active = false;
  stopTimer();
}
