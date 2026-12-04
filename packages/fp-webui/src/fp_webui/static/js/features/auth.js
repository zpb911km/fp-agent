/* ═══════════════════════════════════════════════════════════
   FP WebUI — 登录（遮罩/token/初始化触发）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { setToken } from '../core/http.js';
import { initApp } from './bootstrap.js';
import { stopHealthPoll } from './healthpoll.js';

// ── 登录 ──
export function showLogin() {
  stopHealthPoll();   // 遮罩亮起 = 没有可信徽章值可更新，先停表（登录成功由 initApp 重启）
  document.getElementById('authOverlay').style.display = 'flex';
  document.getElementById('authInput').value = '';
  document.getElementById('authError').classList.remove('show');
  document.getElementById('authBtn').disabled = false;
  setTimeout(function() { document.getElementById('authInput').focus(); }, 100);
}

export function hideLogin() {
  document.getElementById('authOverlay').style.display = 'none';
}

export async function doLogin(token) {
  if (token === undefined) token = document.getElementById('authInput').value.trim();
  token = token.trim();
  if (!token) return;
  var btn = document.getElementById('authBtn');
  var err = document.getElementById('authError');
  btn.disabled = true;
  err.classList.remove('show');
  try {
    var res = await fetch('/api/auth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: token })
    });
    if (res.ok) {
      setToken(token);
      hideLogin();
      clearFragment();
      initApp();
    } else {
      err.textContent = '⛔ Token 无效，请重试';
      err.classList.add('show');
    }
  } catch (e) {
    err.textContent = '❌ 服务器连接失败';
    err.classList.add('show');
  }
  btn.disabled = false;
}

// ── URL fragment 免输登录：书签/链接带 #token=xxx ──
// fragment 不进 HTTP 请求与服务端日志；登录成功后 replaceState 清掉地址栏，
// 之后 token 落在本标签页 sessionStorage，刷新免输。失败则亮遮罩显错误。
export function tryFragmentLogin() {
  var frag = (location.hash || '').replace(/^#/, '');
  if (!frag) return false;
  var eq = frag.indexOf('=');
  var key = eq === -1 ? frag : frag.slice(0, eq);
  if (key !== 'token') return false;
  var token = eq === -1 ? '' : decodeURIComponent(frag.slice(eq + 1));
  if (!token) return false;
  showLogin();   // 遮罩先亮，错误提示才有处可显
  doLogin(token);
  return true;
}

function clearFragment() {
  try { history.replaceState(null, '', location.pathname + location.search); } catch (e) {}
}