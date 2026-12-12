/* ═══════════════════════════════════════════════════════════
   FP WebUI — 历史回看
   renderHistoryMessages：REST 历史 → 消息 DOM（两遍：工具映射→渲染）
   从 ui.js 按职责拆分（组件模块化），2026-11-08
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

import { copyMsgContent, toggleToolRow, buildThinkBlock, renumberLiveMessages, extractCitations, buildCitationsEl } from './messages.js';
// setLiveMsgIndex 住在 state.js（编号状态），**不**在 messages.js。写错模块名不会
// 在运行时报错，而是在 ESM 链接期直接 SyntaxError → 整个模块图不加载、页面白屏
// 卡死（2026 实测事故）。改动本行后务必跑 tests/test_js_imports.py。
import { setLiveMsgIndex } from './state.js';
import { renderMarkdown, renderMath } from './markdown.js';
import { appendRunningToolRow } from './tools.js';
import { scrollToBottom } from './scroll.js';
import { escapeHtml } from './util.js';

// ── system 卡片折叠 ──
// 为什么默认折叠：role=system 的消息在消息流里是**元信息**而不是对话——compact
// 摘要携带着整段被压掉的历史（动辄上千字）、原始 system prompt / 人格设定更长、
// repair 合成消息也一样。它们全展开时把真正的问答挤出屏幕，翻历史得先划过一整屏
// 机器话。折叠成一行「▸ System + 预览 + 字数」，需要时点开即可（交互与工具行/
// 思考块同一套心智：三角指示 + 点头部切换）。
const SYS_PREVIEW_MAX = 60;

/** system 正文 → 单行预览：压缩空白后截断（首行常是空行或半句话，按全文取更稳） */
function sysPreview(text) {
  var s = String(text || '').replace(/\s+/g, ' ').trim();
  return s.length > SYS_PREVIEW_MAX ? s.slice(0, SYS_PREVIEW_MAX) + '…' : s;
}

/** 点/回车切换 system 卡片开合（监听挂在 .sys-head 上，this = 头部元素） */
function toggleSysCard() {
  var card = this.closest('.sys-msg');
  if (!card) return;
  var collapsed = card.classList.toggle('collapsed');
  this.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
}

// ── 会话历史 ──

/** @param {string} sid
 *  @param {Array} messages  形状与 /messages 一致（含 index 权威编号）
 *  @param {{live?: boolean}} [opts] live=true 表示这份 messages 是**在途快照**
 *    （messages?include_live=1：落盘历史 + 未落盘的本轮，同一编号体系）。
 *    差异只有两处：末尾可能有一条 streaming=true 的在途助手条目（打标记供
 *    stream.adoptStreamCard 接管），以及存在「已调用但还没结果」的工具调用
 *    （要建运行中的行并登记，否则随后的 tool_result 找不到宿主）。 */
export function renderHistoryMessages(sid, messages, opts) {
  var container = document.getElementById('messagesContainer');
  if (!container) return;
  // 历史块先建在 DocumentFragment 里，最后一次性插到容器最前（见函数末尾）。
  // 「先 append 到容器」的写法在异步 + 流式并发下会错序：REST 返回之前插进来的
  // 实时卡片/系统提示都在容器里，历史一 append 就落到了它们后面。
  var frag = document.createDocumentFragment();
  var sep = document.createElement('div');
  sep.className = 'history-separator';
  sep.textContent = '📜 历史记录';
  sep.dataset.fpHistory = '1';
  frag.appendChild(sep);

  var allRendered = [];

  // 最近一张助手卡片的 msg-body：后续 tool 行的内嵌宿主
  var _histToolHost = null;

  // 第一遍：从 assistant 消息构建 tool_call_id → tool_name / tool_args 映射
  //（tool 消息本身只有返回值；调用参数存在对应 assistant.tool_calls 里）
  var toolNameMap = {};
  var toolArgsMap = {};
  // 已有结果的 tool_call_id：快照里「有调用、无结果」的那些才是**在途**调用
  var resolvedIds = {};
  messages.forEach(function(msg) {
    if (msg.role === 'tool' && msg.tool_call_id) resolvedIds[msg.tool_call_id] = true;
  });
  // 在途工具调用：本轮还在跑，随后的 tool_result 事件要落在这张行上
  var pendingRunning = [];
  /* ⚠️ 已知残留（未修，机制已确认）：tool 消息**落进 transcript 时不发任何事件**，
     它的完成态只由 tool_result 事件表达。而 tool_result 的 seq 是在 `io.tool_result()`
     那一刻分配的，tool 消息却要等 result 门/插件钩子若干 await 之后才 append。快照
     若正好取在这段窗口里（seq 已含 tool_result、消息尚未提交），该事件会被去重器当
     「≤ 快照游标」丢掉，于是这张运行中的行再没有任何事件能把它标成完成——它会一直
     显示「运行中…」到下一次重连/刷新为止（那时 tool 消息已进 transcript，快照就对了）。
     影响面：一次视觉停滞，不丢内容、不串消息。彻底修法在源头——**tool 消息提交后
     补发一个事件**（或让 tool_result 在提交之后发布），属 core 工具环排序，不在本次
     改动范围内，故此处只登记机制。 */
  // 真正落地的在途工具行数：它们已经烧进了「顺延 index」，liveMsgIndex 必须
  // 同步推过这些号（见函数末尾编号基准处），否则下一个实时工具行会撞号。
  var runningRows = 0;
  messages.forEach(function(msg) {
    if (msg.tool_calls && msg.tool_calls.length > 0) {
      msg.tool_calls.forEach(function(tc) {
        if (tc.id && tc.function && tc.function.name) {
          toolNameMap[tc.id] = tc.function.name;
          var rawArgs = tc.function.arguments;
          if (rawArgs && rawArgs !== '{}' && rawArgs !== '') {
            try {
              toolArgsMap[tc.id] = JSON.stringify(
                typeof rawArgs === 'string' ? JSON.parse(rawArgs) : rawArgs, null, 2);
            } catch (e) {
              toolArgsMap[tc.id] = typeof rawArgs === 'string' ? rawArgs : JSON.stringify(rawArgs, null, 2);
            }
          }
        }
      });
    }
  });

  // 服务端工具（搜索）：assistant.server_tool_calls[].calls[] 携带
  // queries（模型拆的查询词）与 sources（服务端回传来源）。历史快照里
  // 「调用+结果」同在一个字段里（与实时流的两个事件不同），直接按消息收集。
  var serverToolsByMsg = [];
  messages.forEach(function(msg) {
    if (msg.role !== 'assistant' || !msg.server_tool_calls) return;
    var queries = [];
    var sources = [];
    (msg.server_tool_calls || []).forEach(function(st) {
      var calls = (st && st.calls) || [];
      calls.forEach(function(c) {
        if (Array.isArray(c.queries)) queries = queries.concat(c.queries);
        if (Array.isArray(c.sources)) sources = sources.concat(c.sources);
      });
    });
    if (queries.length || sources.length) {
      serverToolsByMsg.push({ queries: queries, sources: sources });
    }
  });

  var srvToolIdx = -1;   // serverToolsByMsg 游标：仅 assistant 消息消耗
  messages.forEach(function(msg) {
    var group = document.createElement('div');
    group.className = 'msg-group';
    group.dataset.fpHistory = '1';   // 幂等重建的凭据：重渲染前整批摘掉
    group.dataset.rhythm = 'compact';
    group.style.borderBottom = 'none';
    group.style.padding = '1px 0';

    var msgDiv = document.createElement('div');

    // ── system 消息（compact 摘要 / 原始 system prompt / repair 合成）：默认折叠 ──
    // 不显示回溯按钮（system 不计入 /back 索引）。折叠态只占一行，点头部展开。
    if (msg.role === 'system') {
      var sysText = String(msg.content || '');
      msgDiv.className = 'msg sys-msg collapsed';
      msgDiv.innerHTML =
        '<div class="msg-side">' +
          '<div class="msg-avatar tool" aria-hidden="true">📋</div>' +
        '</div>' +
        '<div class="msg-body">' +
          '<div class="msg-header sys-head" role="button" tabindex="0" aria-expanded="false">' +
            '<span class="sys-arrow" aria-hidden="true">▸</span>' +
            '<span class="msg-author tool">System</span>' +
            '<span class="sys-preview">' + escapeHtml(sysPreview(sysText)) + '</span>' +
            '<span class="sys-count">' + sysText.length + ' 字</span>' +
          '</div>' +
          '<div class="msg-content sys-body">' + escapeHtml(sysText) + '</div>' +
        '</div>';
      var sysHead = msgDiv.querySelector('.sys-head');
      if (sysHead) {
        sysHead.addEventListener('click', toggleSysCard);
        // 键盘可达：Enter/Space 与点击等价（role=button 必须配键盘语义）
        sysHead.addEventListener('keydown', function(e) {
          if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
            e.preventDefault();
            toggleSysCard.call(this);
          }
        });
      }
      group.appendChild(msgDiv);
      frag.appendChild(group);
      return;
    }

    if (msg.role === 'tool') {
      // ── tool 消息：紧凑行，内嵌前一张助手卡片（方案C，与实时渲染同构）──
      var toolName = toolNameMap[msg.tool_call_id] || 'Tool';

      var hasResult = msg.content && msg.content !== '';
      var displayResult = hasResult ? msg.content : '(空)';
      // 尝试 JSON 格式化
      try {
        var parsed = typeof displayResult === 'string' ? JSON.parse(displayResult) : displayResult;
        displayResult = JSON.stringify(parsed, null, 2);
      } catch(e) { /* 保持原样 */ }

      var histArgs = toolArgsMap[msg.tool_call_id] || '';
      var argsPreview = histArgs ? histArgs.replace(/\s+/g, ' ').trim() : '';
      if (argsPreview.length > 80) argsPreview = argsPreview.slice(0, 80) + '…';

      // 宿主：前一张助手卡片的 msg-body；缺失（历史截断）→ 兜底独立成组。
      // ⚠️ 判据必须是 frag.contains，**不能**是 document.body.contains：本函数把整批
      //    历史建在脱离文档的 DocumentFragment 里（末尾才 insertBefore 落位），此刻
      //    body.contains 恒为 false → 每一条工具行都被判成「无宿主」，裸挂到卡片外。
      //    真机症状：历史里工具行全部漏出助手卡片（#244）。反向验证见
      //    test_webui_history_tool_nesting_e2e.py::test_25。
      var hostBody = (_histToolHost && frag.contains(_histToolHost)) ? _histToolHost : null;

      var row = document.createElement('div');
      row.className = 'tool-row collapsed';
      // 失败/拦截态复原：transcript 里没有 is_error 字段（那是事件层字段），
      // 靠内容前缀判定 —— 与 core 的文案契约一致：
      //   异常 → "工具执行失败 (<name>): …"；守卫拦截 → "被插件拒绝: …"。
      // 不判定的话，刷新历史后失败的工具行会全部显示 "✅ 完成"，与实时渲染不一致。
      var _histIsError =
        typeof msg.content === 'string' &&
        (msg.content.indexOf('工具执行失败 (') === 0 || msg.content.indexOf('被插件拒绝:') === 0);
      row.dataset.toolState = _histIsError ? 'failed' : 'completed';
      row.dataset.toolName = toolName;
      row.onclick = toggleToolRow;

      row.innerHTML =
        '<div class="tool-row-head">' +
          '<span class="tool-row-icon">▸</span>' +
          '<span class="tool-state-icon">' + (_histIsError ? '❌' : '✅') + '</span>' +
          '<strong class="tool-row-name">🛠️ ' + escapeHtml(toolName) + '</strong>' +
          '<span class="tool-row-args-preview">' + escapeHtml(argsPreview) + '</span>' +
          '<span class="tool-row-status" data-state="' + (_histIsError ? 'failed' : 'completed') + '">' +
            (_histIsError ? '失败' : '完成') +
            (msg.index ? ' · #' + msg.index : '') + '</span>' +
        '</div>' +
        '<div class="tool-row-body">' +
          (msg.index ?
            '<div class="tool-row-meta">' +
              '<span class="msg-index-badge standalone">#' + msg.index + '</span>' +
              '<button class="backtrack-btn" title="回溯到此位置" data-index="' + msg.index + '" aria-label="回溯到位置 ' + msg.index + '">↩ 回溯</button>' +
            '</div>' : '') +
          (histArgs ?
            '<div class="tool-args-block">' +
              '<div class="tool-args-label">参数:</div>' +
              '<pre class="tool-args-json">' + escapeHtml(histArgs) + '</pre>' +
            '</div>' : '') +
          '<div class="tool-result-block">' +
            '<div class="tool-result-label">返回:</div>' +
            '<pre class="tool-result-body">' + escapeHtml(displayResult) + '</pre>' +
          '</div>' +
        '</div>';

      if (hostBody) {
        hostBody.appendChild(row);
      } else {
        // 无宿主：单独成组的裸行（不带头像/回溯，仅兜底展示）
        row.style.marginLeft = '12px';
        group.appendChild(row);
        frag.appendChild(group);
      }
      return;

    } else {
      // ── 普通消息（user / assistant）──
      var roleSuffix = (msg.role === 'user') ? ' user-msg' : ' assistant-msg';
      msgDiv.className = 'msg' + roleSuffix;

      var roleConfig;
      if (msg.role === 'user') {
        roleConfig = { avatar: '👤', author: 'OPERATOR', cls: 'user' };
      } else {
        roleConfig = { avatar: '<img src=\"/static/assets/favicon.png\" width=\"18\" height=\"19\" alt=\"\" style=\"vertical-align:middle\">', author: 'FP', cls: 'assistant' };
      }

      var avatarHtml = '<div class="msg-side">' +
        '<div class="msg-avatar ' + roleConfig.cls + '" aria-hidden="true">' + roleConfig.avatar + '</div>' +
        (msg.index ? '<div class="msg-index-badge">#' + msg.index + '</div>' : '') +
        '</div>';

      msgDiv.innerHTML =
        avatarHtml +
        '<div class="msg-body">' +
          '<div class="msg-header">' +
            '<span class="msg-author ' + roleConfig.cls + '">' + roleConfig.author + '</span>' +
            '<span class="msg-time">#' + (msg.index || '?') + '</span>' +
            (msg.index ? '<button class="backtrack-btn" title="回溯到此位置" data-index="' + msg.index + '" aria-label="回溯到位置 ' + msg.index + '">↩ 回溯</button>' : '') +
            '<button class="copy-btn" title="复制消息内容" aria-label="复制消息内容">📋</button>' +
          '</div>' +
          '<div class="msg-content rendered"></div>' +
        '</div>';

      group.appendChild(msgDiv);

      // 复制按钮事件
      var copyBtn = msgDiv.querySelector('.copy-btn');
      if (copyBtn) copyBtn.onclick = function(e) { e.stopPropagation(); copyMsgContent(this); };

      // 渲染内容
      var contentEl = msgDiv.querySelector('.msg-content');
      // assistant 卡片登记为后续 tool 行的宿主；
      // 纯 tool_calls 无正文的卡片隐藏空内容区（与实时流式同构）
      if (msg.role === 'assistant') {
        _histToolHost = msgDiv.querySelector('.msg-body');
        if (msg.tool_calls && msg.tool_calls.length > 0 && !msg.content) {
          contentEl.classList.add('stream-pending');
        }
        // 在途条目（快照专有）：打标给 stream.adoptStreamCard 接管，后续 chunk
        // 才能续进这张卡而不是另建一张；正文还没到就先把空内容区藏起来。
        if (msg.streaming) {
          msgDiv.dataset.fpStreaming = '1';
          if (!msg.content) contentEl.classList.add('stream-pending');
        }
        // 有调用无结果 = 这条工具还在跑：建「运行中」行并登记进 toolCardMap，
        // 随后第一个 tool_result 才能接上（否则 addToolResult 找不到宿主直接丢弃）。
        if (opts && opts.live && msg.tool_calls && msg.tool_calls.length > 0) {
          msg.tool_calls.forEach(function(tc) {
            var cid = tc && tc.id;
            if (!cid || resolvedIds[cid]) return;
            var fn = tc.function || {};
            pendingRunning.push({
              host: _histToolHost,
              name: fn.name || 'Tool',
              args: fn.arguments,
              callId: cid
            });
          });
        }
      } else {
        // user 消息：宿主作废。历史被截断（tool 消息的助手卡片缺失）时，孤儿工具行
        // 只能走裸行兜底——若沿用更早轮次的卡片，就会挂到**别人的**卡片里（错挂）。
        _histToolHost = null;
      }
      // 思考块：已落盘的 reasoning_content → 折叠态插在正文前（n4 历史回看）
      if (msg.reasoning_content) {
        var thinkEl = buildThinkBlock(msg.reasoning_content);
        thinkEl.classList.add('collapsed');
        thinkEl.querySelector('.think-msg-status').textContent =
          '思考 ' + msg.reasoning_content.length + ' 字';
        contentEl.parentNode.insertBefore(thinkEl, contentEl);
      }
      if (msg.content) {
        contentEl.innerHTML = renderMarkdown(msg.content);
        allRendered.push(contentEl);
      }
      // 服务端工具行（历史）：🔍 搜索 紧凑行，完成态 + 来源列表。
      // 与实时流同构（tool-row.server-tool-row），但历史里调用与结果同字段，
      // 一次建成 completed，不走单槽配对。
      srvToolIdx++;
      var srvTool = serverToolsByMsg[srvToolIdx];
      if (srvTool && _histToolHost && frag.contains(_histToolHost)) {
        var qtext = (srvTool.queries && srvTool.queries.length)
          ? srvTool.queries.join(' · ') : '服务端搜索';
        var srow = document.createElement('div');
        srow.className = 'tool-row server-tool-row';
        srow.dataset.toolState = 'completed';
        srow.onclick = toggleToolRow;
        var sbody = '<div class="tool-args-block">' +
          '<div class="tool-args-label">查询:</div>' +
          '<pre class="tool-args-json">' + escapeHtml(qtext) + '</pre>' +
          '</div>';
        if (srvTool.sources && srvTool.sources.length) {
          sbody += '<div class="server-sources">' + srvTool.sources.map(function (s, i) {
            var title = String(s.title || s.url || '').trim();
            var url = String(s.url || '');
            var snippet = String(s.snippet || '').trim().replace(/\s+/g, ' ');
            var titleHtml = url
              ? '<a class="server-source-title" href="' + url.replace(/&/g, '&amp;').replace(/"/g, '&quot;') + '" target="_blank" rel="noopener">' + escapeHtml(title || url) + '</a>'
              : '<span class="server-source-title">' + escapeHtml(title) + '</span>';
            return '<div class="server-source">' +
              '<span class="server-source-idx">[' + (i + 1) + ']</span>' +
              titleHtml +
              (url ? '<span class="server-source-url">' + escapeHtml(url) + '</span>' : '') +
              (snippet ? '<div class="server-source-snippet">' + escapeHtml(snippet.slice(0, 300)) + '</div>' : '') +
            '</div>';
          }).join('') + '</div>';
        }
        srow.innerHTML =
          '<div class="tool-row-head">' +
            '<span class="tool-row-icon">▸</span>' +
            '<span class="tool-state-icon">✅</span>' +
            '<strong class="tool-row-name">🔍 搜索</strong>' +
            '<span class="tool-row-args-preview">' + escapeHtml(qtext) + '</span>' +
            '<span class="tool-row-status" data-state="completed">完成</span>' +
          '</div>' +
          '<div class="tool-row-body">' + sbody + '</div>';
        _histToolHost.querySelector('.msg-content') ?
          _histToolHost.insertBefore(srow, _histToolHost.querySelector('.msg-content')) :
          _histToolHost.appendChild(srow);
      }
      // 引用面板（annotations → url_citation）：live 与历史共用同一渲染函数
      var citEl = buildCitationsEl(extractCitations(msg.annotations));
      if (citEl && contentEl) contentEl.appendChild(citEl);
    }

    frag.appendChild(group);
  });

  // ── 在途工具行（快照专有）：落在宿主卡片内部的末尾 ──────────────
  // 索引 = 「已出现的最大 index」之后按 tool_calls 顺序顺延：这些调用的 role=tool
  // 消息还没落进 transcript，前端只能这样推（与后端 _entries_from_raw 的
  // non_system_idx 递增口径一致）。
  if (pendingRunning.length > 0) {
    var maxIdx = 0;
    messages.forEach(function(m) { if (m.index != null && m.index > maxIdx) maxIdx = m.index; });
    pendingRunning.forEach(function(it, k) {
      if (!it.host || !frag.contains(it.host)) return;
      var row = appendRunningToolRow(it.host, it.name, it.args, it.callId, maxIdx + 1 + k);
      if (row) runningRows++;
    });
  }

  // ── 落位：历史永远锚定容器最前 ────────────────────────────
  // 语义上历史是「更早的内容」，而实时卡片/系统提示一律 appendChild（更晚）。
  // 只要落位是 insertBefore(firstChild)，顺序就与「REST 何时返回、期间谁插了
  // 什么」彻底解耦——agent 忙时切会话（历史还在路上，新 chunk 先建了卡）
  // 也不会再出现「新消息出现在『📜 历史记录』横幅上方」的倒置。
  // 幂等：先摘掉上一次渲染的历史节点，避免重连重拉叠加出第二套历史。
  var stale = container.querySelectorAll('[data-fp-history]');
  for (var s = 0; s < stale.length; s++) stale[s].remove();
  container.insertBefore(frag, container.firstChild);

  // ── 编号基准：历史末尾 index → 校准实时索引 ────────────────
  // 历史落地前建出来的实时卡片（agent 忙时 chunk 抢在 REST 之前）拿的是 clearUI
  // 归零后的临时号（#1、#2…），必须以历史末尾为基准重排，否则回溯索引整体错位。
  var base = 0;
  for (var m = messages.length - 1; m >= 0; m--) {   // 跳过 system 消息（index 为 null）
    if (messages[m].index != null) { base = messages[m].index; break; }
  }
  renumberLiveMessages(base);

  // 在途工具行已经占用了 base+1 … base+k 这 k 个位置（它们的 role=tool 消息还
  // 没落进 transcript，后端 _entries_from_raw 会按 non_system_idx 顺延发号，
  // 与我们烧进行的号码同一口径）。renumberLiveMessages 把 liveMsgIndex 停在
  // base，不推过这 k 个的话，下一个实时工具行会从 base+1 重新数起 → 徽章撞号，
  // 「↩ 回溯」指向错误位置（比不编号更坏：会丢内容）。
  if (runningRows > 0) setLiveMsgIndex(base + runningRows);

  // 批量渲染公式
  if (allRendered.length > 0) {
    renderMath();
  }

  scrollToBottom(true);  // 历史加载/回溯 = 视图重置 → 强制滚底
}




