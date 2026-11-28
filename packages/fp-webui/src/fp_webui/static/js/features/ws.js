/* ═══════════════════════════════════════════════════════════
   FP WebUI — WebSocket 连接生命周期（状态/取消/连接/重连）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { ws, setWs, reconnectTimer, setReconnectTimer, statusEl, stopBtn, updateStatusBar, setProcessing, setSb } from '../ui.js';
import { getToken } from '../core/http.js';
import { dispatch, on } from '../core/events.js';
import { store } from '../core/store.js';
import { loadSessionsList } from './sessions.js';
import { LoadingState } from '../core/spinner.js';
/* 快照闸门（core/snapgate）：取在途快照期间压住实时帧，落地后补放。 */
import { snapGate, pushSnapFrame, endSnapGate } from '../core/snapgate.js';
/* 诊断环（core/diag）：帧记录 / 冻结门 / 连接事件。依赖方向 features → core。 */
import { gateFrame, registerReplay, recvFrame, connEvent } from '../core/diag.js';

// 连接期共享状态：wire.js(pong/connected)、本模块、app.js(visibilitychange)
// 共读写 → 单一可变对象导出（ESM 导入绑定不可重新赋值，let 跨模块不够用）
export const conn = {
  lastPingTime: null,  // ping 发出时刻（延迟测量）
  pingInterval: null,  // 10s 心跳定时器
  lastSeq: 0,          // 已消费最大事件 seq（重连回传做重放协商）
  runId: '',           // 服务端 run_id（重启后变化 → 旧 seq 作废）
  wakeProbe: null,     // 唤醒存活探测定时器
  // ── 连接代际（#228 修复的根）────────────────────────────────
  // 每次 new WebSocket 递增；所有 socket 回调、探针、重连定时器都先比对代际，
  // 过期者一律不改 UI/不调度。这样「旧连接退场」与「新连接建立」的窗口里，
  // 旧 socket 的 onclose 无法把状态打成「已断开」，也无法再排一条重连。
  gen: 0,
  created: 0,            // 累计建连次数（e2e 断言单连接不变式）
  immediateReconnect: false,  // CLOSING 窗口里收到重连请求 → 旧连接一退场就 0ms 接上
  // ── 快照基线（seq 连续性检测的前提）──────────────────────────
  // baseline=false 表示「本地序号还不可信」：刚建连（seq 来自上一个连接）、
  // 或首屏尚未取到快照。此时收到的帧只做去重不做 gap 判断——否则首帧的
  // seq（例如 5000）会被误判成「丢了 5000 帧」，立刻触发一次多余的重取。
  // 设为 true 的唯一时机：一份快照（或一次全量 REST 历史）已经落地。
  baseline: false,
  resyncAt: 0,           // 上次因 seq 断档重取快照的时刻（节流，防抖动风暴）
  // ── 连接锚点（快照取不到时的序号退路）────────────────────────
  // 服务端在 connected 帧里给的 seq = 「连上的那一刻」的权威序号。live 模式的
  // 正常路径由快照的 live.seq 对齐（更晚、更准）；但快照可能取不到（弱网 /
  // 移动端切后台被挂起 / 服务端 5xx）。那时若不回落，lastSeq 会停在上一个连接
  // 的高位值：实时帧被去重器当「重复」**静默丢弃**，而 baseline 又一直是 false
  // （不参与 gap 判断、不报警）→ 界面永久停更且无声。
  // 故失败时回落到锚点：宁可丢掉锚点之前的那几帧（退路历史会补上落盘部分），
  // 也不能让序号空间坏掉。服务端重启换了 run_id 时这个锚点同样正确——它本来
  // 就取自新的序号空间。
  anchorSeq: 0
};

// 摘掉旧 socket 的全部回调：被新连接取代时，旧连接的 close/error 不得再触达状态
function detach(sock) {
  if (!sock) return;
  sock.onopen = null;
  sock.onclose = null;
  sock.onerror = null;
  sock.onmessage = null;
}


// ── 工具函数 ──
export function cancelMessage() {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  if (!store.getState().processing) return;

  // 发送取消请求 → 后端 task.cancel() 注入 CancelledError
  ws.send(JSON.stringify({ type: 'cancel' }));

  // 只禁中断键（➤ 保持可用）：取消在途时用户正想「停掉重说」，
  // 此时打的新消息应当能排队；cancelled 事件后 setProcessing 会复位本键
  stopBtn.disabled = true;
  stopBtn.textContent = '⏳';

  // 安全网：5 秒后如果后端没响应，强制恢复
  var cancelTimeout = setTimeout(function() {
    if (store.getState().processing) setProcessing(false);
  }, 5000);
  // 存储 timeout id 以便 cancelled 事件到达时清理
  window._cancelTimeout = cancelTimeout;
}

/* 收到一帧的唯一处理入口（实时与冻结补放共用）。
   冻结门在最前面：指认模式下 DOM 必须静止，帧先进暂存队列，
   解冻时由 diag.exitFreeze() 通过 registerReplay 逐帧回到这里。
   注意 lastSeq 不与暂存同步——吞下的帧没被消费，补放时照常推进，
   否则解冻后会因 seq 已顶高而把暂存帧全判为重复丢弃。 */
function onRaw(event) {
  if (gateFrame(event && event.data)) return;
  // 快照闸门：取快照期间到达的帧先压住（不解析、不动 DOM），落地后由
  // flushSnapGate 原样喂回来。理由见 core/snapgate.js 顶部注释。
  if (snapGate.on) { pushSnapFrame(event && event.data); return; }
  try {
    var data = JSON.parse(event.data);
    recvFrame(data);
    // 序号去重：重放/实时事件凡 seq ≤ 已消费序号一律丢弃（防重连重复渲染）
    // connected 豁免：它携带服务端当前 seq 供对齐用，由其分支单独处理，
    // 若在此过滤会把 conn.lastSeq 顶到最新，导致随后的重放事件全被误丢。
    if (data && typeof data.seq === 'number' && data.type !== 'connected') {
      if (data.seq <= conn.lastSeq) return;
      // 连续性检测：seq 跳号 = 断线/背压期间有帧被丢弃。事件是**增量命令**
      // （追加正文、给上一张卡贴工具行），中间缺一条就再也补不回来——历史症状
      // 是「工具结果无处可挂」「正文少一段」且前端毫无察觉。此处只做一件事：
      // 让洞变可见并要一份新快照（整体重建是幂等的，重取永远安全）。
      if (conn.baseline && data.seq > conn.lastSeq + 1) {
        var now = Date.now();
        if (now - conn.resyncAt > 1500) {
          conn.resyncAt = now;
          dispatch({ type: 'live_resync', reason: 'seq_gap', from: conn.lastSeq, to: data.seq });
        }
      }
      conn.lastSeq = data.seq;
    }
    dispatch(data);
  } catch (e) {
    console.error('[WS] 解析失败:', e);
  }
}

// 解冻补放：冻结期间暂存的原始帧按到达顺序回到 onRaw（此刻已解冻，门放行）
registerReplay(function(raw) { onRaw({ data: raw }); });

/* 快照落地后开闸：压住的帧按到达顺序原样喂回 onRaw。
   顺序即真相——seq 与到达顺序单调一致，早于快照游标的帧会被去重器丢弃，
   晚于游标的正好接在快照后面（这就是「快照 + 增量」的拼缝）。 */
export function flushSnapGate() {
  var buf = endSnapGate();
  for (var i = 0; i < buf.length; i++) onRaw({ data: buf[i] });
}

/* e2e 接缝：把「一帧原始 JSON」喂进 onRaw —— 与真实 WS 帧**同一条路**（快照闸门 /
   序号去重 / 冻结门 / 断档检测全部生效）。为什么需要它：`window.__fp_dispatch`
   直接调 dispatch，绕过上述前级；凡断言「帧在某个窗口里会不会被吞」的用例，
   用 dispatch 注入测的就不是那条路（会得到假绿或假红）。 */
export function feedRawFrame(obj) {
  onRaw({ data: typeof obj === 'string' ? obj : JSON.stringify(obj) });
}

/* 快照落地（或失败收场）由 features/history.js 广播——用事件解耦，避免
   history → ws → sessions → history 的模块环。 */
on('snapshot_applied', flushSnapGate);

/* 快照取不到时的序号回落：把 lastSeq 拉回本次连接的锚点，并重新武装 gap 检测。
   为什么必须有这一手：正常路径靠快照的 live.seq 对齐序号；快照失败（弱网/
   切后台/服务端错误）时若不回落，lastSeq 停在上一个连接的高位值 → 实时帧被
   去重器当重复静默丢弃，baseline 又恒为 false（不报 gap）→ 界面停更且无声。
   这正是「把静默错配换成了静默停更」的坑，两条路径必须都有人负责恢复序号空间。
   代价：锚点之前的那几帧不再补放（退路历史负责落盘部分），换来的是流不再死。 */
export function armSeqFromAnchor() {
  conn.lastSeq = conn.anchorSeq;
  conn.baseline = true;
}

export function connectWebSocket() {
  if (ws) {
    if (ws.readyState === WebSocket.OPEN) return;        // 已有活连接：不重复建
    if (ws.readyState === WebSocket.CONNECTING) return;  // 建连中：不重复建
    // CLOSING/CLOSED：旧连接正在退场/已退场 → 先摘回调再建新的。
    // 不摘的话，旧 socket 的 onclose 会在新连接已就绪之后把 UI 打成
    // 「已断开」并再排一条 3s 重连（用户看到的「连上→断开→又连上」）。
    detach(ws);
  }

  var gen = ++conn.gen;   // 本代编号：本次建连的所有回调只认这一代
  // 新连接 = 视图待重建：在快照落地前，本地序号不可信（不参与 gap 判断）
  conn.baseline = false;
  var protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  var host = window.location.host;
  var token = getToken();
  // 携带已消费序号与 run_id：后端据此决定重放（replay）还是全量重拉（resync）
  // live=1：本前端自带「在途快照」能力 → 服务端不再重放事件流，改由前端取
  // messages?include_live=1 整体重建（忙时重连的正确路径，见 features/history.js）。
  var wsUrl = protocol + '//' + host + '/ws/chat?token=' + encodeURIComponent(token) +
    '&seq=' + conn.lastSeq + '&run_id=' + encodeURIComponent(conn.runId) + '&live=1';

  // 场景②：连接/重连过程占位（首连与 3s 定时重连共用本入口）
  LoadingState.show(statusEl, '连接中…');
  var sock = new WebSocket(wsUrl);
  conn.created++;
  setWs(sock);

  sock.onopen = function() {
    if (gen !== conn.gen) return;   // 过期连接：静默
    connEvent('open', conn.gen);
    LoadingState.hide(statusEl);    // 先撤占位再改文本，避免「连接中…已连接」并存
    statusEl.textContent = '🟢 已连接';
    LoadingState.hidePage();   // 场景③收口：首屏启动占位在此结束
    setProcessing(false);
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      setReconnectTimer(null);
    }
    // 启动延迟探测（每 10 秒 ping）
    if (conn.pingInterval) clearInterval(conn.pingInterval);
    conn.pingInterval = setInterval(function() {
      if (gen !== conn.gen) return;
      try {
        conn.lastPingTime = Date.now();
        sock.send(JSON.stringify({ type: 'ping' }));
      } catch(e) {}
    }, 10000);
    loadSessionsList();
  };

  sock.onclose = function() {
    if (gen !== conn.gen) return;   // 过期连接退场：不动状态、不排重连
    connEvent('close', gen);
    // #228：区分「立即重连」与「3s 定时重连」——立即路径只有一帧，
    // 不该喊「3 秒后重连」也不该弹页面级遮罩（那正是用户看到的双重提示闪烁）
    var immediate = conn.immediateReconnect;
    conn.immediateReconnect = false;
    LoadingState.hide(statusEl);
    statusEl.textContent = immediate ? '🟠 重连中' : '🔴 已断开';
    if (!immediate) {
      LoadingState.show(statusEl, '3 秒后重连…');   // 对齐下方 3000ms 重连定时器
      // #227 目标②「同一等待场景只留一处提示」：此处原再叠一层页面级遮罩
      // （"与服务器连接已断开，正在重连…"），与行内 spinner 同屏两处、且遮罩盖住
      // 用户正在读的内容。断联是"背景可恢复事件"，行内状态 + 重连后的系统消息已足够；
      // 页面级遮罩只留给首屏启动（spinner.js 的 showPage）。
    }
    setProcessing(false);
    setSb({ latency: null });
    updateStatusBar();
    if (conn.pingInterval) { clearInterval(conn.pingInterval); conn.pingInterval = null; }
    // 本代连接已死：在途 ping 标记与会话存活探针一律作废（否则探针会把
    // 重连后的新连接当成"半开"误杀——#228 的第二个根因）
    conn.lastPingTime = null;
    if (conn.wakeProbe) { clearTimeout(conn.wakeProbe); conn.wakeProbe = null; }
    if (!reconnectTimer) {
      setReconnectTimer(setTimeout(function() {
        setReconnectTimer(null);
        connectWebSocket();
      }, immediate ? 0 : 3000));
    }
  };

  sock.onerror = function() {
    if (gen !== conn.gen) return;
    connEvent('error', gen);
    statusEl.textContent = '🔴 连接错误';
    LoadingState.show(statusEl, '重试中…');
  };

  sock.onmessage = function(event) {
    if (gen !== conn.gen) return;
    onRaw(event);
  };
}

/* 立即重连（唤醒/可见性变化路径的唯一入口）。
   旧连接还处于 CLOSING 时不并行开第二条——只挂号，等它退场后 0ms 接上；
   1.5s 兜底强建，避免 CLOSING 卡住导致永不重连。 */
export function reconnectNow() {
  if (reconnectTimer) { clearTimeout(reconnectTimer); setReconnectTimer(null); }
  if (ws && ws.readyState === WebSocket.CLOSING) {
    conn.immediateReconnect = true;
    var gen = conn.gen;
    setTimeout(function() {
      if (gen !== conn.gen) return;   // 期间已换代（onclose 已接上），无需兜底
      detach(ws);
      connectWebSocket();
    }, 1500);
    return;
  }
  connectWebSocket();
}

/* 休眠唤醒存活探测：可见时立刻探活，5s 无 pong → 只关「本代那条」连接。
   修复点：探针绑定发起时的 socket 与代际，不再用活绑定 ws 去关新连接。 */
export function probeWake() {
  if (!ws || ws.readyState !== WebSocket.OPEN) { reconnectNow(); return; }
  var gen = conn.gen;
  var sock = ws;
  try {
    conn.lastPingTime = Date.now();
    sock.send(JSON.stringify({ type: 'ping' }));
  } catch (e) {}
  if (conn.wakeProbe) clearTimeout(conn.wakeProbe);
  conn.wakeProbe = setTimeout(function() {
    conn.wakeProbe = null;
    if (gen !== conn.gen) return;          // 已换代：旧探针禁止碰新连接
    if (conn.lastPingTime) {               // 本代连接确实没回 pong → 半开，关掉走重连
      try { sock.close(); } catch (e) {}
    }
  }, 5000);
}