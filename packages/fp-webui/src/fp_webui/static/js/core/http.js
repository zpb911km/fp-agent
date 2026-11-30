/* ═══════════════════════════════════════════════════════════
   FP WebUI — 认证与带鉴权的请求
   从 ui.js（认证四件套 + AUTH_KEY）与 app.js（withAuth/authFetch）
   下沉，用于消除 ui → app 的反向依赖（原仅 3 个符号，见
   ESM_AUDIT.md §3.2 / §7 循环依赖解法 1）。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

export const AUTH_KEY = 'webui_token';

export function getToken() {
  return sessionStorage.getItem(AUTH_KEY) || '';
}

export function setToken(t) {
  sessionStorage.setItem(AUTH_KEY, t);
}

export function clearToken() {
  sessionStorage.removeItem(AUTH_KEY);
}

export function isAuthed() {
  return !!getToken();
}

export function withAuth(opts) {
  opts = opts || {};
  opts.headers = opts.headers || {};
  opts.headers['Authorization'] = 'Bearer ' + getToken();
  return opts;
}

/* 401 时的 UI 回调（原为 app.js 的 showLogin）。
   core 不许反向依赖 app，故由 app.js 启动时注入。 */
let _onUnauthorized = null;

export function setOnUnauthorized(fn) {
  _onUnauthorized = fn;
}

export async function authFetch(url, opts) {
  var res = await fetch(url, withAuth(opts));
  if (res.status === 401) {
    clearToken();
    if (_onUnauthorized) _onUnauthorized();
    throw new Error('未授权');
  }
  return res;
}

/* ── 带上传进度的鉴权请求（XHR）─────────────────────────────
   为什么不能用 fetch：Fetch API 只暴露 Request.upload 的 stream 管道，
   没有 progress 事件——「气泡背景随上传进度铺满」这种需求在 fetch 下
   根本拿不到分子/分母。XMLHttpRequest 的 upload.onprogress 是唯一可行解。

   与 authFetch 同族：注入 Authorization、把 401 归一成
   clearToken + _onUnauthorized + reject('未授权')（否则上传路径掉 token
   时静默失败，用户只会看到气泡卡住）。

   返回 { xhr, promise }：xhr 交回调用方 = 气泡上的 × 能把在途上传 abort 掉。
   opts.onProgress(loaded, total)：total=0 表示长度不可知（调用方退化为
   不确定态；老浏览器/被代理改写都会走到）。
   promise resolve {ok, status, data}，网络错误/取消/401 reject。 */
export function authXhr(url, opts) {
  opts = opts || {};
  var xhr = new XMLHttpRequest();
  var promise = new Promise(function (resolve, reject) {
    xhr.open(opts.method || 'POST', url, true);
    // 不设 Content-Type：multipart 的 boundary 必须由浏览器自己生成
    xhr.setRequestHeader('Authorization', 'Bearer ' + getToken());
    if (opts.onProgress) {
      xhr.upload.onprogress = function (ev) {
        opts.onProgress(ev.loaded, ev.lengthComputable ? ev.total : 0);
      };
    }
    xhr.onload = function () {
      if (xhr.status === 401) {
        clearToken();
        if (_onUnauthorized) _onUnauthorized();
        reject(new Error('未授权'));
        return;
      }
      var data = null;
      try { data = JSON.parse(xhr.responseText); } catch (e) { data = null; }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, data: data });
    };
    xhr.onerror = function () { reject(new Error('网络错误')); };
    xhr.onabort = function () { reject(new Error('已取消')); };
    xhr.send(opts.body || null);
  });
  return { xhr: xhr, promise: promise };
}
