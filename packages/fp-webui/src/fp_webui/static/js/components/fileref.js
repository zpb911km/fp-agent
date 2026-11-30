/* ═══════════════════════════════════════════════════════════
   FP WebUI — 文件引用气泡（集散点下载：空心 → 填充 → 实心）
   从 markdown.js 按职责拆出：消息渲染只管 markdown，文件气泡的三态
   与下载进度/内存标记是另一件事，混在一起会让两边的状态都藏不住。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { escapeHtml } from './util.js';
import { getToken } from '../core/http.js';

// 协议相对格式（跨平台稳定），物理路径由服务端按本机集散点解析：
//   [filehub:inbox/<name>] / [filehub:outbox/<name>]（也接受 [file:...] 简写）
var RE_FILE_REF = /\[file(?:hub)?:(inbox|outbox)\/([^\]\r\n]+?)\]/g;

// ── 三个内存态集合（本标签页内有效，刷新即清空）──
// 需求明确"已下载是内存状态，无需探测文件"：不查磁盘、不额外打接口，
// 只记这一次浏览里用户点过并成功落盘的文件。
var _done = new Set();      // key → 已下载过（实心气泡）
var _missing = new Set();   // key → 404 过（集散点里没了：覆盖/清理）
var _inflight = new Map();  // key → 0..1 进度；null = 长度不可知（不确定态）

function _key(box, name) { return box + '/' + name; }

/* 渲染一处引用为气泡。状态在集合里 → 重绘（切会话回来、流式重渲染、
   历史刷新）后依然是空心/实心，不需要把状态挂在 DOM 上。 */
export function renderFileRefs(html) {
  return html.replace(RE_FILE_REF, function (_, box, name) {
    var key = _key(box, name);
    var miss = _missing.has(key);
    var filling = _inflight.has(key);
    var done = _done.has(key);
    var p = _inflight.get(key);
    var pct = _pctOf(p, filling, done, miss);
    var cls = 'file-ref';
    if (miss) cls += ' file-ref-missing';
    else if (filling) cls += ' file-ref-filling' + (typeof p === 'number' ? '' : ' is-indeterminate');
    else if (done) cls += ' file-ref-done';
    return '<a class="' + cls + '" href="#"' +
      ' data-filekey="' + escapeHtml(key) + '"' +
      ' data-filebox="' + escapeHtml(box) + '"' +
      ' data-filename="' + escapeHtml(name) + '"' +
      ' style="--p:' + pct + '%"' +
      ' title="' + escapeHtml(_hint(name, p, filling, done, miss)) + '">' +
      '<span class="fr-label">' + escapeHtml(_label(name, miss)) + '</span></a>';
  });
}

function _pctOf(p, filling, done, miss) {
  if (miss) return 0;
  if (filling) return typeof p === 'number' ? Math.round(p * 100) : 0;
  return done ? 100 : 0;
}

function _label(name, miss) {
  return miss ? '⚠️ ' + name + '（已不存在）' : '📄 ' + name;
}

function _hint(name, p, filling, done, miss) {
  if (miss) return '文件已不存在（可能被覆盖或清理）';
  if (filling) return '下载中…' + (typeof p === 'number' ? ' ' + Math.round(p * 100) + '%' : '');
  if (done) return '已下载（点击可重新下载）';
  return '点击下载 ' + name;
}

// 同一条引用可能出现多次（比如正文和对账卡片各一处）→ 按 key 批量同步
function _forEachBubble(key, fn) {
  var list = document.querySelectorAll('a.file-ref');
  for (var i = 0; i < list.length; i++) {
    if (list[i].getAttribute('data-filekey') === key) fn(list[i]);
  }
}

function _paint(a, key) {
  var miss = _missing.has(key);
  var filling = _inflight.has(key);
  var done = _done.has(key);
  var p = _inflight.get(key);
  var name = a.getAttribute('data-filename') || '';
  a.classList.toggle('file-ref-missing', miss);
  a.classList.toggle('file-ref-filling', !miss && filling);
  a.classList.toggle('is-indeterminate', !miss && filling && typeof p !== 'number');
  a.classList.toggle('file-ref-done', !miss && !filling && done);
  a.style.setProperty('--p', _pctOf(p, filling, done, miss) + '%');
  a.title = _hint(name, p, filling, done, miss);
  var lbl = a.querySelector('.fr-label');
  if (lbl) lbl.textContent = _label(name, miss);
}

function _sync(key) {
  _forEachBubble(key, function (a) { _paint(a, key); });
}

// 进度节流：60ms 一帧足够（CSS 过渡 0.18s 本来就平滑），
// 但结束时（p>=1）必须立刻落地，否则"填满"会晚半拍。
var _lastPaint = {};
function _setProgress(key, p) {
  _inflight.set(key, p);
  var now = Date.now();
  if (typeof p === 'number' && p < 1 && now - (_lastPaint[key] || 0) < 60) return;
  _lastPaint[key] = now;
  _sync(key);
}

function _save(blob, name) {
  var url = URL.createObjectURL(blob);
  var tmp = document.createElement('a');
  tmp.href = url;
  tmp.download = name;
  document.body.appendChild(tmp);
  tmp.click();
  tmp.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
}

async function _download(a) {
  var box = a.getAttribute('data-filebox');
  var name = a.getAttribute('data-filename');
  var key = a.getAttribute('data-filekey') || _key(box, name);
  if (_inflight.has(key)) return;   // 在途：忽略连点（两个流会抢同一气泡的进度）

  _missing.delete(key);
  // 重播动画：先把填充"瞬移"回 0（is-resetting 掐掉过渡），再按进度涨上去。
  // 否则从 100% 直接写 0% 会先看到一段"排空"，像闪了一下。
  _forEachBubble(key, function (b) { b.classList.add('is-resetting'); });
  _setProgress(key, 0);
  requestAnimationFrame(function () {
    _forEachBubble(key, function (b) { b.classList.remove('is-resetting'); });
  });

  try {
    var resp = await fetch('/api/files/download?box=' + encodeURIComponent(box) +
                           '&name=' + encodeURIComponent(name), {
      headers: { 'Authorization': 'Bearer ' + getToken() }
    });
    if (resp.status === 404) throw new Error('404');
    if (!resp.ok) throw new Error('HTTP ' + resp.status);

    var total = parseInt(resp.headers.get('content-length') || '0', 10) || 0;
    var type = resp.headers.get('content-type') || '';
    var blob;
    if (resp.body && resp.body.getReader && total > 0) {
      // 逐块累加 → 气泡按真实字节比例填满（Content-Length 由 FileResponse 给出）
      var reader = resp.body.getReader();
      var chunks = [];
      var loaded = 0;
      for (;;) {
        var r = await reader.read();
        if (r.done) break;
        chunks.push(r.value);
        loaded += r.value.length;
        // 收尾留 1%：真实字节数与 Content-Length 偶有出入（代理改写/压缩），
        // 由最后一帧统一补到 100%，避免"提前满但还在下"
        _setProgress(key, Math.min(0.99, loaded / total));
      }
      blob = new Blob(chunks, { type: type });
    } else {
      // 长度不可知（被代理改写 / 老浏览器无 body reader）→ 不确定态动画，
      // 落地后一次性填满
      _setProgress(key, null);
      blob = await resp.blob();
    }

    _save(blob, name);
    _inflight.delete(key);
    _lastPaint[key] = 0;
    _done.add(key);
    _sync(key);
  } catch (e) {
    _inflight.delete(key);
    _lastPaint[key] = 0;
    if (String(e.message).indexOf('404') !== -1) {
      // 集散点里已无此文件（被覆盖/清理）：虚线告警态，重绘后依然告警
      _missing.add(key);
      _done.delete(key);
      _sync(key);
      return;
    }
    _sync(key);   // 退回点击前的空心/实心态
    _forEachBubble(key, function (b) {
      b.title = '下载失败：' + e.message;
      b.classList.add('file-ref-error');
      setTimeout(function () { b.classList.remove('file-ref-error'); }, 2000);
    });
  }
}

// 文档级委托：消息内容会被整块重绘（innerHTML），单个气泡上的监听活不过一次流式刷帧
document.addEventListener('click', function (ev) {
  var a = ev.target.closest('a.file-ref');
  if (!a) return;
  ev.preventDefault();
  if (a.classList.contains('file-ref-missing')) return;   // 已不存在：不再重试
  _download(a);
});
