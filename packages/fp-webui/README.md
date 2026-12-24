<!-- ⚠️ 生成物：本文件由 scripts/check_docs_sync.py --sync 从 docs/packages/fp-webui.md 生成。
     请修改主文档 docs/packages/fp-webui.md，不要直接编辑本文件。 -->

# fp-webui — FP 的 Web 界面

[![PyPI](https://img.shields.io/pypi/v/fp-webui.svg)](https://pypi.org/project/fp-webui/)
[![Python](https://img.shields.io/pypi/pyversions/fp-webui.svg)](https://pypi.org/project/fp-webui/)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-yellow.svg)](../../LICENSE)

> FastAPI + WebSocket 的浏览器前端：流式对话卡片、会话管理、文件中枢（inbox/outbox），把 FP 的全部能力搬进网页。

## 安装

要求 **Python ≥ 3.11**。

```bash
pip install "fp-agent[webui]"   # 推荐：同时得到 fp 命令与 WebUI
pip install fp-webui            # 只用独立 fp-webui 命令（自带 fp-core，无 fp 入口）
```

首次在交互终端启动会走一遍配置向导（LLM 地址/模型/密钥），写入 `fp-core` 的 `config.json`；
WebUI 本身不弹配置面板，配好即用。

## 启动

```bash
fp --mode webui               # 经统一入口分发（等价 -m webui；参数透传给 WebUI）
fp-webui                      # 独立脚本入口（[project.scripts] fp-webui = fp_webui.main:main）
fp-webui --host 0.0.0.0 --port 9000
fp-webui --expose             # 监听 0.0.0.0，自动探测局域网 IP 并打印可访问地址
fp-webui --reload             # 开发用：uvicorn 热重载
```

默认监听 **`127.0.0.1:8765`**（想给局域网设备访问必须 `--expose` 或显式 `--host 0.0.0.0`）。
启动横幅打印 WebUI / WS / API 三个地址与 Token 末 4 位：

```
  🌐  WebUI: http://127.0.0.1:8765/
  🔌  WS:    ws://127.0.0.1:8765/ws/chat
  📡  API:   http://127.0.0.1:8765/api/health
  🔑  启动 Token: ...a1b2
  📄  Token 文件: ~/.local/share/fp/tokens/.webui_token
```

打开首页输入 Token 即可用（`POST /api/auth` 校验，每 IP 每 10 秒最多 5 次尝试）。
书签/链接可带 `#token=<token>` 免输登录：fragment 不进 HTTP 请求与服务端日志，
验证成功后地址栏被 `replaceState` 清掉，token 落入本标签页 `sessionStorage`
（token 仍会留在浏览器历史中，详见 WebUI 手册 §7.3）。

## 界面与能力

- **流式卡片** — 一轮 = 一张助手卡：思考块、正文、工具行同卡承载。`llm_start` 开新卡、
  `done` 只回写本轮卡片；`thinking_content` / `chunk` 按 512 字符或 50ms 攒批下发。
- **工具行** — 工具调用内嵌为紧凑行（参数预览 80 字符，⏳ 运行中展开、完成折叠）。
  卡片的展示元信息由后端 `/api/ui/schema` 的 `tool_cards` 动态下发，新增工具前端零改动。
- **system 卡片默认折叠** — `role=system` 的消息（compact 摘要、原始 system prompt、
  `repair_tool_ordering` 合成消息）是元信息且可长达上千字，故只占一行「▸ System + 预览 +
  字数」，点头部（或 `Enter`/`Space`，头部 `role=button` + `aria-expanded`）展开，
  展开态限高 `60vh` 内部滚动。system 不计入 `/back` 索引（无徽章、无回溯按钮）。
- **消息只由事件渲染** — 一切用户消息（直发 / 排队消费 / 命令回显）都走 `user_message`
  事件，前端不做乐观渲染；多设备开同一端口看到同一份消息流，且与历史 REST 视图一致。
- **输入语义随设备** — `core/env.js` 用媒体查询（`pointer: coarse` 且无 `any-pointer: fine`）
  判触屏并写 `html[data-input-mode]`：桌面 `Enter` 发送 / `Shift+Enter` 换行，触屏 `Enter`
  换行、发送只走 ➤；`isComposing` / keyCode 229 的回车一律不发送。输入框高度上限读 CSS
  `max-height`（`min(240px, 40dvh)`），量高时保留 `scrollTop`、`touch-action: pan-y` 让框内
  滚动不被外层抢走。
- **重连保序** — 全量重拉的先用 `DocumentFragment` 建好、`insertBefore(firstChild)` 锚定最前，
  实时卡片随后接续；编号基准唯一（历史末条 index → `renumberLiveMessages` 按文档序重排），
  清屏时 `detachStreamDom` 只摘 DOM 保留累积文本。重拉不受 `processing` 阻断，并带请求代次。
- **会话侧栏** — 常驻左侧，`☰` 折叠；搜索、切换、删除、清空、重算关键词（kw），
  并可对历史消息做内容检索（返回真实文件行号）。空跑会话被后端过滤，不占列表。
  卡片交互：**点卡身开合二级菜单**（原 `⋯` 小按钮已删）、切会话走菜单里显式的
  `↗ 打开会话`（点卡身不再隐式切换），菜单 meta 首行是会话 `pwd`（长路径折行不省略）。
- **文件中枢** — 双向哑管道：上传落 `fp_inbox/`（原名、撞名覆盖），agent 产物放
  `fp_outbox/`；消息里的 `[filehub:inbox/<name>]` / `[filehub:outbox/<name>]` 由 Markdown
  渲染器识别为下载链接（带 `Authorization` 头上传下载，token 不进 URL），404 就地转失效态。
  两个方向都是**气泡 + 背景进度**：选中文件后气泡立刻出现、背景随上传进度铺满（`XMLHttpRequest`
  的 `upload.onprogress`；`fetch` 拿不到上传进度），跑满之前发送被闸门挡住（`store.uploading`，
  Enter 与 ➤ 同走 `sendMessage` 一处封死）；下载方向未下载为空心气泡、点击后按 `Content-Length`
  逐块填充、完成为实心，「已下载」是**本标签页内存态**（不探测磁盘），再点会完整重新下载并重播
  动画；上传停滞 120s（无进度事件）判为失败并放开闸门，别让一条死连接锁死发送
  （`features/upload.js`、`components/fileref.js`、`core/http.js:authXhr`）。
- **客户端插件（addons）—— ext 资产类型 `addons`** — 位置 `{DATA}/{fetched,public,private}/addons/<name>/`，
  三来源覆盖序 private > public > fetched，**归 `fp ext` 管**（`ext.py` 的 new/list/info/check/install/promote/share
  全认它）。包 = `addon.json`（ext 兼容 JSON manifest，**无 version**）+ `client/`（ESM，导出
  `activate(host)`/`deactivate(host)`）+ 可选 `server/`（Python 包，`__init__.py` 导出 `register(host)` 或
  `rpc` 表）。**发现、加载、开关全是宿主的事**（`fp_webui/addons.py` + `static/js/features/addons.js`），
  管理器面板内化为 webui 组件（顶栏 🧩，紧挨 `#themeBtn` 左侧）；`main.js` 的硬编码 import 已删，
  登录后 `features/bootstrap.js:initApp()` 拉起宿主管理器（清单接口要 token，登录前拉会 401）。
  接口三个：`GET /api/addons`（清单，含 `source/has_server/server_loaded/server_error`，坏包不隐藏）、
  `POST /api/addons/<name>/rpc/<method>`（服务端能力桥，单一参数化入口 → 路由表恒定，404/400/500 分层，
  addon 抛错不拖垮 webui）、`GET /addons/<name>/<path>`（`client/` 静态资源，免鉴权、扩展名白名单、
  realpath 防穿越、`no-cache`+ETag；`server/` 的 `.py` 与包根 `addon.json` 取不到）。
  **开关只在 `localStorage.fp_addons_enabled`**，服务端**没有状态文件**（代码即真相）：webui 启动即
  全量加载 `server/` 部件、RPC 路由恒挂，开关只决定前端是否 activate/调用。toggle 即热
  `deactivate()`/`activate()`，不用刷新；多标签靠 `storage` 事件同步。`client/` 改一行刷新即生效，
  **`server/` 改动自动热重载**（mtime 判据，下一次 RPC 生效；也可 `POST /api/addons/{name}/reload`）。`deactivate()` 必须完整撤销（热开关反复调用，隐藏不拆=泄漏）。
  `host` 面：客户端 `{name, manifest, call(method, params), asset(rel)}`；服务端
  `{name, dir, manifest, portal, logger, rpc}`（`portal` 即 `fp_core.api` 唯一接口组）。
- **快速命令面板已迁出为插件 `quick-cmd`** — 侧边栏 `⚡ 快速命令` 按钮、命令浮层、`Ctrl+/` 开合、
  方向键/Enter/Esc 键盘分支搬到 `{DATA}/private/addons/quick-cmd/`；**外观不自带**——插件元素直接用宿主的
  `.cmd-palette` / `.cmd-item` / `.sidebar-foot` 组件类名，样式仍由包内 `components.css` / `sidebar.css` 提供
  （宿主不为什么插件改自己的样式表）；包内只保留 `/api/commands` 这个数据接口（插件仍需宿主给命令表）。原实现留在包里时「点按钮没反应」：
  按钮被搬进侧边栏后，同一次点击冒泡到宿主的「点击 `.input-area` 之外就关面板」处理器，
  浮层开了当帧又被关掉；换成插件后按钮与浮层同属一个所有者，外部点击判定显式排除自家按钮。
- **断连续传** — 连接只是传输层：断连只清推送任务与订阅，处理任务归属会话级 runtime 继续跑；
  重连带 `?seq=&run_id=` 协商，能重放走环形缓冲（`replay`），溢出或换轮则 `resync` 让前端全量重拉。
- **忙时重连走「在途快照」（`live=1`，正确性主路径）** — 事件是**增量命令**（追加这段正文、给上
  一张卡贴工具行），重演它必须假设「命令序列完整且从一张空白卡开始」。断线期间的帧会被背压丢弃、
  `clearUI` 后本地仍残留累积文本、末批 token 与 `llm_end` 还会乱序——三条任一成立就得到残缺或重复
  的卡片，而前端**无从判定**。所以前端建连时声明 `&live=1`，服务端随即**不发任何重放**，前端改取
  `GET /api/sessions/{id}/messages?include_live=1`：一份与落盘历史**同构**的消息列表（落盘历史 +
  未落盘的本轮 + 在途正文，后者由 `portal.run.active_io` 找到正在产出的通道取累计全文，故唤醒轮也
  覆盖），带 `live.seq` / `live.processing` / `live.streaming{index,content_ofs,think_ofs}` /
  `live.queued`。前端用**同一个** `renderHistoryMessages` 画一遍并把 `lastSeq` 对齐 `live.seq`——
  「拼」这个动作消失：一份数据、一套编号、一条渲染路径。
  - 拼缝：`chunk` / `thinking_content` 各带 `ofs`（该批首字符在本轮正文里的偏移），前端
    `trimByOffset` 裁掉快照已含的前缀，同一段尾巴不会被追加第二遍
  - 取快照期间的实时帧被 `core/snapgate.js` 压住（不解析不动 DOM），落地后按到达顺序补放——否则
    随后 `clearUI` 会把它们渲染的内容抹掉而 `seq` 已消费，快照与增量之间多一个静默的洞
  - **开闸点必须在 `clearUI()` 之前，不是请求之前**：重建路径是「`clearUI()` → 100ms → 取快照」，
    这段空窗里到达的帧（新发的 `user_message`、工具行、末批 chunk）旧写法不受保护 → 落地时被
    第二次 `clearUI()` 抹掉且不会重放，症状是「按了发送看不见自己那条」（刷新才回来）。故
    `flushPendingHistoryRefresh` 在 `clearUI()` 前先 `beginSnapGate()`；该函数**幂等**（已在闸内
    不清缓冲，先开者负责保护，收场由最后落地的那次请求负责），并有 **20s 悬挂看门狗**兜底强制
    开闸补放——闸门是全局开关，开而不关会让整个界面永久停更且无声
  - **连续性检测**：`seq > lastSeq + 1` = 断线/背压丢过帧（历史症状是「工具结果无处可挂」「正文少
    一段」且前端毫无察觉）→ 本地 `live_resync` 事件重取快照整体重建（1.5s 节流）。这是重连之外的
    第二个入口：连接没断、帧照样会丢
  - **终稿去重（覆盖位）**：`done` 也带 `non_system_count`（提交完最后一条之后才数）。快照或
    REST 历史落地时记下这份列表覆盖到的计数（`features/history.js::_snapCoveredCount`），`done`
    的计数不大于它即判定「这条终稿已经画过」，不再 `addAssistantMessage`。缺这条会漏掉一种很隐蔽
    的重复：快照正好落在「末轮助手消息已进 transcript、`done` 尚未发出」的窗口里（其间还有生命
    周期门、journal 落盘等 await），此时答案已在视图里，但它挂在**历史卡片**上——本连接既没有流
    式轮（`resetStreamEpoch` 已作废 `_stream`），也不会有 `_finalContentAlreadyShown`（那一轮的
    `llm_end` 早于快照，本连接没收到），旧去重条件全部落空，于是同一段答案被画第二张卡（刷新即
    消失：文件里一条、DOM 里两条）。命令轮（`from_command`，输出不落盘、不计计数）不参与此判据；
    覆盖位被该轮 `done` 消费一次即失效。
  - **唯一重建入口**：凡「整体重建视图」一律走快照——重连（`connected`）、`seq` 断档
    （`live_resync`）、`history_changed` 的立即刷新分支、轮次收尾刷新（`↩ 回溯` 与 turn 中被
    重写两类挂起请求，`features/history.js::flushPendingHistoryRefresh`）。`fetchSessionHistory`
    （history-only，读落盘文件）只保留两处：非 `live` 的旧后端兼容分支，以及快照自身失败时的
    退路。理由是 history-only 读的是**轮次结束之后**才写的文件，在窗口内重建必被骗：`cancelled` /
    `error` 时本轮部分正文根本没提交（`clearUI` 之后输出凭空消失）；`done` 之后环顶已消费排队
    消息起了下一轮（新轮不在文件里，且它已发布帧的 `seq` 都在快照点之下不会被重放）→ 界面停在
    一份旧视图上。快照是三者的超集（空闲时本轮段为空，退化成普通历史），契约由
    `tests/test_webui_live_snapshot.py::test_view_rebuild_has_single_entry` 钉死调用点集合。
- **本轮重放（`replay_base`，旧客户端的兼容路径）** — 会话文件在**轮次结束**才落盘，所以轮次进行中
  GET `/messages` 里没有本轮。新开页（`seq=0`）或 `resync` 重连时若本轮仍在跑，服务端按
  `SessionRuntime.turn_base_seq` 把 `(turn_base_seq, 快照点]` 的整轮事件补发，并在
  `connected.replay_base` 告知起点——前端据此把 `lastSeq` **退回**该值（不是对齐到 `data.seq`），
  否则整批事件会被去重器丢弃。缺了它，agent 忙时刷新页面会「卡在一条消息上、只有等空闲再刷才完整」。
  只对**不带 `live=1`** 的旧前端生效（`live=1` 时 `replay` / `turn_replay` 全不发，快照已覆盖到当下）。
- **热重载 / 新建实例** — 命令面 `/reload` 走 execve 原启动命令；`POST /api/agent/new` 只换内存实例（409 拒绝忙时调用）。
- **单实例单轮 / 「停止」到底停谁** — core 有硬闸门：同一 Agent 实例任何时刻只允许一轮（`process` /
  `continue_conversation` / `process_wakeup` 共用 `_enter_turn`，忙时抛 `TurnBusyError`）。因此本模块的忙判据
  **一律**用 `portal.run.status.is_run_active`，**不能**用 `session_runtime.is_running`——后者只覆盖本模块登记的
  轮（WS 直发 / reload 续接），空闲泵起的唤醒轮（后台任务终态、邻居消息、排队消费）恒不登记，判据两端会给出
  相反答案（同一时刻 `/reload` 回「正在处理」、本模块答「空闲」）。旧判据下的症状是「回复完又继续回复」：泵轮
  跑到一半 + 用户直发 → 两条 LLM 并发 → `assistant` 终答之后又续一条 `assistant(tool_calls)`（上下文序列非法），
  且用户点「停止」不是打断在跑的轮，而是**再起一轮**。三处据此对齐：WS 直发忙则转 `submit` 入队；
  `POST /api/chat` 忙时 409；`/api/status` 的 `processing` 计入核心轮。`SessionRuntime.cancel_active()` 先打
  `portal.run.cancel(force=True)`（core 自己持有在跑轮 Task，能命中泵起的唤醒轮），再兜底 cancel 本地 task；
  命中的若是核心轮，本模块补发 `cancelled`（否则前端气泡一直转等一个永不到来的 `done`）。
- **外观** — 深/浅主题（`localStorage.webui_theme`）、迭代器光环与投影装饰（已迁 halo-proj addon：面板开关控制，状态仍存 `localStorage.webui_halo`，默认关闭省 GPU）。
- **前端无构建** — 纯 HTML + CSS + 原生 ESM，无打包步骤；静态引用 `?_t=` 由服务端按**子目录相对路径**取真实 mtime 改写，改完即生效。ESM 入口的版本串取**前端目录树整体状态**（不只是 `index.html` 自身 mtime），否则只改 `js/features/wire.js` 时入口戳不变、浏览器继续用旧模块图。
- **前端过期可视化** — `core/build.js` 在启动与每次 WS 连上做双信号探测（有 `/api/build` 比 `build` 串，否则比入口 `?_t=`），确认过期才在状态栏亮 `🔄 前端已更新 · 点击刷新`；探测失败不报警，离线/旧后端不制造噪声。连接态与重载完成态**一律只由状态栏承载**，消息流不再挂「已重新连接 / 会话内容已重新同步 / Agent 重载完成」任何一条 🔄 横幅（同一时刻只说一遍；重拉期留白由 `LoadingState` 占位兜住），只保留动作回执「🔄 正在热重启（进程级）…」。
- **静态资源强制重验证** — `/static/*` 一律回 `Cache-Control: no-cache`（配 ETag 走 304，代价近零）。只靠 `?_t=` 不够：前端是 ESM import 图，`import './features/x.js'` 的 URL 写死在模块里无法逐个打戳，而 `StaticFiles` 不发 `Cache-Control` 时浏览器按启发性新鲜期（≈`(now - Last-Modified)`×10%，文件越旧缓存越久）缓存——症状是「磁盘 `/static` 与接口全对，用户刷新后界面仍是旧行为」。契约由 `tests/test_static_cache.py` 钉死。

## API 与协议

REST 走 `Authorization: Bearer <token>`（`/api/auth`、`/api/health` 白名单）：

| 路由 | 作用 |
|------|------|
| `POST /api/auth` · `GET /api/health` | 登录校验 · 健康与运行时快照 |
| `POST /api/chat` | 非流式一次性发送（流式请用 WS） |
| `GET /api/sessions` · `GET /api/sessions/search` | 会话列表（含摘要/kw/是否有内容/会话 `cwd`/token 明细 `token_usage.rows`；两端点字段必须同口径——同一张卡片两种来源） · 按正文检索 |
| `POST /api/sessions` · `DELETE /api/sessions/{sid}` | 新建并切换 · 删除（不能删当前会话） |
| `GET /api/sessions/{sid}/messages` · `POST /api/sessions/{sid}/search` | 读全文 · 按内容片段搜消息（返回文件行号）；带 `?include_live=1` 时改读内存 transcript 并追加在途本轮 + `live` 块（忙时重连的快照来源） |
| `POST /api/sessions/{sid}/switch` · `POST /api/sessions/clear` | 切换 · 清空当前会话 |
| `POST /api/sessions/refresh` · `POST /api/sessions/{sid}/refresh` | 重算当前/指定会话关键词 |
| `POST /api/sessions/{sid}/rename` | 人工重命名会话摘要（body `{summary}`）；写入即锁定，`""` = 撤销锁定回到自动派生 |
| `POST /api/agent/new` · `GET /api/commands` · `GET /api/ui/schema` | 换实例 · 斜杠命令表 · WS 协议契约 + 工具卡/面板描述 |
| `POST /api/files`（表单字段 `file`） · `GET /api/files/download?box=&name=` | 上传到 inbox · 从 inbox/outbox 下载（realpath 防穿越） |
| `GET /api/addons` · `GET /addons/{name}/{path}` | 客户端插件清单（`{DATA}/private/addons/`，需 token） · 插件静态资源（**免鉴权**，与 `/static` 同待遇：`<script type=module>`/`import()` 带不了 `Authorization`；扩展名白名单 + realpath 防穿越 + `no-cache`/ETag） |
| `GET /` | 聊天界面 HTML |

WebSocket `ws://host:port/ws/chat?token=<token>&seq=<int>&run_id=<str>`：

- 客户端 → 服务端：`message`（`{type,content}`，运行中自动转 `submit` 入队）、`cancel`、`ping`
- 服务端 → 客户端（全表 36 个 type，单一事实源 `fp_webui/protocol.py`；主要项）：
  - 连接：`connected`（含 `sub_id`/`run_id`/`seq`/`replay`/`resync`/`replay_base`/`live`/`processing`/`pending_ask`）、`ping`/`pong`
  - 前端自产（不经网络，登记在 `protocol.py` 的 `local` 方向）：`live_resync`（seq 断档 → 重取在途快照）
  - 流式：`llm_start`、`thinking_content`、`chunk`、`stream_end`、`llm_end`（含 `annotations` 引用区间）、`info`、`warning`
  - 工具：`tool_select`、`tool_call`、`tool_result`
  - 服务端工具：`server_tool_call`（queries）、`server_tool_result`（sources）——
    DeepSeek 服务端搜索等由服务端执行不经本地执行器；引用卡片由 `llm_end`
    的 `annotations` 与 `server_tool_result` 的 sources 双源合流生成，live 与
    历史重放共用 `messages.js` 同一渲染函数
  - **历史重放的数据前提**：`GET /api/sessions/{id}/messages` 的条目由
    `main.py:_entries_from_raw` 的键白名单决定，`server_tool_calls` 与
    `annotations` 必须在内（`to_serializable` 会落盘它们；读侧裁掉即
    「磁盘上有、页面上没有」——表现为当场看得见、一刷新就丢）
  - 交互：`ask`（schema v2：version/ask_id/prompt/options/suggest）、`user_message`、`queued`、`queue_error`
  - 轮次与生命周期：`done`、`cancelled`、`error`、`reload`、`reload_done`、`shutdown`
  - 模型与 addon：`model_changed`（内核换模型后广播：`kid`/`provider`/`model`，前端据此刷徽章，
    healthpoll 仍留作断线兜底）、`addon_event`（addon 服务端 `host.emit(event, payload)` 的帧，
    前端 `host.on(event, cb)` 按 `addon`+`event` 分发）

事件表冻结为**只做加法**：新增事件须同时更新 `protocol.py`、前端 handler 与契约测试，
未知 type 走通用卡而非静默丢弃。

## 配置

无独立配置文件；LLM、工具、记忆等运行时配置沿用 `fp-core` 的 `config.json`（见配置指南）。

| 项 | 说明 |
|----|------|
| `FP_FILEHUB_DIR` | 覆盖文件中枢根目录，默认系统临时目录（Windows `%TEMP%`、POSIX `/tmp`）；子目录 `fp_inbox/`、`fp_outbox/` 启动时自动创建 |
| `--host` / `--port` / `--expose` / `--reload` | 唯一的服务端参数来源（argparse，默认 `127.0.0.1:8765`） |
| `~/.local/share/fp/tokens/.webui_token` | 启动 Token 文件（`get_data_dir()` 下；macOS/Windows 对应各自数据目录），删掉即重新生成 |
| `localStorage.webui_theme` / `webui_halo` | 浏览器端主题与光环偏好（光环值由 halo-proj addon 写入） |
| `FP_RELOAD_SID` / `FP_RELOAD_HANDOFF` | 热重启 handoff 内部变量，由进程自己设置，无需手工配置 |

> 旧文档中的 `FP_WEBUI_HOST` / `FP_WEBUI_PORT` 一类环境变量**不存在**，请用命令行参数。

## 文档

- [WebUI 手册](https://github.com/zpb911km/fp-agent/blob/main/docs/guide/WebUI手册.md) — 界面细节、认证、WS 协议、开发指南
- [快速开始](https://github.com/zpb911km/fp-agent/blob/main/docs/guide/快速开始.md) · [配置指南](https://github.com/zpb911km/fp-agent/blob/main/docs/guide/配置指南.md) — 首配与 `config.json` 全字段
- [命令参考](https://github.com/zpb911km/fp-agent/blob/main/docs/guide/命令参考.md) — 命令面板里的斜杠命令
- [架构设计](https://github.com/zpb911km/fp-agent/blob/main/docs/dev/架构设计.md) — 界面层与 `fp_core.api` 的边界
- 源码入口：`src/fp_webui/main.py`（路由/WS/启动）、`protocol.py`（事件契约）、`bridge.py`、`static/`

## 依赖

- `fp-core >= 0.2.0`（引擎、会话、工具与生命周期钩子，经 `fp_core.api` 单一接口访问）
- `fastapi >= 0.122.0`、`uvicorn >= 0.38.0`、`websockets >= 13.0`、`python-multipart >= 0.0.20`
- 前端 CDN：`marked`（Markdown）、`mermaid`（图表），无本地构建链

## License

MITNC-1.0 © zpb — 见仓库根 [LICENSE](../../LICENSE)。
