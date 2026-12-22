/* ═══════════════════════════════════════════════════════════
   FP WebUI — 启动装配（登录成功后的唯一入口）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { inputEl } from '../ui.js';
import { applyTheme } from './appearance.js';
import { connectWebSocket } from './ws.js';
import { fetchToolMeta, toolCardCount } from '../core/toolmeta.js';
import { LoadingState } from '../core/spinner.js';
import { startHealthPoll } from './healthpoll.js';
import { bindTouchScroll } from '../components/scroll.js';
import { initAddons } from './addons.js';

// ── 初始化与登录流程 ──

export function initApp() {
  // 遮罩隐藏已在调用点完成（doLogin 路径本就先 hideLogin；
  // 自动登录路径在 app.js DOMContentLoaded 分支补调）——
  // 此处不再 import auth，避免 auth⇄bootstrap 循环依赖。
  // 恢复主题偏好
  var saved = localStorage.getItem('webui_theme');
  if (saved === 'light') applyTheme(true);
  // 光环开关已迁移至 halo-proj addon，由 addon 自行读 localStorage 初始化
  connectWebSocket();
  // 模型徽章改 5s 轮询（用户报「不实时」）：onopen 快照 / reload_done 只覆盖
  // 有事件的时刻，模型经别的路径变化时徽章会停在旧值 —— 见 healthpoll.js 文件头。
  startHealthPoll();
  // 场景③收口：首屏启动占位到 app 可交互（启动装配完成）即结束，
  // 不依赖 ws 连通（ws 挂掉时整页仍可用）；onopen 的 hidePage 为幂等兜底。
  // 返工①：hidePage 撤占位前先给主区接力行内占位——否则 hidePage→connected→
  // fetchSessionHistory 行内 show 之间的窗口里 messagesContainer 真空，
  // components.css 的 :empty::after 空态文本抢跑（用户报的"先见空态后见 spinner"）。
  // connected 分支拉历史则由 fetchSessionHistory 幂等接管；不拉则显式 hide 收场。
  var mainArea = document.getElementById('messagesContainer');
  if (mainArea) LoadingState.show(mainArea, '加载会话内容…');
  LoadingState.hidePage();
  // 工具卡元信息：必须在登录后拉（/api/ui/schema 需鉴权，启动时
  // 尚无 token 会 401）。成功后参数区由后端元信息驱动渲染。
  fetchToolMeta().then(function (ok) {
    if (ok) console.info('[ToolMeta] 工具卡元信息已加载:', toolCardCount(), '个');
  });
  // 客户端插件（addons）：清单 /api/addons 同样要鉴权，故在这里（登录后
  // 唯一入口）拉起宿主管理器。它自己发现三来源、按 localStorage 开关
  // 逐个 import client/ 并 activate；失败只记在面板里，绝不影响主应用。
  try { initAddons(); } catch (e) { console.warn('[addons] 宿主管理器启动失败:', e); }
  // 安卓手势仲裁兜底：聚焦输入框里手指竖拖会被判成拖光标/扩选区，
  // 原生滚动不启动（详见 components/scroll.js · bindTouchScroll）。
  bindTouchScroll(inputEl);
  inputEl.focus();
}
