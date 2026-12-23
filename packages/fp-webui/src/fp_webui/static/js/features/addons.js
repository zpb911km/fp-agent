/* ═══════════════════════════════════════════════════════════
   FP WebUI — addons 宿主管理器（面板 + 加载 + 热开关）
   ───────────────────────────────────────────────────────
   前身是 protocol-draft addon（它自己既是第一份协议草稿、又充当管理器）。
   协议定稿后管理权收回 webui：**发现/加载/开关都是宿主的事**，面板是
   webui 自己的组件（🟣 顶栏 🧩 按钮，紧挨 #themeBtn 左侧）。

   契约（服务端 addon 为 Python 包，前端为 ESM）：
     · 包 = {DATA}/{fetched,public,private}/addons/<name>/
         addon.json   ext 兼容 manifest（唯一注册信息，无状态文件）
         client/      前端：manifest.client.entry（默认 index.js），
                      导出 activate(host) / deactivate(host)（均可缺省）
         server/      服务端（可选）：host.call → POST /api/addons/<name>/rpc/<method>
     · 副作用只许写在 activate 里——同一次页面会话内重复 import() 命中
       模块缓存不重跑模块体，只重跑 activate()；deactivate 必须**完整撤销**
       （热开关会反复调用两者，隐藏不拆 = 泄漏）
     · 开关状态**只**在 localStorage.fp_addons_enabled（服务端没有状态文件）：
       toggle 立即 deactivate()/activate() 热生效，不需要刷新
     · 多标签同步：window 'storage' 事件（同源其他标签改了开关 → 本标签跟着 apply）
     · 禁止 on() 已注册的 WS 事件类型（core/events.js 是单值 Map，会顶掉内置 handler）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { authFetch } from '../core/http.js';

const ROOT = '/addons';
const API_ROOT = '/api/addons';
const ENABLED_KEY = 'fp_addons_enabled'; // { [name]: boolean }

const state = {
  started: false,
  list: [],           // 磁盘清单 [{name, manifest, source, has_server, server_loaded, server_error}]
  loaded: new Map(),  // name -> { mod, host, active }
  errors: new Map(),  // name -> 错误文本
  busy: new Set(),
  fetching: false,
  fetched: false,
  error: null,        // 清单级错误（服务不可达等）
  btn: null,
  panel: null,
};

/* ── 工具 ────────────────────────────────────────────────── */

function readEnabledMap() {
  try {
    const raw = localStorage.getItem(ENABLED_KEY);
    const m = raw ? JSON.parse(raw) : {};
    return m && typeof m === 'object' ? m : {};
  } catch (e) {
    return {};
  }
}

function isEnabled(name) {
  const m = readEnabledMap();
  if (Object.prototype.hasOwnProperty.call(m, name)) return !!m[name];
  return true; // 默认启用（开关初值 = 开，用户关过才关）
}

function setEnabled(name, on) {
  const m = readEnabledMap();
  m[name] = !!on;
  try { localStorage.setItem(ENABLED_KEY, JSON.stringify(m)); } catch (e) { /* 隐私模式 */ }
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

function assetURL(name, rel) {
  return ROOT + '/' + encodeURIComponent(name) + '/'
    + String(rel).split('/').map(encodeURIComponent).join('/');
}

/** 前端入口相对路径（相对 client/）；无 client 部件 → null（纯服务端 addon）。 */
function clientEntry(entry) {
  const m = (entry && entry.manifest) || {};
  const c = m.client;
  if (c && typeof c === 'object' && typeof c.entry === 'string' && c.entry) return c.entry;
  return null;
}

/* ── 样式（自带，不碰 package 的 CSS） ───────────────────── */

const CSS = `
.fp-addon-btn { font-size: 15px; padding: 5px 8px; min-width: 38px; }
.fp-addon-panel {
  position: fixed; z-index: 9000;
  width: min(320px, calc(100vw - 16px));
  display: flex; flex-direction: column;
  max-height: min(62vh, 460px);
  background: var(--bg-primary);
  border: 2px solid var(--border);
  box-shadow: var(--shadow-brutal);
  color: var(--text-primary);
  font-family: inherit; font-size: 12px;
}
.fp-addon-panel[hidden] { display: none; }
.fp-addon-head {
  display: flex; align-items: center; gap: 6px;
  padding: 8px 10px;
  background: var(--bg-secondary);
  border-bottom: 2px solid var(--border);
  font-weight: 700; letter-spacing: 1px; text-transform: uppercase;
  font-size: 10px; color: var(--text-dim); user-select: none;
}
.fp-addon-tag {
  margin-left: auto; font-size: 9px; letter-spacing: 1px;
  color: var(--yellow); border: 1px solid var(--yellow);
  padding: 0 4px; text-transform: none;
}
.fp-addon-list { overflow-y: auto; }
.fp-addon-row {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 10px; min-height: 38px;
  border-bottom: 1px solid var(--border);
}
.fp-addon-row:last-child { border-bottom: none; }
.fp-addon-ico {
  width: 20px; height: 20px; flex: none;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 15px; line-height: 1; object-fit: contain;
}
.fp-addon-name {
  flex: 1; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.fp-addon-name small { color: var(--text-dim); margin-left: 6px; font-size: 10px; }
.fp-addon-row.dim .fp-addon-name { color: var(--text-dim); }
.fp-addon-err { color: var(--red); font-size: 10px; margin-left: 4px; }
.fp-addon-switch {
  flex: none; position: relative;
  width: 34px; height: 18px; padding: 0;
  background: var(--bg-tertiary); border: 1px solid var(--border-strong);
  cursor: pointer; transition: background .12s, border-color .12s;
}
.fp-addon-switch::after {
  content: ''; position: absolute; top: 1px; left: 1px;
  width: 14px; height: 14px; background: var(--text-dim);
}
.fp-addon-switch[aria-checked="true"] { background: var(--accent-soft); border-color: var(--accent); }
.fp-addon-switch[aria-checked="true"]::after { left: 17px; background: var(--accent-hover); }
.fp-addon-switch:disabled { opacity: .35; cursor: not-allowed; }
.fp-addon-foot {
  padding: 6px 10px; font-size: 10px; color: var(--text-dim);
  border-top: 2px solid var(--border); background: var(--bg-secondary);
}
.fp-addon-note { padding: 12px 10px; color: var(--text-dim); line-height: 1.5; }
.fp-addon-note.bad { color: var(--red); }
.fp-addon-note code { color: var(--text-secondary); }
`;

function injectCSS() {
  if (document.getElementById('fp-addon-style')) return;
  const s = document.createElement('style');
  s.id = 'fp-addon-style';
  s.textContent = CSS;
  document.head.appendChild(s);
}

/* ── 顶栏按钮（#themeBtn 左边 = .topbar-right 里 themeBtn 之前） ── */

function mountButton() {
  if (state.btn) { state.btn.hidden = false; return true; }
  const themeBtn = document.getElementById('themeBtn');
  if (!themeBtn || !themeBtn.parentNode) return false;
  const btn = document.createElement('button');
  btn.id = 'fpAddonBtn';
  btn.type = 'button';
  btn.className = 'topbar-btn fp-addon-btn';
  btn.textContent = '🧩';
  btn.title = '插件（addons）';
  btn.setAttribute('aria-label', '插件');
  btn.addEventListener('click', function (e) {
    e.stopPropagation();
    togglePanel();
  });
  themeBtn.parentNode.insertBefore(btn, themeBtn);
  state.btn = btn;
  return true;
}

/* ── 下拉面板 ────────────────────────────────────────────── */

function ensurePanel() {
  if (state.panel) return state.panel;
  const p = document.createElement('div');
  p.className = 'fp-addon-panel';
  p.hidden = true;
  p.setAttribute('role', 'dialog');
  p.setAttribute('aria-label', '插件');
  p.innerHTML = '<div class="fp-addon-head">插件<span class="fp-addon-tag">addons</span></div>'
    + '<div class="fp-addon-list"></div>'
    + '<div class="fp-addon-foot">开关即时生效（前端热卸载）· 服务端代码改动自动热重载</div>';
  document.body.appendChild(p);
  state.panel = p;
  return p;
}

function placePanel() {
  const p = state.panel;
  const b = state.btn;
  if (!p || !b || p.hidden) return;
  const r = b.getBoundingClientRect();
  const w = p.offsetWidth || 320;
  const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
  p.style.top = Math.round(r.bottom + 6) + 'px';
  p.style.left = Math.round(left) + 'px';
}

function togglePanel(force) {
  const p = ensurePanel();
  const show = typeof force === 'boolean' ? force : p.hidden;
  if (!show) { p.hidden = true; return; }
  p.hidden = false;
  placePanel();
  render();
  refresh();               // 每次打开都重拉（内部有并发锁，幂等）
}

function bindGlobalClose() {
  document.addEventListener('click', function (e) {
    const p = state.panel;
    if (!p || p.hidden) return;
    if (p.contains(e.target)) return;
    if (state.btn && state.btn.contains(e.target)) return;
    p.hidden = true;
  }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && state.panel && !state.panel.hidden) state.panel.hidden = true;
  });
  window.addEventListener('resize', placePanel);
}

/* ── server → client 推送（host.on 的订阅表） ─────────────── */
// addon 订阅的事件名两类都收：
//   · 自己服务端 host.emit(name, payload) 发的 addon 事件（addon_event 帧）
//   · core WS 事件（如 model_changed）—— 由 wire.js 转发进来
// 订阅表由宿主持有：**deactivate / 关闭开关时整包清掉**，不让热开关漏监听。
const subs = new Map(); // addonName -> Map(eventName -> Set<cb>)

function _subSet(name, event, create) {
  let m = subs.get(name);
  if (!m) {
    if (!create) return null;
    m = new Map();
    subs.set(name, m);
  }
  let set = m.get(event);
  if (!set && create) {
    set = new Set();
    m.set(event, set);
  }
  return set || null;
}

function clearSubs(name) {
  subs.delete(name);
}

/** addon_event 帧的派发（wire.js 收到 addon_event 时调）。 */
export function notifyAddonEvent(data) {
  if (!data) return;
  const set = _subSet(data.addon, data.event, false);
  if (!set) return;
  set.forEach(function (cb) {
    try { cb(data.payload || {}, data); } catch (e) {
      console.error('[addons] ' + data.addon + '.' + data.event + ' 订阅者出错:', e);
    }
  });
}

/** core WS 事件的派发（wire.js 的 handler 里调，让 addon 能订阅 model_changed 之类）。 */
export function notifyCoreEvent(type, data) {
  subs.forEach(function (m, name) {
    const set = m.get(type);
    if (!set) return;
    set.forEach(function (cb) {
      try { cb(data, { addon: name, event: type, payload: data }); } catch (e) {
        console.error('[addons] ' + name + ' 订阅 ' + type + ' 出错:', e);
      }
    });
  });
}

/* ── 给 addon 的 host 面 ─────────────────────────────────── */

/** 服务端能力桥：host.call('models.switch', {kid}) → POST /api/addons/<name>/rpc/<method>。 */
function makeHost(entry) {
  const name = entry.name;
  return {
    name: name,
    manifest: entry.manifest || {},
    /** 调服务端 addon 注册的 rpc 方法（同步/异步皆可，返回 result）。 */
    call: async function (method, params) {
      const res = await authFetch(
        API_ROOT + '/' + encodeURIComponent(name) + '/rpc/' + encodeURIComponent(method),
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ params: params || {} }),
        }
      );
      if (!res.ok) {
        let detail = 'HTTP ' + res.status;
        try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (e) { /* 非 JSON */ }
        throw new Error(detail);
      }
      const data = await res.json();
      return data ? data.result : undefined;
    },
    /** 本包 client/ 下的静态资源 URL（manifest 里 icon 这类相对路径用）。 */
    asset: function (rel) { return assetURL(name, rel); },
    /**
     * 订阅事件（服务端 host.emit 的 addon 事件，或 core WS 事件如 model_changed）。
     * 返回退订函数；deactivate / 关开关时宿主也会整包清掉，不漏监听。
     */
    on: function (event, cb) {
      if (typeof cb !== 'function') return function () {};
      const set = _subSet(name, String(event), true);
      set.add(cb);
      return function off() { set.delete(cb); };
    },
  };
}

/* ── 清单与插件生命周期 ──────────────────────────────────── */

async function fetchList() {
  const res = await authFetch(API_ROOT, { cache: 'no-store' });
  if (!res.ok) throw new Error('清单请求失败 HTTP ' + res.status);
  const data = await res.json();
  return Array.isArray(data && data.addons) ? data.addons : [];
}

async function loadAddon(entry) {
  const name = entry.name;
  if (!name || state.busy.has(name) || state.loaded.has(name)) return;
  const rel = clientEntry(entry);
  if (!rel) {                      // 纯服务端 addon：没有前端入口，不 import
    state.loaded.set(name, { mod: null, host: makeHost(entry), active: false });
    return;
  }
  state.busy.add(name);
  render();
  try {
    const mod = await import(assetURL(name, rel));
    const host = makeHost(entry);
    if (typeof mod.activate === 'function') await mod.activate(host);
    state.loaded.set(name, { mod: mod, host: host, active: true });
    state.errors.delete(name);
  } catch (e) {
    state.errors.set(name, String((e && e.message) || e));
  } finally {
    state.busy.delete(name);
    render();
  }
}

async function setAddonEnabled(name, on) {
  setEnabled(name, on);
  await applyEnabled(name, on);
  render();
}

/** 只按状态 apply（不写 localStorage）——toggle 与 storage 事件共用。 */
async function applyEnabled(name, on) {
  const rec = state.loaded.get(name);
  const entry = state.list.find(function (x) { return x.name === name; });
  if (on) {
    if (rec) {
      if (!rec.active && rec.mod) {
        try {
          if (typeof rec.mod.activate === 'function') await rec.mod.activate(rec.host);
          rec.active = true;
          state.errors.delete(name);
        } catch (e) {
          state.errors.set(name, 'activate: ' + ((e && e.message) || e));
        }
      }
    } else if (entry) {
      await loadAddon(entry);
    }
  } else if (rec && rec.active) {
    try {
      if (rec.mod && typeof rec.mod.deactivate === 'function') await rec.mod.deactivate(rec.host);
    } catch (e) {
      state.errors.set(name, 'deactivate: ' + ((e && e.message) || e));
    }
    rec.active = false;
    clearSubs(name);   // 关掉就退订：热开关反复拨也不该攒监听
  }
}

let refreshSeq = 0;
async function refresh() {
  if (state.fetching) return;
  const seq = ++refreshSeq;
  state.fetching = true;
  try {
    const list = await fetchList();
    if (seq !== refreshSeq) return;                    // 期间又刷新过：丢旧结果
    state.list = list;
    state.error = null;
    state.fetched = true;
    for (const entry of list) {
      if (isEnabled(entry.name)) await loadAddon(entry);
    }
  } catch (e) {
    if (seq === refreshSeq) state.error = String((e && e.message) || e);
  } finally {
    if (seq === refreshSeq) {
      state.fetching = false;
      render();
    }
  }
}

/* ── 渲染 ────────────────────────────────────────────────── */

function iconHTML(name, manifest) {
  const ic = manifest && manifest.icon;
  if (typeof ic === 'string' && /\.(svg|png|jpe?g|gif|webp)$/i.test(ic)) {
    return '<img class="fp-addon-ico" src="' + esc(assetURL(name, ic)) + '" alt="">';
  }
  return '<span class="fp-addon-ico">' + esc(ic || '🧩') + '</span>';
}

function render() {
  const p = state.panel;
  if (!p) return;
  const listEl = p.querySelector('.fp-addon-list');
  if (!listEl) return;

  if (state.error) {
    listEl.innerHTML = '<div class="fp-addon-note bad">' + esc(state.error) + '</div>';
    return;
  }
  if (!state.fetched) {
    listEl.innerHTML = '<div class="fp-addon-note">加载中…</div>';
    return;
  }
  if (!state.list.length) {
    listEl.innerHTML = '<div class="fp-addon-note">还没有插件。'
      + '在 <code>{DATA}/private/addons/</code> 下 <code>fp ext new addons &lt;name&gt;</code> 即可。</div>';
    return;
  }

  const rows = state.list.map(function (entry) {
    const name = entry.name;
    const m = entry.manifest || {};
    const rec = state.loaded.get(name);
    const active = !!(rec && rec.active);
    const err = state.errors.get(name) || entry.server_error || (m ? null : 'addon.json 损坏');
    const busy = state.busy.has(name);
    const title = m.title || m.name || name;
    // 清单没有 version（代码即真相：版本由 git/仓库承担）——面板不显示版本号
    const errHTML = err ? ' <span class="fp-addon-err" title="' + esc(err) + '">失败</span>' : '';
    const noClient = !clientEntry(entry);
    const disabled = busy || noClient ? ' disabled' : '';
    return '<div class="fp-addon-row' + (active ? '' : ' dim') + '">'
      + iconHTML(name, m)
      + '<span class="fp-addon-name" title="' + esc(name + (err ? '\n' + err : '')) + '">'
      + esc(title) + errHTML + '</span>'
      + '<button type="button" class="fp-addon-switch" role="switch"'
      + ' aria-checked="' + (active ? 'true' : 'false') + '"'
      + ' data-name="' + esc(name) + '" aria-label="' + esc(title) + '"' + disabled + '></button>'
      + '</div>';
  });
  listEl.innerHTML = rows.join('');

  listEl.querySelectorAll('.fp-addon-switch').forEach(function (btn) {
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      const n = btn.getAttribute('data-name');
      const on = btn.getAttribute('aria-checked') !== 'true';
      setAddonEnabled(n, on);
    });
  });
}

/* ── 多标签同步：同源其他标签改了开关 → 本标签跟着 apply ───── */

function bindStorageSync() {
  window.addEventListener('storage', function (e) {
    if (e.key !== ENABLED_KEY || !state.fetched) return;
    for (const entry of state.list) {
      const want = isEnabled(entry.name);
      const rec = state.loaded.get(entry.name);
      const active = !!(rec && rec.active);
      if (want !== active) applyEnabled(entry.name, want).then(render);
    }
  });
}

/* ── 入口（登录成功后的 initApp 里调一次） ────────────────── */

export function initAddons() {
  if (state.started) { if (state.btn) state.btn.hidden = false; return; }
  state.started = true;
  injectCSS();
  if (!mountButton()) {
    setTimeout(mountButton, 0);
    document.addEventListener('DOMContentLoaded', mountButton, { once: true });
  }
  ensurePanel();
  bindGlobalClose();
  bindStorageSync();
  refresh();
  // 调试/测试接缝（与 window.__fp_test 同一思路）
  window.__fp_addons = {
    state: state,
    refresh: refresh,
    loadAddon: loadAddon,
    setAddonEnabled: setAddonEnabled,
    makeHost: makeHost,
  };
}

export function getAddonsState() {
  return state;
}
