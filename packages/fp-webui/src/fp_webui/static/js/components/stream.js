/* ═══════════════════════════════════════════════════════════
   FP WebUI — 流式轮
   llm_start→chunk→llm_end 生命周期 + 思考块折叠/终渲染（_stream 模块私有）
   从 ui.js 按职责拆分（组件模块化），2026-11-08
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { setToolContainerEl, messagesEl } from './state.js';
import { scrollToBottom } from './scroll.js';
import { addAssistantMessage, buildThinkBlock } from './messages.js';
import { removeThinking } from './thinking.js';
import { renderMarkdown, renderMath } from './markdown.js';

/* ═══════════════════════════════════════════════════════════
   流式显示 — 思考块 + 正文流式（n3）
   生命周期（一轮 LLM 调用 = llm_start → … → llm_end）：
     llm_start        → startStreamRound()（重置状态，spinner 由 showThinking 管）
     thinking_content → 思考块懒建（展开态）+ 文本累积，50ms 节流 flush
     chunk            → 首块：折叠思考块；正文消息懒建，100ms 节流重渲染 markdown
     stream_end       → flush（后端已先冲刷缓冲再发，顺序安全）
     llm_end/done/…   → finalizeStreamRound()：终渲染 + 清理
   折叠策略：正文到达前思考块展开；首个正文 chunk 到达即折叠为
   「思考 N 字 · Xs」单行（点击可再展开，保留全文）。
   ═══════════════════════════════════════════════════════════ */
var _stream = null;
// 轮次序号：每轮终结（done/cancelled/error）推进一次，流式轮创建时打上当时的
// 序号（_stream.turnSeq）。_stream 终轮**不销毁**（迟到 token 要并入本轮元素），
// 于是它天然会活过轮次边界——没有序号就无法区分「本轮卡片」与「N 轮前的卡片」。
var _turnSeq = 0;
// 最近若干轮已渲染的正文字（finalizeStreamRound 落定的权威全文，滚动窗口）：
// 用来识别「更早轮次迟到的正文帧」。后端 _pub 是 fire-and-forget，末批 token 曾
// 排在 llm_end 之后，若此时下一轮已 startStreamRound，这批文本就落进**新卡片**
// → 同一条回复显示两次（后端侧已由 io.drain() 从源头钉住顺序，这里是前端侧防线）。
//
// 为什么是**窗口**而不是"最后一个"：迟到帧未必只晚一轮。实测形状是「第 2 轮已
// done，第 1 轮的末批 token 才刷出」——只存最后一轮的话，判据已被第 2 轮覆盖，
// 这段文本就漏检并另起一张卡（e2e `late_tail_chunk_into_next_round` 抓到的正是
// 这个）。窗口取 4 轮足够覆盖批量缓冲可能积压的轮数，且成本可忽略。
var _sealedTexts = [];
var SEALED_WINDOW = 4;
var THINK_FLUSH_MS = 50;    // 思考文本 DOM flush 节流
var CONTENT_FLUSH_MS = 100; // 正文 markdown 重渲染节流

/** 终结当前轮：此后新建的流式轮才算「下一轮」，旧轮卡片不再被终渲染认领 */
export function endStreamTurn() { _turnSeq++; }

/** 现存流式轮是否属于当前这一轮（命令轮没有 llm_start，会撞上上一轮的残留） */
function isCurrentTurnRound() { return !!_stream && _stream.turnSeq === _turnSeq; }

/* ── 偏移对齐（重连快照与增量帧的拼接缝）──────────────────────────
   后端每批正文/思考事件都带 ofs = 该批首字符在本轮文本里的偏移（轮内从 0 起）。
   重连快照已经把「截至某偏移的文本」整体渲染过了，随后到达的批次可能整批或
   部分已被包含——不裁就会把同一段文字追加第二遍（重连后最典型的"内容重复"）。
   返回本批中**尚未计入**的尾部；空串 = 整批重复，调用方直接丢弃。
   保守边界：已知偏移大于本地长度（本页错过了批次）时不裁、照单追加——
   llm_end/done 的终稿会整段覆盖，宁可短暂错位也不丢字。 */
function trimByOffset(text, ofs, curLen) {
  if (typeof ofs !== 'number' || !text) return text;
  if (ofs + text.length <= curLen) return '';        // 整批已包含
  if (ofs < curLen) return text.slice(curLen - ofs);  // 裁掉已包含的前缀
  return text;
}

export function startStreamRound() {
  finalizeStreamRound(); // 上一轮残留兜底（flush + 终渲染）
  setToolContainerEl(null); // 新一轮：工具行宿主重置，不复用上一轮卡片
  _stream = {
    turnSeq: _turnSeq,
    thinkStart: 0,           // 首个思考 token 到达时刻：思考时长的起点
    thinkText: '', thinkEl: null, thinkTimer: null, thinkTicker: null, foldAt: 0,
    contentText: '', contentEl: null, contentTimer: null,
    closed: false  // llm_end/done 后置 true：迟到 token 并入本轮，不新建块
  };
}

/* ── 思考块状态行 ──
   展开期「思考中 · N 字 · Xs」随思考逐步走表；折叠后「N 字 · Xs」定格。
   字数一律取 thinkText.length（真实全文），不做 token 长度累加：累加值在迟到
   token 并入正文块之后会与块里实际显示的文本失配（曾出现「思考 482 字」而块内
   实为 565 字）。时长同理——基准取首个思考 token（真正开始思考那刻），不含首字
   延迟 TTFT：标签写的是「思考 Xs」，把模型还没开口的等待算进去就是不实。 */

/** 思考已进行多久；折叠后冻结在折叠时刻 */
function thinkElapsedMs(s) {
  var end = s.foldAt || Date.now();
  return Math.max(0, end - (s.thinkStart || end));
}

/** 把字数/时长写进状态行（前缀由折叠态推导，无需另传参）。
    正文块与状态行同源同刻更新：只刷状态行、正文走 50ms 节流的话，真机上采到过
    「状态行 175 字 / 块内 68 字」的瞬时脱钩。思考正文是纯 textContent（无 markdown
    解析），顺手同步的代价可忽略，换来「眼见字数 = 块内字数」的恒定一致。 */
function renderThinkStatus(s) {
  if (!s || !s.thinkEl) return;
  var statusEl = s.thinkEl.querySelector('.think-msg-status');
  var bodyEl = s.thinkEl.querySelector('.think-msg-body');
  var text = s.thinkText || '';
  if (!statusEl) return;
  if (bodyEl && bodyEl.textContent !== text) {
    bodyEl.textContent = text;
    bodyEl.scrollTop = bodyEl.scrollHeight;
  }
  var folded = s.thinkEl.classList.contains('collapsed');
  statusEl.textContent =
    (folded ? '思考 ' : '思考中 · ') +
    text.length + ' 字 · ' +
    (thinkElapsedMs(s) / 1000).toFixed(1) + 's';
}

/** 思考期走表：文本按 50ms 才 flush，但模型停顿时字数不变、时长仍在走 */
function startThinkTicker(s) {
  stopThinkTicker(s);
  s.thinkTicker = setInterval(function() {
    if (s.foldAt) { stopThinkTicker(s); return; }        // 已折叠：时长定格
    if (!s.thinkEl || !s.thinkEl.isConnected) { stopThinkTicker(s); return; }
    renderThinkStatus(s);
  }, 200);
}

function stopThinkTicker(s) {
  if (s && s.thinkTicker) { clearInterval(s.thinkTicker); s.thinkTicker = null; }
}

/** 折叠思考块为单行摘要（保留全文可展开）。幂等：重复调用只刷新状态行 */
function foldThinkEl(s) {
  if (!s || !s.thinkEl) return;
  if (!s.foldAt) s.foldAt = Date.now();  // 首次折叠定格时长
  s.thinkEl.classList.add('collapsed');
  renderThinkStatus(s);
  stopThinkTicker(s);
}

export function streamThinkToken(token, ofs) {
  // 空 token 不是思考内容：provider 常在流首/无思考轮发空帧（reasoning_content=""）。
  // 若照单全收，会在没有思考的轮次里凭空长出「思考 0 字」空块——折叠后留一行噪音，
  // 且把「是否已建块」这个状态误置，后续真实正文到达时折叠的就是这个假块。
  if (!token) return;
  token = trimByOffset(token, ofs, _stream ? _stream.thinkText.length : 0);
  if (!token) return;
  if (!_stream) startStreamRound();
  if (!_stream.thinkEl) {
    // 首个思考 token：spinner 让位给真内容
    removeThinking();
    // 回复卡片先行创建，思考块插在卡片内部（header 与 content 之间），
    // 与历史回看路径同构——不再裸挂 msg-group 下破坏卡片统一性
    if (!_stream.contentEl) _stream.contentEl = addAssistantMessage('');
    // 正文未到：隐藏空的 .msg-content，避免思考期卡片下方出现空白占位
    _stream.contentEl.classList.add('stream-pending');
    _stream.thinkEl = buildThinkBlock('');
    _stream.thinkStart = Date.now();   // 起表：此刻起才算「思考」
    _stream.contentEl.parentNode.insertBefore(_stream.thinkEl, _stream.contentEl);
    renderThinkStatus(_stream);      // 建块即给「思考中 · 0 字 · 0.0s」，不留空状态行
    startThinkTicker(_stream);       // 走表：模型停顿时字数不动，时长照走
    scrollToBottom();
  }
  _stream.thinkText += token;
  if (_stream.closed) {
    // 迟到 token（llm_end 后 fire-and-forget 排序晚到）：直写终帧，不排定时器
    if (_stream.thinkTimer) { clearTimeout(_stream.thinkTimer); _stream.thinkTimer = null; }
    var lateBody = _stream.thinkEl.querySelector('.think-msg-body');
    lateBody.textContent = _stream.thinkText;
    lateBody.scrollTop = lateBody.scrollHeight; // 内部滚动区（40vh 封顶）跟随到底
    renderThinkStatus(_stream);      // 字数补进状态行（时长已随折叠定格）
    return;
  }
  if (_stream.thinkTimer) return;
  _stream.thinkTimer = setTimeout(function() {
    if (!_stream || !_stream.thinkEl) return;
    _stream.thinkTimer = null;
    var body = _stream.thinkEl.querySelector('.think-msg-body');
    body.textContent = _stream.thinkText;
    body.scrollTop = body.scrollHeight; // 内部滚动区跟随到底，最新思考始终可见
    renderThinkStatus(_stream);      // token 到达即刻刷新，不等下一拍走表
    scrollToBottom();
  }, THINK_FLUSH_MS);
}

export function streamContentChunk(chunk, ofs) {
  // 空正文不是「正文已到」：provider 会在思考中途发空 content 帧，照单全收会让
  // 思考栏在思考仍在进行时就被折叠（用户看到的就是「思考栏没展开/提前收起」）。
  // 只让步进真实文本的 chunk 承担折叠与建卡。
  if (!chunk) return;
  // 偏移对齐（见 trimByOffset）：快照已渲染过这截前缀就不再追加第二遍。
  chunk = trimByOffset(chunk, ofs, _stream ? _stream.contentText.length : 0);
  if (!chunk) return;
  // 迟到帧防御（见 _sealedTexts 注释）：本轮还没有任何正文字，且这批文本正是
  // **某个已落定轮次**全文的**尾段** → 它是那一轮的末批 token，丢掉即可。
  // 丢弃是安全的：即使误判（新一轮首帧恰好与上轮尾段同文），该轮 llm_end 的
  // finalContent 会整段重渲染权威全文，用户看到的正文不会少字。
  // 单字符/两字符的 chunk（换行、"。"）尾段匹配没有分辨力，不参与判定。
  if (chunk.length >= 3 && (!_stream || !_stream.contentText)) {
    for (var i = 0; i < _sealedTexts.length; i++) {
      if (_sealedTexts[i].slice(-chunk.length) === chunk) {
        console.debug('[stream] 丢弃已落定轮次的迟到正文帧', chunk.length);
        return;
      }
    }
  }
  if (!_stream) startStreamRound();
  // 正文到达 → 思考块折叠（用户决策：正文前展开，正文流式时折叠）
  if (_stream.thinkEl) foldThinkEl(_stream);
  if (!_stream.contentEl) {
    // 复用 addAssistantMessage 的完整消息结构（头像/时间戳/回溯/复制 + liveMsgIndex 记账）
    _stream.contentEl = addAssistantMessage('');
  }
  // 正文首块到达 → 取消空占位隐藏
  _stream.contentEl.classList.remove('stream-pending');
  _stream.contentText += chunk;
  if (_stream.closed) {
    // 迟到 chunk：直写终帧，不排定时器
    if (_stream.contentTimer) { clearTimeout(_stream.contentTimer); _stream.contentTimer = null; }
    _stream.contentEl.innerHTML = renderMarkdown(_stream.contentText);
    return;
  }
  if (_stream.contentTimer) return;
  _stream.contentTimer = setTimeout(function() {
    if (!_stream || !_stream.contentEl) return;
    _stream.contentTimer = null;
    _stream.contentEl.innerHTML = renderMarkdown(_stream.contentText);
    scrollToBottom();
  }, CONTENT_FLUSH_MS);
}

/** 终渲染：flush 残余 + 用权威全文重渲染。
    轮次置 closed 但不销毁——迟到 token（后端 _pub fire-and-forget 排在
    llm_end 之后的末批）并入本轮元素，避免开孤儿思考块。返回是否已显示正文 */
export function finalizeStreamRound(finalContent) {
  if (!_stream) return false;
  var s = _stream;
  s.closed = true;
  if (s.thinkTimer) { clearTimeout(s.thinkTimer); s.thinkTimer = null; }
  if (s.contentTimer) { clearTimeout(s.contentTimer); s.contentTimer = null; }
  if (s.thinkEl) {
    s.thinkEl.querySelector('.think-msg-body').textContent = s.thinkText;
    // 轮次结束一律折叠：纯思考 + 工具调用的轮次根本没有正文 chunk 来触发折叠，
    // 少了这一处，这类卡片的思考栏会一直展开着（用户看到的「不自动折叠」）。
    foldThinkEl(s);
  }
  stopThinkTicker(s);
  // 卡片可能已随 clearUI 作废（重连 resync / 回溯重拉）：此时再写就是写进
  // 脱离文档的"幽灵卡"——写成功了、用户什么也看不到。判为未显示，交回调用方重渲染。
  var shown = !!s.contentEl && document.body.contains(s.contentEl);
  if (shown && finalContent != null) {
    // 权威全文覆盖（llm_end.content / done.final_content）
    s.contentEl.classList.remove('stream-pending');
    s.contentEl.innerHTML = renderMarkdown(finalContent);
    renderMath();
  }
  // 落定本轮正文字：供 streamContentChunk 识别「更早轮次的迟到帧」
  var sealed = finalContent != null ? finalContent : s.contentText;
  if (sealed) {
    _sealedTexts.push(sealed);
    if (_sealedTexts.length > SEALED_WINDOW) _sealedTexts.shift();
  }
  scrollToBottom();
  return shown;
}

/** done 专用终渲染：只承接**本轮**的流式卡片，并推进轮次序号。

    命令轮（/sc、/task、/memory…）不走 llm_start → startStreamRound 不重置
    _stream，它仍指向上一轮的卡片（终轮不销毁，见上）。若 done 照旧把
    `final_content` 写进去，命令输出的文本就会**覆盖上一轮的正文**：
    卡片看似"被吞掉"、信息缺失，而刷新页面走 REST 历史又完好无损
    （典型症状：/sc 的结果出现在上一轮答案的位置、命令气泡反而在它下面）。
    故：跨轮不写，交回调用方 addAssistantMessage 另起卡片。

    返回 true 表示「本轮正文已由流式卡片承载」（调用方跳过重复渲染）。*/
export function finalizeStreamRoundForDone(finalContent) {
  var sameTurn = isCurrentTurnRound();
  var shown = sameTurn ? finalizeStreamRound(finalContent) : false;
  endStreamTurn();  // 本轮到此终结：下一轮的卡片必须换序号
  return shown;
}

/** clearUI 配套：摘掉流式轮的 DOM 引用（卡片随容器被清空，已成幽灵节点）。

    为什么不能只清容器：`_stream` 是轮次级状态（终轮不销毁，迟到 token 要并入），
    它攥着 thinkEl / contentEl 两个 DOM 引用。`messagesEl.innerHTML = ''` 之后这两个
    引用指向脱离文档的元素，而 streamContentChunk 看到 contentEl 已存在就不再建卡——
    于是后续所有正文都写进无人可见的幽灵卡：**看起来 agent 卡死、其实一直在输出**。
    重连 resync / history_changed 重拉 / agent 忙时切会话，都是这条路径。

    只摘 DOM、**保留累积文本**（thinkText / contentText）：下一个 token 到达时
    `if (!_stream.contentEl)` 会重建卡片，节流 flush 把累积全文一次写进去，
    已生成的内容不会因为清屏而丢。 */
export function detachStreamDom() {
  if (!_stream) return;
  if (_stream.thinkTimer) { clearTimeout(_stream.thinkTimer); _stream.thinkTimer = null; }
  if (_stream.contentTimer) { clearTimeout(_stream.contentTimer); _stream.contentTimer = null; }
  stopThinkTicker(_stream);
  _stream.thinkEl = null;
  _stream.contentEl = null;
  // 容器已清空：历史会由 REST 重拉权威渲染，旧轮次的正文字不再作判据
  // （留着会把新一轮首帧误判成迟到帧——虽然终渲染能兜住，但没必要冒险）。
  _sealedTexts = [];
}

/** 快照重建前的**全面**复位（比 detachStreamDom 更彻底）。
    区别就在「累积文本」：detachStreamDom 故意保留 thinkText/contentText，因为它是
    「清屏但继续追加」；而重连快照**自带**在途全文（且已渲染进 DOM），若沿用旧累积，
    下一批 chunk 会接在旧文本后面 → 正文凭空多出一截（重连后最典型的"内容重复"）。
    故这里连累积一起丢掉、并推进轮次序号：本页所有旧卡片就此作废，归属重判。 */
export function resetStreamEpoch() {
  if (_stream) {
    if (_stream.thinkTimer) { clearTimeout(_stream.thinkTimer); _stream.thinkTimer = null; }
    if (_stream.contentTimer) { clearTimeout(_stream.contentTimer); _stream.contentTimer = null; }
    stopThinkTicker(_stream);
  }
  _stream = null;
  _sealedTexts = [];
  _turnSeq++;
}

/** 把快照里「还在写」的那张卡接管为本轮流式卡（快照与后续 chunk 的拼接点）。
    快照的 messages 末尾可能有一条 streaming=true 的助手条目（正文/思考已累计到
    某一偏移，但本轮还没结束）。它已经由 renderHistoryMessages 画成普通卡片，
    若撒手不管，后续 chunk 会因 `_stream` 为空而**另建**一张卡——用户看到同一条
    回复裂成两张。这里把它挂回 `_stream`，正文/思考的累积从快照给的长度起算，
    于是 ofs 裁剪与终渲染都落在同一张卡上。 */
export function adoptStreamCard(opts) {
  opts = opts || {};
  var card = messagesEl.querySelector('[data-fp-streaming]');
  if (!card) return false;
  var contentEl = card.querySelector('.msg-content');
  if (!contentEl) return false;
  // 选择器必须与 buildThinkBlock 产出的类一致（.think-msg）。写成不存在的旧名
  // 会**恒取不到**：后续 think_token 于是认为「还没有思考块」，在同一张卡里再
  // build 一个空块插进去 —— 快照的思考内容旁边凭空多一块，正是本次要消灭的
  // 双份渲染。
  var thinkEl = card.querySelector('.think-msg');
  var content = opts.content || '';
  _stream = {
    turnSeq: _turnSeq,
    thinkStart: Date.now(),
    thinkText: opts.thinking || '',
    thinkEl: thinkEl,
    thinkTimer: null, thinkTicker: null,
    // 折叠只由「正文是否已到」决定，与实时路径同一规则（正文前展开、正文流式
    // 时折叠）。无脑折叠会让「仍在思考」显示成「思考 Xs」已完结，而时长定格在
    // 接管那一刻。
    foldAt: (thinkEl && content) ? Date.now() : 0,
    contentText: content,
    contentEl: contentEl, contentTimer: null,
    closed: false
  };
  // 后续工具行挂进这张卡（与实时路径同构：一张助手卡 = 一轮的宿主）
  setToolContainerEl(card.querySelector('.msg-body'));
  if (thinkEl) {
    if (content) thinkEl.classList.add('collapsed');
    renderThinkStatus(_stream);
    if (!content) startThinkTicker(_stream);   // 仍只有思考：时长照走，别冻住
  }
  return true;
}

