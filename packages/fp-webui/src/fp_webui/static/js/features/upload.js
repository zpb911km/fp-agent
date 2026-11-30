/* ═══════════════════════════════════════════════════════════
   FP WebUI — 文件上传（集散点 inbox：选中即直传 · 气泡进度 · 发送闸门）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { showError, inputEl } from '../ui.js';
import { authXhr } from '../core/http.js';
import { store } from '../core/store.js';

// ── 文件上传（集散点 inbox） ──
// 选中即后台上传，气泡背景随进度铺满；进度跑完（state==='ready'）才允许发送
// ——闸门由 store.uploading 表达，发送路径与 ➤ 的禁用态都读它。
//
// 条目模型（进度必须住在模型里，而不是只写在 DOM 上）：
//   { id, name, size, loaded, state:'uploading'|'ready'|'error', ref, path, xhr }
// _entries 按选定顺序保留到「发送」或「× 移除」，中间不清空。
var _entries = [];
var _seq = 0;

function _findById(id) {
  for (var i = 0; i < _entries.length; i++) if (_entries[i].id === id) return _entries[i];
  return null;
}

function _fmtSize(n) {
  if (!n) return '';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(1) + ' MB';
}

/* 在途条目数 → 状态树。发送闸门的唯一真相：
   失败/取消也必须递减，否则用户会被永久锁在"上传中"，再也发不出消息。 */
function _syncGate() {
  var n = 0;
  for (var i = 0; i < _entries.length; i++) if (_entries[i].state === 'uploading') n++;
  store.setState({ uploading: n });
}

export function isUploading() {
  return store.getState().uploading > 0;
}

/* ── 上传停滞看门狗：闸门不能被一条卡死的连接永久关闭 ──
   为什么不用 xhr.timeout：XHR 的 timeout 量的是**总时长**，慢速链路上的大文件
   会被误杀；这里量的是「多久没有进度事件」——真停滞（掉线、NAT 表项老化、
   服务端半开）时进度事件会彻底停，而 × 是用户唯一的出路，不该指望他自己发现。 */
var STALL_MS = 120000;
var WATCH_MS = 5000;
var _watchdog = null;

function _ensureWatchdog() {
  if (_watchdog) return;
  _watchdog = setInterval(_tickWatchdog, WATCH_MS);
}

function _tickWatchdog() {
  var now = Date.now();
  var active = false;
  for (var i = 0; i < _entries.length; i++) {
    var e = _entries[i];
    if (e.state !== 'uploading') continue;
    active = true;
    if (now - (e.lastTick || now) < STALL_MS) continue;
    // 先转 error 再 abort：abort 的 reject 是异步的，若状态还留着 uploading，
    // catch 会把它当成「用户点了 ×」而把气泡整个摘掉（用户看不到失败原因）。
    var x = e.xhr;
    e.state = 'error';
    e.xhr = null;
    try { if (x) x.abort(); } catch (e2) {}
    _paintEntry(e);
    showError('上传超时：' + e.name + '（网络停滞，点 × 移除后重选）');
  }
  if (active) _syncGate();
  if (!active && _watchdog) { clearInterval(_watchdog); _watchdog = null; }
}

export function onFileInputChange(ev) {
  var files = ev.target.files || [];
  for (var i = 0; i < files.length; i++) uploadFile(files[i]);
  ev.target.value = '';  // 允许重复选择同一文件
}

/* 上传一个文件到 inbox。返回 Promise：成功 resolve 服务端响应（含 ref），
   失败 resolve null —— **不 reject**，因为 UI 主路径（选文件）不关心返回值，
   reject 会变成 unhandledrejection 噪声；诊断模块（core/diag）靠 null 判定失败。 */
export function uploadFile(file) {
  var entry = {
    id: 'f' + (++_seq),
    name: file.name || 'file',
    size: file.size || 0,
    loaded: 0,
    state: 'uploading',
    ref: '',
    path: '',
    xhr: null,
    lastPct: -1,
    lastTick: Date.now()
  };
  _entries.push(entry);
  _renderBar();   // 气泡立刻出现，不等服务端返回
  _syncGate();
  _ensureWatchdog();

  var fd = new FormData();
  fd.append('file', file, entry.name);
  var req = authXhr('/api/files', {
    method: 'POST',
    body: fd,
    onProgress: function (loaded, total) { _onProgress(entry, loaded, total); }
  });
  entry.xhr = req.xhr;

  return req.promise
    .then(function (res) {
      if (!res.ok) throw new Error((res.data && res.data.detail) || ('上传失败 HTTP ' + res.status));
      entry.state = 'ready';
      entry.ref = res.data.ref;
      entry.path = res.data.path;
      entry.loaded = entry.size;
      entry.xhr = null;
      _paintEntry(entry);
      _syncGate();
      return res.data;
    })
    .catch(function (e) {
      // '已取消' 只来自 × 的手动 abort（看门狗已自行把条目转 error，走下面分支）；
      // 用户点 × 时 _dropEntry 已把条目摘掉，故这里按状态区分，别看错误串
      if (e.message === '已取消') {
        if (entry.state === 'uploading') _dropEntry(entry);
        return null;
      }
      // 401 已由 authXhr 弹出登录遮罩，不再叠加一条错误提示
      if (e.message !== '未授权') showError('上传失败: ' + e.message);
      entry.state = 'error';
      entry.xhr = null;
      _paintEntry(entry);
      _syncGate();
      return null;
    });
}

function _onProgress(entry, loaded, total) {
  if (entry.state !== 'uploading') return;
  if (total > 0) entry.size = total;   // lengthComputable 时以服务端/浏览器报的总长为准
  entry.loaded = loaded;
  entry.lastTick = Date.now();   // 喂看门狗：有进度事件就是还活着（必须在提前 return 之前）
  var pct = entry.size ? Math.min(99, Math.floor(loaded / entry.size * 100)) : -1;
  // 整数百分比没变就不碰 DOM：进度事件每秒几十次，每次都写样式会让
  // 过渡动画反复重启（表现为"抖"），也白吃 GC
  if (pct === entry.lastPct) return;
  entry.lastPct = pct;
  _paintEntry(entry);
}

function _paintEntry(entry) {
  var el = document.querySelector('.pending-file[data-fid="' + entry.id + '"]');
  if (!el) return;
  var pct;
  if (entry.state === 'ready') pct = 100;
  else if (entry.state === 'error') pct = 0;
  else pct = entry.size ? Math.min(99, Math.floor(entry.loaded / entry.size * 100)) : 0;

  // 长度不可知（老浏览器 / 被代理改写）→ 退化成"爬坡"动画，而不是假装 0%
  el.classList.toggle('is-indeterminate', entry.state === 'uploading' && !entry.size);
  el.classList.toggle('is-ready', entry.state === 'ready');
  el.classList.toggle('is-error', entry.state === 'error');
  el.style.setProperty('--p', pct + '%');

  var nameEl = el.querySelector('.pf-name');
  if (nameEl) nameEl.textContent = (entry.state === 'error' ? '⚠️ ' : '📄 ') + entry.name;
  var pctEl = el.querySelector('.pf-pct');
  if (pctEl) {
    pctEl.textContent = entry.state === 'uploading'
      ? (entry.size ? pct + '%' : '…')
      : (entry.state === 'error' ? '失败' : '');
  }
  el.title = entry.state === 'ready'
    ? entry.path
    : entry.state === 'error'
      ? '上传失败：' + entry.name + '（点 × 移除后重选）'
      : '上传中… ' + (_fmtSize(entry.loaded) || '0 B') + ' / ' + (_fmtSize(entry.size) || '?');
}

/* 只补新条目、只删已移除的条目——整块 innerHTML 重绘会把正在走的
   CSS 过渡掐断（本仓 .pending-file 的填充就是靠过渡平滑的）。 */
function _renderBar() {
  var bar = document.getElementById('pendingFiles');
  if (!bar) return;
  if (!_entries.length) { bar.hidden = true; bar.innerHTML = ''; return; }
  bar.hidden = false;
  for (var i = 0; i < _entries.length; i++) {
    var e = _entries[i];
    if (bar.querySelector('.pending-file[data-fid="' + e.id + '"]')) continue;
    var el = document.createElement('span');
    el.className = 'pending-file';
    el.dataset.fid = e.id;
    el.innerHTML = '<span class="pf-name"></span><span class="pf-pct"></span>' +
      '<button class="pending-file-x" data-fid="' + e.id + '" ' +
      'aria-label="移除文件" type="button">×</button>';
    bar.appendChild(el);
    _paintEntry(e);
  }
  var live = bar.querySelectorAll('.pending-file');
  for (var j = 0; j < live.length; j++) {
    if (!_findById(live[j].dataset.fid)) live[j].remove();
  }
}

function _dropEntry(entry) {
  var i = _entries.indexOf(entry);
  if (i >= 0) _entries.splice(i, 1);
  var el = document.querySelector('.pending-file[data-fid="' + entry.id + '"]');
  if (el) el.remove();
  var bar = document.getElementById('pendingFiles');
  if (bar && !_entries.length) { bar.hidden = true; bar.innerHTML = ''; }
  _syncGate();
}

// 粘贴截图/文件直传（截图场景主通道）
inputEl.addEventListener('paste', function (ev) {
  var items = (ev.clipboardData && ev.clipboardData.items) || [];
  var picked = false;
  for (var i = 0; i < items.length; i++) {
    if (items[i].kind === 'file') {
      var f = items[i].getAsFile();
      if (f) { uploadFile(f); picked = true; }
    }
  }
  if (picked) ev.preventDefault();
});

/* ── 移除按钮：事件委托（原内联 onclick 在全局作用域求值，
   ESM 化后 removePendingFile 不再是 window 符号 → 点击即 ReferenceError。
   改为容器委托：容器静态存在于 index.html，innerHTML 重绘不掉监听。）
   上传中点 × = 取消上传（abort 在途 XHR）；已落盘的副本留在集散点不回收
   （都是副本，宁可多占不误删）。 */
document.getElementById('pendingFiles').addEventListener('click', function (e) {
  var btn = e.target.closest('.pending-file-x');
  if (!btn) return;
  var entry = _findById(btn.dataset.fid);
  if (!entry) return;
  if (entry.state === 'uploading' && entry.xhr) {
    try { entry.xhr.abort(); } catch (e2) {}
  }
  _dropEntry(entry);
});

/* ── compose.js 的待发文件出口 ──────────────────────────────
   hasPendingFiles() 判存在（只认已就绪的：失败的气泡不该能发出去），
   consumePendingRefs() 取引用串并清空这些条目。 */
export function hasPendingFiles() {
  for (var i = 0; i < _entries.length; i++) if (_entries[i].state === 'ready') return true;
  return false;
}

export function consumePendingRefs() {
  var refs = [];
  var keep = [];
  for (var i = 0; i < _entries.length; i++) {
    if (_entries[i].state === 'ready') refs.push(_entries[i].ref);
    else keep.push(_entries[i]);
  }
  if (!refs.length) return '';
  _entries = keep;
  _renderBar();
  _syncGate();
  return refs.join(' ');
}
