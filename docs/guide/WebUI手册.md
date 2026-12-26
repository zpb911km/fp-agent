# FP WebUI 使用手册

> **版本**: 1.0.0  
> **文件**: `fp_webui/main.py` + `fp_webui/static/index.html`  
> **端口**: 8765（默认）

---

## 目录

1. [概述](#1-概述)
2. [快速启动](#2-快速启动)
3. [功能一览](#3-功能一览)
4. [架构说明](#4-架构说明)
5. [API 参考](#5-api-参考)
6. [WebSocket 协议](#6-websocket-协议)
7. [认证机制](#7-认证机制)
8. [会话管理](#8-会话管理)
9. [热重载机制](#9-热重载机制)
10. [开发指南](#10-开发指南)

---

## 1. 概述

WebUI 是 FP 的**浏览器界面**，以插件模式运行在 Agent 核心之上，**不修改** `fp_core/core/` 中的任何代码。

它提供了：

| 功能 | 说明 |
|------|------|
| 🖥️ **实时聊天** | 通过 WebSocket 流式通信，实时推送思考/工具调用/回复 |
| 🔐 **Token 认证** | 启动时自动生成唯一 Token，防止未授权访问 |
| 📋 **会话管理** | 查看历史会话、切换、删除、回溯到任意位置 |
| 🔄 **热重载** | 不重启服务器即可刷新 Agent 代码（开发利器） |
| 🆕 **新建 Agent** | 创建全新 Agent 实例（完全重置状态） |
| 🎨 **深色主题** | 赛博朋克风格 UI，响应式适配桌面/平板/手机 |
| 📐 **公式渲染** | 使用 KaTeX 渲染 LaTeX 数学公式 |
| 📝 **Markdown** | 使用 marked.js 渲染 Markdown 内容 |

---

## 2. 快速启动

### 2.1 环境要求

```bash
pip install 'fastapi[standard]' uvicorn
```

### 2.2 启动

```bash
cd /path/to/fp-agent

# 方式一：模块启动（推荐）
python3 -m app.webui.main

# 方式二：直接启动
pip install fp-agent[webui]
fp-webui
```

### 2.3 启动参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--host` | `0.0.0.0` | 监听地址 |
| `--port` | `8765` | 监听端口 |
| `--reload` | 关闭 | 启用 uvicorn 热重载（开发用，修改 `.py` 文件自动重启） |

### 2.4 访问

启动后终端会打印：

```
  🌐  WebUI: http://0.0.0.0:8765
  🔌  WS:    ws://0.0.0.0:8765/ws/chat
  📡  API:   http://0.0.0.0:8765/api/health
  🔑  启动 Token: xxxxxx
  📄  已写入: /path/to/fp-agent/.webui_token
```

打开浏览器访问 `http://localhost:8765`，输入 Token 即可使用。

> **内网穿透**：如果在远程服务器上运行，可以用 `--host 0.0.0.0`（默认），通过 IP 访问。

---

## 3. 功能一览

### 3.1 聊天界面

- **发送消息**：在底部输入框输入；发送键语义**跟着输入设备走**（由
  `pointer: coarse` 且无 `any-pointer: fine` 判定，结果写到 `html[data-input-mode]`）：
  桌面（`keyboard`）= `Enter` 发送 / `Shift+Enter` 换行；触屏（`touch`）= `Enter` 换行、
  发送只走 ➤（手机没有 Shift，不该沿用桌面语义）。提示文案（`.input-hint`）与 ask 卡片
  的按键说明同源二选一。输入法组合中（`isComposing` 或 keyCode 229）的回车只确认候选词，
  任何模式都不发送
- **输入框可上下滑动**：高度上限**只由 CSS `max-height` 决定**（`min(240px, 40dvh)`），
  超出后**框内**滚动而不是整页滚。三条约束保证手感：①`autoResize` 只写内容真实高度
  （`height:auto` → `scrollHeight`），封顶交给浏览器——**不再**用
  `parseFloat(getComputedStyle().maxHeight)` 自算一遍（该值写成 `min(...)` 时是 `NaN`，
  会被静默兜成 160，于是「框多高」与「是否溢出」变成两套真相）；②量高会临时塌陷、
  必然把 `scrollTop` 夹回 0，故先记下原位置，贴底则保持贴底、否则还原用户拖到的位置；
  ③`touch-action: pan-y` 让竖向手势归输入框，但它**只是「允许 pan」，不参与手势仲裁**：
  聚焦的 textarea 里手指落在文字上竖拖，会被判成「拖光标/扩选区」，原生滚动压根不启动
  （表现为怎么拖都纹丝不动）。因此 `bindTouchScroll`（`components/scroll.js`）兜底：
  拖起来先看浏览器有没有真的滚，没滚就临时打开 `readOnly` 退出编辑态、自己写 `scrollTop`，
  松手还原只读状态与选区；位移 <6px 的点按全程不干预，光标定位不受影响
- **忙时是「两个键」而不是「一个键变形」**：`➤` 的语义恒为发送，agent 忙时变为
  **排队**（`title` 与触屏提示写明），`⏹️` 只在忙时出现在 `➤` 左侧。曾经的写法是忙时把
  `➤` 顶替成 `⏹️`：桌面还有 `Enter` 这条暗路可发，触屏（`Enter` 只能换行）则**没有任何
  发送入口**——两个语义不同、可撤销性相反的动作，必须是两个键。`➤` 固定在最右，忙闲切换
  时位置不漂移；取消在途中只置灰 `⏹️`，`➤` 仍可用（取消往往正是为了「停掉重说」）。
  `⏹️` 打断的是**实例上正在跑的那一轮**，含你看不见的后台唤醒轮（后台任务终态、邻居消息、
  排队消息消费都会自己起一轮），不只是你刚发的那条
- **消息由事件驱动显示**：所有用户消息（直发、空闲泵注入、排队消费、
  命令回显）统一经 `user_message` ws 事件渲染，前端不做本地乐观渲染——
  多设备单端口访问时各端看到同一份消息流，且与历史 REST 视图一致
- **卡片归属按轮次判定**：`llm_start` 开新一轮并新建流式卡片，`done` 只把终稿写回
  **本轮**卡片。终轮卡片有意不销毁（迟到的 token 仍要并入），所以 `done` 必须核对
  轮次序号——命令轮（`/sc`、`/task` …）不发 `llm_start`，若让它无条件认领残留卡片，
  命令输出就会覆盖掉上一轮的答案正文（症状：上方卡片被吞、刷新又好了，因为落盘历史
  没坏、坏的是实时 DOM）。`error`/`cancelled` 终结本轮，`resync` 重建 UI 后旧卡片
  指针作废、终稿一律新建卡片
- **运行中发送**：处理中输入框保持可用，消息经 `submit()` 排队、在当前轮次环顶
  穿插消费；`queued` 回执经总线广播，全设备渲染 `⏳ 已排队` 标记气泡，
  消费落盘时由 `user_message` 事件就地转正；轮次结束（`done`）时清除
  残留标记。运行中输入斜杠命令会被拒（`queue_error` 事件，仅提示、不改变处理状态）
- **实时反馈**：Agent 思考时显示动画进度条，思考 token 到达后切换为卡片内
  的展开式思考块（正文到达、或本轮转入工具调用/结束时自动折叠，状态行实时显示字数与时长）；
  工具调用以紧凑行内嵌在助手卡片中
- **序号徽章**：user/assistant 卡片头像下方显示 `#N` 徽章，序号与后端上下文
  索引（`/back` 所用）对齐——工具消息占一个序号、命令轮不占号，跳号是
  对齐关系的自解释呈现
- **历史与实时保序**（重连 / 切会话 / agent 正忙时最容易翻车的一处）：全量重拉的历史
  先建成 `DocumentFragment`、最后 `insertBefore(firstChild)` 锚定容器**最前**，实时卡片
  再按到达顺序接在后面——顺序与「谁先返回」解耦，不会出现「新消息从历史顶部往下长」。
  编号只认一个基准：历史落地后由历史最后一条的 index 决定 `base`，`renumberLiveMessages`
  按**文档序**统一重排实时卡片（含工具行内徽章），不在两处各算一遍。清屏时流式轮的 DOM
  引用会被摘掉但累积文本保留（`detachStreamDom`），下个 token 到达即重建卡片并补写全文
- **历史里的工具行必须内嵌助手卡片**（`components/history.js`）：宿主是「前一张助手卡片的
  `.msg-body`」，并行 `tool_calls` 共用同一张卡。**两个判据都是有来历的坑**：① 查宿主是否
  仍可用只能用 `frag.contains()`，**不能用 `document.body.contains()`**——整批历史建在脱离
  文档的 `DocumentFragment` 里（末尾才 `insertBefore` 落位），用后者在建卡期恒为 false，
  会把每条工具行都判成「无宿主」而裸挂到卡片外（节点自带 `margin-left:12px`，肉眼即
  「工具漏出来了」）；② 遇到 user 消息必须清空宿主——历史被截断（tool 消息的助手卡片缺失）
  时，孤儿工具行应走裸行兜底，沿用旧宿主就会挂进**别人的**卡片。回归锚点：
  `fp-webui/tests/e2e/test_webui_history_tool_nesting_e2e.py`（DOM 祖先 + 几何盒子双判据）
- **回溯按钮**：每条消息右侧的 `↩ 回溯` 按钮（工具行展开态也有），可回到该
  位置重新对话
- **自动跟随滚动**：会话列表贴底（<80px）时新内容自动滚到底；上滑解除跟随
  （可自由翻阅历史），滑回底部自动恢复跟随。视图重置类场景（加载历史、
  切换会话、回溯）仍强制滚底
- **复制按钮**：每条消息头部的 `📋` 按钮，复制该消息的纯文本内容，成功后
  按钮短暂高亮。经 `http://IP` 非安全上下文访问（`--expose` 局域网场景）时
  浏览器没有 Clipboard API，前端自动降级到 `execCommand('copy')`；两条通道
  都失败则按钮短暂显示 `⚠`，不假报成功

### 3.2 顶栏按钮

顶栏只留**视图开关**，会话级操作全部收进左侧边栏（见 3.4）。

| 按钮 | 功能 |
|------|------|
| ☰ **侧栏** | 展开 / 折叠左侧边栏（窄屏下退化为会话抽屉）。位置在最左，贴 sidebar 上缘，折叠后正对展开位置 |
| ☀️/🌙 **主题** | 切换深色 / 浅色主题（状态存 `localStorage.webui_theme`） |

### 3.3 工具调用

工具调用不再独立成卡，而是以**紧凑行**内嵌在当轮助手卡片中（一张卡片
承载一轮的思考块、正文与全部工具行）：

- 单行显示：状态图标 + 工具名 + 参数预览（80 字符截断）+ 运行状态
- ⏳ 运行中：行展开，参数完整可见（脉冲边框提示进行中）
- ✅/❌ 完成后：自动折叠为单行，结果追加在参数下方——点开可对照
  「什么输入带来什么输出」，内容完整显示不设高度上限
- 工具行展开态显示消息序号 `#N` 与 `↩ 回溯` 按钮，与后端上下文索引对齐
- 参数下方「原始 JSON」是行内 `<details>`：点击只展开自身并撑开所在行，
  **不会**冒泡触发整行折叠翻转（行的折叠仍只由点行头/行身切换）
- 历史会话渲染同构：tool 消息折叠为行，内嵌在前一张助手卡片内
- 纯工具调用轮（无思考/正文）懒建空卡片，只留 header 与工具行

**服务端工具**（DeepSeek 服务端搜索等，由服务端执行、不经本地执行器）：

- `server_tool_call` → 紧凑搜索行 `🔍 搜索: q1 · q2`（查询词可见）
- `server_tool_result` → 行内 completed + 来源列表（`[N] title — url`，可点击）
- 答案气泡底部**引用卡片**：`llm_end` 的 `annotations`（url_citation）与
  `server_tool_result` 的 sources 双源合流，live 与历史重放共用同一渲染
- **刷新后的历史回看**：数据来自 `GET /api/sessions/{id}/messages`，条目需带
  `server_tool_calls`（🔍 搜索行）与 `annotations`（引用卡片）两字段——
  两者随会话落盘，读侧不透出就会表现成「当场看得见、一刷新就没了」
- 服务端工具行与本地工具行同锁串行，视觉一致

### 3.4 侧边栏与历史会话

会话列表是**常驻左侧边栏**（不是浮层），`☰` 折叠；窄屏下退化为抽屉 +
半透明 scrim，点 scrim 关闭。

**侧栏头部**：🆕 新建会话 · 🔄 重载（进程级热重启，等价 `/reload`，见 10.2）·
⟳ 刷新（重算列表并按需刷新当前会话关键词）。

**搜索**：输入即过滤，匹配正文 / 标题 / 关键词，多词取「同现」而非任一命中。

**会话卡片**主行只留两样：`summary` + 3 个关键词（右上角原有的 `⋯` 小按钮已删除）。
日期、消息数、创建时间等元信息与操作全部收进二级菜单——列表只用来辨认
「这个会话在干什么」，不用来罗列数据。

**开合入口 = 卡片本身**：点卡身（或聚焦后按 `Enter` / `Space`）展开/收起二级菜单，
展开态由卡片自己的边框与底色回执（同列表只允许一张展开）。手机端条目够大，
比原来 23×21 的 `⋯` 好按得多；`⋯` 删除后开合状态只有卡身一个来源，不再有
两个按钮各记一份 `aria-expanded`。

- 每个会话标题下方显示 3 个关键词（后端 KL 管线预算好，前端只读）：标题常是
  「推送」「ok」这类无信息内容，靠关键词辨认它在干什么
- 二级菜单：**pwd 行** + 会话元信息 + token 明细 + `↗ 打开会话` + 删除
  （当前会话不可删除）+ ⟳ 重算 kw（重算走 `POST /api/sessions/{id}/refresh`，
  本地 KL 管线、零 LLM）
- **pwd 行**（菜单 meta 首行）：`📁 <会话创建时的工作目录> pwd`。它是「这条对话
  在哪个项目里」的唯一线索，也是 meta 里唯一**不设长度上限**的一行——长路径
  任意位置折行、**不截断不省略**（覆盖 `.sim-v` 的 `nowrap`/`ellipsis`）。
  早期会话没记 `cwd` → 该行不渲染（不造空行）。
- **切会话是显式按钮**：点卡身**不再**切换会话（原来「点一下卡片就跳过去」，
  误触率高），改由菜单里的 `↗ 打开会话` 执行；当前会话那颗显示 `✓ 当前`。
- **token 明细**（二级菜单里逐行，只有花过 token 的会话才显示）：
  `🪙 总计` / `📥 输入未命中` / `🎯 输入命中` / `⬇ 输出` / `⚡ 命中率` 五行，
  数字千折 `k`、百万折 `M`（`2.96M`），悬浮显示精确值与口径说明。数据来自
  `meta.token_usage`（**每轮问答落盘**的累计快照），后端摘成成品行下发，
  前端只插值——口径不写第二份。两个诚实的边界：①模型未上报缓存细分时，
  输入退化成单行「输入」、命中率显示 `—`（不填 0%）；②思考 token 已含在
  「输出」内，只进悬浮说明，不另开一行重复计数。
- **改标题**：点开卡片后的 `✎ 重命名` 进入就地编辑——标题原地变输入框，
  `Enter` 保存、`Esc` 取消、失焦即保存；上限由后端下发的
  `summary_limit` 决定（`maxlength`，输入时就看得见边界，而不是保存后才发现被截）。
  保存走 `POST /api/sessions/{id}/rename`，**写入即锁定**：从此这个标题不再被
  自动摘要覆盖（否则下一句话就把名字改了）。输入框预填：锁定过的会话填当前名字，
  未锁定的填空——避免让人误以为自动摘要是自己起的。**清空后保存 = 撤销锁定**，
  回到「跟随末条用户消息」的自动摘要；卡片只局部更新，不重绘整列表。
- 当前会话有蓝色边框标识
- 底部 `⚡ 快速命令` 入口：打开快捷命令浮层（快捷键 `Ctrl+/` 不变）。
  **入口本身已不在包里**——它由客户端插件 `quick-cmd`（`{DATA}/private/addons/quick-cmd/`）
  自行挂到侧边栏，外观复用宿主的组件样式（插件不带 CSS）；插件没装/被关掉时这一块整块不存在，其余功能不受影响
- **摘要列始终可读**：后端 `list()` 保证 `summary` 非空——老会话缺摘要时
  按文件里最后一条用户消息回填，摘不出给 `(无摘要)` / `(空白会话)`，
  前端兜底也不再用 sid 冒充标题
- **0 长度会话不出现**：正文没有任何消息行的会话（「新建即弃」的占位、
  空跑的子任务）被后端过滤，列表里只看得到有内容的会话与当前会话

### 3.5 光环与投影（halo-proj addon）

「迭代器光环」是纯装饰层，`aria-hidden`，不影响任何交互与数据。
**光环本体不可见**（`#halo-bg` 为 `opacity:0`），屏幕上看到的是它投在 UI
表面上的影像 —— 详见下面的「投影」。

> **已迁移为 addon**：`halo.js` / `proj.js` 从主仓 `static/js/` 迁入
> `addons/halo-proj/`，由 webui 的 addon 宿主管理器加载（默认启用，
> 登录后自动激活）。顶栏 ✨/💤 开关按钮已移除——halo 是否显示取决于
> 面板（顶栏 🧩）中 halo-proj 的开关状态。

- **实现**：`halo.js` 用 Canvas 2D 逐帧绘制，移植自
  `tools/halo2139_sim.py`（Rain World `OracleGraphics.Halo` 的逐参数复现）——
  2 个主环 + 100 个独立呼吸的 MemoryBit + 20 条贝塞尔连线，`expand`/`push`/`white`
  三个受激发的全局量，固定 40Hz tick，渲染端在两 tick 间线性插值。
  时间基准是固定步长累加器而非 rAF 的 `dt`，掉帧只补 tick、不改变推进量，
  因此行为与帧率无关
- **双色**：空闲冷青 / 处理中暖橙。思考态只换色、不干预状态机——激发仍由
  随机事件驱动；配色随深/浅主题切换（观察 `documentElement` 的 class）
- **状态同步**：`halo.js` 注册 `core/hooks.js` 的 `uiStateChanged` 回调，
  由 `components/state.js` 的 `notifyUiStateChanged` 在状态变更后主动通知，
  从状态栏数据推出 `idle`/`thinking`，不需要反向依赖
- **省电**：关闭时 `cancelAnimationFrame` 并清屏；页面不可见（`visibilitychange`）
  时暂停 tick，回到前台重跑预热，避免长时间空转后状态跳变
- **高分屏**：CSS 只负责让 canvas 铺满 `#halo-bg`，backing store 的像素比
  由 `halo.js` 的 `resize()` 按 `devicePixelRatio`（上限 2）设置

#### 投影（`proj.js`）

光环不直接显示，而是当作一台**位于无限远处的投影仪**，把影像按平行光投到
深度不同的 DOM 表面上，合成到一个全屏 `#proj-layer`（`mix-blend-mode: screen`，
`pointer-events:none`，不碰交互）。

- **几何**：平行光意味着各层等大、等清晰，**只有位置**错位：
  `u = x + z·tan(YAW)`、`v = y − z·tan(PITCH)`，无缩放因子、无 `blur`。
  近层恒偏移右上、远层恒偏移左下，方向全场一致。
  不用「有限距离 + 透视除法」：那样偏移量会随元素相对投影仪的位置改变方向，
  同一层不同位置的错位方向会打架，看起来违反物理
- **深度分层**：顶栏 `z=0`、输入区 `z=+32`、消息三档 `z=+72/0/−72`、
  消息区底板 `z=−280`（全场最远）
- **视差幅度要小**：`YAW = PITCH = 2°`（`tan2° ≈ 0.035`），近层只偏移约 2.5px。
  幅度一大，同一个光环就会在多层各画出一份、读成「好几个 halo」，
  而不是「一束光落在前后错落的纸面上」
- **背板双通道**：底板 `alpha 0.2`，光晕层 24× 降采样 + 本体层 6× 降采样，
  先晕后体。**不用 `ctx.filter = 'blur()'`**——它把 fps 从 28 打到 12，
  而 blur 成本在 GPU/合成阶段，`drawMs` 只有 2.55ms 测不出来，只看 JS 计时会
  误判为无损；降采样近似模糊的成本与半径基本无关
- **锈蚀缺口**：三尺度噪点（96/22/8px）叠加后分两档——`alpha=255` 真挖穿、
  `alpha=110` 半透风化，实测受损覆盖率 4.1% / 13.5%。单尺度硬阈值只会得到
  均匀噪点，不像表面被啃穿；想「颗粒大而数量少」应加大 cell，而非压低阈值
- **`#halo-bg` 置 `opacity:0` 但保留尺寸**：它只作 canvas 取样源。
  **不能改 `display:none`**——那会让 `clientWidth` 归零，`halo.js` 的整个仿真
  退化
- **模态**：每帧检测 `#authOverlay`/`#sessionsModal`，打开期间停止投影，
  关闭后自动恢复

### 3.6 指认式报障（发现问题时一键留证）

界面出错时，用语言描述往往说不准两件事：**这段界面属于哪个组件**，以及
**错误一闪而过、来不及指**。所以前端内置一个「行车记录仪」（`core/diag.js` +
`core/diagui.js`）：平时静默滚一个 60 秒的环，出事按下就交证据。

**入口**（五个，桌面与移动端都有）：

| 入口 | 平台 | 行为 |
|---|---|---|
| 长按顶栏 🧩（`#fpAddonBtn`）600ms | 移动 + 桌面 | 进指认模式（浮窗出现，屏幕冻结）——**主入口** |
| 长按右下角热区 600ms | 移动 + 桌面 | 同上（**兜底**：抽屉展开时顶栏被盖住，那时只有它可达） |
| `Ctrl+Shift+B` | 桌面 | 同上 |
| `Alt+点击` | 桌面 | 不进模式，点哪记哪，直接出文件 |
| 脚本报错 / 异步异常 | 两端 | **自动上闸**：屏幕停在出事那一刻，右下角浮出 `⏸ 已自动冻结 [指认]` |

**两处落点是互补的，不是一个替代另一个**。主入口是顶栏那颗 🧩（38×44）：
右下角 16×16 的隐形热区（`.fp-diag-handle`，`opacity:0`，只参与命中测试）
隐蔽是优点、抠手指是缺点，真机上更常见的不是「按到了」而是「按飘了」。但角落
那 16×16 不能删——窄屏抽屉展开时整条顶栏被 `scrim(110)/抽屉(120)` 盖死，
而「抽屉开着」恰恰是最可能需要报障的一屏：它 `fixed` + `z-index:9997`，恒在
抽屉之上（任何状态都按得到）、恒在遮罩 `9998` 之下（进模式后被盖住，不与指认
抢事件），且没有业务语义，短按什么都不做。

**🧩 是业务按钮，两条语义必须分得干净**：短按照旧开插件面板（冻结虽从
`pointerdown` 就起，但阈值内松手 → 静默回滚，时间轴不留 `F`）；长按成立后
**吞掉紧随的那一次 click**，否则一松手 `togglePanel()` 被顺带执行——「我想报障，
结果面板弹了」。为此还需 `-webkit-touch-callout:none` + 挡掉长按时的
`contextmenu`，否则浏览器的长按菜单会来抢这 600ms。

原先绑在状态栏上，有两个毛病：20px 的细条手指按不准；更要命
的是窄屏抽屉展开时，整条状态栏被 `scrim(110)/抽屉(120)` 盖死——而「抽屉开着」
恰恰是最可能需要报障的一屏。现存界面里找不到可替代的元素（抽屉展开时可达集合
= {抽屉 ∪ scrim}，抽屉收起时 scrim 是 `display:none`，交集为空），所以兜底热区
由诊断层自己提供：`fixed` + `z-index:9997`，恒在抽屉之上（任何状态都按得到）、
恒在遮罩 `9998` 之下（进模式后被盖住，不与指认抢事件）。它没有业务语义，
短按什么都不做，误碰的代价只有一次静默 freeze/unfreeze。

**断线不算事故，不会自动上闸**。手机端切后台、锁屏时浏览器会挂起页面，
WS 必然断开、回来时重连；frp 链路上抖一下也一样。拿它上闸等于用户每次切个
App 回来都被弹一次「已自动冻结」——那是噪音，不是帮助。所以
`close / error / half-open` 只写进时间轴（`C close` 仍是定位「界面卡住 /
丢帧」的关键证据），自动上闸只留给真正抛了异常的两条路。

**冻结是「按下即冻」，不等手势完成**。长按阈值只用来区分「点」与「按」，
不承担「要不要冻」——所以不存在「长按期间错误已经跑掉」。松手判定为普通
点击时静默回滚：解冻 + 暂存帧按序补放，时间轴不留噪声。

**指认过程**：

- 浮窗实时写出光标下元素的归属（`components/messages.js · assistant 卡`）——
  这就是「不知道错在哪个部分」的直接答案，指的那一刻就看得见
- **鼠标**：指到哪写哪，点即记录
- **触屏**（无 hover）：点一下只**预览**（绿框锁定 + 浮窗出「确定」/「重选」），
  按「确定」才记录——`pointerType` 判据，触屏笔记本接鼠标仍是一点即记
- 浮窗落点按 24px 网格现算「控件最少」的空位，可拖动，贴近时半透明不遮挡

**记录落在哪**：一按即生成 `diag-<时间>-<rand>.json` 传进 filehub（`inbox/`），
并自动挂进输入框上方的待发附件。**你自己按 `➤` 发送**——走的是普通文件流程，
没有新操作要学。想补一句话就发消息，不补也能定位。

报告内容（约 1–2KB，只记帧头不记正文）：`where`（归属/选择器/祖孙链/viewport
内 HTML 快照/同类节点计数，替你说「重复了」「少了」）、`timeline`（以**按下那
一刻**为 0 点的前后事件，负数是之前；发送前犹豫多久证据都不滑走）、`env`
（视口/DPR/可见性/网络/`frozen_by`）。

**关闭**：`?diag=0`（单次）或 `localStorage.fp_diag='0'`（长期）。关闭后
两个模块都不装，一行代码不跑。

---

## 4. 架构说明

```
┌─────────────────────────────────────────────────┐
│                   浏览器（前端）                    │
│            HTML + CSS + Vanilla JS               │
└──────────────────────┬──────────────────────────┘
                       │ WebSocket (实时)
                       │ HTTP REST (查询)
                       ▼
┌─────────────────────────────────────────────────┐
│              FastAPI 服务器（后端）                │
│                                                  │
│  ┌──────────────┐    ┌──────────────────┐       │
│  │  REST API    │    │  WebSocket       │       │
│  │  /api/*      │    │  /ws/chat        │       │
│  └──────┬───────┘    └────────┬─────────┘       │
│         │                     │                  │
│         ▼                     ▼                  │
│  ┌──────────────────────────────────┐           │
│  │         EventBus                  │           │
│  │   异步发布/订阅事件总线           │           │
│  └──────────────┬───────────────────┘           │
│                 │ 生命周期钩子                    │
│                 ▼                                │
│  ┌──────────────────────────────────┐           │
│  │         WebUIPlugin              │           │
│  │   桥接插件：Agent → EventBus     │           │
│  └──────────────┬───────────────────┘           │
│                 │ 注册钩子                       │
│                 ▼                                │
│  ┌──────────────────────────────────┐           │
│  │         Agent 核心                │           │
│  │    LLM + Tools + Skills          │           │
│  └──────────────────────────────────┘           │
└─────────────────────────────────────────────────┘
```

### 核心组件

#### 4.1 EventBus（事件总线）

异步发布/订阅模式，一个 `asyncio.Queue` 的封装。

- 支持多个订阅者（多个浏览器标签页）
- 自动清理消费太慢的连接
- 最大缓冲 256 条事件

#### 4.2 桥接插件（EventBridge + WebUIBridge）

监听 Agent 的**生命周期钩子**，将内部状态实时推送到前端。
core 内置 `EventBridge` 负责 LLM/工具级事件；WebUI 随
`portal.ctl.open(plugins=)` 注册 `WebUIBridge`（`fp_webui/bridge.py`）
负责**消息级**事件：

| 钩子 | 事件 | 前端效果 |
|------|------|----------|
| `ON_BEFORE_LLM_CALL` | `llm_start` | 显示"思考中"动画 |
| `ON_AFTER_LLM_CALL` | `llm_end` | 显示 LLM 回复 |
| `ON_TOOL_SELECT` | `tool_select` | 显示计划调用的工具列表 |
| `ON_TOOL_CALL` | `tool_call` | 显示工具调用卡片 |
| `ON_TOOL_RESULT` | `tool_result` | 更新工具调用结果 |
| `ON_ERROR` | `error` | 显示错误信息 |
| `ON_BEFORE_RESPONSE` | `response` | 显示最终回复 |
| `ON_SHUTDOWN` | `shutdown` | 显示关闭通知 |
| `ON_CTX_APPEND`（op=`user`，WebUIBridge） | `user_message` | 渲染用户气泡——直发 / 排队消费 / ask 回答 / 空闲泵注入的统一显示入口 |
| `ON_COMMAND`（handled 或有输出，WebUIBridge） | `user_message`（`ephemeral`） | 命令输入回显：不落盘、不计回溯索引；显式让渡（fallthrough）不发，由 `ON_CTX_APPEND` 兜底防双渲染 |
| `ON_CTX_APPEND` / `ON_ITERATION` / `ON_TURN_END` / `ON_CONTEXT_UPDATE` / `ON_COMMAND`（WebUIBridge，**msg_count 连续性校验**） | `history_changed` | 上下文被整体重写后广播：改写型**命令**（`/back` `/sc` `/clear` `/fork`…）与改写型**工具**（shortcircuit 退化/合并历史块）都走 `set_messages`/`replace_all`，不经 `add_*` → 前端卡片与落盘失配。判据是连续性而非命令名：桥跟随每条入库后的真实长度，任何绕过 append 的批量改写都会让下一个观察点 `msg_count ≠ 期望值` = 断裂。`ON_CTX_REPAIR` 只同步基线不广播（引擎内部修复不算用户可见改写）。失效模式刻意选「响亮误报」（漏发 append 钩子→多刷一次）而非「静默漏报」 |

#### 4.3 认证中间件

FastAPI 的 `@app.middleware("http")`，拦截所有 `/api/*` 请求（白名单除外），验证 `Authorization: Bearer <token>` 头。

#### 4.4 WebSocket 端点

`/ws/chat` 端点使用 `token` 查询参数进行认证，连接后主循环：

1. 订阅 EventBus → 后台任务持续推送事件到前端
2. 接收前端消息 → 调用 `agent.process()` 处理
3. 处理过程中产生的所有事件通过 EventBus → WebSocket 实时推送

**连接 ≠ 任务**（断连语义）：处理任务与 `WebSocketIO` 归属会话级
`SessionRuntime`（单例），不属于任何连接。浏览器关闭/休眠断开时，
端点 `finally` 只清理推送任务和订阅，**agent 继续运行**；重连后通过
事件重放续传（见 6.5）。任务只在三种情况下终止：用户显式 `cancel`、
服务端 shutdown、任务自然结束。

---

## 5. API 参考

所有 API 端点（除 `/api/auth`、`/api/health` 外）都需要 `Authorization: Bearer <token>` 头。

### 5.1 认证

#### `POST /api/auth`

验证 Token 并登录。

```json
// 请求
{ "token": "your_token_here" }

// 成功响应
{ "status": "ok", "message": "验证通过" }

// 失败响应
401 { "detail": "Token 无效" }
```

#### `GET /api/health`

健康检查。

```json
// 响应
{
  "status": "ok",
  "agent": "deepseek/deepseek-r1-0709",
  "session": "session_xxx",
  "subscribers": 1
}
```

### 5.2 聊天

#### `POST /api/chat`

发送消息并获取回复（非流式）。流式请使用 WebSocket。

```json
// 请求
{ "message": "你好" }

// 响应
{
  "response": "你好！我是 FP...",
  "session_id": "session_xxx"
}
```

### 5.3 会话管理

#### `GET /api/sessions`

列出所有历史会话。

```json
// 响应
{
  "sessions": [
    {
      "id": "session_xxx",
      "message_count": 12,
      "created": "2026-06-07T20:00:00",
      "summary": "WebUI 文档讨论",
      "is_current": true
    }
  ]
}
```

#### `POST /api/sessions`

创建新会话并切换到它（自动为旧会话生成摘要）。

```json
// 响应
{ "session_id": "session_yyy", "status": "created" }
```

#### `DELETE /api/sessions/{session_id}`

删除指定会话（不能是当前会话）。

```json
// 响应
{ "status": "deleted", "session_id": "session_xxx" }
```

#### `GET /api/sessions/{session_id}`

获取指定会话的完整历史（按 agent 内部 context 格式返回）。

> **注意**：此端点会**修改 Agent 的当前状态**（切换会话再切回），频繁调用可能有副作用。如只需查看消息，请用下面 `/messages` 端点。

#### `GET /api/sessions/{session_id}/messages`

**推荐**。直接读文件获取消息，不触碰 Agent 状态。返回的消息按 1-based 索引排列，与 `/back` 命令编号一致。

```json
{
  "session_id": "session_xxx",
  "total": 12,
  "messages": [
    { "index": 1, "role": "user",     "content": "你好" },
    { "index": 2, "role": "assistant","content": "你好！" },
    { "index": 3, "role": "user",     "content": "帮我查个东西" },
    { "index": 4, "role": "assistant","content": "好的",
      "tool_calls": [{ "function": { "name": "web_search", "arguments": "..." } }] }
  ]
}
```

#### `POST /api/sessions/{session_id}/switch`

切换到指定会话。自动为旧会话生成摘要。

```json
// 响应
{ "session_id": "session_xxx", "status": "switched" }
```

#### `POST /api/sessions/{session_id}/refresh`

重算该会话的关键词（本地 KL 管线，零 LLM 调用）。供侧栏 ⟳ 刷新与会话卡片的
「⟳ 重算 kw」使用。作用于**会话文件**，因此归 `portal.ctl.sessions` 正门
（`fp_core.api`）；前端不得直连 `fp_core.core.session_keywords`。

```json
// 响应
{ "status": "refreshed", "kw": ["经理", "提醒", "连接"] }
```

会话文件不存在 → `404`（前端按「无此会话」降级，不视为错误）。

#### `POST /api/sessions/clear`

清空当前会话内容。

```json
// 响应
{ "status": "cleared" }
```

### 5.4 Agent 控制

#### `POST /api/agent/new`

创建全新 Agent 实例。

**流程**：
1. shutdown 旧 Agent（保存会话后优雅退出）
2. 重新 `from fp_core.core.agent import Agent` 获取最新类
3. 创建新 Agent，注册 WebUIPlugin
4. 创建全新会话（清空上下文）
5. 通过 EventBus 推送 `reload` / `reload_done` 事件通知前端

**安全保证**：
- 处理中请求 → 返回 `409 Conflict`
- 创建失败 → `_agent` 保持 `None`，下次请求自动重建
- 活跃 WebSocket 连接透明切换到新 Agent

```json
// 响应
{ "status": "ok", "session_id": "session_new", "model": "deepseek/..." }

// 冲突
409 { "detail": "Agent 正在处理请求，请稍后重试" }
```

#### `POST /api/reload`（已移除）

同进程 `importlib.reload` 热重载端点已删除——热重启统一到命令面 `/reload`
（进程级 execve，见 §9；前端「🔄 重载」按钮即转发该聊天命令）。
`fp-webui` 入口 `main()` 首行捕获启动命令快照（`FP_LAUNCH_JSON`，新入口契约
第 0 步 `capture_launch_command()`），**直启 `fp-webui`（不经 `fp --mode`）同样可正常热重启**。
`POST /api/agent/new` 仍走 `_replace_agent()`，但只剩"内存清空、新建 Agent"
语义，不再重载模块、不恢复旧会话。

---

## 5.x 文件集散点（file hub）

WebUI 提供双向文件通道（插件内实现，不依赖 core/bridge）：

- **上传**：`POST /api/files`（multipart **`file`** 字段，一个请求一个文件；多选取多次调用）→ 落盘到集散点 `fp_inbox/`，同名**覆盖**（副本语义，不丢真身），响应返回 `{name, path, size, ref}`。
- **下载**：`GET /api/files/download?box=<box>&name=<name>`，`box` 限 `inbox|outbox`，`realpath` 校验严格在对应目录内（防穿越）；支持 HEAD 探测。文本类文件（`text/*`）响应自动追加 `charset=utf-8`，防止浏览器按本地编码解码中文乱码。`FileResponse` 带 `Content-Length` —— 前端据此算下载进度。

物理位置：`tempfile.gettempdir()` 下的 `fp_inbox/` 与 `fp_outbox/`（Windows=`%TEMP%`、Termux=其私有 tmp、POSIX=系统 /tmp 目录），可用环境变量 `FP_FILEHUB_DIR` 覆盖；启动时自动创建，临时目录语义即集散点，多实例共享、删了不心疼。

**引用协议**（跨平台稳定，物理路径本地解析）：消息文本中的
`[filehub:inbox/<name>]` / `[filehub:outbox/<name>]`（由
`static/components/fileref.js` 的 `renderFileRefs` 正则识别）会被渲染为可点击的
**下载气泡**——用户消息与 agent 消息均渲染。三态：未下载=空心（透明底 + 细边框），
点击后按 `Content-Length` 逐块填充背景，完成=实心；「已下载」是**本标签页内存态**
（不探测磁盘），刷新回空心，再点会完整重新下载并重播填充动画。下载经 `fetch` +
`Authorization` 头取 blob（token 不入 URL），404 就地转「已不存在」虚线失效态，
其它错误红框抖动提示。上传组件（📎 / 粘贴截图）选中即后台上传：气泡立刻出现、
背景随上传进度铺满（`XMLHttpRequest.upload.onprogress`，`fetch` 拿不到上传进度），
**跑满之前发送被闸门挡住**（`store.uploading`，Enter 与 ➤ 同走 `sendMessage`），
完成后发送时自动拼引用进消息。

Agent 侧约定：hub 是哑的——收件处理、文件挪放、产物放 `fp_outbox/`
等决策都在端点（agent / 用户）侧完成。

---

## 5.y 客户端插件（addons）—— ext 资产类型 `addons`

前端可被现场扩展。addon 是 `fp ext` 的**第五类资产**：位置
`{DATA}/{fetched,public,private}/addons/<name>/`（三来源覆盖序 private > public >
fetched），**归 fp 入口的 ext 管**（`fp ext list/new/install/promote/share/check` 都认它），
webui 不碰 core。

```
{DATA}/{fetched,public,private}/addons/<name>/
  addon.json      ext 兼容 manifest（唯一注册信息）
  client/         前端 ESM：manifest.client.entry（默认 index.js），导出 activate/deactivate
  server/         服务端 Python 包（可选）：__init__.py 导出 register(host) + rpc 表
```

`addon.json`（**没有 version 字段**：代码即真相，版本由 git/仓库承担）：

```json
{
  "schema": 1, "name": "deepseek-price", "type": "addons",
  "description": "...", "author": "", "license": "GPL-3.0",
  "title": "DeepSeek 峰谷价", "icon": "💰",
  "client": {"entry": "index.js"},
  "server": {"entry": "__init__.py"}
}
```

新建：`fp ext new addons <name>`（生成 `addon.json` + `client/index.js` 脚手架）；已有的
addon 包用 `fp ext list` / `info` / `check` 查看。

| 接口 | 鉴权 | 说明 |
|---|---|---|
| `GET /api/addons` | 需 token | 三来源清单（覆盖序）：`{addons:[{name, manifest, source, has_server, server_loaded, server_error}]}`。`addon.json` 缺失/损坏**不隐藏**该包（`manifest: null`），坏包看得见 |
| `POST /api/addons/<name>/rpc/<method>` | 需 token | 服务端能力桥：body `{"params": {...}}` → `{"result": ...}`。404=包/方法不存在，400=params 非对象，500=addon 自己抛错（**不拖垮 webui**） |
| `GET /addons/<name>/<path>` | **免鉴权** | `client/` 下的静态资源（`<script type="module">` / `import()` 带不了 `Authorization` 头，故与 `/static` 同待遇）。**扩展名白名单**（js/mjs/css/json/map/md/txt/svg/png/jpg/gif/webp/woff/woff2/ttf）+ `realpath` 必须真落在 `client/` 内（同时挡 `../` 与指向外部的符号链接）+ `no-cache`/ETag（改一行刷新即生效）。`server/` 的 `.py` 与包根 `addon.json` 天然取不到 |

**权责（改之前先读）**：发现、加载、开关**全是宿主的事**
（`fp_webui/addons.py` + `static/js/features/addons.js`），管理器面板是 webui 自己的组件
（顶栏 🧩，紧挨 `#themeBtn` 左侧）。`main.js` 里那行硬编码 import 已删——登录后由
`features/bootstrap.js` 的 `initApp()` 拉起宿主管理器（清单接口要 token，登录前拉会 401）。

**开关状态只在浏览器 `localStorage.fp_addons_enabled`**，服务端**没有**状态文件
（多一份状态就是多一个自称真相的真相）。于是：

- webui 启动即**全量加载** `server/` 部件、RPC 路由恒挂（单一参数化入口 → 路由表恒定，
  热开关不需要卸载路由）；开关只决定前端是否 activate / 是否调用。
- 开关是**热**的：toggle → 立即 `deactivate()` / `activate()`，不用刷新。
- 多标签页同步靠 `window` 的 `storage` 事件（不再靠刷新）。
- `client/` 改一行刷新即生效；`server/` 改动**自动热重载**（mtime 判据，下一次 RPC 生效，也可 `POST /api/addons/{name}/reload` 显式触发）。

**契约**：客户端 `host` = `{ name, manifest, call(method, params), asset(rel) }`，
`host.call('models.switch', {kid})` → `POST /api/addons/<name>/rpc/models.switch`；
`host.asset('x.png')` → `/addons/<name>/x.png`。服务端 `host`（`register(host)` 拿到）=
`{ name, dir, manifest, portal, logger, rpc }`，`portal` 即 `fp_core.api` 唯一接口组；
rpc 方法从 `host.rpc[...]` 注册，或 export 模块级 `rpc` 表。

副作用只许写在 `activate(host)` 里——同一页面会话内重复 `import()` 命中 ESM 模块缓存、
不重跑模块体，只重跑 `activate()`；因此 `deactivate()` **必须完整撤销**（元素、样式、监听、
定时器一并撤），热开关会反复调用两者，「隐藏但没拆」就是泄漏。一个 addon 的 `server/`
import 期就炸 → 只记进清单的 `server_error`（面板显示「失败」），`/api/health` 照常 200。

已知限制：清单接口要 token，故加载在登录后开始；插件改动不触发宿主构建戳提示
（`_compute_build_stamp` 只扫包内 static），改完自己刷新。**不要把插件放进 `static/`**
——那会被分发出去，且 `?_t=` 改写会漏掉子模块。

**范例插件 `deepseek-price`**（`~/.local/share/fp/private/addons/deepseek-price/`，
自带 `README.md` 即协议参考）：模型徽章 `#modelBadge` 显示 deepseek 系模型时，
在它**右侧**标注当前是峰价还是谷价。它把上面每一条契约都落成了可运行代码——
`activate`/`deactivate` 幂等且完整可逆（元素、自注入 `<style>`、观察器、定时器一并撤）、
`insertBefore(el, badge.nextSibling)` 精确落位、`MutationObserver` 跟随徽章文本、
`fetch(new URL('./holidays.json', import.meta.url))` 读自带数据文件、纯逻辑外置
`peak.js` 可脱离浏览器单测、留 `window.__fp_price` 测试接缝、**不订阅任何 WS 事件**。
峰谷判据取自官方定价页原文（工作日 UTC 01:00-04:00 / 06:00-10:00 为峰，
即北京 09:00-12:00 / 14:00-18:00；其余含周末与法定节假日全天为谷，谷价单价为峰价一半），
节假日表是数据文件、缺年份会在 tooltip 显式告警而非静默。回归见
`tests/e2e/test_price_indicator_e2e.py`（4 例，其中一条内部逐点切 9 个冻结时钟时点验峰谷边界）。

---

## 6. WebSocket 协议

### 6.1 连接

```
ws://host:port/ws/chat?token=your_token
```

### 6.2 客户端 → 服务器

```json
// 发送消息
{ "type": "message", "content": "你好" }

// 心跳（服务器每 30 秒发 ping，客户端回复 pong）
{ "type": "ping" }
```

### 6.3 服务器 → 客户端

| type | 字段 | 触发时机 |
|------|------|----------|
| `connected` | `sub_id`, `run_id`, `seq`, `session_id`, `processing`, `pending_ask`, `replay`, `resync`, `replay_base`, `live` | 连接成功 + 运行时快照 + 重放协商（见 6.5）；`live=true` 表示本连接自带快照，服务端不重放 |
| `ping` | — | 心跳（30 秒超时保活） |
| `llm_start` | — | Agent 开始调用 LLM（前端：起流式轮次 + spinner） |
| `thinking` | `status`: `start`/`stop` | 思考阶段开始/结束（与 `llm_start`/`llm_end` 配对，动画指示用） |
| `thinking_content` | `token` | **思考 token 批**（后端 WebSocketIO 已合并：攒 512 字符或 50ms 发一批）。**空批不下发**（provider 的 `reasoning_content=""` 空帧在 core 即被丢弃，否则前端会凭空长出「思考 0 字」空块）。前端渲染为可折叠思考块：正文未到时展开流式显示，状态行「思考中 · N 字 · Xs」随 token 实时刷新（200ms 走表，模型停顿时字数不动、时长照走）；首个**非空**正文批到达、**或本轮结束**（纯思考+工具调用的轮次没有正文批，由 `llm_end`/`tool_select` 兜底）即折叠为「思考 N 字 · Xs」单行——字数取块内全文、时长定格于折叠时刻（基准是首个思考 token，不含首字延迟），点击可展开全文。历史回看经 `reasoning_content` 渲染同构折叠块（无时长：未落盘） |
| `chunk` | `content` | **正文 token 批**（同 512 字符/50ms 合并），**空批不下发**——空 `content` 帧若下传会被当成「正文已到」而提前折叠思考栏。前端流式渲染 markdown。**顺序保证**：后端在收尾前 `await io.drain()`，故末批 `chunk` 必先于 `stream_end`/`llm_end` 到达；前端另有防线——迟到帧若正是「最近 4 轮某轮已落定正文的尾段」直接丢弃（终渲染以 `llm_end`/`done` 的 `final_content` 为权威全文），跨轮时不会另长一张卡 |
| `stream_end` | — | 一轮流式输出结束（后端先冲刷缓冲再发，并在交棒前 drain，故必先于 `llm_end`/`done`；前端为 no-op，仅 `llm_end`/`done` 负责终渲染去重） |
| `llm_end` | `content`, `has_tool_calls`, `tool_names` | LLM 返回结果（流式已渲染正文时前端跳过重复渲染） |
| `tool_select` | `tools: string[]` | Agent 选择要调用的工具（前端只确保宿主卡片存在，不单独渲染卡片） |
| `tool_call` | `name`, `args` | 工具开始执行——前端建紧凑工具行并展开显示参数 |
| `tool_result` | `name`, `result`, `is_error` | 工具执行完成——前端自动折叠工具行为单行，结果追加在参数下方；`is_error` 为真时该行红色失败态（守卫拒绝/执行异常均带此标记） |
| `response` | `content` | Agent 生成最终回复 |
| `error` | `error` | 发生错误 |
| `done` | `session_id`, `final_content`, `from_command?` | 一次请求处理完毕；`from_command` 标记命令轮（如 `/history`），前端据此渲染为 ephemeral——不占回溯索引、无徽章无按钮，修掉命令挤占序号致回溯错位的问题 |
| `cancelled` | — | 请求被取消 |
| `shutdown` | — | Agent 关闭 |
| `reload` | `message` | Agent 开始重载 |
| `reload_done` | `session_id`, `model` | Agent 重载完成 |
| `ask` | `version`, `ask_id`, `prompt`, `options`, `suggest` | 交互式问答（v2 结构化：`options` 渲染一键选择按钮、`suggest` 渲染推荐徽章；v1 旧前端只有 `prompt`） |
| `user_message` | `content`, `ephemeral?` | **用户消息显示触发源**：直发与环顶注入（排队消费、ask 回答、空闲泵注入）经 `ON_CTX_APPEND` 广播；命令回显带 `ephemeral: true`（不落盘、不计回溯索引）。前端凭此渲染用户气泡 → 多设备单端口同步、与历史 REST 一致 |
| `queued` | `content` | 运行中 submit 入队回执——**总线广播**（非直发），全设备渲染 ⏳ 气泡；消费落盘时经 `user_message` 就地转正，不重复渲染 |
| `history_changed` | `msg_count` | 上下文被整体重写（改写型命令**或**改写型工具如 shortcircuit，`msg_count` 连续性校验触发，WebUIBridge）——前端 `clearUI` + 重取**在途快照** `?include_live=1` 全量重渲染（同一数据源、同一渲染函数，见 §忙时重连），消除卡片与后端落盘失配。**时机闸门**：turn 进行中收到只记账（`_pendingHistoryRefresh`），待 `done`/`cancelled`/`error` 收尾后统一刷——立刻刷会抹掉正在流式生成的卡片，且此刻落盘历史尚不含本轮。收尾刷同样走快照而非 `GET /messages`：`cancelled`/`error` 时本轮部分正文没提交（history-only 会让它凭空消失），`done` 后环顶可能已起下一轮（history-only 拿不到） |
| `info` | `content` | IO 通道信息 |
| `hint` | `content` | 提示信息 |
| `item` | `content` | 列表项输出 |

### 6.4 事件流示例

```
← { "type": "connected", "sub_id": "sub_0", "run_id": "a3db74cf",
     "seq": 42, "session_id": "s_...", "processing": false,
     "pending_ask": null, "replay": false, "resync": false }
→ { "type": "message", "content": "帮我搜一下今天的新闻" }
← { "type": "user_message", "content": "帮我搜一下今天的新闻", "seq": 43 }
← { "type": "llm_start", "seq": 44 }
← { "type": "tool_select", "tools": ["web_search"], "seq": 45 }
← { "type": "llm_end", "has_tool_calls": true, "tool_names": ["web_search"], "seq": 46 }
← { "type": "tool_call", "name": "web_search", "args": "新闻", "seq": 47 }
← { "type": "tool_result", "name": "web_search", "result": "...", "seq": 48 }
← { "type": "llm_start", "seq": 49 }
← { "type": "thinking", "status": "start", "seq": 50 }
← { "type": "thinking_content", "token": "用户在问新闻，先整理…", "seq": 51 }
← { "type": "thinking", "status": "stop", "seq": 52 }
← { "type": "chunk", "content": "今天的新闻有", "seq": 53 }
← { "type": "chunk", "content": "以下几条：...", "seq": 54 }
← { "type": "stream_end", "seq": 55 }
← { "type": "llm_end", "content": "今天的新闻有以下几条：...", "has_tool_calls": false, "seq": 56 }
← { "type": "done", "session_id": "session_xxx", "final_content": "...", "seq": 57 }
```

> 注：`thinking_content`/`chunk`/`stream_end` 由 WebSocketIO 发布，
> token 已按 512 字符/50ms 合并成批。这些帧在通道里是**排队**发出的
> （`ensure_future`），而 `llm_end`/`done` 走 EventBridge 是**同步落地**——
> 历史上因此出现过 `llm_end → done → chunk` 的帧序，跨轮时让同一段答案
> 落进下一轮的卡片（用户看到「同一条最终回复显示两次」）。现由生产者在
> 交棒前 `await io.drain()` 钉住 `chunk… → stream_end → llm_end → done`；
> 前端仍保留迟到帧识别作为防线，但不依赖它保正确性。

### 6.5 断连、重连与事件重放

**两种接续方式，前端自己选**（建连时声明）：

| 方式 | 前端建连参数 | 服务端行为 | 适用 |
|------|------|------|------|
| 增量重放 | `?seq=&run_id=`（不带 `live`） | 能重放 → `replay`；溢出/换轮 → `resync`；忙时补 `replay_base` | 旧客户端；也能工作，但依赖「事件序列完整」 |
| **在途快照** | 再加 `&live=1` | `replay` / `turn_replay` **一发不发**，前端自己去取快照 | 现役前端：忙时重连的唯一正确路径 |

**为什么忙时必须走快照**：事件是**增量命令**（「追加这段正文」「给上一张卡贴工具行」），
重演它要成立必须假设「命令序列完整」+「从一张空白卡开始」。断线期间的帧会被背压丢弃、
`clearUI` 之后本地仍残留累积文本、末批 token 与 `llm_end` 还会乱序——三条任一成立，重演就
得到残缺或重复的卡片，而且**前端无从判定自己拿到的是一份错视图**（这正是「忙时断线重连
就错配」的根因）。换掉前提即可：不重演，取一份**完整消息列表**。

**快照接口**：`GET /api/sessions/{id}/messages?include_live=1`

- 数据源换成**内存 transcript**（当前会话）+ 末尾追加在途那条助手条目 —— 与落盘文件的条目
  **同构**，因此历史与未落盘的本轮可以用**同一套编号、同一个渲染函数**画出来
- 在途正文取自 `portal.run.active_io`（正在产出的那个通道）的已发布累计，所以**唤醒轮**
  （后台任务终态 / 邻居消息起的轮，前端根本没持有通道引用）也被覆盖
- 附带 `live` 块：`seq`（取快照那一刻的总线序号）、`processing`（含唤醒轮，权威口径
  `portal.run.status.is_run_active`）、`streaming{index,content_ofs,think_ofs}`（在途卡片
  的编号与已计入偏移）、`queued`（排队中的人类消息 → 重建 ⏳ 气泡）
- 函数体**无 `await`**：transcript 切片、在途累计、`current_seq` 三者取自同一时刻，
  不会出现「内容和游标不同步」

**前端怎么落地**（`features/history.js::fetchLiveSnapshot`）：

1. `clearUI()` + `resetStreamEpoch()` —— 连**累积文本**一起作废（否则下一批 chunk 接在旧文本
   后面，同一条回复显示两遍）
2. 一个数组、一次 `renderHistoryMessages(msgs, {live:true})` —— 不分两条渲染路径
3. `live.streaming` 那条 `adoptStreamCard()` 接管为当前流式卡，后续 chunk 续进同一张卡
4. `conn.lastSeq = live.seq`（快照已含 ≤ 它的全部帧），`processing` 照 `live.processing` 恢复
5. 整个过程**幂等**：重连、seq 断档、显式请求都走它，结果只取决于服务端当下的 transcript，
   重复调用不会叠加内容

**两条缝，都堵上了**：

- **时间缝**：请求在飞、快照未落地时到达的实时帧，由 `core/snapgate.js` 压住（只存原始
  JSON，不解析不动 DOM），落地后按到达顺序 `flushSnapGate()` 补放——`seq ≤ 快照游标`的被
  去重器丢弃，`>` 游标的正好接在后面
- **内容缝**：`chunk` / `thinking_content` 各带 `ofs`（该批首字符在本轮正文里的偏移，轮内从
  0 起、`stream_end` 归零），前端 `trimByOffset` 裁掉快照已包含的前缀

**序号连续性检测（重连之外的第二个入口）**：连接没断、帧照样会丢（背压/慢客户端）。
`onRaw` 里 `data.seq > lastSeq + 1` 即判为断档 → dispatch 本地事件 `live_resync`
（前端自产、不经网络，登记在 `protocol.py` 的 `local` 方向）→ 重取快照整体重建，1.5s 节流。
在此之前这种错配是**完全静默**的：前端只判「这帧是不是旧的」，从不判「序号是否连续」，
症状表现为「工具结果无处可挂」「正文少一段」。

> 为什么用 `live.processing` 而不自己判「忙」：服务端原先只认「网页发起的轮次」，
> 后台任务/邻居消息/排队消费起的轮它看不见，会在真忙时回答「不忙」。现口径统一到
> `portal.run.status.is_run_active`，且**前端其实不需要判忙**——空闲时快照的「本轮部分」
> 天然是空数组，直接退化成普通历史重拉。

**事件缓冲（增量重放路径）**：服务器为每个事件编号（全局递增 `seq`）并写入
2000 条环形缓冲。重连时携带 `(seq, run_id)` 协商：

- `run_id` 相同且缓冲未溢出 → `replay: true`，`connected` 之后
  紧跟重放缺失区间事件，**无缝续传、无重复**
- 缓冲溢出（断连太久）→ `resync: true`，前端丢弃本地流式区，
  改用 `GET /api/sessions/<id>/messages` 全量重拉权威历史
- `run_id` 变化（服务端已重启）→ 同样 `resync: true`，
  旧 `seq` 作废

**本轮重放（`replay_base`）——只对不带 `live=1` 的旧客户端**（`live=1` 时连同 `replay` 一起全不发，
快照已覆盖到当下；保留它是因为协议要向后兼容，且环形缓冲仍在）。会话文件在
**轮次结束**才落盘，因此轮次进行中 `GET /messages` 里只有上一轮及更早的内容。
新开页面（`seq=0`，无从协商）与 `resync` 这两条路径于是都拿不到本轮——用户看到
「重连后卡在一条消息上、列表不流式刷新，刷新网页也没用，只有等 agent 空闲再刷
才完整」。故服务端在 `SessionRuntime.start()` 记下本轮起点 `turn_base_seq`，
新连/resync 时若本轮仍在跑，就把 `(turn_base_seq, 快照点]` 的本轮事件**全部补发**，
并让 `connected.replay_base` 告知起点：

- 前端见到 `replay_base` 非 `null` 时，`lastSeq` 对齐到它而**不是** `data.seq`——
  这批事件的 `seq` 全都 ≤ 快照点，对齐到 `data.seq` 会被去重器（`seq <= lastSeq
  即丢弃`）**整批静默丢掉**，症状与没修一样
- 本轮起点已被挤出环形缓冲（`events_since` 返回 `None`）→ 放弃补发，退回
  「历史-only」，比拿半截事件重建出残缺卡片更诚实
- 与 `replay`/`resync` 互斥：`seq > 0` 且能重放时，缺失区间本就含本轮事件，不重复补

**重拉的三条硬约束**（重连时 agent 正忙是最容易翻车的场景，三条缺一都会错乱）：

1. 重拉**不因 `processing` 跳过**——`resync` 已经把界面清空了，跳过重拉只会留一块
   空白，而实时卡片又从 `#1` 开始编号（用户看到的就是「历史不显示、消息从 1 开始」）
2. 每次重拉带**请求代次**：慢响应回来时会话若已切换则丢弃，A 会话的历史不会盖到 B 上
3. 历史**前置落位 + 单一编号基准**，见 3.1「历史与实时保序」——否则就会出现
   「切会话后历史出现了，但新消息从历史顶部往下生成」

**提示语分工**（同一事实只说一处）：连接态（建连中 / 已断开 / 已连接 / 已重载）**全部**由
状态栏 `#connectionStatus`（spinner + 文本）承担，消息流里一条横幅都不留——
「已重新连接」「会话内容已重新同步」「Agent 重载完成」三类同义文案已全部删除。
删后的留白由既有机理兜住：重拉期 `LoadingState` spinner 占位，拉完历史自然出现在最前。

**运行时快照**：`connected` 携带 `processing`（是否仍在处理）与
`pending_ask`（等待中的问答元数据 `{ask_id, prompt, options, suggest}`，无则 `null`）。
重连的前端据此恢复"处理中"状态与**整个问答卡片**（v1 只有布尔 → 降级为恢复输入提示），
不会因断连而状态错乱。

**ask 答复**：前端答复消息在 `message` 之上携带 `ask_id` 对账
（`{type:"message", content, ask_id}`）——服务器 `feed_reply(text, ask_id)`
精确唤醒对应问答且幂等（重复答/已超时 → 按普通消息处理）；不带 `ask_id`
则唤醒最新等待中的问答。

**保活与半开连接**：客户端断开后服务器 90 秒无上行即主动关闭
连接；前端 `visibilitychange` 从休眠唤醒时立即重连并发存活 ping，
不等 3 秒重连定时器。

---

## 7. 认证机制

### 7.1 Token 生成

启动时自动在项目根目录生成 `.webui_token` 文件，内容为 `secrets.token_urlsafe(32)` 生成的随机字符串。

- **幂等设计**：文件已存在且内容有效（≥32 字符）则复用，不覆盖
- **终端显示**：启动时打印在终端，方便复制
- **路径**：`/path/to/fp-agent/.webui_token`

### 7.2 验证流程

1. **前端**：打开页面 → 输入 Token → `POST /api/auth` 验证 → 存入 `sessionStorage`
2. **免输登录（URL fragment）**：书签或链接带 `#token=<token>` 时，打开页面
   自动走同一 `POST /api/auth` 验证，成功后 `history.replaceState` 清掉地址栏
   （fragment 不进 HTTP 请求、不进服务端日志），token 落入本标签页 `sessionStorage`
3. **REST API**：`Authorization: Bearer <token>` 头，中间件拦截（`/api/auth` 和 `/api/health` 白名单）
4. **WebSocket**：`token` 查询参数，连接时验证
5. **自动登录**：`sessionStorage` 已有 token 时（刷新/重开页）由 `initApp()`
   直接进入——`initApp` 统一先 `hideLogin()`，登录遮罩（CSS 默认
   `display:flex`）不会残留盖页拦截点击

### 7.3 安全性

- 使用 `secrets.compare_digest()` 进行**常量时间比较**，防止时序攻击
- Token 存储在浏览器 `sessionStorage`（关闭标签页即失效）
- fragment 免输登录的 token 会留在**浏览器历史**里（到达本条目的那次导航）；
  登录成功后地址栏已被 `replaceState` 清干净，此时再收藏的书签不带 token
  （想彻底不留痕：别收藏带 `#token=` 的地址，用历史记录里已登录的条目进入）
- 部署时应确保 `.webui_token` 文件不被公开访问
- 文件权限：写入后 POSIX 平台收窄为 `0o600`（`platform_utils.restrict_file_permissions`）；
  Windows 无 POSIX 权限位，此处是有意的 no-op——访问控制由用户目录 ACL 承担

---

## 8. 会话管理

### 8.1 会话生命周期

```
创建新会话 (POST /api/sessions)
    │
    ▼
发送消息 → 自动记录到当前会话
    │
    ▼
切换会话 (POST /api/sessions/{id}/switch)
    │  ├─ 保存旧会话上下文
    │  └─ 自动为旧会话生成摘要（调用 LLM）
    │
    ▼
删除会话 (DELETE /api/sessions/{id})
```

### 8.2 回溯机制

前端每条消息右侧的 `↩ 回溯` 按钮对应 Agent 的 `/back` 命令：

```
/back <消息索引> 2
```

点击后：
1. 清除当前界面
2. 通过 WebSocket 发送 `/back` 命令
3. Agent 回溯到该位置重新开始
4. `done` 事件到达后自动加载会话历史

### 8.3 摘要生成

切换/新建会话时，自动为旧会话生成摘要，**不调用 LLM**（避免切换/新建卡顿）：

1. **策略**：标题取**最后一条非系统注入的 user 消息**，**硬 20 字上限**（被截断时末位补 `…`）（与核心 `save_and_summarize` 统一入口同一策略，切换路径零 LLM 调用）
2. **随写随更**：用户消息落盘时（`save_message`）就刷新摘要，不等切换/退出——进程被杀摘要也已在盘上
3. **列表回填**：`/api/sessions` 返回的 `summary` 保证非空（缺失的从会话文件现场推导），空会话给 `(空白会话)`、摘不出给 `(无摘要)`；无消息且无摘要的 0 长度占位会话直接不返回
4. **回退**：旧会话的空摘要标记仍写 `"empty_session"`（仅在文件已在盘上时），展示层把它当作空会话处理

---

## 9. 热重载机制

### 9.1 适用场景

- **修改了核心代码**（`fp_core/` 任何模块、用户目录扩展）
- 点击顶栏「🔄 重载」按钮，或聊天框输入 `/reload` —— 两者等价，同一条路径

### 9.2 原理：命令面 /reload（进程级 execve 热重启）

按钮向聊天发送 `/reload` 命令 → core 命令面经
`fp_core.core.handoff.perform_exec_reload`：落盘会话（`ensure_on_disk`
硬校验，文件不在盘上绝不重启）→ 写 handoff `{sid, ts, frontend, kind="command"}`
→ `os.execve` 按原启动命令替换进程 → 新实例恢复会话、置 `_reload_notice`
→ 入口显示「热重启完成」。**WebUI 服务器进程整体被替换**，前端自动重连。
同进程 `importlib.reload` 路径（原 `/api/reload` 端点与 `_reload_modules`）
已删除，全站只此一条激活路径。

### 9.3 安全保证

| 场景 | 行为 |
|------|------|
| Agent 正在处理请求 | 命令面返回 `409 Conflict`，稍后重试（判据为整轮忙碌 `is_run_active`，工具执行期同样拒绝） |
| 会话文件未能落盘 | 拒绝重启并回滚，当前实例无损 |
| exec 失败 | 全量回滚（内存快照+磁盘+删 handoff），当前实例继续运行 |
| WebSocket 连接活跃 | 进程替换时断开，前端凭 `run_id` 重连/`resync` 续传（见 6.5） |

### 9.4 前端行为

1. 点击「🔄 重载」→ 发送 `/reload` 聊天命令，消息流显示「🔄 正在热重启（进程级）」系统消息
   （这是**动作回执**：告诉用户点下去有效），状态栏同步显示重载中
2. 进程替换 → 收到 `reload_done` 事件 → 更新 session_id 和 model，状态栏转为
   `🟢 已连接（已重载）`——完成态**只在状态栏说一次**，消息流不再补「重载完成」横幅
3. **已知行为**：进程替换瞬间的旧 WS 连接不会收到即时 close（fd 被新进程继承），
   前端靠 10s ping/pong 检测自愈重连（见 6.5），重连时从环形缓冲拿到 `reload_done`

   重载/重连的「进度」只由状态栏说（`🔄 重载中` → `🟢 已连接（已重载）`），消息流里
   **不再追加任何 🔄 横幅**——同一时刻说两遍同一件事是本手册反复收敛过的一点。
4. **前端代码过期提示**：ESM 模块 URL 不变，`no-cache` 只在页面**重新导航**时生效，
   热重启/重连都不会重下 js——于是「后端已更新、界面还是旧行为」极易被误判成 bug。
   前端启动与每次 WS 连上都做一次双信号探测（`/api/build` 存在则比 `build` 串，
   否则比 `index.html` 入口的 `?_t=` 版本戳，该戳由前端目录树整体状态生成），
   确认过期才在状态栏亮 `🔄 前端已更新 · 点击刷新`；**探测失败一律不报警**（离线/旧后端
   不得制造噪声），点一下即 `location.reload()`

### 9.5 工具面 reload 与会话续接（LLM 发起）

core 内置 `reload` 工具为两段式：先调用获得隔离测试告示与一次性动态口令，
子进程完成隔离测试后再携口令执行——同一 `perform_exec_reload`（`kind="tool"`）：

1. 补齐全轮缺失 tool 结果并落盘 → handoff → execve；新实例恢复会话并
   **续接对话**（`_pending_continue` → `continue_conversation`，输出入
   EventBus 环形缓冲）
2. 前端凭 `run_id` 重连，缓冲溢出时以 `resync: true` 补取最新状态（见 6.5）
3. 重启期间的新请求由 `session_runtime.is_running` 拦截，不与续接并发

两面差异只在门禁与续接：**工具面**有口令门禁+对话续接；**命令面**（本节 §9.2）
免口令+一行完成提示。

---

## 10. 开发指南

### 10.1 目录结构

```
└── static/               # 根只留 4 项：index.html + css/ + js/ + assets/
    ├── index.html         # 前端页面骨架（单页应用，仅容器 + 脚本挂载）
    ├── css/
    │   └── tokens/base/components/overrides.css  # @layer 分层样式
    ├── js/                # 全部 JS 整包（相对 import 同层不变）
    │   ├── main.js        # ESM 入口：import 图装配 + 内联事件属性全局挂载
    │   ├── app.js         # 装配层（~105 行）：handlers 注册 + 启动分支 + 对 main.js re-export
    │   ├── ui.js          # barrel：聚合导出 components/
    │   ├── components/    # ui.js 拆出的 14 个组件模块（state/messages/stream/tools/…）
    │   ├── features/      # app.js 按职责拆分（2026-10 拆，原 1179 行/9 职责）
    │   │   ├── wire.js    #   27 个 on() 事件接线（契约测试从此抽取分发表）
    │   │   ├── ws.js      #   连接生命周期 + conn 共享状态（seq/runId/ping）
    │   │   ├── compose.js #   发送/键盘/回溯委托
    │   │   ├── sessions.js #  会话列表/搜索/切换/删除（事件委托，非内联 onclick）
    │   │   └── ask/auth/upload/agent/history/appearance/bootstrap.js
    │   └── core/          # 事件注册表 / store / 工具卡元信息 / HTTP 封装
    └── assets/
        └── favicon.png    # 网站图标（消息头像亦引用 /static/assets/favicon.png）
```

> 缓存失效：服务 index 时 `_stamp_cache()` 自动把 `?_t=` 改写为对应静态文件 mtime，
> 并下发 `Cache-Control: no-cache` —— 改 ui.js/app.js/tokens.css 等即自动生效，
> **无需**人肉同步 index.html 里的版本串（2026-10-08 起）。
> 光环（halo.js/proj.js）已迁出主仓为 halo-proj addon，缓存由 addon 通道各自管理。

### 10.2 启动开发模式

```bash
# 方式一：使用 uvicorn reload（修改 .py 文件自动重启）
# 方式一：热重载
fp-webui --reload

# 方式二：仅启动后端，前端用其他工具调试
python3 -c "
from app.webui.main import app
import uvicorn
uvicorn.run(app, host='0.0.0.0', port=8765, reload=True)
"
```

### 10.3 前端无构建

前端使用**纯 HTML + CSS + Vanilla JavaScript**，无构建工具、无框架依赖。

**渲染库一律本地自托管，首屏不依赖任何境外 CDN**（2026-12-27 起）：

| 库 | 位置 | 加载方式 |
| --- | --- | --- |
| marked 15.0.6（Markdown） | `static/vendor/marked.min.js` | `index.html` `<script defer>` |
| DOMPurify 3.2.4（XSS 清洗） | `static/vendor/purify.min.js` | 同上 |
| KaTeX 0.16.21 + auto-render + 字体 | `static/vendor/katex.min.{js,css}` / `fonts/` | 同上 |
| mermaid 11.12.1（任务图 / ```mermaid） | `static/vendor/mermaid.min.js` | **按需懒加载**，见下 |

为什么不能挂 CDN：`<script defer src="https://…">` 会**阻塞 `DOMContentLoaded`**，
而业务代码是 `type=module`（天然 defer）——module 要等 DCL 才执行。CDN 一慢，
整个前端就卡在登录遮罩后面（不是"图渲染慢"，是页面根本起不来）。当天实测 jsdelivr
拉 mermaid 150s 只下到 188KB，DCL 58.6s，e2e 的 `page.goto(15s)` 逐个超时。
版本清单、换源与更新方法、第三方许可证见 `static/vendor/README.md` 与
`static/vendor/licenses/`；回归护栏是 `tests/test_static_first_paint.py`（纯静态，毫秒级）。

**mermaid 懒加载**：它 2.7MB，占渲染库总体积八成，而只有页面真出现图时才需要。
`js/components/mermaid.js` 观察 DOM，出现 `.mermaid` 节点才注入 `<script>`（并发去重）；
**取不到就静默降级为代码块**，不影响其余渲染——离线/内网用户照常能用。

网页字体（Google Fonts）仍是外链，但用 `media="print"` + `onload` 切回 `all` 的
**非阻塞**装载法；失败只是回落系统字体栈。

所有业务逻辑在 `static/js/` 的 ES 模块中，由 `index.html` 引入。

### 10.4 调试

- **后端日志**：启动终端输出，包含 `[WebUI]` 前缀
- **前端日志**：浏览器控制台 `console.log` / `console.warn`
- **WebSocket 消息**：浏览器 Network → WS 面板可查看实时帧

### 10.5 添加新 API

1. 在 `main.py` 中添加新的 `@app` 路由
2. 如果不需要认证，添加到 `_AUTH_WHITELIST`
3. 在 `index.html` 的 JS 中通过 `authFetch()` 调用
4. 更新本文档

### 10.6 添加新事件类型

1. **消息级**事件在 `bridge.py`（`WebUIBridge`）添加生命周期钩子监听；
   **LLM/工具级**事件在 core 的 `EventBridge`（core 变更须走 core 流程）
2. 在 `features/wire.js` 用 `on('事件名', function (data) {…})` 注册处理器
   （分发走 `core/events.js` 注册表；未知类型由 `dispatch()` 兜底 warn，
   契约测试从 `features/wire.js` 的 `on(...)` 注册抽取分发表）
3. 如需前端 UI 元素，添加对应的 DOM 渲染逻辑
4. 更新本文档的 WebSocket 协议表（§6.3）

---

## 附录

### A. 端口占用

```bash
# 查看 8765 端口是否被占用
lsof -i :8765

# 或
ss -tlnp | grep 8765
```

### B. 常见问题

**Q: 页面白屏 / 无法连接**
- 确认服务器已启动
- 检查防火墙/安全组是否放行 8765 端口
- 查看终端有无报错日志

**Q: Token 无效**
- 复制完整的 Token（含等号）
- 检查 `.webui_token` 文件内容
- 重启服务器生成新 Token

**Q: 重载后工具命令报错**
- 可能是因为 `importlib.reload` 未完全刷新所有子模块
- 尝试「🆕 新建」或完全重启服务器

### C. 相关文件

| 文件 | 用途 |
|------|------|
| `fp_webui/main.py` | WebUI 后端服务器 |
| `fp_webui/bridge.py` | 消息级桥插件（`user_message` 事件源） |
| `fp_webui/static/index.html` | 前端单页应用 |
| `.webui_token` | 自动生成的认证 Token |
| `fp_core/core/agent.py` | Agent 核心类 |
| `fp_core/core/lifecycle.py` | 生命周期钩子系统 |
| `fp_core/core/io.py` | `WebSocketIO` 通道类 |

---

*文档版本: 1.0 · 最后更新: 2026-10-10*
