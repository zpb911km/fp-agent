/* ═══════════════════════════════════════════════════════════
   FP WebUI — 在途快照闸门（core，无依赖）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

/* 为什么需要这道闸：
   重连快照（GET /messages?include_live=1）是**异步**的。在「发出请求」到
   「快照落地并渲染」这段时间里，实时帧照常到达——若让它们直接进 DOM，随后
   快照一 clearUI，这些帧渲染的内容就被抹掉，而它们的 seq 已被消费（去重器
   不会重放）→ 快照与增量之间多出一个静默的洞。
   所以取快照期间把原始帧**压住**（只存 JSON 字符串，不解析），快照落地后再按
   到达顺序补放：seq ≤ 快照游标的帧会被去重器丢弃，> 游标的正好接在后面。
   溢出策略：快照本身就覆盖了「取快照那一刻」的全部内容，因此压不住的旧帧
   丢掉不丢信息（丢弃后若真出现 gap，前端还有 seq 连续性检测兜底）。 */
export const snapGate = {
  on: false,
  buf: [],
  max: 4000
};

/* 悬挂看门狗：闸门是**全局**开关，一旦有人开了却没人关，整个界面就永久停更
   （比丢一条消息更坏，而且完全无声）。正常收场者一定存在（快照的 finish、
   历史的 done、或这层硬超时），但「提前开闸」把开闸点与请求之间的空窗也纳入
   了保护范围，开闸者与收场者于是不再严格一一对应——所以这里补一层硬超时：
   到点强制开闸，把压住的帧原样交回去。最坏情况是顺序略乱，好过永久定格。 */
var STUCK_MS = 20000;
var _wd = null;
var _onStuck = null;

/** 注册悬挂超时的收场动作（ws.js 注册 flushSnapGate）——
    用回调注册而非直接 import，避免 core → features 的反向依赖。 */
export function onSnapGateStuck(fn) { _onStuck = fn; }

function armWatchdog() {
  if (_wd) clearTimeout(_wd);
  _wd = setTimeout(function() {
    _wd = null;
    if (!snapGate.on) return;
    if (typeof console !== 'undefined') {
      console.warn('[SnapGate] 闸门悬挂 ' + STUCK_MS + 'ms，强制开闸补放 ' + snapGate.buf.length + ' 帧');
    }
    snapGate.on = false;
    if (typeof _onStuck === 'function') _onStuck();
  }, STUCK_MS);
}

/** 开闸。
    **幂等**：已在闸内直接返回、不清缓冲。为什么要幂等——「提前开闸」让两处
    都可能想开（重建入口在 clearUI 前开，随后的 fetchLiveSnapshot 在请求前再开）。
    若第二次开闸重置缓冲，空窗里压住的帧就被丢掉，而这个函数存在的全部理由
    就是「别丢」。先开者负责保护，收场由最后落地的那次请求负责（它必然 finish）。 */
export function beginSnapGate() {
  if (snapGate.on) { armWatchdog(); return; }
  snapGate.on = true;
  snapGate.buf = [];
  armWatchdog();
}

/** 关闸并取出待补放的原始帧（调用方负责按到达顺序喂回去） */
export function endSnapGate() {
  snapGate.on = false;
  if (_wd) { clearTimeout(_wd); _wd = null; }
  var out = snapGate.buf;
  snapGate.buf = [];
  return out;
}

export function pushSnapFrame(raw) {
  if (snapGate.buf.length >= snapGate.max) snapGate.buf.shift();
  snapGate.buf.push(raw);
}
