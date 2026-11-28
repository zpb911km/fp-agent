/* ═══════════════════════════════════════════════════════════
   FP WebUI — 历史加载与轮次收尾刷新（回溯/重写两类挂起请求）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { _pendingBacktrack, _pendingHistoryRefresh, setPendingBacktrack, setPendingHistoryRefresh, clearUI, renderHistoryMessages, resetStreamEpoch, adoptStreamCard, addQueuedMessage, setProcessing } from '../ui.js';
import { authFetch } from '../core/http.js';
import { LoadingState } from '../core/spinner.js';
import { dispatch } from '../core/events.js';
import { beginSnapGate } from '../core/snapgate.js';
import { conn, armSeqFromAnchor } from './ws.js';

// ── 轮次收尾统一刷新：消费「↩ 回溯」与「turn 中被重写」两类挂起请求 ──
// 两者成因不同：回溯路径已在前端 clearUI 过（本地已清空），而重写路径的卡片
// 已与后端落盘失配 → 必须先 clearUI 再全量重拉。合并为一次请求避免重复拉取。
export function flushPendingHistoryRefresh(sid) {
  if (!_pendingBacktrack && !_pendingHistoryRefresh) return;
  var needClear = _pendingHistoryRefresh;
  setPendingBacktrack(false);
  setPendingHistoryRefresh(false);
  if (!sid) return;
  /* 空窗保护：`clearUI()` 到这里排队的快照请求之间隔着 100ms，此间到达的实时帧
     （用户按下发送后的 user_message、工具行、末批 chunk…）若照常渲染，会被快照
     落地的 clearUI 抹掉，而它们的 seq 已被去重器消费 → **永久不可见**（用户症状：
     按了发送，看不见自己那条）。提前开闸把它们压进缓冲，快照落地后按序补放。
     幂等：fetchLiveSnapshot 里那次 beginSnapGate 不会重置缓冲（见 core/snapgate.js）。 */
  beginSnapGate();
  if (needClear) {
    clearUI();
    // 返工①：clearUI 真空到 100ms 重拉 show 的帧，:empty::after 空态抢跑——先 show 占位
    // （fetchLiveSnapshot 的 show 幂等接管；回溯路径 needClear=false，clearUI 在按钮侧、
    // 属"turn 收尾等待"排除邻域，不在本次返工面内）。
    LoadingState.show(document.getElementById('messagesContainer'), '重新加载会话内容…');
  }
  /* 走**在途快照**而不是 history-only —— 这是最后一条「第二数据源」路径。
     history-only 读的是落盘文件，而落盘发生在轮次**结束之后**，两类调用方
     恰好都踩在窗口上：
       · `history_changed` 在 turn 中被挂起、到 done/cancelled/error 才消费：
         done 时本轮确已落盘，但 cancelled/error 时**部分正文根本没提交**，
         clearUI 之后就只剩文件里的旧内容 →「刚生成的输出凭空消失」。
       · 排队消息在 done 之后立刻起下一轮（环顶消费）：history-only 拿不到这
         新的一轮，且它已发布的帧 seq 都在快照点之下，去重器不会重放 → 界面
         停在一份旧视图上直到下次重连。
     快照是 history 的**超集**（空闲时本轮段为空，退化成普通历史），所以凡
     「整体重建」一律走它：一份数据、一套编号、一条渲染路径。
     （异常路径下若快照自身失败，它会自动退回 history-only，见 fallback()。） */
  setTimeout(function() { fetchLiveSnapshot(sid); }, 100);
}

// 历史请求代次：只认最新一次（见 fetchSessionHistory）
var _histReqSeq = 0;

/* ═══════════════════════════════════════════════════════════
   快照覆盖位：done 终稿去重的判据（-1 = 无有效快照）
   ───────────────────────────────────────────────────────────
   一份完整消息列表（在途快照或 REST 历史）落地时，它带的 non_system_count 就是
   「服务端此刻已落定多少条非 system 消息」。done 也带同一口径的数字（提交完最后
   一条之后才数）。两者一比，就能回答前端自己**无法**回答的问题：
   **这条终稿是不是已经被我画过了**。

   为什么必须有这个判据——它是「忙时重连后历史消息重复」最难查的一条路径：
   快照可能正好落在「末轮助手消息已进 transcript、done 还没发出」这段窗口里
   （其间还有生命周期门、journal 落盘等若干 await，窗口不短）。此时视图里已经
   有这条答案，但它是**历史卡片**：手上没有流式轮（resetStreamEpoch 已把 _stream
   作废），`_finalContentAlreadyShown` 又是本连接专属的标志（那一轮的 llm_end
   在快照之前就发过了，本连接压根没收到，故恒为 false）。于是 done 走到
   addAssistantMessage，同一段答案被画第二张卡——用户看到的就是「历史消息重复/
   错配」，而且刷新页面就消失（文件里只有一条、DOM 里有两条）。

   语义边界：覆盖位只对「它诞生时的那一轮」负责，被 done 消费一次即失效
   （clearSnapshotCoverage），否则命令轮这类「不增计数」的轮次会被它误吞。
   ═══════════════════════════════════════════════════════════ */
var _snapCoveredCount = -1;

/** 快照/历史是否已覆盖「服务端已落定 n 条非 system 消息」这个状态 */
export function snapshotCovers(n) {
  return _snapCoveredCount >= 0 && typeof n === 'number' && _snapCoveredCount >= n;
}

/** 用掉即失效：别让一个快照的覆盖位继续管后面的轮次 */
export function clearSnapshotCoverage() { _snapCoveredCount = -1; }

/* ── 视图核对信号（DOM 可观测）：html[data-fp-restore] = "pending" | "done" ──
   pending = 当前 DOM 尚未与服务端核对（快照/历史还在路上），内容随时可能被
   整体替换；done = 已核对完毕，此后 DOM 只接受增量。
   为什么需要这个信号：忙时重连用一份快照**整体重建**视图，落地时 clearUI。
   在这段窗口里往 DOM 塞东西的人，塞进去的都会被随后那次重建抹掉——实时帧有
   snapGate 挡住（压到落地后补放），但**不经过 onRaw 的注入**（e2e 的
   window.__fp_dispatch、外部脚本）绕不过去，于是表现为「明明渲染了却查不到」。
   有了它，「等视图稳定再注入」就从 sleep 猜时机变成可断言的事实
   （e2e 夹具据此等待，见 tests/e2e/conftest.py::page）。 */
export function markRestore(state) {
  if (typeof document === 'undefined' || !document.documentElement) return;
  document.documentElement.dataset.fpRestore = state;
}

export function fetchSessionHistory(sid) {
  // 二次修改①：打开会话拉历史的等待期不再是空白
  //（switchSession/重连重拉/轮次收尾刷新均汇聚于此）
  var mainArea = document.getElementById('messagesContainer');
  if (mainArea) LoadingState.show(mainArea, '加载会话内容…');
  markRestore('pending');
  function done() {
    if (mainArea) LoadingState.hide(mainArea);   // renderHistoryMessages 若整体替换内容，hide 幂等兜底
    markRestore('done');   // 视图已与服务端核对：此后 DOM 只接受增量
  }
  // 请求代次：连通重拉 / 切会话 / history_changed 可能并发（甚至会话不同）。
  // 慢响应的旧请求若照样渲染，会把 A 会话的历史盖到 B 会话视图上——只认最新一次。
  var req = ++_histReqSeq;
  // 请求发出即作废旧覆盖位：本次落地之前，视图不能宣称"已覆盖任何计数"
  _snapCoveredCount = -1;
  authFetch('/api/sessions/' + sid + '/messages')
    .then(function(r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(function(data) {
      if (req !== _histReqSeq) return;   // 已被更新的请求取代：不碰 DOM、不撤占位
      var msgs = data.messages || [];
      // 覆盖位：这份列表已画出「已落定 non_system_count 条」。退回历史-only 的
      // 路径同样需要它——快照取不到时最容易被 done 补画出一条重复的终稿。
      if (typeof data.non_system_count === 'number') _snapCoveredCount = data.non_system_count;
      // 编号基准不在这里算：renderHistoryMessages 落地后按「历史末尾 index +
      // 文档序」统一校准实时索引（唯一权威，见 components/messages.js
      // renumberLiveMessages）。此前这里另设一次 setLiveMsgIndex，两处各算一遍，
      // 谁后跑谁说了算——历史在路上时建出的实时卡片没有一处能纠正它。
      if (msgs.length > 0) {
        renderHistoryMessages(sid, msgs);
      }
      done();
    })
    .catch(function(err) {
      if (req !== _histReqSeq) return;
      console.warn('[History] 加载历史失败:', err.message);
      // 返工①：失败≠「加载完成且为空」，不得落入 :empty::after 空态（误导用户
      // "没有消息可回复"）。仅当容器无真实内容时插一行失败提示（占位不计入——
      // done() 随后会撤占位，若按"占位存在即跳过"，撤后真空仍会落入空态）。
      var host = document.getElementById('messagesContainer');
      if (host && host.querySelector(':scope > :not([data-fp-loading])') === null) {
        var line = document.createElement('div');
        line.className = 'msg-group';
        var inner = document.createElement('div');
        inner.className = 'msg';
        inner.style.justifyContent = 'center';
        inner.style.padding = '8px 0';
        var span = document.createElement('span');
        span.style.color = 'var(--text-dim)';
        span.style.fontSize = '12px';
        span.textContent = '⚠️ 会话内容加载失败（' + err.message + '），可切换会话或刷新重试';
        inner.appendChild(span);
        line.appendChild(inner);
        host.appendChild(line);
      }
      done();
    });
}

/* ═══════════════════════════════════════════════════════════
   在途快照：忙时重连的唯一视图来源（替代事件流重演）
   ───────────────────────────────────────────────────────────
   为什么不是「重演本轮事件」：事件是**增量命令**（追加这段正文、给上一张卡贴
   工具行），重演前必须保证「命令序列完整且从一张空白卡开始」。断线期间的帧
   会被背压丢弃、clearUI 之后本地仍残留累积文本、末批 token 与 llm_end 还会
   乱序——三条任一成立，重演就得到残缺或重复的卡片，而且**前端无从判定**。
   快照换一个前提：不重演，而是取一份与落盘历史**同构的消息列表**
   （messages?include_live=1：落盘历史 + 未落盘的本轮 + 在途正文），用同一个
   renderHistoryMessages 画一遍，再把 lastSeq 对齐到快照携带的 seq。
   于是「拼」这个动作消失了：一份数据、一套编号、一条渲染路径。
   ───────────────────────────────────────────────────────────
   幂等：本函数任何时刻可重入（重连、seq 断档、显式请求都走它），结果只取决于
   服务端当下的 transcript —— 重复调用不会叠加内容。 */
export function fetchLiveSnapshot(sid) {
  if (!sid) return;
  // 闸门：请求期间到达的实时帧先压住（落地后按序补放），否则它们渲染的内容会
  // 被随后的 clearUI 抹掉、seq 却已消费 → 快照与增量之间多一个静默的洞。
  beginSnapGate();
  markRestore('pending');   // 视图正在被整体重建：此刻注入的东西都会被 clearUI 抹掉
  var mainArea = document.getElementById('messagesContainer');
  if (mainArea) LoadingState.show(mainArea, '恢复会话…');
  // 与普通历史请求共用代次：后发者胜，慢响应的旧请求不许把视图盖回去
  var req = ++_histReqSeq;
  // 请求发出即作废旧覆盖位（本次落地之前，视图不宣称"已覆盖任何计数"）
  _snapCoveredCount = -1;

  /* 看门狗：请求若悬死（弱网 / 移动端切后台被系统挂起 / 代理吞连接），snapGate
     会一直关着——此后所有实时帧只进缓冲区不渲染，界面**静默停更**，要等下一次
     重连才恢复。而本函数现在不只服务重连，还接管了 `history_changed` 与轮次收尾
     刷新，被"重建视图"挡住的窗口变多了，悬死的代价也就变大了。
     所以给快照一个硬超时：到点主动 abort，让 catch 走 fallback（回落序号锚点 +
     history-only），流重新流动起来。不能用"定时开闸"代替：先渲染再被 clearUI 抹掉
     的那批帧 seq 已被消费，正是本改要消灭的静默洞。 */
  var _wdCtrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
  var _wd = setTimeout(function() {
    _wd = null;
    if (_wdCtrl) { try { _wdCtrl.abort(); } catch (e) {} }
  }, 10000);
  function stopWatchdog() { if (_wd) { clearTimeout(_wd); _wd = null; } }

  function finish(ok) {
    stopWatchdog();
    if (mainArea) LoadingState.hide(mainArea);
    // 开闸补放压住的帧（快照未落地也要开，否则实时流永久停摆）
    dispatch({ type: 'snapshot_applied' });
    /* ok=false 是退路：真正的收场在下方的 fetchSessionHistory 里——它成功或失败
       都算「核对结束」，由它置 done。这里若跟着置 done，等 done 的人会以为视图
       已稳定，而历史其实还在路上（同一窗口，同一类错配）。 */
    markRestore(ok ? 'done' : 'pending');
  }

  /* 被更新的请求取代：**什么都不许碰**。
     这里若也走 finish() 就会 endSnapGate() 提前放行，而新快照**还在路上**：
     缓冲区里属于它的帧先渲染进 DOM，随后它一 clearUI 全抹掉，这些帧的 seq 却
     已被去重器消费 → 正是本改要消灭的那个「静默的洞」。（闸门是幂等的，被取代
     的这次不会重置缓冲，所以缓冲内容整个归并到新请求那一次 flush 里，按到达
     顺序补放仍然正确。）同时也不许撤占位：占位归新请求管。 */
  function abandoned() { return req !== _histReqSeq; }

  /* 退路：快照取不到。两件事有严格顺序——
     ① 先把**序号空间**修好（armSeqFromAnchor：lastSeq 拉回本次连接的锚点、
        重新武装 gap 检测）。不修就开闸，实时帧会被上一个连接留下的高位
        lastSeq 当「重复」静默丢弃，而 baseline 又恒 false 不报警 → 症状从
        「历史错配」变成「界面停更且无声」，比原病更隐蔽。
     ② 再开闸（否则实时流永久停摆），最后才拉落盘历史当最低保障。
     代价写明：锚点之前那几帧不再补放（它们本已落在落盘历史里，退路会画出）。 */
  function fallback(err) {
    console.warn('[History] 在途快照失败，退回历史-only:', err && err.message);
    armSeqFromAnchor();
    finish(false);
    fetchSessionHistory(sid);   // 其 show 幂等接管占位
  }

  authFetch('/api/sessions/' + sid + '/messages?include_live=1',
            _wdCtrl ? { signal: _wdCtrl.signal } : undefined)
    .then(function(r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(function(data) {
      stopWatchdog();
      if (abandoned()) return;
      var msgs = data.messages || [];
      /* 「不是超集」= 不是快照，不许按快照重建。
         判据：响应里**没有 live 段**。include_live=1 在新后端恒带 live（哪怕本轮
         空闲，也带 seq/processing/streaming/queued），所以缺它只可能是：
           · 旧后端 / 中间层改写了查询串 —— 它根本没把「未落盘的本轮」算进来；
           · 桩或代理返回了别的形状。
         此时这份 messages 只是**落盘历史**，用它 clearUI 就是拿一个不含在途内容的
         旧视图去覆盖一个含它的视图：用户刚看到的那句话 / 那半段答案当场消失，
         而它们的 seq 已被去重器消费，不会重放。所以按「取不到快照」处理 —— 走
         fallback（修序号 + 开闸 + 退回 history-only 的「只补不删」）。 */
      if (!data.live || typeof data.live !== 'object') {
        fallback(new Error('响应无 live 段（不是在途快照）'));
        return;
      }
      var live = data.live;
      // ① 清空：DOM + 流式轮引用 + 工具映射 + 索引计数
      clearUI();
      // ② 连**累积文本**一起作废（快照自带在途全文，沿用旧累积会让下一批
      //    chunk 接在旧文本后面 → 同一条回复显示两遍）
      resetStreamEpoch();
      // ③ 一套编号、一条渲染路径：历史与本轮条目同一数组、同一序
      if (msgs.length > 0) renderHistoryMessages(sid, msgs, { live: true });
      // ④ 在途正文那条 → 接管为当前流式卡，后续 chunk 续进同一张卡
      var st = live.streaming;
      if (st && st.index != null) {
        var entry = null;
        for (var i = 0; i < msgs.length; i++) {
          if (msgs[i].index === st.index) { entry = msgs[i]; break; }
        }
        adoptStreamCard({
          content: (entry && entry.content) || '',
          thinking: (entry && entry.reasoning_content) || ''
        });
      }
      // ⑤ 排队气泡（跨连接存续）
      (live.queued || []).forEach(function(c) { addQueuedMessage(c); });
      // ⑥ 游标对齐：≤ seq 的帧都已被这份快照包含
      conn.lastSeq = (typeof live.seq === 'number') ? live.seq : 0;
      conn.baseline = true;
      // ⑦ 覆盖位：这份快照已画出「已落定 non_system_count 条」。随后 done 若带的
      //    计数不大于它，说明终稿早在快照里画过了——不许再补一张卡（见文件头部
      //    「快照覆盖位」注释：这是忙时重连后答案重复的第二条路径）。
      _snapCoveredCount =
        (typeof data.non_system_count === 'number') ? data.non_system_count : -1;
      setProcessing(!!live.processing);
      finish(true);
    })
    .catch(function(err) {
      stopWatchdog();
      if (abandoned()) return;   // 见 abandoned()：连闸门都不许碰
      fallback(err);
    });
}