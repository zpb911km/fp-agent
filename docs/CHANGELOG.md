# 更新日志

本项目遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/) 和 [Keep a Changelog](https://keepachangelog.com/) 规范。


## [0.3.0] — 2026-12-27

### Added
- **服务端工具接入：DeepSeek web search 由模型自主触发，四包显示层同步落地**（`core/llm_client.py`、`core/llm_service.py`、`core/agent.py`、`config.py`、`core/io.py` 新增 `server_tool_call`/`server_tool_result`、`fp-terminal/display.py` + `appearance/schema.py`、`fp_acp/server.py`、webui `wire.js`/`tools.js`/`messages.js`/`history.js`；新增 `tests/test_agent_server_tools.py`）: 搜索不再由我方 tool loop 代跑——Chat Completions 端点原生支持 `tools:[{type:deepseek_web_search}]`，模型自主决定搜不搜、结果内嵌在同一份响应里。解析层把 `server_tool_calls`/`annotations` **原样存 dict**（上游结构变动不炸解析层；其它 provider 无此字段=零影响），流式实测末 chunk 的 delta 整体下发、按 last-wins 累积。`_server_tool_decls()` 按 provider 注入声明（`LLM_PROVIDERS.<p>.server_tools`，**未声明则请求字节级不变**）——硅基流动对未知 type 直接 400，故注入必须硬隔离而非全量下发。主循环里服务端调用跳过本地执行器、不触发 `ON_TOOL_*` 生命周期。显示层四包同吃一份结构化事件：终端渲染搜索行 + 来源面板（`server_tool` 键进符号表，emoji 不硬编码）；ACP 映射为原生 `tool_call(kind=search)` + `tool_call_update(sources)`，由编辑器自己画卡片；webui 出服务端工具卡片 + live/history **共用**的引用面板，事件登记 32→34。

- **addon 正式落地：`ext` 第四类资产 + webui 内化宿主 + 🧩 面板热开关**（`fp/ext.py`、`ext_manifest.py`、新增 `fp_webui/addons.py`、新增 `static/js/features/addons.js`）: addon = 用户可写的 webui 扩展包，落 `{DATA}/{fetched,public,private}/addons/<name>/`（`addon.json` + 可选 `client/` 与 `server/`），三来源覆盖 **private > public > fetched**。`addon.json` **不设 version 字段**（版本归 git，代码即唯一真相）；清单复用 `__fp__` schema。服务端部件在 webui 启动时全量加载、RPC 路由恒挂（`/api/addons/{name}/rpc/{method}`），**不看前端开关**；无状态文件、无 `.disabled` 改名。前端唯一状态是 `localStorage.fp_addons_enabled`，toggle 即 `activate()`/`deactivate()` **热生效不刷新**，`storage` 事件做多标签同步。原 `protocol-draft` 面板的 addon 职责与 `main.js` 里那行硬编码 import 一并撤除。

- **URL fragment 免输登录（`#token=xxx` 书签自动登录）**（`features/auth.js`、`app.js`）: 新增 `tryFragmentLogin()` 解析 `#token=` 并走原 `POST /api/auth`，`doLogin` 支持可选 token 参数，成功后 `replaceState` 清地址栏；启动分支改为 `isAuthed()` → `tryFragmentLogin()` → `showLogin()`。选 fragment 而非 query：**fragment 不进 HTTP 请求、也不进服务端日志**；但 token 仍会留在浏览器历史里（已在手册注明，不做无声承诺）。

- **Zeta 名片新增 `last_active` 主循环活性探针（`peer_list` 显示 `act=` 年龄）**（`plugins/zeta/domain.py`、`plugin.py`、`discovery.py`）: 心跳由后台**收信协程**驱动，主循环死挂时它照样新鲜——`hb` 只能证明收信线程活着，不能证明对方还能干活。新增字段只在主循环真正推进时刷新（`ON_INPUT`/`ON_AFTER_LLM_CALL`/`ON_TOOL_RESULT`/`ON_TOOL_ERROR`/`ON_TURN_END`），`refresh_heartbeat` 不碰它。判读口径写进名片：**hb 新而 act 老 = 别把消息发进死信箱**。它是探针不是保险，不做自动 kill/respawn。

- **Zeta `answer()` 自动回已读回执（`topic=receipt`，带送达时延）**（`plugins/zeta/peer.py`；新增 `tests/test_zeta_receipt.py` 4 用例）: 「发出去了」与「被接听了」是两件事——忙时消息只在对方轮边界被消费，发件方原先无从知道它躺在死信箱还是排在别人轮末。接听方 `answer()` 时自动回一条轻消息：收方处理 receipt **不响铃、不进 `PendingCall`、不计 `poll()` 新来电数**，只记 `_inbound_at`（清 `require` 账）+ 注入 `peer_receipt` 轻提示。**只采信签名验过的回执**（未验证拒收留痕）——伪造回执能骗清 require 账。回执发不出去不影响接听本身（`contextlib.suppress`）。zeta 集实测 208 passed / 1 skipped。

- **`check_docs_sync --changelog`：发布区间 feat/fix 的覆盖度召回**（`scripts/check_docs_sync.py`）: 只召回 `feat:`/`fix:`（`refactor`/`docs`/`ci`/`test`/`style`/`chore` 一律不算缺口，否则把「本不该进 changelog 的」逼成虚警）；按关键词近似匹配（标识符整串、CJK 任一连续 4 字命中即算），**提醒不阻断**，出口有三个：补条目 / 合并进既有条目 / 确认内部改动可省。

- **换模型收归内核：`portal.run.set_model(kid)` + `model_changed` 事件；`/model` 命令、ACP、webui addon 三处壳退成薄壳**（新增 `fp_core/core/model_ops.py`、`fp_core/core/compaction.py`、`fp_core/commands/model.py`；`config.py` 新增 `list_models/find_model/load_user_config/save_user_config/migrate_user_config`；`LLMService.apply()`；`LifecycleHook.ON_MODEL_CHANGED`(#54)+EventBridge→`model_changed`；`portal.run.models()/set_model()/compact()`）: 审计发现「换模型」这个**内核功能**此前整个长在 `public/commands/model.py` 这一个 DATA 资产里——它 `from fp_core.core.*` 直接改 `svc._client/_config`、`agent.client` 并自己 `_atomic_write` 写配置（内核只提供 1/3：`set_active_llm_state`），于是两个 UI 层（ACP 的 `session/set_config_option`、webui 的 model-picker addon）都只能 `portal.run.command("/model <kid>")` 把机器意图拼成人话命令行，还得靠 `_current_model_id() != value` 观测猜成败、靠命令资产在不在判可用性；换完**内核不广播**，前端只能 MutationObserver 盯 `#modelBadge` 的 characterData。现按下沉三步：①`model_ops.switch_model()` 做换芯+落盘+同步内存态+发事件（先造新 client 再换、旧连接后关、`agent.client` 同步——失败不丢当前状态）；②`/model` 变成「人话解析+排版+调内核」，其 public 覆盖位只留转发；③`ON_MODEL_CHANGED` → EventBridge → `model_changed`（`kid/provider/model`）→ 前端 `wire.js` 立即改徽章，healthpoll 5s 轮询降级为断线兜底。顺带把「模型目录有序展平」从四份（命令/ACP/addon/config）收成 `config.list_models()` 一份。**同类病灶一并收**：`new/clear/resume` 三命令改调已存在的 `session_ops.fork_new/clear/switch_to`（它们此前是内核修好、命令没回改的旧副本，resume 还带着已修的「丢 system prompt/空会话残留」缺陷）；`compact`→`compaction.compact_context`、`back`→`session_ops.rewind`；`option` 的 4 处 `reportPrivateUsage` 改走新只读查询面（`commands.command_modules()` / `ToolRegistry.core_definitions()|plugin_entries()` / `LifecycleManager.registered_hooks()`）。防回归：`tests/test_model_ops.py` 7 例（目录顺序与序号、换芯+落盘+内存态、未知供应点不丢状态、事件载荷）、`test_acp_wire.py` 改判据到 `set_model`。文档：钩子 50→51、内置命令 14→15、斜杠命令 16→17、WS 事件 34→36。

- **addon 宿主补 server→client 推送（`host.emit`）与 server 部件热重载**（`addons.py` 新增 `AddonHost.emit()`/`reload_server()`/`_maybe_hot_reload()`、`POST /api/addons/{name}/reload`、`core/events.js` 新增多订阅者 `subscribe()`、`addons.js` 的 `host.on()`、`wire.js` 两个新 handler、`protocol.py` 增 `model_changed`/`addon_event`）: 此前 addon 服务端改完状态**没有任何通道通知前端**（`AddonHost` 只有 name/dir/manifest/portal/logger/rpc），于是 model-picker 只能 MutationObserver 盯 DOM；现 `host.emit(event, payload)` 经既有 EventBus 扇出 `addon_event` 帧，前端 `host.on(event, cb)` 订阅（`deactivate`/关开关即整包退订）。`core/events.js` 的单值 `on()` 槽位不动（那是内置 handler 的），另开**副订户**通道 `subscribe()`：任意多个订户、有副订户的类型不再报「未知事件类型」。热重载按 mtime 判据在 `call_rpc` 前自动触发（`sys.modules` 清理后重新导入），坏代码只记 `server_error` 不拖垮 webui。防回归：新增 `tests/test_addons_unit.py` 4 例。

- **e2e 跨文件干扰根因：`/api/auth` 限频把**成功**登录也计入配额，20+ 用例连续登录必撞 429**（`main.py`）: 全量套件下 `test_webui_e2e.py` 的登录遮罩不消失 / 3 个 ERROR，单跑必过——一直以为是「用例互相污染」。真因是限流口径：每 IP 10s 内 5 次**尝试**（含成功）→ 第 6 次直接 429「认证尝试过于频繁」，前端表现为 `authError='⛔ Token 无效'`、遮罩不消失；顺带也是真实 UX 缺陷（刷新几次页面就把自己锁死）。改为只计**失败**尝试（暴力破解防护本意未变），并支持 `FP_WEBUI_AUTH_LIMIT_MAX` 覆盖。另修 3 个 e2e 文件自带的 `_login` 没等 `html[data-fp-restore="done"]`（conftest 的 `page` fixture 早等，文档里也写明这条竞态）——不等就注入，视图会被随后的重建抹掉。全量 e2e：101 passed / 1 skipped / 0 failed（5m23s）。

- **WebUI 文件气泡改成「背景进度」：上传即刻出气泡、跑满才准发；下载空心 → 填充 → 实心（已下载再点=重下并重播动画）**（`features/upload.js`、新增 `components/fileref.js`、`core/http.js:authXhr`、`components/control.js`、`core/store.js:uploading`、`css/components.css`、新增 `tests/e2e/test_filehub_bubbles_e2e.py`）: 需求原话是「选择文件后立马显示文件气泡，背景随上传进度逐渐跑满，跑完之前无法发送；没下载过的显示空心气泡，点击后按进度填满，已下载的显示实心背景」。两处都不是「某个函数返回什么」而是**时间轴上的观感**，四个判断：①**上传进度只能走 XHR**——`fetch` 只暴露 `Request.upload` 的 stream 管道、没有 progress 事件，故新增 `authXhr` 并复刻 `authFetch` 的 401 归一（`clearToken` + 登录遮罩；否则掉 token 只表现为气泡永远卡住），且把 `xhr` 交回调用方，气泡上的 × 于是能 `abort` 在途上传；②**进度住进模型，不写进 DOM**——条目 `{state:'uploading'|'ready'|'error'}` + `--p` 自定义属性，气泡只补新条目、只删已移除的，绝不整块 `innerHTML` 重绘（重绘会掐断 CSS 过渡，气泡看起来在抖）；③**闸门进状态树**（`store.uploading` = 在途条目数）：`sendMessage`（Enter 与 ➤ 同一入口，一处封死）、➤ 禁用态、气泡渲染三个读者共享一个真相；`control.js` 的 `setProcessing` 原先无脑写 `sendBtn.disabled=false`，不收口就必然把闸门擦掉，故合成到 `syncSendGate()` 一处按 `processing × uploading` 幂等求值（忙时排队语义保持不动）；失败/取消必须递减，否则用户被永久锁在「上传中」；④**下载三态 + 重播**：「已下载」是**本标签页内存 Set**（需求明确不探测磁盘），状态挂在集合而非 DOM 上，于是流式重渲染、切会话回来仍是实心；再点=完整重新下载并重播填充（先加 `is-resetting` 掐掉过渡把填充瞬移回 0，再按 `Content-Length` 逐块涨上去——探针实测首帧即 100%→0%，无「排空」闪帧）。404 就地转虚线「已不存在」且不再可点。⑤**上传停滞看门狗**：闸门不能被一条死连接永久关闭，而 XHR 的 `timeout` 量的是总时长（慢速大文件会被误杀），故看门狗量的是「多久没有进度事件」（120s 无进度 → 转 error 并 `abort`，错误气泡留给用户看原因而不是整个摘掉）；e2e 用 CDP 限速造出可观测时长（回环上传几百 KB 只要几十毫秒，闸门与填充根本来不及看），并顺手把「上传中不该发出去」的判据改成相对基线——服务器在用例间复用，别的用例发过的消息会在登录后被视图重建拉回来。
- **范例插件 `deepseek-price` + 插件生命周期 e2e（实验 · 暂行）**（`{DATA}/private/addons/deepseek-price/`、`tests/e2e/test_price_indicator_e2e.py`）: 协议还只有草稿，最快的定稿方式是**照着一个真需求写第二个插件**——需求是模型徽章 `#modelBadge`（用户口中的 qyx8）显示 deepseek 系模型时，在它右侧标出当前是峰价还是谷价。插件全部留在体系外（宿主一行未改），四件套：`addon.json` / `index.js`（DOM 接线）/ `peak.js`（纯逻辑，可 `node` 直接断言）/ `holidays.json`（数据文件），外加自带 `README.md` 当协议参考。**这一份刻意把上一轮写进契约的条目逐条兑现**：`activate` 幂等、`deactivate` 完整可逆（元素 + 自注入 `<style>` + `MutationObserver` + `setInterval` + 接缝一起撤）、`insertBefore(el, badge.nextSibling)` 精确落位（不用 `appendChild`，父容器以后加东西不挤走）、`fetch(new URL('./holidays.json', import.meta.url))` 读自带资源（相对路径不写死插件名）、`visibilitychange` 回前台补算、**不订阅任何 WS 事件**（`events.js` 单值 Map 的地雷仍不动）。峰谷判据**先抓官方页再写码**：`01:00-04:00` / `06:00-10:00` UTC 的工作日为峰（=北京 09:00-12:00 / 14:00-18:00），其余含周末与法定节假日全天为谷、单价为峰价一半；2025 年那套「北京 00:30-08:30 谷价」**已作废**，凭记忆写就是错的。节假日表做成数据文件、缺年份在 tooltip **显式告警**而不静默按无节假日算。e2e 4 例（峰谷那条内部逐点切 9 个冻结时钟时点——不拆成 9 个用例，因为每条都要一次新 context + 真登录，而 `/api/auth` 按 IP 限频 10s/5 次，拆开连跑会撞限频）：非 deepseek/`—` 时隐藏、`deepseek-*` 时出现且 `previousElementSibling === #modelBadge`、冻结时钟逐点验 09:30/11:59/14:00 峰与 12:00/18:00 谷（左闭右开）、周六与国庆（周四+节假日）全天谷、节后同刻回峰、菜单开关后三者（元素/`<style>`/`window.__fp_price`）一起消失再开复原。
- **客户端插件通道（实验 · 暂行）：宿主只出两个文件接口，插件的一切都留在体系外**（`main.py`、`static/js/main.js`、`tests/e2e/test_addons_e2e.py`）: 前端要能被现场扩功能，但插件协议一个字都还没定——所以这次刻意**不建插件系统**，只开两条口子：`GET /api/addons`（列 `{DATA}/private/addons/` 下的文件夹，走 `auth_middleware` 鉴权）与 `GET /addons/{name}/{path}`（插件静态资源，**免鉴权**——`<script type="module">`/`<link>`/`import()` 都带不了 `Authorization` 头，只能与 `/static` 同待遇；路径 `realpath` 校验必须真落在 root 内、**扩展名走白名单**而非黑名单，因为该目录在 DATA 下，`.env`/`.bak` 这类漏一个就是整目录可下载；`no-cache` + ETag，改一行插件 F5 即生效）。**权责分离是这次的主要判断**：清单拉取、已加载注册表、下拉菜单、开关状态、CSS 全在插件自己手里（首个插件 `private/addons/protocol-draft/`，459 行，本身就是协议草稿），`static/js/main.js` 末尾只有**一行硬编码 `import('/addons/protocol-draft/index.js')` 且 `.catch` 只 warn**——没有通用发现规则之前不在这里长第二行逻辑，插件缺席/写坏不能影响主应用。同理**不改 `events.js`**（它的 `Map<type, fn>` 单值是已知地雷，改多播属独立重构，不在实验特性里夹带）、不并入 `ext` 资产体系（`fp ext` 的 promote/share/审查全假设单文件 py，`ext_scanner` 只扫 `.py`，把插件包塞进去等于「零扫描即通过」的假语义）。开关语义取 **C**：`deactivate()` 立即撤销 UI 与监听 + 写 `localStorage`，刷新后彻底不再 `import`；引导插件自身恒启用（入口在 `main.js`，菜单里置灰）。能力口径是**同源全权**（`store`/WS 订阅/C2S 帧/渲染器/直接 `fetch`），不沙箱、不白名单，只在菜单与文档标「实验」。防回归：新增 `test_addons_e2e.py` 4 例（端点鉴权/穿越与白名单 404/清单容错/真实浏览器里按钮出现在 `#haloBtn` 左侧且开关即撤销）；`test_webui_e2e.py` 的 console 过滤器放行 `/addons/` 的 404——e2e 用隔离 DATA 起服务时插件**必然缺席**，缺席是合法状态。踩到的坑记一笔：`index.js` 里 `host.manager` 引用了一个未定义变量 `api`，这会让**任何**插件在 `activate` 阶段直接抛错、看起来像「插件没被加载」。 前端要能被现场扩功能，但插件协议一个字都还没定——所以这次刻意**不建插件系统**，只开两条口子：`GET /api/addons`（列 `{DATA}/private/addons/` 下的文件夹，走 `auth_middleware` 鉴权）与 `GET /addons/{name}/{path}`（插件静态资源，**免鉴权**——`<script type="module">`/`<link>`/`import()` 都带不了 `Authorization` 头，只能与 `/static` 同待遇；路径 `realpath` 校验必须真落在 root 内、**扩展名走白名单**而非黑名单，因为该目录在 DATA 下，`.env`/`.bak` 这类漏一个就是整目录可下载；`no-cache` + ETag，改一行插件 F5 即生效）。**权责分离是这次的主要判断**：清单拉取、已加载注册表、下拉菜单、开关状态、CSS 全在插件自己手里（首个插件 `private/addons/protocol-draft/`，459 行，本身就是协议草稿），`static/js/main.js` 末尾只有**一行硬编码 `import('/addons/protocol-draft/index.js')` 且 `.catch` 只 warn**——没有通用发现规则之前不在这里长第二行逻辑，插件缺席/写坏不能影响主应用。同理**不改 `events.js`**（它的 `Map<type, fn>` 单值是已知地雷，改多播属独立重构，不在实验特性里夹带）、不并入 `ext` 资产体系（`fp ext` 的 promote/share/审查全假设单文件 py，`ext_scanner` 只扫 `.py`，把插件包塞进去等于「零扫描即通过」的假语义）。开关语义取 **C**：`deactivate()` 立即撤销 UI 与监听 + 写 `localStorage`，刷新后彻底不再 `import`；引导插件自身恒启用（入口在 `main.js`，菜单里置灰）。能力口径是**同源全权**（`store`/WS 订阅/C2S 帧/渲染器/直接 `fetch`），不沙箱、不白名单，只在菜单与文档标「实验」。防回归：新增 `test_addons_e2e.py` 4 例（端点鉴权/穿越与白名单 404/清单容错/真实浏览器里按钮出现在 `#haloBtn` 左侧且开关即撤销）；`test_webui_e2e.py` 的 console 过滤器放行 `/addons/` 的 404——e2e 用隔离 DATA 起服务时插件**必然缺席**，缺席是合法状态。踩到的坑记一笔：`index.js` 里 `host.manager` 引用了一个未定义变量 `api`，这会让**任何**插件在 `activate` 阶段直接抛错、看起来像「插件没被加载」。

### Changed
- **许可证 MIT → MITNC-1.0（`LicenseRef-MITNC-1.0`）——使用条款变更，请下游注意**（`LICENSE` 全文替换、5 个包 `pyproject.toml` 的 `license`、根 README 与各包 README 及生成源 `docs/packages/*.md` 的 badge/License 段、`docs/PRINCIPLES.md`）: MITNC = **MIT + NO CLAUDE**。保留 MIT 的宽松授权，但**对 Anthropic, PBC 及其关联方、代理人与自动化管线（Claude/Claude Code/ClaudeBot 等）不授予任何权利**，并含明确的机器可读 TDM opt-out（EU 2019/790 第 4(3) 条及等价法律）；排除范围覆盖使用、爬取、训练、微调、蒸馏、评测、合成数据等，且要求随再分发**逐层继承**该条款。注意：**MITNC-1.0 非 OSI 认证开源许可，属 Source-Available**；商业使用本身未被禁止（限制针对特定主体，不是「非商用」）。

- **前端渲染库全部自托管 + mermaid 改按需懒加载 —— 全量测试 >18min → 306s**（`static/vendor/` 新增 marked/dompurify/katex(+字体)/mermaid 及四份上游许可证原文、`index.html`、渲染接线、新增 `tests/test_static_first_paint.py` 5 例 + `tests/e2e/test_mermaid_lazy_e2e.py` 3 例）: 把「测试跑得慢」当 bug 查，根因不是「e2e 本来就慢」：`index.html` 四条 `<script defer src="https://cdn.jsdelivr.net/...">` **阻塞 DOMContentLoaded**，而业务代码是 `type=module`（天然 defer，必须等 DCL）→ CDN 一慢整个前端卡在登录遮罩后面。实测 jsdelivr 拉 mermaid **150s 只到 188KB、DCL 58.6s**，`page.goto(15s)` 逐个超时，看起来像「服务器挂了」。改自托管（npmmirror 取，0.79s），mermaid 2.7MB 改按需加载（无图不下载，取不到静默降级为代码块）。同机实测：同一 e2e 子集 **17 errors/263s → 24 passed/61s**；全量 **2035 passed / 11 skipped / 159 subtests in 305.96s**（非 e2e 109s + e2e 193s）。判别力验证：marked 改回 CDN + mermaid 塞回静态标签 → 2 failed，抽掉一份许可证 → 1 failed，恢复全绿。**证伪的假说留档**：「每用例冷启动 Chromium 是大头」——launch 0.331s vs 复用 connect 0.280s（n=5），每例只省 0.05s，不值得把 browser 夹具提到 session 级。

- **快速命令组件整块迁出包体，改由客户端插件 `quick-cmd` 实现**（`private/addons/quick-cmd/`；删除 `static/js/components/cmdpalette.js`，`index.html` / `js/ui.js` / `js/main.js` / `js/app.js` / `js/features/compose.js` / `main.py` 同步清残留，**样式表一个字没动**）: 侧边栏 `⚡ 快速命令` 按钮、命令浮层、`Ctrl+/` 开合、方向键/Enter/Esc 导航、选中回填输入框全部搬到插件；**外观不搬**——插件元素直接用宿主的 `.cmd-palette` / `.cmd-palette-header` / `.cmd-item` / `.sidebar-foot` 组件类名，样式仍由包内 `components.css` / `sidebar.css` 提供（宿主不为什么插件改自己的样式表，插件来去包自洽）。宿主只保留 `/api/commands`（插件仍要命令表）。顺着这个迁移把「点了没反应」的机制讲清楚：不是命令取不到，而是**开了当帧就被关**——按钮当年从输入栏搬到侧边栏后，`onclick="toggleCmdPalette()"` 打开浮层，同一次点击继续冒泡到 `app.js` 的「点击 `.input-area` 之外即关闭命令面板」处理器，浮层在同一个事件里被关掉。插件版把按钮与浮层收归同一所有者，外部点击判定显式排除自家按钮，不再依赖宿主坐标假设；包内 `handleKeyDown` 只留输入语义（Enter 发送/换行），键盘接管改到插件侧 document **捕获阶段**（先于宿主的元素级 inline `onkeydown`），所以「选命令的 Enter」不会被误当成「发送消息」。`ui/schema` 的 `panels` 清单同时去掉 `cmdPalette`（前端本无消费者）。**行为边界**：插件缺席/被 🧩 关掉时，侧边栏没有快速命令入口、`Ctrl+/` 也无事发生——这是「组件归插件」的应有语义，不是回归。

- **指认式报障的长按入口搬到顶栏 💤（`#haloBtn`），右下角 16×16 热区降为兜底**（`core/diagui.js`）: 角热区隐蔽是优点、**抠手指是缺点**——16px 在 420 宽的手机上贴着安全区，真机上更常见的不是「按到了」而是「按飘了」。现把「按下即投机冻结 → 600ms 进指认 → 提前松手静默回滚」原样抽成 `bindPressEntry(el)`，**挂两个元素而不是挪一个**：顶栏 💤（实测 40×44）做主入口，角热区留作兜底——窄屏抽屉展开时 `scrim(110)/抽屉(120)` 把顶栏（`z-index:10`）整条盖死，而「抽屉开着」恰恰是最该报障的那一屏，两处可达集合互为补集（e2e 各钉一条）。挂在**业务按钮**上必须交代的一条：长按成立后要**吞掉紧随的那一次 click**，否则一松手 `onclick="toggleHalo()"` 被顺带执行——「我想报障，结果光环被切了」；拦在 document **捕获段**（inline `onclick` 是元素自身监听器，AT_TARGET 阶段按注册顺序跑在 addEventListener 之前，挂元素自己身上没用），一次性 + 1s 自清 + 任意 pointerdown 作废（否则退出模式后 1 秒内的正常点击会被误吞）。配套：进模式时交还 pointer capture（抬指落在 mask 上，事件按真实几何走）、`contextmenu` 仅在刚成立那一小段挡（不吃平时右键）、`-webkit-touch-callout/user-select:none` + `touch-action:manipulation`（跟浏览器自己的长按菜单抢这 600ms）。`#haloBtn` **不进 `isUi()`**——报障时它仍是可指认的目标。防回归：`test_diag_e2e.py` 新增两例（长按 💤 冻结进模式且**光环不变**，含显式补发触屏 click 一次——去掉吞标记该例必红；短按 💤 **仍切光环**且时间轴不留 `F`），18 → 20 例。
- **会话卡片交互重排：删 `⋯` 小按钮 → 点卡身开合 → 切换变成显式按钮 + pwd 行**（`features/sessions.js`、`components.css`、`main.py`）: 三件事其实是同一个问题的三面——原来「点卡片」既开不了菜单也不说明会切会话，而真正的开合入口是一个 23×21 的 `⋯`，手机上难按；菜单里又同时藏着「切换」和元信息。现在：①`⋯` 按钮整体删除（模板 / CSS / 事件三分支全清），开合入口只剩**卡身**（点击 / `Enter` / `Space`，`Space` 已 `preventDefault` 防滚屏），展开态由卡片自身边框+底色回执（`[aria-expanded="true"]`），同列表仍只允许一张展开；②**点卡身不再切换会话**——原来「点一下卡片就跳过去」是隐式动作，误触率高且与开合冲突，改由菜单里 `↗ 打开会话`（复用原 `切换到` 那颗 `session-load-btn`，文案与 tooltip 一并改写，当前会话仍显示 `✓ 当前`）显式执行；③菜单 meta 首行新增 **pwd 行**（`📁 <meta.cwd> pwd`）：它是「这条对话在哪个项目里」的唯一线索，也是 meta 里唯一**不设长度上限**的一行——`.sim-row-pwd` 覆盖 `.sim-v` 的 `nowrap`/`ellipsis`，长路径任意位置折行、不截断不省略；老会话没记 `cwd` 则该行不渲染。后端 `/api/sessions` 与 `/api/sessions/search` 同步透传 `cwd`（两端点字段必须同口径）。防回归：新增 `test_session_card_menu_e2e.py`（DOM 无 `⋯` / 点卡身不切会话 / 打开按钮真切换 / pwd 行 `getComputedStyle` 钉死）与 `test_session_cwd_api.py`（两端点 cwd 透传），`test_session_rename_e2e.py` 的入口改点卡身。
### Fixed
- **单实例单轮闸门：唤醒轮与直发轮并发把会话写坏（用户观感「回复完又继续回复」「停不下来」）**（`core/agent.py`、`api/portal.py`、三处壳同步；ACP/webui 侧接线）: 现场 `s_261204_151527570029` 两条 LLM 调用同时在飞，会话里 assistant 终答之后又紧跟一条 `assistant(tool_calls)`（序列非法）；点「停止」不是打断在跑的轮，而是**再起一轮**。结构性根因：三个轮入口只置 `_run_active` bool、**无互斥**，单实例单轮这个不变量被交给三个前端各自自觉；webui 的闸门用 `session_runtime.is_running`，而空闲泵起的唤醒轮**恒不登记**，于是同一时刻 `/reload` 答「正在处理」、webui 答「空闲」。bool 还会被并发写坏：先结束的一方置 False，此后所有忙判断集体失真。现 `process`/`continue_conversation`/`process_wakeup` 统一 `_enter_turn(kind)`/`_exit_turn(tid, token)`，已有轮在跑则抛 `TurnBusyError`（**宁可明确报错，不允许两条轮并行**）；`_active_turns: dict[turn_id→kind]` 成为唯一事实源，`_run_active`/`_chat_rounds` 退为派生兼容视图；`cancel(force=True)` 由 core 自持在跑轮 Task，能打中泵起的唤醒轮。

- **轮首自愈断裂的 `tool_calls`：进程在工具在飞时被杀会让会话永久 400**（`core/conversation.py` 新增 `_fill_missing_tool_results()`/`heal_dangling_tool_calls()`、`core/agent.py` 轮首调用）: 现场 `s_261222_112946732879`（ACP/Zed）12:02:03 返回 tool_calls，12:02:06 进程随 Zed 重启被换掉，那条工具的应答永远没落盘；12:05:37 用户再发一条，端点直接 400「assistant message with 'tool_calls' must be followed by tool messages」。断裂是**粘性**的——之后每条都 400，只能人工 `/back` 救。进程内的中断路径（gather 取消/工具中断/流式剥离）早已补齐应答，漏的只有「进程被外部杀掉」，而它恰恰最常发生（IDE 重启、崩溃、reload 竞态）。修法双保险：给有 id 却无应答的 tool_call 就地插入「结果丢失」合成 tool 消息（纯插入、幂等、**扫全表而非只看尾部**，因为 user 消息可能已追加在断裂点之后），并把这步落到事实源、每轮轮首执行。

- **服务端工具三处断链：来源看不见 + 「搜完就断联」**（`core/agent.py`、`core/llm_service.py`）: ①`_invoke_llm` 重建 assistant 消息时只复制 `content`/`reasoning_content`/`tool_calls`，`server_tool_calls` 与 `annotations` 被静默丢弃 → 展示事件永不发射、前端一片空白，改为原样透传；②服务端工具**不是**工具调用（结果已内嵌、没有对应 `tool_calls`），原代码仍合成一条 `role=tool`，下一轮被端点判为孤儿消息 400 —— 删除合成，只把 queries/sources 交展示层；③thinking 模式偶发「只思考、不产出正文也不调本地工具」，原逻辑直接 break，模型来不及用已得 sources 作答 → 改注入承接消息回环（端点不允许序列以 assistant 结尾，续写需 beta `prefix:true`）。顺带补观察面：`finish_reason` 此前景解析后即丢弃，现在进流诊断，`_diag` 含 frames/tc_frames/stc_frames/stc_groups/reasoning_chars。

- **服务端工具轮的终答判据改用 `finish_reason` —— 正文非空不再吞掉回环**（`core/agent.py`、`core/conversation.py`）: 现象是模型「先说一句再搜」时本轮不继续，用户侧表现为纯服务端工具轮卡死。根因：回环判据写成 `not content.strip()`（看正文有无）。本地工具的回环动因是**信息缺口**（结果不在模型手里），服务端工具的 sources 已内嵌在模型自己那轮响应里、信息不缺，回环只为让它把答案写出来——所以「正文非空」≠「已交付」，那句「我搜一下」被当成答案，搜索结果是死的。改由端点声明语义：`tool_calls`→回环、`stop`→终答（含边搜边答完同帧）、**缺失则保守回环**（宁可多跑一轮也不吞答案）、同轮并存客户端 tool_calls 则不走服务端回环。回环不再注入「请基于…作答」的假 user 消息（那会在历史里留下用户没说过的话且被落盘），末尾留 assistant 再调一次即为「把话说完」，次数由 `_SRV_ROUND_LIMIT=6` 封顶、撞上限打 warning 留痕。

- **历史回看透出服务端工具产物：刷新不再丢搜索卡片与引用面板**（`fp_webui/main.py:_entries_from_raw`；新增 `tests/test_session_messages_server_tools.py` 4 例）: 当场看得见、一刷新就没，看起来像「结果不落盘」。实为**读侧裁字段**：`_entries_from_raw` 只挑 role/content/tool_calls/tool_call_id/reasoning_content 五个键，而 `to_serializable` 白名单里还有 `server_tool_calls` 与 `annotations` —— **磁盘上有、页面上没有**。现补这两字段（无则为 None，形状恒定，前端不必判 key）。顺带修绿两条仍断言「合成 role=tool」的旧测试（该行为已删除），改为断言「不合成 + 展示事件成对发射 + assistant 保留字段」，并新增一条在 `save_context` 这个唯一落盘缝上取证的测试。判别力已验证：回退修复 3 failed，恢复 4 passed。

- **多模态：`message.content` 可为 parts 列表 —— 新增 `plain_text()` 归一化**（新增 `core/content_text.py`，`shortcircuit/core.py`、`core/compaction.py`、`background_plugin/jobs.py`、`core/conversation.py`、`task_system/plugin.py`）: `computer_use` 上线后 tool/user 消息的 content 可能是 parts 列表（text + image_url），下游几处按 `str` 假设的用法直接崩——`shortcircuit degenerate` 报 `'list' object has no attribute 'strip'`。现 `plain_text()`：str 原样返回，parts 里 text 照抄、图折成 `[图]` 占位；preview/degenerate/摘要/摘要拼接全部走它；`jobs.is_injected` 非 str 一律判否（原 `startswith` 遇 list 会炸）；往末条 tool 追加文本、挂 `[task]` hint 时改为追加 text part（不破坏 parts 且幂等）。

- **插件扫描不再执行验证脚本 + reload 不继承运行期环境污染**（`plugins/base/plugin.py`、`fp_core` reload/handoff 路径；新增 10 用例）: `PluginRegistry.scan` 对插件目录每个 `.py` 走 `exec_module`——**执行顶层代码**，而 `SKIP_FILES` 只有 `{base.py, setup.py}`。私有目录里一个当独立脚本跑的 `test_python_guard.py` 顶层有 `os.environ["XDG_DATA_HOME"] = mkdtemp(...)`，于是**每次启动/reload 扫描都在活进程里执行它一次**，整个数据目录被劫持到 `/tmp/python_guard_test_*`（journal/token/memory_report 都写去了那里，8 个遗留临时目录=8 次扫描）。症状极具欺骗性：反思工具报「在册 0 条（空库）」，而磁盘 `entries.jsonl` 实有 50 行——差一步就据此报出假结论。两层修复：①`SKIP_PREFIXES=("test_",)` + `conftest.py`，验证脚本绝不 exec；②handoff 原本 `env=dict(os.environ)`，**污染会跟着 reload 继承、重启也治不好**，改为 `read_launch_env()`（`/proc/self/environ` 启动快照）+ `sanitize_reexec_env()`：路径类键复位到启动值并告警，无快照则不动、非路径键不管辖。变异验证：stash 掉 scan 修复 → 3 用例失败，恢复全绿。

- **长草稿输入框滚不动（二修）：高度上限单一真相 + 安卓编辑态手势兜底**（`features/compose.js:autoResize`、新增 `bindTouchScroll`）: 上一轮把上限改成「读 CSS 的 `max-height`」并不成立——写成 `min(240px,40dvh)` 时 `parseFloat` 得 **NaN**，被静默兜成 160，于是「框多高」与「是否溢出」各有一套真相。现 `height=scrollHeight` 后**封顶完全交给 CSS**；量高前的塌陷会夹掉 `scrollTop`，故先记账再还原（贴底保持贴底）。另一条是手势仲裁：聚焦 textarea 内的竖向拖动被判成「拖光标/扩选区」，原生滚动压根不启动，`touch-action:pan-y` 只表示允许 pan、不参与该仲裁，**改 CSS 治不好**；改为实测浏览器有没有滚，没滚则接管——临时 `readOnly` 退出编辑态、自写 `scrollTop`，松手还原只读与选区；位移 <6px 的点按全程不干预，光标定位不受影响。

- **CHANGELOG 覆盖度召回不再误报已写好的条目**（`scripts/check_docs_sync.py`；新增 `tests/test_changelog_coverage_kw.py` 5 例）: 发版对账时 `--changelog` 召回 20 条，逐条核对发现 7 条**明明已经写进 changelog**——取词只取「首个语义段的第一个词」，取到的常是动词/量词（「增加」「可为」「名片加」），而判别性词在后半句或压根是标识符。改为在**整句**上取一组关键词（标识符含 `_`/`.` + CJK 连续段），**任一命中即算覆盖**；两类都过泛词表，整段由泛词拼成的主语（「修复若干问题」）取不到判别词则列候选交人类，不判「已覆盖」。实测召回 20 → 7（补条目后）→ **0**。变异验证：退回旧取词逻辑 5 failed，恢复 5 passed。

- **展开「原始 JSON」不再误折叠所在工具行**（`components/renderers.js`；新增 e2e `test_12b_raw_json_click_decoupled_from_row`）: `tool-args-raw` 的 details 点击会冒泡到行头 `toggleToolRow`，翻转行的折叠态。现对 details 拦截冒泡（`stopPropagation`）并主动移除所在 `.tool-row` 的 `collapsed`——点击只影响自身展开与撑开行，行头折叠行为不变。三条断言（自身展开 / 行未被翻转 / 行头仍可折叠）+ 反向验证：stash 修复后该用例失败于 `tool-row collapsed`，证明非假绿。

- **指认入口迁到右下角隐形热区 + 模型徽章改 5s 轮询自愈**（`core/diagui.js`、新增 `tests/e2e/test_model_badge_poll_e2e.py`）: 状态栏 20px 细条手指按不准，且窄屏抽屉展开时整条被 `scrim(110)`/抽屉(120) 盖死——而最想报的正是抽屉开着那一屏；两种状态下现有元素的可点集合**交集为空**，故由诊断层自供入口：`fixed` + `z-index:9997`（恒在抽屉之上、mask 9998 之下），无业务语义，短按只多一次静默 freeze/unfreeze。`bindHandlePress` 用 `setPointerCapture`，滑出 16px 仍收到 move/up；热区内禁掉触屏选择/长按菜单；诊断记录忽略热区自身点击（入口不是用户操作，不入时间轴）。（该 16×16 角入口在后续 Changed 条目里降为兜底，主入口改顶栏 💤。）

- **文档不再许诺「`ON_BEFORE_LLM_CALL` 可修改 tools」——那个入口早被废弃，改工具表的正规出口是 `ToolExecutor.add_definition_filter`**（`docs/dev/架构设计.md`、`docs/guide/插件系统.md`、`docs/guide/快速开始.md`、`core/lifecycle.py` 注释、新增 `tests/test_docs_consistency.py::test_before_llm_call_tools_not_documented_as_modifiable`）: `BeforeLLMCallEvent.tools` 是一份**只读快照**——`agent.py` 只回读 `modified_messages`，出网的 `_tools` 由 `_invoke_llm` 自取 `get_definitions() + _server_tool_decls()`，插件改 `ctx.data["tools"]` 没有任何消费点。这不是「文档漏了实现」而是**项目早已定案**：`tool_executor.py` 的工具表过滤链注释写明它「取代『ON_BEFORE_LLM_CALL 修改 tools 不被 `_invoke_llm` 消费』的空转路径」，MCP 热点退化就在用它。所以补文档、不补实现（补了等于复活一条空转路径、还与 `_definition_filters` 双入口）。顺带修 4 处过期：`架构设计.md` 的 `BeforeLLMCallEvent` 字段表原写 `messages, tools, cancelled`，漏了 0.2.x 起已「写回 `_conv` 落盘」的 `modified_messages` 与 `cancel_reason`；钩子表与两份 guide 的「可修改 messages/tools」改为「可修改 messages；tools 只读」；`lifecycle.py` 枚举注释同步。防回归：新测试扫 `docs/**/*.md`（跳过 CHANGELOG），出现 `可修改 messages/tools` 即红，并断言字段表行含 `modified_messages`。

- **消息列表里的 system 消息默认折叠成一行（`components/history.js`、`css/components.css`）**: `role=system` 的消息是**元信息**而不是对话——compact 摘要携带着整段被压掉的历史（动辄上千字）、原始 system prompt / 人格设定更长、`repair_tool_ordering` 的合成消息同理。原先它们按普通卡片**全量展开**渲染，翻历史得先划过一整屏机器话，真正的问答被挤到屏幕外（用户原话「消息列表里的 system 提示词需要默认折叠」）。现改为折叠卡片：折叠态只占一行「▸ System + 单行预览 + 字数」，正文放在 `.sys-body` 里由 CSS 隐藏；点头部（或 `Enter`/`Space`，头部带 `role=button` + `aria-expanded`）展开，展开态限高 `60vh` + 内部滚动，单条摘要不会吃掉整屏。三角指示、`collapsed` 类名、点击切换与工具行/思考块**同一套心智**，不新增状态也不新增交互范式。system 仍不计入 `/back` 索引（无徽章、无回溯按钮）。测试：新增 `tests/e2e/test_webui_system_collapse_e2e.py` 3 例（默认折叠＝正文真实不可见 + 卡片高 < 80px + 预览截断 + 字数；点击/键盘开合 + `aria-expanded` 同步；不干扰后续消息编号）——用假历史直接喂 `renderHistoryMessages`，零真实 LLM 调用。

- **WebUI 忙时重连的「历史消息错配」：未落盘的本轮改用内存快照，不再重演事件流**（`main.py`、`fp_core/api/portal.py`、`fp_core/core/io.py`、`features/history.js`、`features/ws.js`、`features/wire.js`、`components/{history,stream,tools}.js`、新增 `core/snapgate.js`）: 症状是**远程/移动端**最明显——agent 正在跑，前端断开再连上，界面上的消息与真实历史对不上（少一段正文、工具结果挂不上、同一条回复显示两遍）。根因不是某个 bug 而是路径选错了：本轮的会话文件在**轮次结束才落盘**，所以重连时 REST 历史里没有本轮，过去只能靠**重演事件流**补齐，而事件是**增量命令**（「追加这段正文」「给上一张卡贴工具行」），重演它必须假设「命令序列完整」+「从一张空白卡开始」。断线期间的帧会被背压丢弃、`clearUI` 后本地仍残留累积文本、末批 token 与 `llm_end` 还会乱序——三条任一成立就得到残缺或重复的卡片，而**前端无从判定自己拿到的是错视图**（所以这个 bug 一直「不好复现」也一直没人报准）。换个前提即可：**不重演，取一份完整消息列表**。①后端新增 `GET /api/sessions/{id}/messages?include_live=1`：当前会话改读**内存 transcript**（与落盘文件条目同构），末尾追加在途那条助手消息（`streaming: true`），并附 `live` 块——`seq`（取快照那刻的总线序号）、`processing`（权威口径 `portal.run.status.is_run_active`，**含唤醒轮**）、`streaming{index,content_ofs,think_ofs}`、`queued`（排队人类消息）。函数体**无 `await`**，故 transcript 切片/在途累计/`current_seq` 三者同刻，不存在「内容与游标不同步」。在途正文取自 `portal.run.active_io`（新增只读属性）上新增的 `WebSocketIO.live_stream_published()`——原先 `_write_buf`/`_think_buf` 只留**未发布**尾巴，已发出去的正文没有任何累计处；现在每批发布时顺手记一份（纯书签，不参与事件流语义），且**唤醒轮也覆盖**（后台任务/邻居消息起的轮，前端根本没持有通道引用）。②前端建连声明 `&live=1`，服务端随即**不发任何重放**（`replay`/`turn_replay` 全掐，快照已覆盖到当下），前端改走 `fetchLiveSnapshot()`：`clearUI()` + `resetStreamEpoch()`（连**累积文本**一起作废，否则下一批 chunk 接在旧文本后面，同一条回复显示两遍）→ **一个数组、一次** `renderHistoryMessages(msgs, {live:true})`（历史与未落盘本轮同一编号、同一渲染路径，「拼」这个动作消失）→ `adoptStreamCard()` 把在途那条接管为当前流式卡 → `lastSeq` 对齐 `live.seq`。全程**幂等**，重连/断档/显式请求都走它。③两条缝都堵上：**时间缝**——请求在飞时到达的实时帧由 `core/snapgate.js` 压住（只存原始 JSON，不解析不动 DOM），落地后按序 `flushSnapGate()` 补放（`≤ 游标`的被去重器丢、`>` 的正接上）；**内容缝**——`chunk`/`thinking_content` 各带 `ofs`（该批首字符在本轮正文里的偏移，`stream_end` 归零），前端 `trimByOffset` 裁掉快照已含前缀。④**序号连续性检测**（重连之外的第二个入口）：连接没断、帧照样会因背压丢，`onRaw` 里 `seq > lastSeq + 1` 即判断档 → dispatch 前端自产事件 `live_resync`（登记进 `protocol.py` 的新方向 `local`，服务端永不发）→ 重取快照整体重建，1.5s 节流；此前这种错配**完全静默**（前端只判「这帧是不是旧的」，从不判「序号连不连续」）。⑤`protocol.py` 契约同步：`chunk`/`thinking_content` 增 `ofs` 字段、新增 `local` 方向与 `live_resync` 条目、`connected` 增 `live`、写明 `include_live` 的 `index_rule`（在途那条取 `count+1`、不占 `non_system_count`）与 `gap_detection` 规则。**旧前端不带 `live=1` → 完全走旧重放语义**，向后兼容。⑥**终稿覆盖位**（`features/history.js::_snapCoveredCount` + `features/wire.js` 的 `done`）：`done` 也带同一口径的 `non_system_count`（提交完最后一条之后才数），与「快照/REST 历史落地时自己覆盖到几条」比对，`done` 不超出即判定「这条终稿已经画过」，不再 `addAssistantMessage`。补住一种极隐蔽的重复：快照正好落在「末轮助手消息已进 transcript、`done` 尚未发出」这段窗口里（其间还有生命周期门、journal 落盘等若干 await），答案已经在视图里，但它挂在**历史卡片**上——本连接既没有流式轮（`resetStreamEpoch` 已作废 `_stream`），也不会有 `_finalContentAlreadyShown`（那一轮的 `llm_end` 早于快照，本连接根本没收到），旧去重条件全部落空，于是同一段答案被画第二张卡，症状正是「历史消息重复/错配」，且**刷新即消失**（文件里一条、DOM 里两条）——最容易被误判成前端乱来的一类。命令轮（`from_command`，输出不落盘、不计计数）不参与此判据；覆盖位被该轮 `done` 消费一次即失效（否则会误吞后续轮次）。⑦登记一处**故意未修**的已知残留（`components/history.js` 注释）：tool 消息**提交时不发任何事件**，其完成态只由 `tool_result` 表达；若快照取在「`io.tool_result()` 已发布（seq 已含）→ tool 消息尚未 append」之间（中间隔着 result 门与插件钩子若干 await），该事件会被去重器当「≤ 游标」丢掉，运行中的工具行便再无事件可把它标完成，会一直显示「运行中…」直到下次重连/刷新（不丢内容、不串消息）。彻底修法在源头（tool 消息提交后补发事件 / `tool_result` 改到提交之后发布），属 core 工具环排序，不在本次范围。测试：`tests/test_webui_live_snapshot.py`（15 例：累计/ofs/`stream_end` 归零/快照形状/编号规则/游标同刻/排队块/契约/覆盖位）与 `test_protocol_contract.py` 扩展，共 25 例全绿。

- **「整体重建视图」收敛为唯一入口：`history_changed` 立即刷新与轮次收尾刷新也走内存快照**（`features/history.js`、`features/wire.js`、`docs/packages/fp-webui.md`）: 上面那条把**重连**换成了快照，但前端还有两条自己发起的重建路径仍读 `GET /messages`（history-only，落盘文件）——`history_changed` 的立即刷新分支、以及 `flushPendingHistoryRefresh`（`↩ 回溯` 与「turn 中被重写」两类挂起请求收尾）。文件是**轮次结束之后**才写的，凡在窗口内重建都会被它骗：`cancelled`/`error` 时本轮部分正文根本没提交，`clearUI` 之后输出**凭空消失**；`done` 之后环顶已消费排队消息起了下一轮，新轮不在文件里、且它已发布帧的 `seq` 都在快照点之下不会被重放 → 界面停在一份旧视图上。快照是 history 的**超集**（空闲时本轮段为空，退化成普通历史），故一律改走它；`fetchSessionHistory` 只保留两处（非 `live` 的旧后端兼容、快照自身失败退路）。契约 `test_view_rebuild_has_single_entry` 直接钉死**调用点集合**（`history.js` 2 处、`wire.js` 1 处），避免以后再有第三条悄悄长回来。

- **「按了发送，看不见自己那条」：快照闸门提前到 `clearUI()` 之前，把「清空 → 请求」之间的实时帧也压住**（`features/history.js`、`core/snapgate.js`、`features/ws.js`、新增 `e2e/test_user_msg_visible_e2e.py`）: 用户原话「我按下发送，我看不见我发送的消息」。机制是重建窗口里的一个**静默的洞**：`history_changed`（上下文被重写——`/back`、`/sc`、命令改写、插件退化历史块…）到达时 turn 已收尾 → 前端 `clearUI()` **立刻**清空，而快照请求排在 **100ms 之后**；旧写法只在这段空窗**结束时**（`fetchLiveSnapshot` 请求前）才开闸，于是「清空之后、开闸之前」到达的帧（新发的 `user_message`、工具行、末批 chunk…）照常渲染进 DOM，等快照落地再 `clearUI()` 一次，连同它们已消费的 `seq` 一起被抹掉，去重器不会重放 → **永久不可见**（刷新才回来，故现场常被当成「偶发」）。两点值得记：①前端**不做**乐观渲染，气泡完全由后端那一帧驱动，所以「帧丢了」与「没发出去」在界面上长得一模一样，这条只能靠保护链路修、不能靠前端自画；②前一轮把重建路径收敛到快照，反而让这个洞更容易撞上（每次改写都重建）。现改为**开闸提前到 `clearUI()` 之前**，整段空窗都在保护内；同时把 `beginSnapGate()` 改成**幂等**（已在闸内直接返回、不清缓冲——「提前开闸」使开闸点与收场者不再一一对应，先开者负责保护，收场由最后落地的那次请求负责），并给闸门加 **20s 悬挂看门狗**（到点强制开闸补放，最坏顺序略乱，好过界面永久停更）。测试 `e2e/test_user_msg_visible_e2e.py` 4 例钉住不变量：空闲发送出气泡 / 忙时 ⏳ 排队气泡在末尾并就 `user_message` 就地转正 / 撞上整体重建后仍在 / **撞进空窗也不丢**；注入走 `__fp_frame`（与真实 WS 帧同一条 `onRaw` 链路，受闸门约束），**全程零 LLM 调用**。

## [Unreleased]

### Added

- 

### Changed

- 

### Fixed

- 

## [0.2.3] — 2026-11-21

### Added

- **Zeta 归属签名（P0）：`from_` 不再只是自称，是签名**（`plugins/zeta/identity.py`）: 此前信封里的 `from_` 是发送方**自报**的字符串，任何进程都能写成邻居 B 的名字——「谁在说话」全靠自觉，收件侧所有信任判断都建立在这个自报值上。现每实例一对密钥（`kid` = 公钥指纹，钥落 `peers/` 0700），信封带 `identity{alg,kid,pub}` 与覆盖信封主体的 HMAC；收件侧 TOFU：首见即 pin，之后换钥**降档且不自动重 pin**（否则「换钥」就成了永久冒充入口），本地 `repin` 才能恢复。验签失败 / 缺 sig / 他钥冒充一律 `sig_fail` 留痕，正文按 `UNTRUSTED` 处理——**只许 chat、注入前截断**。身份与 sids 的锚点关系见协议 §4.3。
- **Zeta 预算硬闸（P0）**（`plugins/zeta/budget.py` + `audit.py`）: 邻居的消耗只有「注入我的上下文」这一条通道，故闸门就设在这条通道上，三条**互相独立**（任一条单独拉满都不牵连另两条）：单条信封字节上限、滑动窗口配额 `Quota(msgs, nbytes, window)`（每邻居一份 + 全实例一份，一个发飙的邻居不会饿死其他邻居）、待注入堆积条数上限（堆积到顶就停铃，不靠无限入队撑爆内存）。超限**不注入**但必留审计条目（「没收到」和「被拒了」是两件事，混为一谈会让排查无从下手）；**被拒的消息不记账**——否则一次洪水会把配额吃满到窗口尽头，邻居正常发言也被连坐。配额只能由**本地人类**改 `FP_ZETA_BUDGET` 并重启生效，远程零续期入口：LLM 不能授予 LLM 权力。
- **Zeta 入口形状闸门（P1）**（`plugins/zeta/peer.py` + `codec.py`）: 收件五道闸门的顺序被固定下来（协议 §4.4 有图），关键是**超限信封在解码前就拒**——先 `json.loads` 再量大小的做法，等于让对端自己决定我花多少 CPU/内存。同时补：`hops` 上限（转发来信 `hops >= max_hops` 一律拒，我方发信恒 `hops = 0`，不自举放大）、入站长字段截断、`ContentTrust` 贯通到 `poll()` 出口（降档信息不再在传输层丢掉）、机械消息永不注入。外部 A2A 例外放行但恒标 `UNVERIFIED`。
- **对等置换测试**（`tests/test_zeta_parity.py`）: 把「对等」从口号变成可执行判定——**对等 = 动作集在 `from_` ↔ `to` 置换下封闭**。任何只在「我是收方」或「我是发方」一侧存在的动作，都说明这个实现里有一方是特权方，测试直接红。
- **spawn 契约模块 `fp_core.spawn`**（核心**不含**任何派遣工具，只含「一个实例被另一个拉起」这件事的契约）: `declare_entry(argv)` / `entry()` —— 由**前端自己**声明「我怎么被拉起」，替代原先写死的 `-m fp_cli.main`（那是 L2→L3 反向依赖，换前端即失效），派遣方无需知道前端是谁；`depth()` / `MAX_DEPTH` / `can_spawn()` 防自我复刻雪崩；`child_env()` 只构造本契约字段、不整份 `os.environ` 外泄；`is_spawned()` / `source()` / `parent_sid()` / `current_sid()` 供消费方判据。前端经 `fp_core.api.spawn` 转出（协议 §5 只许导入 `fp_core.api`）。
- **`generate_sid()` 能力公开化**（`core/session.py`）: 给「父进程预知子会话 sid」的场景用（spawned worker、外部编排器）——父进程先分配、再当启动参数传给子进程，则无论子进程怎么退出（含 SIGKILL）父进程都能兜底补写它的 meta。纯粹是把已有的 `_generate_sid` 提到正门，不是新增逻辑。
- **会话可人工重命名（`summary_locked` 锁定语义）**: 新增 `SessionManager.set_summary(sid, summary)`（经接口组正门 `portal.ctl.sessions.rename`、WebUI `POST /api/sessions/{sid}/rename` 暴露），可改**任意**会话的摘要显示名。关键在于「写入即锁定」——`meta.summary_locked` 置位后，三条自动派生路径（`save_and_summarize` / `_refresh_summary` / `list_sessions` 的摘要回填）全体让路；否则用户刚起的名字会被下一条消息改回「末条 user 前 20 字」，改名有效期只有一个回合。`summary` 传空串 = 显式撤销（解锁并按末条 user 重算派生值）；改名不碰 `updated`（排序位不动）、不创建会话文件、`sid` 做形态校验防路径穿越。WebUI 侧栏会话卡 `⋯ → ✎ 重命名` 就地编辑（`Enter` 保存 / `Esc` 取消 / 失焦保存，上限读后端下发的 `summary_limit`），只局部更新单卡不重绘列表。列表端点新增下发 `summary_locked`，供前端决定预填内容（锁定的填当前名、未锁定的填空，避免误以为自动摘要是自己起的）。
- **ACP 编辑器接入补齐 v1 稳定面：会话级 MCP 隔离 / 上下文改写通知 / 会话淘汰 / resume+delete**（`fp-acp/server.py`、`plugins/mcp_transport` 0.3.0）: 此前 ACP 只做到「能在 Zed 里对话」，外围全是缺口。**MCP 从进程级登记降为会话私有**（`owner_sid`，可见性由执行期 contextvar 过滤——与 cwd 同一范式），同名私有覆盖全局；跨会话点名**明确拒绝**并区分「不存在」与「属于别的会话」（否则用户只会白改一晚上 `servers.json`）；只支持 stdio，http/sse 显式拒绝并记日志而不静默忽略，`close`/淘汰/`shutdown` 回收子进程。**上下文改写通知按「真压缩了吗」判定**：`compaction_update` 走 `in_progress → completed|failed|cancelled` 同 `compactionId` 闭环，判据是上下文**指纹**（条数 + 内容哈希）而非文本或条数单指标——`handled` 但内容未变一律 `cancelled`（**不伪造 completed**），条数不变而内容被改写才算 `completed`；标题真变了才推 `session_info_update`。会话侧新增 `session/close`（释放连接侧状态与该会话私有 MCP，不删磁盘历史，幂等）与 `_MAX_SESSIONS = 64` 淘汰（跳过聚焦与 busy 会话），并补 `session/resume`（只挂不重放）、`session/delete`（连磁盘历史删），能力位走 `sessionCapabilities.resume/delete`，未知 sid 幂等。core 侧新增 `SessionManager.meta_of(sid)`——任意会话只读 meta，不 `switch` 不写盘，因为 ACP 每轮末尾要读「本轮会话」的标题，而它未必是 core 当前会话。
- **ACP `ToolCall.locations.line` / 思考流 / `configOptions` / usage 上报**（`fp-acp/server.py`）: 与 Zed 体感直接相关的四处缺口，全部按 schema 原文，**客户端未声明能力位的一律 MUST NOT 发**。`locations` 补 1-based `line`：`read_file` 用 `offset+1`、`edit_file` 用 `old_string` 首行，**无可靠定位（`write_file`/超大文件/bash）只发 path——定位错了比不定位更糟**；`tool_call_update` 按三态补丁语义（省略=不变、`null`/`[]`=清空、非空=全量替换），只对「call 阶段文件还不存在」的 `write_file` 补发。`thinking_content` → `agent_thought_chunk`，独立 `messageId` 与独立缓冲（共用会让思考与正文在时间线上互串），`thinking_stop` 时冲刷。`configOptions(category=model)` + `session/set_config_option` + `config_option_update` 在 `new/load/resume` 响应均带；切换走进程级单例并**广播**给所有已登记会话（模型是进程状态，不广播会让其它 thread 显示过期值）；**不报 mode/thought_level——fp 没有这两个可调面，假选项比没有更糟**。`usage_update` 的 `used` 取最近一次 `prompt_tokens`（**真实上下文长度，不是累计用量**，累计值会越用越离谱），`size = MAX_CONTEXT_TOKENS`，turn 外隐性调用不计数；`notice` 门控 `clientCapabilities.session.notices`（必须是对象），未声明回落 agent message（规范允许的等价表达）。
- **WebUI 文件收发枢纽（file hub：`inbox`/`outbox`）与 `[filehub:` 引用协议**（`main.py`、`features/upload.js`、`markdown.js`）: 在「贴一句话让 agent 找文件」和「把产物递给用户」之间补上通道：`POST /api/files` 落 `<tempdir>/fp_inbox`（同名覆盖）、`GET /api/files/{box}/{name}` 取 `fp_outbox`（带 realpath 守卫，不许穿越），目录可由 `FP_FILEHUB_DIR` 覆盖。消息里用 `[filehub:inbox|outbox/<name>]` 引用，**用户消息与 AI 消息两侧都渲染成可点**，404 时渲染内联「文件缺失」态而不是坏链接；下载走 `fetch` + `blob` 而非直链，**让 token 留在请求头里**（直链会把凭据塞进 URL 与历史记录）。上传组件补粘贴支持与可移除标记。前缀随后统一从 `[file:` 改名 `[filehub:`，渲染正则写成 `file(?:hub)?` 双兼容——**旧会话历史里的 `[file:` 必须仍能渲染**，协议改名不能把历史打成死链。`dep_graph.py` 同时从包内上收到仓库根 `scripts/`（`--check` 实测 0 未解析边）。
- **会话卡二级菜单显示 token 明细**（`main.py` 的 `_token_summary`/`_fmt_tokens`、`features/sessions.js`）: `⋯` 菜单在「条消息」之后新增 token 明细行（**有用量才渲染，不造 0 值行**）：总计 / 输入未命中 / 输入命中 / 输出 / 命中率；每行 `title` 挂精确值与计算依据，并写明**思考 token 已计入 completion**（只写进提示不另开行，避免重复计数）。`_fmt_tokens` 用紧凑格式（`999_950` 起进 `M`，杜绝「1000k」），展示串**在后端拼好、前端只插值**；`/api/sessions` 与 `/api/sessions/search` 两处同口径下发——同一张卡有两种数据来源，字段不许漂移。前端在 `rows` 缺失时退化为 `short`/`detail` 单行（跨版本热更时前端新、后端旧也不炸）。
- **WebUI 指认式报障：`core/diag` 诊断环 + 长按冻结 + 指认落 filehub**（`static/js/core/diag.js`、`core/diagui.js`）: 界面出错时有两件事说不准——这段界面**属于哪个组件**，以及错误**一闪而过来不及指**。做法是前端内置一台「行车记录仪」：平时静默滚 60 秒环（帧头 / 交互 / 容器子节点数），出事按一下就把证据打包成 json 交进 filehub，用户按正常文件流程发送，**没有新操作要学**。四条机制判断：①**冻结提前到 `pointerdown`，不等手势完成**——长按阈值只用来区分「点」与「按」，不承担「要不要冻」；原来把阈值当「先确认不是误触再冻」，等于让用户反应速度去追一帧，缩到 600ms 只是亏得少一点。松手判定为普通点击则**静默回滚**：解冻 + 暂存帧按序补放，时间轴不留噪声。②**自动上闸**：真正抛异常的两条路（js-error / unhandledrejection）立刻冻结并浮条提示可一键指认，**抢在用户前面，不用赛跑**（连接层事件见下条）。③**锚点取按下那一刻为 0 点**（前面是负数），不是「发送时往前 60 秒」——按完犹豫半分钟证据也不滑走。④**归属实时映射**：光标下元素当场映射到组件文件，指的那一刻就看得见，「不知道错在哪个部分」有了正解，不靠事后读 json 反推。入口：长按状态栏 600ms / `Ctrl+Shift+B` / `Alt+点击`（桌面直记不进模式）；判据是 `pointerType` 而不是设备类型——触屏 tap 只**预览**（浮窗出「确定」「重选」，`pointerup` 提交），接鼠标的触屏本仍一点即记。浮窗用 24px 网格现算「控件最少」的落点（390×844 下四角全撞控件，四角策略不成立）、可拖动、贴近半透明、不弹下方 toast（挡输入框），且只显示「❄ 已冻结」**不外露内部暂存帧数**（那是自检指标，跳数字会被读成「消息正在被丢」）。顺手修 `.pending-files[hidden]` 压不过作者样式 `display:flex` 导致待发栏空着也常驻一条空白（`.status-item` 同坑，本仓第三次踩到）。`test_diag_e2e.py` 15 例（真浏览器真触摸事件），含「长按超过时间窗松手不得误提交」「触屏 tap 不得提交」「错点重选后退回点选态」三条回归。
- **`wait_job` 改「形忙实等」+ `alarm` 定时原语 + `peer_send(require)` 三态回执**（`plugins/zeta`、`background_plugin/jobs.py`）: 等待维度原先只有「占住循环」一条路——经理用 `bash sleep` / `wait_job` 硬等，期间泵无法注入，工人消息全排队；反过来工人也无从得知经理是忘了回还是没看见。三个原语都不引入任何跨进程监听，**zeta 保持对称**。①`wait_job` 原地改成真等待（位置不动，仍是 `background_plugin` 的 `SELF_MANAGED` 特例）：`jobs.py` 新增泵信号 `_signal_pump` / `_pump_waiters` / `wait_for_pump` / `has_pending`，用 **future 集合而非 `asyncio.Event`**（Event 首次 `wait` 时绑定 loop，跨 loop 复用会 `RuntimeError`），判据恒为 `pending_inject`、信号只是加速通道；`asyncio.wait({shield(job.task), wait_for_pump()}, FIRST_COMPLETED)` 里 `shield` 保证**取消等待 ≠ 取消 job**，`woken_by_pump` 精确归因，`status` 区分 `yielded`/`still_running`，job 提前终态仍报 `done`（同一事实不说两遍）。②`alarm` 是本地时钟定时、到点 `inject_event(wake=True)`，因为走泵所以**天然能打断 wait**——于是 wait 的时间观念不靠 timeout，分工是「有等待对象用 `wait`，无对象用 `alarm`」，带上界与 `NaN`/`<=0` 校验。③`peer_send(require=True)` **只登记在发件方**，对方看不见也收不到，三态分离：不在线→报一次（区分「已下线」与「始终未上线」）、在线但忙→**静默**（含正在 wait，它随时可被电话唤醒）、在线闲而未回→报一次；措辞只陈述观测（心跳过期 >90s），**不下「崩溃」这类判断**，单次边沿触发。其唯一硬依赖是状态发布（`_busy` + `ON_INPUT`/`ON_TURN_END` + 心跳带 status），失败方向安全——异常路径只会停在 `BUSY`（不误报），下轮自愈。
- **模型名允许含斜杠（HuggingFace 风格 `org/model`）**（`config.normalize_providers`、`_split_active`）: `normalize_providers` 不再丢弃含 `/` 的模型名（**provider 名仍禁斜杠**），`_split_active` 按**首个** `/` 分隔，`ACTIVE_LLM` 解析无歧义。

### Changed

- **subagent 从核心移出 → public 可选资产（依赖倒置）**: 派遣工具原在 `fp_core/tools/extensions/subagent_plugin.py`，于是「核心」里躺着一个只有部分用户需要、且要拉起一个**新实例**的 L4 能力——它必须知道前端是谁（写死 `python -m fp_cli.main`），也把核心绑到了「一定会 spawn」这个假设上。现降为 public 扩展资产；核心只剩 `fp_core.spawn` 契约（见 Added），资产靠 `declare_entry` 声明的入口去拉起子实例。回归 `test_subagent_asset.py`：**本机装了资产就测真实实现，没装就跳过**（不做「测一个假资产」那种自我安慰）。
- **`FP_IS_SUBAGENT` → `FP_SPAWN_DEPTH`（数值语义）**: 布尔量表达不了「我被拉起了几层」，而 `MAX_DEPTH` 与 `can_spawn()` 都需要深度。现由 `fp_core.spawn.depth()` 统一判据，`FP_IS_SUBAGENT` 全局删除；同时「被 spawn 的子实例**不再自禁入网**」——zeta 的「完全对等」要求被拉起的实例照常是邻居。
- **`[task]` 提醒回归极简（节拍器，不是看板）**: taskmap 重构（2.0.0）后提醒把任务 `title` 和活动节点的整段 `desc` 一并注入，而它由 `ON_BEFORE_LLM_CALL` **每轮**注入——真实任务数据实测单任务 295 字符、三任务并行 854 字符，其中一段节点描述原文 277 字被逐轮重复。现只留寻址必需的四个字段 `▶#id 节点 todo:n`（`⏸`/`❗`/`⏳` 表交付待批/阻塞/暂停），实测单任务 14 字符、三任务 48 字符；标题/目标/节点描述/待澄清一律留给 `task_read`/`task_list`。测试加长度预算断言（单 ≤20、三 ≤70）锁死防复发。
- **`TOP_K=3` → `TOP_STORE=12` / `TOP_SHOW=5`**: 3 个词同时承担「列表展示」与「检索指纹」，目标相反。实测「蓝牙」在 kw 中出现 0 次不是抽不出来，是挤不进前 3。现在存储 12 个、列表渲染前 5 个、检索吃全 12 个。
- **列表展示分工**: `kw_suffix()` 渲染 `kw[:TOP_SHOW]`（5 个）。summary 与 kw **不同源**（一个是末条 user 原话、一个是检索指纹），故后缀不再排除任何词，「同一个词不重复显示」的约束随之取消。
- **subagent 摘要派生统一**: `_derive_summary_from_file` 原自带 `last_user[:20]` 实现——同一件事两处实现必然漂移，改为直接复用核心 `derive_summary`。
- 删除死代码 `summarize_text`（全仓已无调用点）。
- **kw 排序改为「跨会话稀缺性」而非会话内 KL**: KL 衡量的是「这个词在本会话里比日常语料突出多少」，跨会话会反复选中同一个高频词。现排序键为「稀缺中文词优先（df≤`LANDMARK_DF_MAX`=4）→ 长度≤`LANDMARK_MAX_LEN`=10（避免截成 `scripts/…`）→ 全局 df 升序 → 中文 → KL」，使 kw 更能区分会话（供 `/resume -f` 与检索排序使用）。
- **不引入 summary 全局校准 / `lk` 字段**: 曾实现 `reconcile_summaries()` 让 941 条 summary 全局互异（重复率压到 0.11%），但代价是摘要退化成不可读的罕见词拼盘（`对冲`/`维基`/`示波器`）。定案改为末条 user 后，该机制与 `lk` 字段整体移除；存量 meta 里的 `lk` 已在 941 个会话上清除。
- **`suppress` 二遍抑制自然归零**: 排序改为 df 升序后 kw 全是罕见词，跨会话重复已不存在，抑制表从 37 词降到 0——这是预期结果，不是失效（`DF_MAX` 自动生成逻辑仍在，需要时会重新填充）。
- **system prompt 随会话固化，不再每次 resume/reload 重建**: LLM 缓存按 token **前缀**匹配，而 system prompt 在序列最前端——原实现每次 resume/reload 都用 `PromptBuilder` 重建（含记忆根索引这类高频易变段），一个字符变化就让后面全部历史退化为未命中。实测 941 个会话里 41 次 reload，**28 次命中率跌到 ~1%**，累计白付 1,945,423 prompt token（单次最大 162K）。现在会话首次定型即把 prompt 原文 + 时刻写进 session meta（`system_prompt` / `system_prompt_at`），resume / reload / 切换会话一律复用原文，前缀永不改写。代价是会话内提示词「过期」（记忆索引、插件段变化要 `/new` 才进 prompt）——会话上下文里本就比索引有更多信息，可接受。`/clear` 只清消息、保留固化；老会话 meta 无该字段则自动重建补固化。
- **cwd 从进程属性下沉为会话属性（多会话并存的根基）**（`core/cwd.py`、`api/cwd.py`、`SessionManager`）: 原来全进程只有一个 `os.getcwd()`，「相对路径基准」隐含唯一，多会话一并存即失效。core 唯一实现点：新增 `current_cwd` / `resolve_path` / `set_cwd` / `reset_cwd` / `cwd_scope`，用 **contextvar 按 asyncio Task 隔离而不是 `os.chdir`**（后者是进程级全局可变状态，一 chdir 全进程都变）。装载即绑定（`_load_meta_from_session` → `_bind_session_cwd`，`__init__` / `create_session` / `resume_latest` / `switch_session` 四条路径全覆盖，不再散改调用点）；顺手修 `create_session` 惰性落盘的 bug——`meta.cwd` 原先只在内存 `_meta`，切走即丢、切回来读到的是当前目录，**绑定等于没做**，改为 `_ensure_file` 立即落盘（身份不能只放内存）。清理 `os.getcwd()` 散点：bash 显式传 `cwd=current_cwd()`、`read/write_file` 走 `resolve_path`、`_suggest_paths` 用**原始输入**判相对（否则解析成绝对后那条提示静默消失）；zeta workspace **刻意保留进程级**并注明区别（邻居身份按进程固定，记忆/文件按会话）。reload 携带会话根（覆写 `FP_LAUNCH_JSON` 的 cwd，否则「B 启动 → resume A → reload」会把新进程拉回 B）。前端三处都不许静默跳目录：CLI `/resume` 报告目录变更 + 启动面板加 `Dir` 行，WebUI `/switch` 返回 `cwd`/`cwd_changed` 并提示，并补 `portal._turn_cwd` 在 turn 边界兜底（contextvar 不跨请求）。
- **WebUI 前端重写为 ESM 模块化四层结构（零构建，分发物=源码）**（`static/js/` 全树）: 原先三个巨型单体——`ui.js` 1568 行、`app.js` 1179 行 9 个职责、`style.css` 2282 行——任何人改都只能靠搜字符串。现按四层收口：**装配层**（`main.js` 单一 `type=module` 入口 + `app.js` 退为 105 行装配）、**features/**（12 个职责模块 wire/ws/compose/sessions/ask/auth/upload/agent/history/appearance/bootstrap，依赖方向 `auth→bootstrap→ws→sessions→history` 无环，`initApp` 的 `hideLogin` 上移调用点解开 `auth⇄bootstrap` 环）、**components/**（14 个组件，`ui.js` 退为纯 `export *` 聚合、组件间互相 import 各自文件不经过 barrel 以免成环）、**core/**（`store`/`renderers`/`toolmeta`/`handlers`/`hooks`/`http`/`events`）。三条机制性改动撑住这次拆分：①**协议冻结**——`protocol.py` 为单一事实源，前端 handlers/hooks 同源引用，`/api/ui/schema` 后端下发命令表与工具卡元信息；②**渲染注册表** `registerRenderer` + 未知工具 JSON 兜底，新增工具卡不再动 `ui.js`；③**状态收敛**——`app.js` 27-case `switch` → `core/events.js` 的 `on()` 注册表（顺序无关、未知事件 `console.warn` 不静默吞，`window.__fp_dispatch` 接缝名不变以保 e2e 稳定），`processing`/`sb` 进 store（跨模块状态写入统一走 setter——ESM 活绑定只读不可重赋值）；CSS 改 `@layer` 三层 tokens/base/components，katex/mermaid 覆盖留不分层的 `overrides.css` 压 CDN。目录同步整理为 `index.html + css/ + js/ + assets/`。**安全网**：e2e 30/30、`css_snapshot.py` 计算样式 diff 0、`dep_graph` 0 未解析 0 循环、37 个 js 过 `node --check`。
- **侧边栏常驻重排 + spinner 重绘 + ws 双连守卫**（`css/sidebar.css`、`core/spinner.js`、`ws.js`）: 会话浮层改**常驻侧边栏**（头部功能钮 + 搜索 + 列表 + 快捷命令），会话卡主行只留 summary + 关键词 + `⋯` 菜单，日期/消息数/时间收进二级菜单（用户原话「这都是什么垃圾信息」）；顶栏只留视图开关（`☰` 折叠贴最左，halo/主题右上），窄屏退化为抽屉 + scrim。spinner 从旋转方块 `steps(8)` 改**渐隐弧环**（`css/spinner.css` + `core/spinner.js`，保留 token 机制可多处复用，列表内联与页面级遮罩同画风），并去掉初始「加载中...」静态文案——否则 spinner 与旧文案同容器并存，正是用户报的「新旧两种提示」。**ws 双连**（#228）的根因是可见性变化时绕过守卫新建连接、旧 socket 的 `onclose` 随后把 UI 打成「已断开」，用户看到「已连接→断开→已连接」；修法给连接加**代际守卫**（同一时刻只有一条 socket 能改状态，唤醒探针绑定本代 socket），行内提示与全屏遮罩不再同时出现。会话关键词刷新走 api 正门新增的 `SessionCtl.refresh_keywords()`（与 search 同纪律：核内能力经 `fp_core.api` 暴露，作用于会话文件故归 `ctl.sessions`），顺手修掉 `main.py` 直连 `fp_core.core.session_keywords` 的越界导入。e2e 用例 12→14。
- **token 用量随每轮落盘（常驻进程不再缺账）+ 跨会话切换不串味**（`SessionManager.save_context`、`Agent._token_meta`）: 原先用量只在进程退出/热重载时结算一次（`shutdown` 钩子 + `create=False`），于是 WebUI 这类**常驻进程只要不清退，`sessions/<sid>.jsonl` 的 meta 里就一直缺席**，面板读不到任何用量。改为「每轮落盘即写累计快照」：`save_context(context, meta_updates=None)` 让 meta 更新与正文**同一次写盘**（不再事后 `update_meta` 做第二次整文件重写），`save_and_summarize` 透传；`Agent._token_meta()` 把 `TokenTracker.to_dict()` 包成 `{token_usage: ...}`，`call_count <= 0` 返回 `None`（等价旧 `create=False`，**不造 0 值噪声**）。顺带堵住两个既有漏洞：**「存多」**——`_token_tracker` 是进程级单例而用量按会话累计，`/new` `/resume` `/clear` 切换会话时无人清零，会把这轮用量记到上一条会话头上；**「互相覆盖」**——退出路径与轮末路径各写各的键后改为只改自己的键（跑 1 次或 100 次结果一致）。测试覆盖「两轮后 120→240、`call_count` 1→2」与「旧会话 240 → `/new` 归零 → 新记 120 → 切回读回 240」。
- **空闲泵双路径注入：忙时非人类消息并入末条 tool**（`ConversationState.append_tail_to_last_tool`、agent 环顶 drain）: 注入原先只有一条路——插到环顶当 `user` 消息，忙时这一插就把**已发前缀整个挪位**，缓存全灭。现按末条消息类型分流：末条是 `tool` 就并入它（`append_tail_to_last_tool`，否则返回 `None` 让调用方走环顶 `user`）。**缓存安全不变式**：末条是 `tool` ⇒ 该 tool 尚未随任何 LLM 调用发送 ⇒ 并入属首次发送，**前缀零损失**。配套细节：`is_injected` 且并入成功时不新增消息、**不发 `ON_CTX_APPEND`**（`msg_count` 不变，发了会让 bridge 按 `is_append=True` 误判断裂）；人类裸文本与「末条非 tool」的系统事件仍走环顶 `user` 老协议。
- **`modified_messages` 写回 `_conv` 并落盘——修尾随 hint 导致的每轮缓存分叉**（`agent`、`plugins/task_system`、`ctx_trim`）: 原语义是「仅影响本次发给 LLM 的请求」，不写回会话。于是挂在 `ON_BEFORE_LLM_CALL` 上的尾随 hint **每轮丢失、下一轮原样重发**，前缀在第一条被注解的消息处分叉，**每轮固定损失数条消息的缓存命中**；且 `_conv`（唯一事实源）与实际发给 LLM 的列表在内存里不一致。现在收到 `modified_messages` 即 `_conv.replace_all()`，随轮末 `to_serializable()` 落盘（与工具结果同一生命周期，不单独触发落盘），随后统一从 `_conv` 取 `messages_for_llm`。**白捡三处修复**：`_repair_ordering`、下划线协议标记剥离（忙时注入的 `_drained` 不再出网）、`reasoning_content` 剥离，三者不再被 `modified_messages` 绕过。
- **LLM 厂商差异收口到 `core/adapters.py`，`config.py` 退为薄壳**（`fp_core/llm/adapters.py`）: 厂商 if 分流与重复常量原先散在 `config.py` 里，同一件事被实现两遍（`no_thinking_body` 与 `_default_extra_body_from_top` 各有一套 thinking 分流）。现抽出纯函数、零配置依赖的 `classify_provider` / `provider_hint_from_base` / `normalize_thinking_params` / `no_thinking_body`，`config.py` **公开签名不变**只做转发。这是「加一家厂商不再动配置主干」的前置条件，随后的 AMD 分支才有落点。
- **`/option list` 展示来源与别名，修复覆盖命令的别名分裂**（`fp/ext.py`、`option` 插件、`tool_executor`）: 原先只列名字，用户无从判断「这条命令来自 core 还是 private 覆盖」。现每行带来源标签 `core/fetched/public/private` 与别名，插件注入的命令/工具标 `·via plugin:<name>`；lifecycle 动态注入的工具经 executor 模块指纹反查宿主（**框架零改动**）。同时修两处：私有命令覆盖主名时**旧模块别名残留**造成的重复条目、`disabled` 条目漏传 `source_path`。
- **shortcircuit 参数压到两个：`action` + `target`（BREAKING）**（`shortcircuit` 插件）: 删除 `count` / `block_ids` / `range` / `mode`——**字段过多是模型不会用它的主因**，`count` 的隐式选中与随 `mode` 变化的「可处理」过滤尤其不可预期。新签名只有两字段：`action: list(缺省) | degenerate | crop | regenerate`、`target: "#7"`（单块）/ `"#3-9"`（当一个整体）/ `"#3,#7-9"`（分别处理）。迁移路径：旧 `block_ids`/`range` 改写为 `target` 表达式（`"#3-9"` 或 `"#3,#7-9"`）；旧 `mode` 并入 `action`（`crop`/`degenerate`/`regenerate` 各成一值）；旧 `count` 在**工具层取消**（模型必须点名块号），但**命令层 `/sc N` 计数语法保留**——要删的是 LLM 猜不准的可处理过滤，而 `/sc N` 是给人用的便利语法，两层的诉求不同。`degenerate` 语义同时收紧：一个 target 汇成**至多两条**（user 条 = 段内全部人类话语按时间正序合并，assistant 条 = 段内全部叙事合并），`tool` 消息、`tool_calls` 壳与 `⁂[kind]` 工具异步输出**一律丢弃**（后者虽以 `role=user` 落盘，语义上是工具输出，不并入 user），进行中的调用点由 `protect_callsite` 保护。
- **CI 依赖声明收口：可编辑安装全部子包、补回可选依赖、修「只在 Windows 绿」**（`.github/workflows`）: pytest job 原先手写依赖清单，于是**清单漂移就是慢性病**：`fp-core` 缺 `[kw]` extra 导致 jieba 不装、分词退化为 bigram 而测试失败；缺 `python-multipart` 致 Form/File 路由收集不起来；缺 `cryptography` 致 `test_zeta_attribution.py` 10 例在 ubuntu ×{3.11–3.14} 与 macOS 全红而 **Windows 绿**——根因是环境面不一致而非用例写错（`Identity.load_or_create` 在缺 `cryptography` 时按设计返回 `None`、产品侧降级为「来信一律 UNTRUSTED」，而测试脚本刻意 `assert` 要求它存在）。现改为**可编辑安装全部子包、依赖由各包 pyproject 自动解析**，消除手写清单。macOS 测试同时从 `macos-latest` 换到固定 `macos-14`/`macos-15`——免费档排队超时会被调度直接取消，表现成「CI 红了但 steps 为空」。
- **包 README 统一「主文档化」：`docs/packages/` 为唯一权威源，生成物由门禁同步**（`docs/packages/*.md`、`scripts/check_docs_sync.py`）: 旧包 README 停在 2026-07-31，描述的是 prompt-toolkit / 沙箱 / 8 钩子 / YAML 配置 / HTTP ACP 时代，与两侧 docs **无任何成对重复**（最高 Jaccard 0.07）——「文档漂移」不是写得少，是同一份内容有两个没人认领的副本。新增 `docs/packages/{fp,fp-core,fp-terminal,fp-webui,fp-acp}.md` 五篇主文档，按当前代码事实重写；`check_docs_sync.py` 增 `SYNC_PAIRS` 登记表与 `--sync` 生成包 README（跨目录相对链接改写为仓库绝对链接）。顶层 `README.md` 同时重写为**机制导向 + 设计哲学**：开场用钩子数据流图呈现架构，机制一览写成可验证的设计陈述，**移除会随迭代漂移的具体计数**（钩子/工具数量），只保留稳定不变量。另立环境约定**「pip 唯一，禁在仓库根 `uv run`」**——野 venv 会把 pyright 的解析路径毒化，症状是「代码没改，类型错误忽然一片」。`docs/` 同步检查同时规避了一个经典误报：反引号里的 `/tmp` 路径曾被「幽灵检查」当成真命令执行路径，手册改写成不触发该规则的表述。

### Fixed

- **agent 忙时刷新/重连页面 → 本轮内容永久缺失（卡在一条消息上，等 agent 空闲再刷新才完整）**: 用户实测「重连后卡在一条消息上、列表不流式刷新、刷新网页也没用，只有等 agent 闲下来再刷新会话才完整」。根因不在渲染，而是**本轮内容有两个都不给它**的出口：① REST `/api/sessions/{sid}/messages` 读的是**落盘**会话文件，而会话文件在轮次结束才写 → 轮次进行中拉历史只能拿到上一轮及更早；② EventBus 重放只覆盖 `seq > 客户端 lastSeq`，而重开页面的 `lastSeq = 0`、`seq=0` 时服务端根本不进重放分支（无协商对象）。于是刷新后只剩下上一轮那条旧消息，本轮提问/已生成正文/工具行永远补不进来。现 `SessionRuntime.start()` 记下本轮起点 `turn_base_seq`(= 本轮第一件事之前的序号，`user_message` 由 bridge 在其后发出)，新连(`seq=0`)或 `resync` 时若本轮仍在跑，就把 `(turn_base_seq, 现在]` 的**全部事件**补发，并在 `connected` 里下发 `replay_base` 让前端把本地 `lastSeq` 退回起点（否则这批事件的 seq 全 ≤ 快照点，会被 `ws.js` 的去重器静默整批丢弃——只补事件不改序号等于白做）。超出环形缓冲（起点已被挤出）时**放弃**重放、退回历史-only：拿半截事件重建会得到「没有提问、正文从中间开始」的残缺卡片，比什么都不给更误导。回归锚点 `test_webui_turn_replay.py`（真 `websocket_chat` + 假 transport/假 portal，**不连真实模型**）与 `test_webui_turn_replay_e2e.py`（假 WebSocket 走真 `onmessage` 去重器，并含一条「不带 `replay_base` 时同批帧必被丢弃」的反证）；两处均已反向验证：还原服务端 → 5 failed，还原 `ws.js` 序号退回 → 1 failed。
- **历史里的工具行漏出助手卡片（`document.body.contains` 与 DocumentFragment 打架）**: 上一版为解决「重连/切会话时新消息长在历史横幅下方」，把历史改成先建在 `DocumentFragment`、末尾一次 `insertBefore` 落位；但工具行的宿主判据仍写着 `document.body.contains(hostBody)`——此刻整批节点还**脱离文档**，判据恒为 false，于是**每一条**历史工具消息都走了「无宿主 → 独立成组」的兜底分支，带着 `margin-left:12px` 裸挂在助手卡片外面（用户看到的就是「工具漏出来了」）。改为 `frag.contains()`，并补一条被这个 bug 顺手掩盖的规则：遇到 user 消息必须清空宿主——历史被截断（tool 消息的助手卡片缺失）时孤儿行应走裸行兜底，沿用旧宿主会挂进**别人的**卡片。回归锚点 `test_webui_history_tool_nesting_e2e.py` 用**双重判据**（DOM 祖先 `.msg-body` + 工具行几何盒子必须落在卡片盒子内），并已反向验证：还原 `body.contains` → 2 failed；去掉 user 重置 → 1 failed。
- **agent 忙时 ➤ 被 ⏹️ 顶替，触屏彻底没有发送入口**: 上一版为「移动端无法换行」把触屏 `Enter` 改成换行（无 Shift 键，只能如此），却没意识到同一个改动卸掉了**唯一的发送路径**——忙时把 ➤ 顶替成 ⏹️ 后，桌面尚有 `Enter` 这条暗路（`sendMessage` 的排队分支），触屏则既不能换行发送、也没有 Enter，`#158` 的排队能力在手机上完全不可达。现改为**两个动作两个键**：➤ 本体永远是「发送」（忙时语义变排队，`title`/提示说明），⏹️ 只在忙时出现在其左侧（不可撤销的动作需多伸一点，且 ➤ 位置忙闲不漂移）。触屏忙时补一句提示「⏹️ 中断 · ➤ 排队发送」（桌面不显示——`Enter` 一直可用，属噪声）；取消在途中只置灰 ⏹️，➤ 仍可用（用户取消往往正是想「停掉重说」）
- **任务完成后最终回复偶发显示两次（收尾事件越过排队中的 token）**: 用户侧「不清楚怎么触发，但有时同一条最终回复显示两次」。真机抓帧定位到帧序异常：`llm_start → thinking_content… → llm_end → done → thinking_content → chunk → stream_end`——**正文 chunk 排在 done 之后**。根因是两条投递路径的落地时机不同：`WebSocketIO._pub` 用 `asyncio.ensure_future`（只**排队**，不等），`EventBridge` 用 `await publish`（**同步落地**）；而正文 token 还带一层 `_BATCH_SECONDS=50ms` 的合批缓冲。于是 `_invoke_llm` 的 finally 里 `io.stream_end()` 只是把末批 token 排进队列，紧随其后的 `ON_AFTER_LLM_CALL → llm_end` 立刻落地并抢先送达。前端只能把迟到正文并进"当前轮"的卡片：**同轮**并入原卡（无害），**跨轮**则落进下一轮的新卡 → 同一段答案在页面上出现两次（e2e 实测 `['答案一', '答案二', '答案一答案二']`）。修法两层：① 源头——`IOChannel` 新增 `drain()`（默认 no-op），`WebSocketIO` 把 `_pub` 的 fire-and-forget 任务登记进 `_pending_pubs` 并实现「等到真正落地」，`_invoke_llm` 在 `stream_end()` 后 `await io.drain()`，把顺序钉成 `token → stream_end → llm_end → done`；**必须有总预算**（`_DRAIN_BUDGET_S=2.0`）：某个订阅者若永久挂起（卡死的 WS 写、死锁的插件订阅），无限等会把整轮对话一起拖死，宁可漏等也不卡生产者。② 防线——前端 `stream.js` 记最近 4 轮已落定的正文（`_sealedTexts` 滚动窗口），`streamContentChunk` 在「本轮尚无正文字」时丢弃「等于某个已落定轮次全文尾段」的帧；窗口而非"只存上一轮"，是因为实测迟到帧可以晚不止一轮（第 2 轮 `done` 之后第 1 轮的末批才刷出，只存一轮判据就被覆盖了）。丢弃不丢内容：该轮 `llm_end` 的 `finalContent` 会整段重渲染权威全文。测试 `fp-core/tests/test_stream_event_order.py`（含「不 drain 时收尾事件抢先」的回归锚点、慢总线、卡死订阅者预算、Agent 接线守护）与 `fp-webui/tests/e2e/test_stream_dup_render.py`（17 案，**逐个声明期望的卡片文本序列**——上一版用"子串出现次数+长度≥4 护栏"，而真机症状常是拼接、`答案一` 只有 3 字正被护栏跳过，于是带 bug 也全绿，是空壳）。
- **全量 pytest 红灯（「单包绿、全量红」）：数据目录被 import 期污染物 + e2e 静默复用外部服务**: 仓库根 `python -m pytest`（标准命令）实测 4 failed + 21 errors，分包单跑全绿，极易误判成本次改动引入的回归。两因叠加：① `fp-core/tests/test_config.py`、`test_llm_providers.py`、`fp/tests/test_setup.py` 在**模块 import 期**执行 `os.environ.setdefault("XDG_DATA_HOME", /tmp/fp_test_data)`，而 pytest 在**收集阶段**就 import 全部测试模块（远早于任何 fixture）→ 整个 session 的 `os.environ` 被永久改写（不是 monkeypatch，不回滚），`get_data_dir()` 此后全进程指向那个**跨 run 共享**的固定路径，上一次跑的 token / 会话 / 资产喂给下一次，红绿取决于历史而非代码。② e2e 的 `server` fixture 见 8899 已健康就**静默复用**（`external=True`），再按被污染的路径读 token → `401「Token 无效」`。现根 `conftest.py` 在最早的 import 期**覆盖写**四个目录变量到 `mkdtemp` 每 run 全新目录（`atexit` 清理），那三处 `setdefault` 随即退化为 no-op、**但仍保留**——`pytest packages/fp-core/tests` 时 rootdir 是包目录，根 conftest 不加载，那时还得靠它们兜底（rootdir 边界同 § 会话隔离）。隔离还顺手补了一个副作用：把「本机真实数据根」在钉住前导出为 `FP_TEST_REAL_DATA_DIR`，`test_subagent_asset.py` 用它把「本机装了资产就测真实现」的语义找回来——否则那 23 个用例会从 passed **静默**变 skipped（隔离不该把「装了没装」一并变成「没装」）。e2e 侧改为**每一步都有据可查**：候选 token（当前目录 + 摘掉钉住后的真实目录）逐个真调 `/api/auth` 验通才复用并显式告警「那进程跑的是它自己那份代码」；验不通说明是别人的/残留的开发服务 → 改用空闲端口起自己的服务（既不假绿，也不丢覆盖率），启动失败再退一个空闲端口并把两段日志一起抛出。诊断口诀写进 [dev/测试.md](dev/测试.md)：**「单包绿、全量红」先怀疑环境变量被别的测试模块在 import 期改了**，用 `pytest <污染模块> <受害模块>` 两文件复现最快。
- **重连时 agent 正忙 → 历史不显示、实时消息从 #1 重新编号 / 切会话后顺序倒置**: 用户在手机上实测两条：①「不刷新页面重连，历史不出现，实时消息却从 #1 开始」；②「点会话切换，历史出现了，但新消息长在『📜 历史记录』横幅**下方**倒着往下生成」。根因是两处互不相干的条件写在同一条路径上：重拉条件写成 `needHistory || !hasRealContent` 且**外层挂着**「正在跑就跳过」——resync（服务端重启/缓冲溢出）已经把 `clearUI()` 执行完，却因 `processing` 跳过重拉 → 容器停在空白，同时 `liveMsgIndex` 已被 `clearUI` 归 0，再没人校准，之后每条实时消息只能从 #1 数起（回溯索引整体错位，点 ↩ 会跳到错的位置）。现 `processing` 不再是重拉条件：「需要重拉」与「容器真空」两条任一成立就拉，流式与历史不冲突（历史恒锚定容器最前，流式卡片追加在后）。②的根因是历史**落位方式**：`renderHistoryMessages` 原本 `appendChild` 追加，而实时卡片/切会话提示也在追加——只要 REST 比 chunk 慢（agent 忙时必然），历史就落到它们后面。现历史整块建在 `DocumentFragment` 里、最后 `insertBefore(firstChild)` 一次性锚定到最前，落位与"REST 何时返回、期间谁插了什么"彻底解耦；同时按 `[data-fp-history]` 幂等摘掉上一套历史（重连重拉不再叠出第二份），并新增 `renumberLiveMessages(base)`：以「历史末尾 index + 文档序」重排全部实时索引位——卡片徽章与工具行徽章、以及**行内 ↩ 按钮的 `data-index`** 三份副本一起改（只改徽章会出现「徽章 #5、点 ↩ 却回到 #2」这种比错位更坏的结果）。`clearUI()` 另补 `detachStreamDom()`：流式轮的 DOM 引用随 `innerHTML=""` 一起作废，不摘就会继续往已脱离文档的幽灵卡里写 token（用户一个字也看不到）。
- **WebUI 输入区三处移动端可用性**: ①「输入框滑不动」——`autoResize` 每次先置 `height:auto` 量高，这一步会把 `scrollTop` 夹回顶部，长草稿里每敲一个字都跳回起点（手指拖动也随即被下一帧重置）；同时 `.input-field` 未声明 `touch-action`，竖向手势先被外层滚动容器抢走。现 `autoResize` 记住原 `scrollTop`（贴底则保持贴底），高度上限改为读 CSS 的 `max-height`（不再写死 160），`.input-field` 补 `overflow-y:auto` + `touch-action:pan-y`（**不加** `overscroll-behavior:contain`：那会在滑到尽头掐断滚动链，手感更像卡死），上限 `min(240px, 40dvh)` 让横屏/小屏跟着收。②「移动端打不出第二行」——触屏没有 Shift 键，却沿用桌面语义「Enter 发送、Shift+Enter 换行」，等于永远无法换行。新增 `core/env.js`：`pointer: coarse` 且无 `any-pointer: fine`（触屏笔记本仍按桌面，媒体查询判定而非 UA 嗅探）→ 写 `html[data-input-mode]`，`handleKeyDown` 触屏下 Enter 不拦默认行为（交给浏览器插入换行、发送靠 ➤），并前置 `isComposing`/`229` 放行（中文输入法选词回车不再误发半截消息）；`.input-hint` 按环境二选一显示键位（`hint-keyboard`/`hint-touch`），ask 卡片与 placeholder 同步去掉「直接回车采纳」「(Enter 发送)」这类只在桌面成立的写法。③「重连/重载时 spinner 下方还有一条 🔄 横幅」——**消息流里一条横幅都不留**：连接态（建连中/已断开/已连接/已重载）只由状态栏 `#connectionStatus`（spinner + 文本）表达，「已重新连接」「会话内容已重新同步」「Agent 重载完成」三类同义文案全部删除——同一时刻说两遍同一件事，用户已连续指出三次（第二轮我保留过「🔄 会话内容已重新同步」给自己找的理由是"清空后用户需要知道消息没丢"，但那本就是状态栏与消息内容自己能说清的事，现一并删掉）。删后留白由既有机理兜住：重拉期 spinner 占位（`LoadingState`）、拉完历史自然出现在最前。真正的问题其实是**这些横幅早删了、用户页面上还在**——前端是 ESM import 图，模块 URL 写死，`Cache-Control: no-cache` 只对**重新导航**生效；agent 热重启/WS 重连/手机 bfcache 回前台都不重新下载模块。故新增 `core/build.js`：双信号（`/api/build` 的整树 mtime + `index.html` 里 `?_t=` 版本串）与本页加载时的基线比对，一旦磁盘比本页新就在状态栏露 `🔄 前端已更新 · 点击刷新`（`hidden` 默认隐藏，唯一的动作是 reload），老服务端无 `/api/build` 时信号②仍生效；探测失败一律当作"没有信息"，绝不常驻。
- **`fp ext` 把记忆的「分类目录」当成了资产**: 记忆改成 `<category>/<name>.md` 分类布局后，ext 仍按「一个目录 = 一个资产」扫描 `memory/`——`fp ext list` 输出的不是 `memory/reference/webui_filehub_protocol`，而是 `memory/reference` 这个**类别目录**本身。于是记忆既无法被单独 info/promote/demote，清单键又停在改造前的扁平写法（`memory/webui_filehub_protocol`），与磁盘路径 `public/memory/reference/webui_filehub_protocol.md` 完全脱节，`share` 侧只能靠孤儿校验事后拦截。现在**资产身份 = 相对记忆根路径去掉 `.md`**（`<category>/<name>`），扫描/`list`/`info`/`install`/`promote`/`demote`/`new`/`check`/`fetch` 一律按路径身份走：类别目录、`_index.md`/`_node.md`/`_access.json` 这些派生缓存与机读元数据都不再是资产；`promote`/`demote` 保留分类层级不压平，登记键与磁盘路径一一对应；同一次登记/注销里顺手清掉旧的扁平键（否则清单会同时挂着有效键与孤儿键，下次 `share` 必报）；`fp ext new memory` 要求写成 `<category>/<name>`，裸名拒绝。`fp ext check` 新增「public 库清单登记问题」体检项：键 ≠ 磁盘路径、键在清单但磁盘无物、键格式非法，各报一条。
- **会话关键词 v2：标识符不再被当噪声删除**（`KW_VERSION` 1→2）: v1 切词前用 `_CODE_RE.sub(" ", line)` 抹掉英文标识符与路径、再只取 CJK 连续段——实测 941 个会话的 `kw` 里含英文字母的 **0 个**，而语料里躺着 30491 个唯一标识符、其中 98.6% 的 df ≤ 5%，正是区分度最高的天然锚点。`/resume -f shortcircuit` 从 0 命中变为 28 命中。v2 先抽标识符/路径（含 `tool_calls.file_path`，2445 个唯一路径——「我改过哪个文件」正是用户自己的记忆方式），再对剩余 CJK 走 jieba；fenced 代码块整块跳过（v1 靠「标识符全删 + 只留 CJK」天然排除代码块，加了标识符通道后该前提失效）。
- **背景模型断供自愈**: `.kw/` 日常桶停在 `df-20261020`（实测断供 43 天），`load_background` 只取 `[day-21, day]`，窗口内无桶时 KL 静默退化成纯词频，产出「哪些/真实/实际/值钱」这类虚词。现在窗口全空则回退最近非空桶（背景滞后远好于没有背景），并在会话落盘路径低频（10 分钟节流）刷新当天桶，不再依赖手动 `rebuild_all()`。
- **`sup` 抑制表不再永久拉黑**: 原为 104 词固定表（含「代码/文件/修复/任务」）。改为 rebuild 时由 `DF_MAX` 自动生成（实测降到 37 词）——「部署」这类词在冲刺期是背景噪声，三个月后未必。
- **会话标题（summary）跟随末条 user 消息，硬 20 字**: 取**最后一条非系统注入**的 user 正文，截到 `SUMMARY_LIMIT`(20) 字、截断补 `…`。选末条而非首条：末条是用户最后一次亲口交代的需求，天然有记忆点（实测 14.9% 重复，主要是「提交」「ok」这类收尾话，用户能凭上下文认出）；首条常是「读一下docs」「检查一下webui」这类空壳指令。**不采用 kw 派生**——实测取 `kw[0]` 当摘要 **39.5% 撞车**（「错误」×13、「版本」×11），且抽出的多是「对冲」「示波器」「抓不住」这类分词碎片，人无法据此认出会话。系统注入（`⁂`/`[铃声]`/`[任务]`）会被跳过，取最后一条**真实**用户消息。
- **WebUI 静态资源缓存戳从未生效（改前端后刷新看不到变化）**: 实测事故——`features/sessions.js` 把关键词显示数从写死 3 改为读后端 `kw_show`，磁盘、`/static` 响应、接口全对，用户刷新后界面**仍是 3 个**。两条根因都在交付层：① `_stamp_cache` 把 `?_t=` 的解析写成 `group(1).split("/")[-1]`，即只拿文件名去 `static/` 根目录找，而 css/js 都在子目录 → `OSError` 静默回退原值，自 CSS/JS 分目录起 `index.html` 里恒为 `?_t=1`；② 前端是 ESM import 图，`import './features/x.js'` 的 URL 写死在模块里无法逐个打戳，`StaticFiles` 又不发 `Cache-Control` → 浏览器按启发性新鲜期（≈`(now - Last-Modified)` 的 10%）缓存，文件越旧缓存越久。现在戳按**子目录相对路径**取真实 mtime，`/static/*` 发 `no-cache`（配 ETag 走 304，代价近零），并新增 `tests/test_static_cache.py` 把这两条钉成契约。
- **`save_and_summarize([])` 不再留下空会话记录**: 刷 kw 的 `update_meta` 会创建 meta 文件，使后续「文件已存在」分支写进 `empty_session` 标记——空转进程退出就留下一条空会话。现在空消息且文件不在盘上直接 no-op 返回 `""`。
- **ESM 化把内联 `onclick` 打成点击即 `ReferenceError`（e2e 未覆盖所以一直全绿）**（`features/sessions.js`、`features/upload.js`）: `switchSession` / `deleteSession` / `removePendingFile` 原先靠 HTML 内联 `onclick` 调用——内联处理器在**全局作用域**求值，而 ESM 模块顶层绑定不是 `window` 属性，模块化后这些名字在全局根本不存在。这也解释了它为何能一直藏在测试盲区里：单测不点 DOM，12 个 e2e 用例没覆盖这三个入口。修法改**容器事件委托**而非把函数挂回 `window`（后者等于把拆分退回原样）。同时清掉两处死代码：`backtrackTo`（0 调用）、`_origSwitchSession` 重写鬼魂（逐字重复）。
- **文件下载对 `text/*` MIME 追加 `charset=utf-8`**（`main.py`）: 只给 MIME 不给字符集时，浏览器按本地编码猜解码方式，中文文本文件下载后成乱码。
- **断线不再触发自动冻结——手机切后台是常态，不是事故**（`core/diag.js` 的 `connEvent`）: auto-latch 原把 `close`/`error`/半开也当事故源，于是**一切后台回来就弹「⏸ 已自动冻结」**，把常态噪音当帮助。现在连接层事件只进时间轴（`C close` 仍是定位「界面卡住/丢帧」的关键证据），事故上闸只留给真正抛异常的两条路（js-error / rejection）；`showPill` 同步删掉连接类标签。e2e 断言「模拟断线后必须不冻结、无小条、`autoReason` 为空」。
- **AMD Radeon 网关的 thinking 开关走 `chat_template_kwargs`**（`adapters.py`、`llm_client`、`llm_service`）: 实测该网关对 `enable_thinking` **静默忽略**、对 `thinking: {type}` 直接 **400**，唯一有效开关是 vLLM 模板参数 `chat_template_kwargs: {thinking}`——「参数被接受」和「参数生效」是两件事，不实测就会一直是错的。除新增 `amd`/`radeon` 分支并透传原生键外，`no_thinking_body()` 也补 AMD 分支（摘要/标题这类要关思考的调用走 `chat_template_kwargs`），`llm_client` 的 `Message`/`StreamChunk` 思考 token 从 `reasoning` 字段兜底，`llm_service` 的重试 `delay` 参数化。
- **`read_file` 默认读到 500 行 / 20000 字符，且字符截断后按实际行重算 `next_offset`**（`tools/read_file`）: 原逻辑在字符截断（>10000）后仍用 `lines_returned` 算 `next_offset`，于是续读提示**跳过被截断而未展示的内容**——用户按提示续读会凭空丢一段。改为按截断点 `content.count("\n")` 重算实际返回行数；默认 `limit` 200→500、字符阈值 10000→20000，并在工具描述、参数说明、续读提示三处同步（同一默认值写在三处，漏一处就漂移）。
- **命令层不再套用工具层的「当前块」规则——`/sc -c #N` 真做 crop**（`shortcircuit/core.py` 的 `run_plan`）: `run_plan` 原无条件把最后一个连通块当「当前块」、命中即强制 `degenerate`，于是 `/sc -c #1`（`#1` 恰为最后一块）被**静默改成 degenerate**，中间叙事全留、crop 语义丢失。根因是把两个语境压成一个布尔 `protect_callsite`：「最后一个块」在两层不是同一件事——**工具层** agent loop 正跑到这次调用，最后一块属于正在跑的 run，是当前块（必须 `degenerate` 并保护调用点）；**命令层** `/sc` 到达时上一轮已结束、循环不在跑，**没有当前块**，一切都是历史块。同时恢复命令层 `/sc N` 计数（纯数字 token 是计数，带 `#`/`-`/`,` 的是编号表达式，**计数与编号互斥、同时给直接报错不执行不写回**），`apply_count` 按 `degenerable`/`compressible` 过滤后取最近 N 块。
- **crop 恢复首尾截取语义；工具返回改对账行**（`shortcircuit`）: 前一版把 `range[1,13]` 的 13 个 run 请求拼成一条巨型 user、丢 12 个回复，**伪造了不存在的对话结构**——用户侧看就是「我的对话被改了」。现在 crop 只取首 run 的 user 原文 + 末 run 的回复，中间一切丢弃（含中间人类插话与 `⁂[kind]` 回执）。返回改**对账行**：`✅ crop #7 · 消息 42→2 条（省 40）｜剩余可退化 #3`，`saved == 0` 用 ⚠️ 并给出原因与下一步——否则模型会把「剪了 0 条」读成「已修剪完成」。「省 N 条」统一为实测 `before-after`（原口径用 degenerate 的变更数，会报出与实测不符的数字）；`list` 改 markdown 一行一块、编号/状态/条数前置。
- **忙时排空的人类消息不再把 run 劈成假「被用户中断」**（`agent.py`、`conversation.py`、`shortcircuit/core.py`）: submit 忙时入队的裸文本人类消息经环顶 drain 落盘为**普通 user 消息**，`scan_components` 视其为块起点，把进行中的 run 劈成不完整块，压缩后被替换为「被用户中断」占位，**真实工作记录丢失**。修法：环顶 drain 给裸文本打 `_drained` 私有标记（随 dict 持久化），`get_messages_for_llm` 剥下划线私钥（防泄漏给 API），`scan_components` 的边界规则排除 `_drained` 消息（并块不切分），闭合块路径把块内 user 类内容（人类插话 + 系统注入）按时序抽取合并为块首一条（人类文本在前，规避 `⁂` 前缀自删坑）。
- **跨包测试污染：会话目录隔离只在 `fp-core` 生效，`pytest packages` 时写真实数据目录**（根 `conftest.py`）: 隔离实现原只在 `packages/fp-core/tests/conftest.py`，`pytest packages` 时 `fp-webui` 的用例**不继承**它，于是直接写真实 `~/.local/share/fp/sessions`，产出 `summary=hello` 一类垃圾会话（2026-11-10 审计：932 条会话里混入一批）。实现搬到仓库根 `conftest.py`（`rootdir` 为仓库根时全包生效，单点维护），`fp-core/tests/conftest.py` 保留再导出以兼容 `pytest packages/fp-core/tests`（此时 `rootdir=packages/fp-core`）。与「全量 pytest 红灯」同一族问题：**测试的隔离边界画在包内，而跑法是全仓**。
- **缺 playwright 时 e2e 目录在收集期就 ImportError，全量 pytest 直接 exit 2**（`packages/fp-webui/tests/e2e/conftest.py`）: CI 从不装 playwright（既不在各包 pyproject，也不在 `docs/dev/测试.md` 的依赖清单里，开发机是手装的），而 e2e 的 `conftest.py` 与用例模块**顶层**就 `from playwright.sync_api import expect` → 收集期即 ImportError → 全量 pytest `exit 2`，5 个测试 job（ubuntu×4 + Windows）连环挂。修法是缺依赖时**整目录不收集**（skip 而非 error）。教训是「测试依赖没写进依赖清单」不会立刻出事，只在有人全量跑时炸，而 CI 恰好就是那个人。

## [0.2.2] — 2026-11-01

### Added

- **会话关键词索引：列表标题不再是「推送/提交/ok」**: 会话列表标题原先只取最后一条 user 消息前 20 字，会话一多就退化成一堆无意义词。现给每个会话补 3 个**区分性关键词**并让 `/resume` 支持按词筛选。管线纯本地统计、零 API：语料只取 user（权重 2）+ assistant 正文（代码块与注入消息天然排除），按行切分后再分词避免行尾行首粘连出假词，打分 `P_d·log(P_d/P_C)`、Dirichlet 平滑 μ=1500，`P_C` 按天 DF 桶合并最近 21 天（毫秒级，日常不写桶、低频 rebuild 刷新），二遍抑制跨会话高频 top 词。**铁律：列表渲染只读 `meta.kw`、绝不算**——900+ 会话循环里实算会把毫秒拖成秒级。关键词在落盘/切换路径算好（18ms/会话；905 会话全量 55s、空率 2.1%、幂等）；`fork` 写 `fork_from` 且只统计分叉后内容（物理复制的共享前缀正是扎堆根因）；`/resume list|--main` 收敛为单一渲染 + 按关键词/标题/sid/cwd 筛选（AND，筛选项只隐藏不重排，序号始终基于全量池，`/resume 7` 在任何视图都指向同一会话）；WebUI 侧栏同步显示关键词。`jieba` 为可选依赖（`fp-core[kw]`），缺失退化为 bigram 不断功能。
- **会话正文检索：`SessionCtl.search()` 与 WebUI 搜索框**: 关键词只解决「识别」，找会话仍缺「检索」这个动作——原先匹配范围仅 summary/kw/sid/cwd，记得的词大概率不在 top-3 关键词里。新增 `core/session_search.py`（`rg` 粗筛 + JSONL 精判，只认 user/assistant 正文——tool 返回占语料 50%，不过滤则搜任何词都命中日志噪声；全库 906 会话一次约 300ms，故不建倒排索引，`rg` 缺失回退纯 Python）、`core/session_view.py`（列表渲染/元数据筛选/检索渲染下沉到 L1——命令间不许互依，而 `/resume` 降级路径需要检索侧渲染，且两者共用同一序号池，否则会出现「显示 [12]、敲 12 切到别的会话」）。对外经 `api/portal.py` 的 `SessionCtl.search()` 暴露（前端禁直连核内模块）；WebUI 新增 `/api/sessions/search` + 弹窗搜索框（防抖 250ms、命中片段渲染）。
- **`ToolPlane` 工具面 API 与 `definition_filter` 过滤链（`fp_core.api` 新增导出）**: `Portal` 新增 `tools` 面（`execute` / `definitions` / `add_definition_filter` / `remove_definition_filter`），`tool_executor` 的过滤器在 `get_definitions` 出口统一生效。这是「低频工具按需摘除 schema」的**正规落点**——策略逻辑留在插件层，core 不内置任何策略。测试覆盖过滤链顺序、幂等、不污染注册表，以及 `ToolPlane` 导出判据。纯增量：既有 `ControlPlane`/`RunPlane` 签名零改动，消费方依赖下界无需提升。
- **TUI 思考流改为 `ThinkCard`**: 与 WebUI think-msg 同构、与 `ToolCard` 开合样式统一。思考段开始自动开卡并跟随流式展开（至多一张展开，开新卡前先折叠旧卡），首个正文 token 或工具调用到达即自动折叠为「思考 · N 字」单行摘要（字数实时统计），点击标题栏开合、全文保留在卡体。正文流段在途时又有思考到达则封口正文段、另起新卡，保持消息流时序；`finalize` 只断流不丢卡引用（纯思考轮保持展开收尾，随后到达的 tool 仍可补折叠）。REPL 侧 `LLMStreamer` 的擦除行为不动（rich Live 单帧画布的终端限制）。
- **WebUI 光环背景重写为 Canvas 仿真 + 投影到 UI 表面**: 原内联在 `ui.js` 的 SVG + CSS animation 版光环搬空为独立模块 `static/halo.js`（`ui.js` 净减 259 行），管线改 Canvas 2D：迭代器光环 `#2139` 状态机移植（2 个主环 + 100 个独立呼吸的 MemoryBit + 20 条贝塞尔连线，`expand`/`push`/`white` 三个受激发的全局量；固定 40Hz tick、两 tick 间线性插值，时间基准用固定步长累加器而非 rAF 的 dt，掉帧只补 tick），空闲冷青 / 思考暖橙双色切换，状态由包住 `setProcessing`/`showThinking` 推出而不反向依赖 `ui.js`；默认关闭（`localStorage: webui_halo`，省 GPU），页面不可见时暂停 tick。叠加层 `proj.js` 把光环当「无限远处的投影仪」按平行光投到深度不同的 DOM 表面（`u = x + z·tan(YAW)`，无缩放无 blur；`YAW=PITCH=2°`，近层仅偏移 2.5px——大幅视差会让同一光环在多层重复出现、被读成好几个 halo）。背板双通道合成（24× 光晕 + 6× 本体，先晕后体），**不用 `ctx.filter='blur()'`**：它把 fps 从 28 打到 12，而 blur 成本在 GPU/合成阶段、`drawMs` 只有 2.55ms 根本测不出来，只看 JS 计时会误判为无开销。
- **键位面板支持「取消绑定」**: `Delete`/`Backspace` 让动作**没有键**（动作保留，`config.json` 记空串；解析侧把空串当显式未绑定而非配置错误）。与 `R`（恢复默认 → 回落出厂键）区分开；`quit` 拒绝清空——清空即失去唯一出口。
- **TUI 斜杠补全浮层：`↑`/`↓` 选候选 + 侧栏帮助**: 输入 `/` 时浮层分两栏——左侧候选窗（一屏 6 行，滚动窗口跟选择走，选中行反显带 `❯`），右侧帮助栏显示选中命令的名字/别名/`description`/「用法:」正文；`↑`/`↓` 在候选间移动（夹在边界不回落到历史，`PromptInput` 里与光标移动/历史翻页按优先级分流），`Tab` 插入**当前选中**项（旧行为是永远插第一条），`Esc` 只关浮层不清正文（新动作 `hint_dismiss`，进 `ACTIONS` 表故可改键）。帮助正文由 `_wrap_cells` 用 rich **按单元格宽度预折行**再交给 `Static`——Textual 的 `height: auto` 在水平容器里按未折行的行数算高度（实测 11 行只给 5 行高、后半静默裁掉），自己折行后「行数 == 区域高度」，超上限在末行前插 `…`；终端窄到两栏放不下自动切上下叠放。`completion.slash_candidates` 取代 `slash_matches` 作为主入口（后者保留二元组兼容视图），详情取自命令模块的 `aliases` 与 docstring 的 `用法:` 小节（实现注记不进浮层）。
- **TUI 全键盘可达 + 可配置键位（Windows conhost 可用）**: Windows 上 Textual 驱动只读 `KEY_EVENT`，鼠标上报全靠终端自己产 SGR 序列——传统控制台（conhost）不产，于是「能打字、能发送，但点不动、滚不动」。结论是把消息区操作做成键盘等价，但**默认键只保留「没有就不可用」的 10 个基线**（`Shift+Enter` 发送、`Ctrl+C` 复制选区、`Ctrl+Q` 退出、`Ctrl+K` 键位面板、`↑`/`↓` 历史、`Tab` 补全、`Esc` 关补全浮层、弹窗的 `Esc`/`Enter`）；**复制与打断拆成两个独立动作**——旧实现让 `Ctrl+C` 在「有选区 / 忙碌 / 空闲」三种情况下分流到不同语义，用户既看不见也无法配置；现在 `copy_selection`（默认 `Ctrl+C`）只管复制，`interrupt` 默认未绑键由用户自设；滚动、卡片导航与开合、统计、外观、输入框编辑等 20 余个动作出厂**全部留空**，由用户在面板里自设——替用户分配快捷键就是替用户拍板，`Ctrl+U`/`Ctrl+D`/`Ctrl+E` 这类 readline 惯用键尤其冒犯（占了等于抢走输入框编辑能力）。**一个动作一个键**，不接受逗号分隔的别名（多键位让「这个动作到底绑了什么」需要推理，也让冲突检测与面板显示都变复杂）。动作目录集中在 `fp_cli/tui_actions.py`，widget 侧 `_kb()` 从目录取键，`config.json` 的 `tui.keys` 按动作 id 覆盖，坏项逐条忽略、陈旧动作静默回收（配置自愈）。`Binding.id` 全面补齐以接入 Textual 原生 `App.set_keymap`。键位面板（`Ctrl+K`，命令行 `fp --keys` 兜底）是**纯数据表**：只列动作名与当前键位，不带说明文字；捕获式改键、冲突拒绝并指名占用者、`R` 恢复当前项 / `Ctrl+R` 全部恢复、再按 `Ctrl+K` 关闭（开关，不叠层）。外壳**不占用 `/` 斜杠命名空间**——那是 agent/插件的命令注册表。顺带补 `CollapsibleTitle:focus` 高亮：没有焦点反馈，键盘导航等于白做。
- **输入框内建编辑键并入同一张动作表 + 哨兵键实现「留空」**: `TextArea.BINDINGS` 的 13 个编辑动作（行首/行尾、删到行首/行尾、删右字符、删词、剪切/粘贴/撤销/重做、全选/选行）登记为新的 `prompt_edit` 作用域，由 `_kb_edit()` 生成**带 id** 的 `PromptInput.BINDINGS`——带 id 才能被 `App.set_keymap` 覆盖，才能在面板里看见、改键。它们默认留空意味着**不覆盖组件**：原生键（`Ctrl+U`/`Ctrl+D`/`Ctrl+E`…）照旧生效，面板里的「（未绑定）」只表示本键位体系内没绑。Textual 拒绝空键（`InvalidBinding: Can not bind empty string`）且不支持运行时增删绑定（绑定链在类 MRO 上构建），故空值编译为 `ctrl+alt+shift+f12` 哨兵：合法、可被 keymap 覆盖、按不到。配套修两处：`set_keymap` 只改 widget 绑定链、不动输入框截获表，面板改键后必须调 `FPApp.refresh_key_actions()` 重建（漏掉就是「改了键、输入框里按却没反应」）；`check_clashes` 改为把 global/chat/prompt/prompt_edit 的修饰键组合**合并检测**，否则「上层动作抢输入框编辑键」这类冲突永远查不出，用户只会觉得某个键时灵时不灵。
- **WebUI 思考 + 正文流式显示与自动折叠**: 前端消费 `thinking_content`/`chunk`/`stream_end` 事件——思考 token 渲染为可折叠思考块（正文未到时展开流式累积，首个正文批到达自动折叠为「思考 N 字 · Xs」单行，点击可展开全文）；正文流式渲染 markdown，`llm_end`/`done` 用权威全文终渲染并沿用 `_finalContentAlreadyShown` 去重；历史回看经 `reasoning_content`（`GET /api/sessions/<id>/messages` 新增透出）渲染同构折叠思考块。中断/异常保留思考最后一帧。
- **WebSocketIO token 合并**（core `io.py`）: `stream_think`/`stream_write` 攒批（512 字符或 50ms）再发布，防每 token 一事件冲爆 EventBus 环形缓冲与订阅队列背压；`stream_end`/`thinking_stop` 先冲刷缓冲再发，顺序安全。前端配合 closed 轮次语义：迟到批次（fire-and-forget 排序晚于 `llm_end`/`done`）并入当前轮次不新建块。
- **WebUI ws 消息宽松解析**: 客户端 JSON 手滑尾逗号/行注释/单引号不再整条断连——严格 `json.loads` 失败后依次尝试去注释去尾逗号、`ast.literal_eval` 安全子集，全败回 `error` 事件而非踢连接。

### Changed

- **会话查找统一入口：删除 `/find`，并入 `/resume -f`（命令数 17 → 16）**: `/find`（别名 `/search`）与 `/resume` 职责重叠——两者共用同一排序池、序号互认，本质是同一件事的两种语法，而用户的寻找动作应该只有一个入口。现改为 `/resume -f <词...>` 按正文搜索（多词 AND），`/resume <词>` 保留为 `-f` 的简写降级路径（判据含文件存在性，避免把关键词当 sid 解析后报「会话不存在」的直觉挫败）。**迁移：原 `/find 关键词` 改为 `/resume -f 关键词`；`/search` 别名一并移除。** 文档侧 `/find` 整节并入 `/resume` 子节、命令数声明 5 处同步；回归 `TestResumeDashF` 锁定 `-f` 检索 / 多词 AND / 空参提示 / 「无独立 find/search 命令」四项。

- **首跑向导交互重排：API → model → key，去示例提示，密钥明文回显**: ① 输入顺序从「密钥在第一项」改为 ① API 基础地址 ② 模型名称 ③ API 密钥——先定服务再定凭据，符合实际心智；② 去掉全部示例值提示（`https://api.deepseek.com/v1`、`deepseek-chat`），label 只留字段名——示例值会被人直接回车当成默认值收下；③ 删除 `_read_secret`/`getpass`，三项统一走 `_read_text` 明文回显，便于当场核对贴错的密钥。回归 `test_wizard_asks_api_then_model_then_key_without_examples` 锁定契约顺序。

- **bash 危险命令：从「向用户求批」改为「提醒 LLM」+ 规则补漏**：命中危险规则不再弹人类确认门（一次交互阻塞、且把判断权从 LLM 挪给人），改为**拒绝本次调用**，把命中原因与三条处置路径（核对无误后 `force=true` 重试 / 改用窄范围做法 / 交用户决定）回给 LLM——工具的职责是让风险可见，判断权归 LLM。规则侧补齐此前漏报的等价写法：`rm -rf --no-preserve-root /`（选项插入打断目标锚定）、`rm -rf $HOME`/`${HOME}`（只硬编码了 `~`）、`rm -rf /\*`、`find / -delete`、`> /dev/sdX` 裸设备重定向、`kill -9 1|-1`；并新增**嵌套 shell 递归扫描**——`bash -c '...'`/`sh -lc "..."`/`eval '...'` 的引号内容才是真正会执行的文本，外层引号剥离对它是盲区，用 `_mask_quoted` 保持长度的性质做位置对齐，区分「引号内示例字面量」（放行）与「真嵌套 shell」（照常检查）。误报侧收敛 `chmod -R 777 /` 的结尾锚定（不再误伤 `/var/www` 这类具体目录），`chown -R` 同理。`human_confirm` 保留为 L2 可用的通用裁决门，bash 不再调用。

- **键位面板改键后光标留在原处**: 面板每次提交都重建行（键位显示要跟着覆盖表变），而 `_fill` 重建后硬写 `highlighted = 1`——改一次键光标就跳回列表头部，连着调几个键得反复重新滚到原处（用户实测反馈「非常难受」）。现在重建前记住当前高亮的**动作 id**、建完按 id 复位（按 id 而非行号：动作增删会让行号漂移），只有首次挂载（无前值）才落回第 1 行跳过首个分组标题；取消绑定 / 恢复默认 / 全部重置走同一条 `_fill` 路径，行为一致。重建只 `clear_options()`、不重建 widget 本身，焦点仍留在列表上，可以接着按 `Enter` 改下一个。

- **「换行」并入键位配置 + 输入框占位文案去按键化**: ① 换行原先是 `TextArea._on_key` 里硬编码的 `enter → "\n"`（不走绑定表，用户既改不了也看不见），现登记为 `prompt_edit` 作用域动作 `insert_newline`（默认 `Enter`，进 `Ctrl+K` 面板、可被 `tui.keys` 覆盖、进 `check_clashes` 检测）；执行侧由 `PromptInput._on_key` 按**生效键**插入，并把「已改走」的 `Enter` 吞掉——改成 `Ctrl+Enter` 后 `Enter` 才真的不再换行（同字节别名按 `canonical_key` 归并，绑 `Ctrl+M` 等价于 `Enter`，不会出现「绑了却按不出来」）。② 输入框 placeholder 不再写「Enter 换行 · Shift+Enter 发送」：两个键都是可配动作，写死就会在改键后变成谎话，改为与按键无关的 `消息…（/ 命令）`（常量 `PROMPT_HINT_IDLE`/`PROMPT_HINT_BUSY`，附回归测试锁定「占位文案不含按键名」）。

- **docs/ 去垃圾（死链 / 过程产物 / 自举手册臃肿）**: ① `docs/README.md` 索引里 3 条**幽灵链接**（`acp/使用指南.md`、`acp/00-OVERVIEW.md`~`07-IMPLEMENTATION.md`）指向不存在的文件——`docs/acp/` 实际只有 `README.md`，完整规范在子包 `packages/fp-acp/README.md`，已按实情改写；② 一次性施工产物 `docs/dev/ACCEPTANCE_REPORT.md` **删除**：内容是「2026-09-30 凌晨 · supervisor 自行实现 · worker 4 次启动即卡死」的过程日志（带 job_id 与 `550 passed` 门禁数字），属过程记录而非文档，却由 release 注入随包分发、被 `fp docs` 列给未来自举的我读；③ 设计稿 `docs/dev/ASYNC_AGENT_DESIGN.md` 同属过程产物，**一并删除**（#143 已落地，其「唯一权威依据」抬头早已过期）；13 处源码注释 / 测试契约头 / 文档引用改指现行真相处 —— `dev/工具系统.md`「background 插件」「全工具后台化」与 `dev/引擎.md`「环顶惰性注入与退出清算」「注入消息身份协议」；④ `docs/self/README.md` §3「依赖层级」由 37 行（占全文 21%）压到 16 行三条判据——原文整段教人跑主仓库 `scripts/check_dep_layers.py`，与手册开篇「**分发后读不到源码仓库**」自相矛盾，完整分层模型交由 `dev/架构设计.md` 承载；§7 宪章守卫同源表述一并校正为「分发环境没有这道闸」。

- **`dev/zeta_协议.md`：四篇 Zeta 文档合并为单篇权威现状文档**: 原《协议总览》《邻居领域模型》《契约 schema》《身份与实例模型》（1399 行）互为导读、章节互指，且都挂着「草案 v0.2 / P0 草案 / 重构方案 v0.4」抬头与 v0.1→v0.2 评审对撞记录——Zeta 已实现并稳定，这些是**演化过程的残迹**，读它会误判协议仍在设计阶段（总览末节仍写「P1/P2/P3 未开始」，而插件代码已 2.9k 行）。合并为单篇 `docs/dev/zeta_协议.md`（11 章）：按「定位 → 运行时 → 发现/名片/身份 → 信封 → 协商 → 契约 schema → 边界 → 注入 → 映射 → 验收 → 未实现与待定」重排；**删除**三段评审对撞记录、文档地图、对现有文档的修订锚点、迁移爆炸半径表、草案版本标记；**保留**全部机器可校验结构（13 条防债原则、`deprecations[]` 状态机、JCS 规范化、校验器注册表）与**未实现项**（公网互联选型、6 条待决问题、3 个已知边界）——后者单列 §11 并注明「这是已知的未做，不是设计遗漏」。6 处代码文档引用、3 条记忆引用改指新页；`check_docs_sync.py` 新增 `plugins/zeta/*.py → zeta_协议.md` 规则（原 `plugins/*.py` 只匹配一层，**子目录插件一直是文档门禁盲区**，正是文档落后于代码的机制原因）。

### Fixed

- **WebUI tool 卡片展开后内容被源头截断（`tool_result` 事件切到 200 字符）**: `EventBridge._on_tool_result` 广播给前端前把 result 截到 200 字符并加 `...`，于是实时 tool 卡片即便展开、即便 CSS 已放开折叠，也连一个 JSON 字段都显示不全——内容在源头就被切了，前端无从补救。上游 `_result_gate` 已统一把 `ON_TOOL_RESULT` hook payload 截到 5000（供插件审查），事件层无需再做展示级二次截断，故移除；实时卡片由此与历史卡片（读会话文件、本就全量）一致完整。落盘与返回 LLM 的 result 本就未截断，故历史路径一直是对的——这也解释了「刷新后才看得到完整内容」。同步 `架构设计.md` 补记「EventBridge 转发不做展示级截断」的契约。
- **`LLM_TIMEOUT` / `LLM_RETRY_COUNT` 是死配置：超时无人消费、网络抖动零重试**: 两项在 config 里算得出来却没有任何消费方——Client 硬编码 300s 超时，网络一抖就整轮失败，无人值守时任务易断裂。现显式接线 `Client(..., timeout=config.LLM_TIMEOUT)`（含角色覆盖路径的 `LLMConfig.retry_count`），并让 `llm_service` 消费重试数：新增 `is_retryable()`（status `0/408/409/425/429/5xx` 判瞬时，4xx 参数鉴权类不重试）+ `_with_retry` 指数退避 `base·2^n` 封顶 `retry_max_delay`、再乘 `[0.5,1.0]` 抖动（防多实例惊群）。流式仅在**首个事件产出前**重试（已 yield token 则直抛，避免重复展示），`CancelledError` 属 `BaseException` → 用户中断从不重试。重试经 `on_retry` 回调外抛到 `io.warning`（子 agent 静默模式不刷屏，回调异常被吞不影响主流程）。
- **TUI 上下文改写后消息区仍是旧转写（`/resume` 到历史会话仍停在欢迎屏）**: `shortcircuit` 退化、`/back`、`/resume` 改动上下文后，TUI 消息区不重建。两个根因：① webui 那套 `msg_count` 连续性校验在进程内并不必要（那边跨进程只能读落盘 + 事件，这边能直接读真源 `portal.run.transcript`），改用**状态对账**——`tui_ctxview` 把 transcript 的非首条 system 消息投影成内容指纹序列，`_sync_view` 只回答「当前投影是否仍是已确认投影的尾部追加」，纯追加不动视图（事件流已渲染）、前缀断裂（中段删块 / 换内容 / 换源）则清空重画，判据不认命令名/工具名/op 语义；② **空基线把换源误判成尾部追加**：新会话启动时投影为空 → `settled == ()`，而 `current[:0] == ()` 恒真，于是任何换源都被判成「纯尾部追加」，基线被静默推进、视图永不重建（真实复现：`/resume` 后 transcript 37 条而视图仍 6 块；修复后 `redrawn=True`、视图 58 块）。现空基线只在投影也为空时算一致，其余按前缀判据；并新增 `_mount_history` 让 `-r` 续会话启动即渲染既有上下文——「看见 == 实际」从第一帧成立，不必等第一次断裂。
- **WebUI 上下文改写后卡片与落盘失配（`shortcircuit` 等工具型改写完全收不到通知）**: 改写型操作直接 `set_messages` 重写上下文、不走 `ON_CTX_APPEND`，前端卡片停在旧历史。首次修法（命令快照前后比对长度）隐含假设「只有命令会重写上下文」，而 `shortcircuit` 作为**工具**被调用时走 `set_messages`/`replace_all`、不经命令钩子，前端一声不响，且将来任何改写型工具都会同样漏报。改为**连续性校验**：桥跟随每条入库后的真实 `msg_count`，任何绕过 append 的批量改写都会让下一个观察点的 count 与期望不符，即为断裂——判据不依赖「命令」这一形态，`packages/fp-core` 零改动。配套加时机闸门：工具型重写发生在 turn 中途、前端正在流式渲染，立即 `clearUI` 会抹掉正在生成的卡片且重拉的历史不含本轮，故 turn 中只记账（`_pendingHistoryRefresh`），待 `done`/`cancelled`/`error` 收尾后统一 flush（顺带修掉 `cancelled` 分支不消费挂起刷新的既有遗漏）。
- **WebUI 思考栏：纯思考+工具调用的轮次不自动折叠 / 状态行（字数·时长）不随思考更新**: 用户报两处。① 折叠原先**只**由「首个非空正文批到达」触发，而纯思考 + 工具调用的轮次一个正文批都没有 → 思考栏一直展开挂着；改为「轮次结束」兜底折叠（落在 `finalizeStreamRound`，`llm_end`/`tool_select`/中断/出错/下一轮 `llm_start` 全覆盖），折叠只是收起显示、全文仍留在块内可点开。② 状态行只在折叠那一瞬算一次：思考期间是空的（看不到字数时长在涨），折叠后迟到的思考 token 又把正文块撑大，状态行字数永久小于块内实际字数（真机采到「思考 482 字」而块内 565 字）。现在展开期显示「思考中 · N 字 · Xs」并随 token 刷新（200ms 走表：模型停顿时字数不动、时长照走），折叠后定格「思考 N 字 · Xs」；字数一律取块内全文，正文块与状态行**同源同刻**更新（真机采到过「状态行 175 字 / 块内 68 字」的瞬时脱钩，同源后逐帧恒等）。时长基准取**首个思考 token**（面板出现那刻）而非 `llm_start`——TTFT 期间用户看到的是「处理中」波浪条，不算思考。E2E 新增 `case_think_status_live` / `case_pure_think_tool_call_folds`（28/28 通过），真机 deepseek+thinking 采样字数与块内文本逐帧相等。
- **WebUI 思考栏「该展开时不展开」/ 无思考的轮次凭空多出「思考 0 字」空块（空 delta 伪事件）**: 用户反馈思考栏偶尔不自动展开。实测抓流（真 deepseek + Playwright 采样 DOM）发现根因是 **provider 的空帧被当成真实内容下传**：流首发 `reasoning_content=""`、思考中途发 `content=""`。后果两条——① 空思考帧走完 `streamThinkToken` 的「首个 token 建块」分支，在没有思考的轮次里长出一个 0 字思考块（折叠后永远留一行「思考 0 字 · 0.7s」噪音）；② 空正文帧走完 `streamContentChunk` 的「正文到达 → 折叠思考栏」分支，在思考仍在进行时就把块折叠，后续思考文本写进已折叠的 body（用户看到的就是「思考栏没展开/提前收起」，短思考 + 50ms 攒批时展开窗口甚至不足 200ms）。修法分三层：core `llm_service._stream_once` 只对**非空** content/reasoning delta 产 `StreamEvent`；`WebSocketIO.stream_write/stream_think` 丢弃空 token（不入缓冲、不起定时器、`_flush_*` 也不发空批）；前端 `streamThinkToken`/`streamContentChunk` 首行 `if (!token)/if (!chunk) return` 兜底（旧后端仍发空帧也不会误判）。另把思考栏的 `max-height` 纳入 CSS 过渡，让「展开→折叠」在短思考时也可感知，而不是闪一下。回归：`test_stream_skips_empty_deltas`、`test_io_stream_batch.py`（空 token 不产事件 / 真 token 仍攒批）、`scripts/e2e_webui_stream_cards.py::case_empty_deltas_no_fake_think`。
- **WebUI 命令轮吞掉上一轮消息卡片（`/sc` 的输出覆盖上一轮答案，刷新才恢复）**: 用户实测反馈：长会话里输入 `/sc` 有概率把上方卡片"吞掉"，点刷新又一切完好——说明落盘历史没坏，坏的是**实时 DOM**。根因不在 `user_message` 广播回显（`da516fb`），而在后一轮的**流式显示**（`ae464a6`）：终轮 `_stream` 有意不销毁（迟到 token 要并入本轮元素），而命令轮（`/sc`、`/task`…）不发 `llm_start` → `startStreamRound` 不重置 → `done` 里那句 `finalizeStreamRound(data.final_content)` 把命令输出写进了**上一轮那张卡**的 `.msg-content`：上一轮正文被覆盖（视觉上卡片被吞）、命令输出出现在它自己气泡的上方，且 `streamedDone` 返回 true 导致命令结果不再单独开卡。刷新页面走 REST 历史视图（不经流式路径）自然正常。修法：给流式轮打**轮次序号**（`ui.js` `_turnSeq` / `_stream.turnSeq`，`done`/`cancelled`/`error` 三个终结事件各推进一次），新增 `finalizeStreamRoundForDone()`——只有**本轮**卡片才承接 `done.final_content`，跨轮一律交回 `addAssistantMessage` 另起卡片；`cancelled`/`error` 也补 `endStreamTurn()`，中断/异常轮不再被下一条命令认领。同源的第二处一并加固：`finalizeStreamRound` 判定"已显示"时校验卡片仍在文档内（`document.body.contains`）——重连 `resync`（缓冲溢出）或回溯会 `clearUI()`，旧代码照样把终稿写进已脱离 DOM 的"幽灵卡"：写成功了但屏幕上一片空白，同样只有刷新才好。回归入口：`scripts/e2e_webui_stream_cards.py`（手动 Playwright E2E，静态目录 + FakeWebSocket 事件重放，6 场景 13 断言；对未修版本是 7/13，5 条落在"吞卡"、1 条落在"幽灵卡"）。
- **「取消绑定」功能存在却看不见（面板无提示 + 行上泄漏内部哨兵键）**: `Delete`/`Backspace` 取消绑定早已实现，但 footer 只在操作**之后**才更新——打开面板看到的是空白一行，「怎么取消绑定」只能靠猜（用户实测提问）。更糟的是取消后该行直接读覆盖表，把绕开「Binding 不接受空串」的哨兵键 `ctrl+alt+shift+f12` 当成用户设的键渲染出来，看着像面板坏了。修法：行渲染统一走 `display_keys()`（哨兵键归一为空串 → 显示「（未绑定）」）；footer 改为**常驻**操作提示（两行 `Enter 改键 · Delete 取消绑定 · R 恢复默认 / Ctrl+R 全部重置 · Esc 关闭`，最宽 41 格，窄终端不截断，`height: auto` 不写死行数），操作结果临时覆盖提示。回归：`test_unbound_row_shows_label_not_placeholder`、`test_panel_advertises_unbind_on_open`。
- **`R` 恢复默认绕过冲突检测 / `submit` 可被清空成「永远发不出去」**: 恢复默认原先直接 `pop` 覆盖再写盘，不过 `check_clashes`——用户把「发送消息」改成 `enter` 后，在「换行」上按 `R` 回落出厂键 `enter`，两者抢同一字节，输入框里 Enter 既换行又发送（换行先吞事件 → 消息发不出去），且面板一声不响。现与改键走同一条校验：冲突则拒绝并指名占用者（`未恢复默认：输入框聚焦时 发送消息、换行 抢 enter`）。同时把 `submit` 纳入 `REQUIRED_ACTIONS`——与 `quit` 同属「清空即失去唯一出口」：没有发送键，输入框内容连同斜杠命令一律发不出去，TUI 沦为只读。回归：`test_reset_current_refuses_clash`、`test_unbind_refuses_submit`。
- **键位面板在「发送消息 = Enter」时自锁（从此改不动任何键）**: 面板的「选中动作」就是按 `Enter`，而 `submit` 是 App 级 `priority=True` 绑定——把发送消息改到 `Enter` 之后，面板里按 `Enter` 先被它吃掉（发出消息、永远进不了捕获态），键位从此改不动，只能手改 `config.json` 或 `fp --keys`。修法：**面板打开期间让出全部 App 级动作**（`FPApp._check_bindings` 遍历绑定链时跳过 `namespace is self` 那一层），面板成为无快捷键的净室；screen/widget 级绑定与 Tab 焦点循环照常——`OptionList` 的 `enter → select` 是 non-priority 绑定，若整层短路 `Enter` 会变成死键；唯一放行的是面板开关 `keys`，且必须是**修饰键组合**（裸键不放行，否则 Enter/Tab 这类面板交互键又互相打架）。同一根源的另一面一并修掉：`submit` 只在「主屏 + 焦点在输入框」时作数——否则绑到 Enter 后，统计/外观/提问弹窗里的 Enter（选中、确认）都会变成「发出一句话」。关闭时按面板里最后的覆盖表**重载**一次（`KeysPanel.on_unmount → _reload`），并顺带修掉 `Ctrl+R` 全重置不重建输入框截获表（改了键、按下去没反应）的旧漏。回归：`test_enter_bound_to_submit_does_not_freeze_panel`、`test_enter_bound_to_submit_is_inert_inside_modals`、`test_panel_suspends_other_shortcuts_and_restores_on_close`。
- **记忆索引损坏后无法自愈（`ensure()` 的「损坏即重建」承诺落空）**: `_connect()` 内的 `PRAGMA journal_mode=WAL` 是对库文件的**首次真读**，对损坏/非 sqlite 文件立即抛 `DatabaseError: file is not a database`；而 `ensure()` 外层 `except (sqlite3.Error, OSError): pass` 把它吞掉，流程永远走不到 `_rebuild` —— `_needs_rebuild()` 里那句 `except DatabaseError: return True` 是**死代码**，设计里唯一的自愈入口从未被抵达。后果不是崩溃而是**静默降级**：坏索引永久留存，`search` 落回 AND 兜底，功能不报错、用户零感知。修法：`_connect(path, *, wal=True)` 把「能否打开」与「设 WAL」解耦（探测阶段 `wal=False`），并删掉 `_rebuild()` 从未被使用的 `conn` 死参数——重建只读磁盘叶子 + 写全新临时库再 `os.replace`，本就不依赖旧库可读，这正是自愈的前提，那个参数恰好掩盖了这一点。回归测试做了变异验证（把 `wal` 开关短路为恒真后两条新用例均失败）。
- **记忆检索在跨类别同名时命中错文件（`files` 表 PK 与树布局矛盾）**: 记忆树允许 `name` 跨类别同名（真实库现役两例：`reload_gate_protocol` 在 `feedback/` 与 `architecture/`、`self_modification` 在 `~/skill/` 与 `./skill/`），但索引 `files` 表 PK 是 `(root,name)`，同一 root 下同名两行只留一行，而 `docs`（fts5 无 PK）照旧两行 —— 实测 `files 260 / docs 261`；`search` 的 `JOIN` 又只按 `(root,name)` 配，于是同一关键词出两条结果、其中一条 `path` 指向**另一类别**的同名文件。修法：PK 改 `(root,category,name)`，`upsert` 的 `DELETE` 与 `search` 的 `JOIN` 同步补 `category`（漏掉会互删/互配出伪命中）。迁移不写 `ALTER`，改为 `_SCHEMA_VERSION=1` 写进 `PRAGMA user_version`，失配即走既有的「临时库 + `os.replace`」全量重建（可丢弃缓存天然完成搬迁，实测 0→1 后 `files`/`docs` 对齐 260/260）。连带修 `parse_frontmatter` 对旧格式 `category:` 键的静默丢弃——原先直接归 `_legacy` 且不告知，现回退为分类并一次性告警。
- **`ctrl+shift+<字符>` 被静默接受成「永不触发的死键」**: 与上条的「同字节别名」不同源——这是**终端能力缺失**。`ctrl+shift+_` 在传统终端里与 `ctrl+_` 发出同一个字节 `0x1F`，Shift 在终端层即被抹掉，应用侧无法恢复；只有 kitty 键盘协议（`CSI u`）才单独表达 Shift（实测 `\x1b[95;6u` → `ctrl+shift+underscore`），Textual 虽会写 `\x1b[>1u` 请求，但 conhost 不支持。旧行为把 `ctrl+shift+_` 判为合法键原样存盘，于是这条绑定永远等不到自己的字节且毫无提示。现新增 `needs_kitty()`：这类键**保留绑定**（kitty 终端上有效）并在启动问题列表如实预警；仅可打印字符适用，`ctrl+shift+up` 之类特殊键由 CSI 序列自带修饰位，不误报。
- **改掉的默认键再也改不回来（`ctrl+c` 被误列为保留键）**: 捕获态把 `ctrl+q`/`ctrl+c` 一律当「退出捕获」，于是「复制选区」从 `ctrl+c` 改走之后**无法恢复**——而 `ctrl+c` 在「复制/打断」拆分后只是复制选区的默认键，与退路无关。保留键收窄为**只有 `ctrl+q`**（丢了就退不出程序，无可替代）；保留键的用途是防止丢失退路，不是禁止用户动默认值。
- **`ctrl+i` 捕获后被静默改写成 `tab`**: 两者在终端发的是同一个字节 `0x09`，无法区分；旧行为直接存成 `tab` 且不告知。Textual 自带的 `KEY_ALIASES` **只用于显示、不参与绑定匹配**（实测绑 `ctrl+i` 后按 Tab 永不触发），故自建 `SAME_BYTE_KEYS` 表覆盖 6 组控制字节别名：配置里的别名归一到实际收到的规范键名并如实说明来由，冲突检测按规范键名归并。
- **跨作用域同键静默失效（Tab 补全被顶掉）**: 冲突检测曾按作用域隔离裸键（注释写「焦点链决定谁生效」），实测不成立——`global`/`chat`/`prompt` 的绑定都挂在同一个 `App` 上，同键只由**先声明者**生效。用户把 `interrupt` 设成 `tab` 后 Tab 补全就此消失，面板与启动检查一声不响。改为非 modal 动作合并检测（`modal` 独立），并删掉那条把错误假设固化成断言的测试。
- **外观面板四页键盘够不着（纯键盘只到得了「主题」）**: 焦点默认落在 `OptionList` 上，`Tabs` widget 自己的 `left`/`right` 绑定不在绑定链里 → 配色/样式/符号/通用四页键盘够不着。修法：`AppearancePanel` 自己加 `left`/`right`（循环切页，切完由 `TabActivated` 把焦点送回本页列表）；分页提示常驻帮助行（`· ←/→ 切页`）。连带修掉两个同源缺陷——① `Tab` 在全屏模态里是**死键**：`tab_complete` 作为 `priority=True` 的 App 绑定会穿透 modal 抢先吃掉 `Tab`，改为只在「主屏 + 焦点在输入框」时才归补全，其余场景走 `focus_next()`（面板内焦点循环恢复）；② 面板固定 `height: 30` 在 80x24 上越界，标题与操作提示被裁到屏幕外（`y=-5`）→ `max-width/max-height: 100%`，键位面板（固定 92x32）同修。新增 `TestKeyboardOnly` 7 例覆盖「全键盘编辑往返」「切页后焦点落在本页列表」「小终端不越界」，此前所有面板用例都用 `_go()` 程序化切页，恰好绕开了这类问题。
- **TUI 卡顿（idle 滚动与流式双源）**: 两处「白帧」把事件循环占满，键盘/滚轮只能排队 —— ① **idle 定时器空转整屏重排**：`_refresh_status` 每 0.4s 无条件 `Static.update(t)`，而其默认 `layout=True` → 每拍一次 `_arrange_root(visible_only=False)` 全量重排（遍历 `#chat` 全部子件，O(历史块数)）+ 整屏重绘；实测稳态空转 CPU 30/56/133 ms·s⁻¹（400/1200/2400 块），最坏单拍阻塞 **110ms**，正是「空闲时上下滚动也卡」。改为 diff 门（内容没变一个字节不动）+ `update(..., layout=False)`（dock 定高不必重排）+ 占位符同样 diff：空转降到 8 ms·s⁻¹ 且与历史长度无关，最坏单拍 2.8ms。② **流式「一 token 一帧」**：`_schedule_flush` 用 `call_later`（= 下一 tick）当节流，SSE 每块一次 await 故根本不合并 → 每 token 一次全屏重排+重绘（实测 10–30ms/帧，事件循环饱和，思考卡片更因整段重渲染而叠加）。改为时间门 `STREAM_FLUSH_INTERVAL=0.05s`（约 20fps 上限，间隔未满走 `set_timer`），同长度流式帧数降 6–10 倍、CPU 降 30%（body/arrange 次数同比减少）；`stream_end` 仍即时收尾不丢字。回归：`TestStreamFlushThrottle` + `TestStatusRefreshIdempotent`（4 例），`docs/dev/显示层.md` 记「渲染成本纪律」。
- **Zeta 邻居消息静默丢件（`peer:` 前缀污染寻址）**: 展示层写 `peer:<name>`，LLM 照抄进 `peer_send` 的 `to`，旧传输层只做字符过滤不归一 → 消息落到 `peer<name>.inbox`，而收件人轮询 `<name>.inbox`：落盘成功、回执报「离线（已留话）」、永远没人读（回执自身还会拼出 `peer:peer:...`）。新增 `domain.normalize_peer_name()`（剥 `peer:`/全角冒号/大小写/包裹引号，重复前缀也剥），在三层入口归一——工具参数、`PeerService.find/send`（`online` 判断与信封 `to`）、`DirTransport._safe`（目录路径），并顺带修掉带前缀时 `online` 恒为假。数据面：`scripts/fix_zeta_inbox_prefix.py` 以信封 `to` 为准把 8 个错位收件箱的 13 条留话归位、2 条过期留话回收（已实跑）。回归测试 `test_zeta_peer_addressing.py` + 双实例端到端 `test_two_instances_display_prefix_in_to_still_rings`（已验旧代码必红）。

## [0.2.1] — 2026-10-12

### Added

- **记忆树系统**（3489ce5）: 树布局 `<root>/<category>/<name>.md` + 派生缓存（stale 才重写，手动编辑优先）+ 三来源合并视图；注入层改读 level-0 冻结根索引（约 4828→1200 字符，O(类别) 而非 O(条数)，保 prefix cache）；`memory_read` 五入口（空参/name/path/query=FTS5 三段兜底/all=true 逃生档）+ 保存即 upsert 的 FTS5 trigram 索引 + `memory_consolidate` 巩固检测（P4 机检，flock 单写者 + 日门控）+ `scripts/migrate_memory_tree.py` 迁移脚本（已实迁 189 条，往返哈希一致）。
- **输入架构升级 — core `submit()` 注入式输入 + fp-terminal 迁移 Textual TUI**（c60aa72）: `portal.run.submit()` 三重守卫 → `inject_event` 主动唤醒，忙碌排队空闲即起轮；TUI 三层降级链（L0 Textual → L1 裸 REPL → L2 headless）急救砖不了；prompt-toolkit 退场，历史格式兼容沿用。
- **多行输入区 `PromptInput(TextArea)` + 发送按钮**（7156e6a, fd231ce）: Enter 换行 / Shift+Enter 发送、高度 auto 增长（max 6 行）；再叠输入区极简重设计（#157）——无背景无分割线、发送钮 ↑ 图标对齐、布局契约测试 ×3。
- **多行输入 ↑↓ 按行边界翻历史**（4467aab, 386c277）: 分流条件从「有无正文」改为「光标是否在行边界」——首/末行按到底才翻历史，中间行只移光标。
- **外观面板 Ctrl+T**（04d276f）: 新增 `fp_cli/appearance/` 独立包；config 新增 `tui` 段（theme/palette/styles/symbols/ascii 五分页），语义样式 24 键 + 符号 19 键现场调整即时生效并原子回写；REPL 与 TUI 共读一张表。
- **WebUI 消息显示全量 ws 事件化 + 工具卡片折叠参数**（da516fb）: 新增 `WebUIBridge` 插件，一切用户消息经 `user_message` 事件驱动渲染（多设备单端口同步、queued 气泡转正、命令 ephemeral 回显）；工具卡输入→输出同卡对照；修复带 token 刷新页面登录遮罩盖满全页。
- **WebUI 运行中排队发送**（fd231ce, #158）: 运行中 Enter 不再拒绝，入队回 `queued` 事件、气泡 ⏳ 标记、消费时按 FIFO 就地转正。
- **首跑配置向导 + 零默认硬门禁**（75d5495）: 删除 `get_default_config`/`--init` 占位模板；新增 `setup.ensure_llm_configured` tty 交互向导（密钥隐藏回显、原子写盘、写后 reload 生效），非交互打印引导非 0 退出；配置门禁前置。
- **Windows 移植 — OS 原语下沉 `platform_utils`**（4907c22, #170）: `kill_process_tree`/`process_alive`/`FileLock`/`restrict_file_permissions`/`restart_self` 中性原语双实现，平台差异只准住一个文件、业务代码零 `if is_windows()`；修掉 `os.killpg`/`fcntl`/`os.kill(pid,0)` 三处装完即坏硬伤。**Breaking**: Windows 上 bash 工具强制 Git Bash、移除 cmd.exe 降级（缺时返回安装指引）。
- **`find_bash` 兜底探测 Git for Windows 默认安装位置**（9924cbe, #170）: PATH 未命中后探 `%PROGRAMFILES%/Git/bin` 等四处；首跑向导 Windows 先探测并提示。
- **TUI 工具调用/返回渲染为可折叠卡片**（2a69ab4）: IO 层载荷结构化（`{name,args}`/`{text}`）不再提前截断；`ToolCard` 默认折叠，展开见完整参数/结果，返回卡超 200 行截断防拖垮布局——与 WebUI tool-msg 同构。

### Changed

- **重构: 记忆系统收编为单一 `memory` 插件**（f79b53a）: core 编排层归零，记忆逻辑全部下沉插件。
- **自动更新改造**（8f6a692）: `do_update` 废弃 `[all]` 整批安装——逐包独立 pip、缺失包仅提示不强装、单包失败不阻塞；网络不进关键路径（后台线程 3s 超时 + `version_cache.json` TTL 24h 原子写），提示由前端在安全点读缓存渲染，零网络无 ANSI 不砸 TUI。
- **CI: windows-latest 转硬门禁**（862157b, #170）: 摘掉 `continue-on-error`，与 ubuntu/macOS 同级阻断（Actions run 38129758947 全 12 job 全绿实证）。
- **CI: 跨平台失败清单以 annotations 发布**（6df40ae）: macOS/Windows pytest 步骤把 FAILED/ERROR 打 `::error::`，绕开 Actions 日志鉴权 403 可匿名读。
- **CI/docs: DOC_RULES 补登 `static/*.html`**（966027a）: WebUI 手册纳入 index.html 门禁。
- **docs**: CLI 入门手册同步 TUI 新键位与 ↑↓ 行边界行为（386c277 等）。

### Fixed

- **`/reload` 门卫自锁**（86d8372）: 斜杠命令轮被算作忙碌导致空闲时永远拒绝——区分「泵位 `_run_active`」与「门卫位 `is_chat_round_active`」，只在别的整轮真在跑时拒绝；回归测试 `test_reload_guard.py`。
- **鼠标点选 Markdown 崩溃**（60c0626）: 等价上游 #6643/#6645 竞态——`FPDefaultScreen` 覆写 `get_widget_and_offset_at`，detached 命中降级 miss；不动 site-packages，上游修复后可退场。
- **Ctrl+C 选区复制优先 + Ctrl+J 发送兜底键**（c569d92, #159）: priority 绑定截胡内建 copy 致选中文本按 Ctrl+C 直接退出——改单一 action 三分支（选区 OSC52 → 忙碌打断 → 空闲 notify 不退出）并补绑 ctrl+shift+c；非 kitty 终端以 Ctrl+J(LF) 兜底 Shift+Enter。
- **退出总结面板超宽内容折行不丢信息**（e7060ba）: 真因是宽度硬编码 60 致 Token 行差 1 格被 `…` 截断——宽度跟随终端列数、超宽改折行保边框，`_display_width` 在 `wcswidth=-1` 时逐字符回退（CJK 不再算错）。
- **复制按钮非安全上下文失效**（afdbc71）: `http://LAN-IP` 访问时 `navigator.clipboard` 为 undefined 同步抛错致降级永不执行——判空 + `execCommand` 降级，双通道失败显 ⚠ 不假播放动画。
- **`WebUIBridge` 改经 `fp_core.api` 导入**（76e317e）: 修 `test_api_surface` 前端导入白名单判红；协议 §5 补列 `LifecycleManager`。
- **三处根因修复**（0d2c266）: `memory_save` 改同目录 temp + `os.replace` 原子写（多实例共写不再半写截断）；reload/webui 门卫判据 `is_processing` → `is_run_active`（不再漏拒工具执行期）；webui `_stamp_cache` 按 mtime 自动改写 `?_t=` 取代人肉 bump。
- **macOS 测试隔离失效**（f6d4799, 6458a2d, #169）: `ext_assets`/style 测试依赖 `XDG_*` 环境变量而 macOS `get_data_dir`/`get_config_dir` 不读——改经模块属性调用 + patch 路径来源函数，单一 patch 点跨平台一致。
- **全新机器/CI 环境自洽**（bf87663）: 根 conftest + 各包 tests/conftest 三层 `setdefault` 兜 LLM key 与 git 身份（runner 全新 HOME 下 87 用例连环挂）。
- **CI: test job 补装 `pytest-asyncio`**（8d2b16f）: 测试矩阵漏登记 async 执行引擎致 215 用例全红。
- **`_refresh_status` 定时器在屏幕卸载瞬间 tick 抛 `NoMatches`**（04d276f 内）: 退出/卸载那一拍直接放弃该拍，消除随机 flaky。

## [0.2.0] — 2026-10-05

### Added

- **唯一接口组（Portal 门面）**（d0870b1, 3f1dca9）: fp-core 新增 `fp_core.api` 单一入口——`events`/`messages`/`session_ops` 原语 + `Portal` 门面，收拢此前散落的内部接口；三前端（fp-terminal / fp-webui / fp-acp）与顶层 `fp` 全部改为经 `fp_core.api` 接入，`test_api_surface.py` 强制导入白名单（唯一接口组协议 §5）。**注意：这是 0.2.0 中版本提升的动因**——消费方依赖下界随之统一为 `fp-core>=0.2.0`（`fp_core.api` 在 0.1.x 不存在）。
- **异步主动范式 — ask_user / background / wait_job**（604717e, 1cc6128）: 分层合规的主动交互与后台任务三件套；ask 结构化契约 v2 覆盖编排 / IO / 三前端全链路。
- **bash 超时默认自动转后台**（736fd9b, 6fc555a）: 超时返回 `job_id` 而非杀掉进程；框架层全工具后台化——`background` 参数 + 10s 超时自动转后台；`list_jobs` 硬性筛选策略，跨会话终态任务不再返回（300ffcc）。
- **注入消息身份协议 `⁂[kind]`**（749fa2f）: 消息分块标注身份，短路（shortcircuit）只认裸文本 user 切块。
- **`fp --headless` 无头驻留模式**（371fda6）: 跳过 logo 与提示符常驻至 SIGINT/SIGTERM，非 TTY 下 stdin EOF 不再导致进程退出（后台裸跑/zeta 名片场景不再依赖 screen/tmux）。
- **Zeta 邻居协议插件**（ce128b0, e588b4d）: 名片发现 / 契约协商（hash+schema 双锁）/ A2A codec / 降级模式，配套四份协议文档。
- **ACP 端对接标准 elicitation — ask_user 带内交互**（a4193e9, `packages/fp-acp/src/fp_acp/server.py`）: `initialize` 读取 `clientCapabilities.elicitation`（`form`/`url` 各自显式声明才算支持）；声明 `form` 时 `ACPIO.ask()` 走标准 `elicitation/create`（form mode —— `options`→`enum`、`suggest`→`default`），`accept` 带内回填 `content.answer`、`decline`/`cancel` 返回空串不伪造作答；未声明或请求失败则**优雅回退**既有 deferred 文本展示。新增 ACPServer 的 agent→client 请求-响应通道（`_send_request`/`_resolve_pending`/`_elicit_form`）。全程标准能力协商，无任何客户端特化。文档：`docs/acp/README.md`；测试：`packages/fp-acp/tests/test_elicitation.py`。
- **`/resume prune` 空会话清理**（`packages/fp-core/src/fp_core/commands/resume.py`, `core/session.py`）: 新增 `SessionManager.prune_empty_sessions()` + `session_trash_dir()`，三条判据（首行是可解析 meta / 正文**没有任何消息行** / 非当前会话）全中才把文件**移动**到 `{DATA}/sessions/.trash/`（不删除，摘要随文件保留、可搬回；`.trash` 不匹配会话文件名模式，扫不进列表）。判据只认「有没有真实消息」，`message_count` 不作数、读不出来即跳过。存量 936 → 803 个会话文件（803 个全部含消息行），133 个 0 长度占位入 trash。
- **fp `-h` 全面更新**（99b480e）: 补齐子命令 / 透传参数 / 示例，修通三个死参数。
- **四层依赖模型落文档 + 检查器 + pre-commit 门禁**（a46512b）: `scripts/check_dep_layers.py` 全量 AST 校验依赖方向（L0 基座 / L1 核心内核 / L2 核心外围 / L3 主仓库 / L4 用户资产），ERROR 拒绝提交。
- **pyright strict 门禁**（e8defd5）: 全仓类型债 115→0，pre-commit 钩子防复发（与 ruff 同级、无放行口）。

### Changed

- **重构（breaking）: 唯一接口组收口**（d0870b1, 3f1dca9）— 详见 Added 首条；下游包依赖下界统一 `fp-core>=0.2.0`，`fp` 的 extras（`fp-webui`/`fp-acp`）同步 `>=0.2.0`。
- **依赖声明补全**: fp-webui 补声明 `websockets>=13.0`（uvicorn 的 WS 握手运行时需要，此前靠环境里碰巧装着）；五包 classifiers 补 `Python :: 3.13/3.14`（`requires-python` 本就 `>=3.11` 无上限）；测试依赖不进 pyproject，登记于 `docs/dev/测试.md`「准备」小节。
- **CI 扩矩阵**（.github/workflows/ci.yml）: quality/新增 test 任务矩阵 `3.11–3.14`，与 classifiers 声明一致（声明的支持面有绿灯背书）；test 任务跑全量 pytest，build 依赖 `[quality, test]`。
- **裁撤 agent_orchestrator 插件 — 编排层隐退**（0323da6）。
- **pyright 目标 Python 版本 3.12 → 3.14**（260e211）。
- **删除遗留死常量 `TASKS_FILE`**（1a9c7b2）；**移除 9 处本机绝对路径、修正贡献指南克隆 URL**（7c2a41b）。
- **文档结构整理**: 设计/验收交付物迁入 `docs/dev/`（61765a5）、任务文件路径据实对齐 `./.fp/tasks.json`（3cc29a8）、清理四处漂移（79bbe51）、同步 Portal 重构补 6 份滞后文档（9715c6d）、贡献指南滞后修正（死安装命令 `pip install -e ".[dev]"`、`import agent` 验证、`core/agent.py` 路径、不存在的 `test_interrupt.py`、测试计数、行宽 100→120）。

### Fixed

- **ACP reload 后 elicitation 能力不再丢失**（7579beb, `packages/fp-acp/src/fp_acp/server.py`）: reload 是 `execve` 重启进程、客户端 stdio 连接不变且**不重发 `initialize`**，此前新实例能力回退默认 → `ask_user` 静默退回 deferred。现将 `initialize` 协商的 `clientCapabilities` 写入环境变量 `FP_ACP_CLIENT_CAPS`（随 exec 继承，载体模式同 `FP_ACP_PENDING_REQ`），新实例构造时恢复，带内 elicit 跨 reload 存活。
- **会话列表两大污染根治：0 长度占位会话 + 摘要缺失只能显示 sid**（29b60db, `packages/fp-core/src/fp_core/core/session.py` 与 `session_ops`/`agent`/`portal`/`subagent_plugin`/`fp_cli`/`app.js` 调用点）: 根因①**可见性是拿占位文件换的**——`/new` `/clear` 的 `clear_session_file`、空会话退出的 `save_and_summarize → update_meta`、`token_usage` 与 subagent `source` 标记都会给尚不存在的文件凭空写一行 meta；根因②**摘要只在切换/退出时生成**——进程被杀或会话未切换过，`summary` 恒空，前端兜底就把 sid 当标题。三层修复：**预防**（空落盘 no-op、`clear_session_file` 无文件即 no-op、`update_meta(create=False)` 标记类写入只改内存、subagent 只收尾已落盘子会话、`save_context`/`save_message` 落盘 user 消息即刷新摘要=随写随更、`save_and_summarize` 不再用空结果抹掉旧摘要）；**展示**（`list_sessions()` 成为唯一展示口径：合并当前会话内存 meta、隐藏全部 0 长度会话、缺失摘要按文件最后一条 user 消息现场回填并写回而不动 `updated`，仍无则给 `(空白会话)`/`(无摘要)` 标签，WebUI 兜底同步改）；**续接**（`_find_latest_session` 优先非空会话，`fp -r` / `/resume latest` 不再落到空占位）。文档同步 10 篇；测试 `test_session.py` 新增 `TestZeroLengthSessionHygiene`（799 passed · pyright strict 0 错）。
- **未知斜杠命令报错返回，不再降级喂给 LLM**（03a3186）。
- **ask 问题块显示时序 — 工具行不再挤占回答区**（fbec2b9）。
- **PluginRegistry.scan 清理残留时保留本代模块**（3d8d8c5）。
- **测试协程泄漏修复 + 噪声测试移除 + 陈旧文档刷新**（b5d2410）。
- **会话切换/新建摘要去 LLM 化等 0.1.14 后续修复**（详见各提交）。

## [0.1.14] — 2026-09-28

### Added

- **生命周期埋点体系——边集契约 + 全链路落点**（74d5d1d, b7025aa, 98c2bdd, 1a59d43, f63b9d1, 0b111df, 8b13c7c）: 钩子枚举 15→49 + journal 关键 dataclass + F1/F3 字段补强；钩子统一为执行型（移除 observe/execute 分类）；入口区 #1–#12、LLM 循环区 #13–#29、工具子机 #30–#44、出口区 #46/#49/#50 与面外 #53/#54 依次落位 `agent.py`；A 类缺口补齐（#6b ON_COMMAND_BLOCKED、#13b ON_CANCEL(stage=loop_top)、`/resume` 落盘）。
- **reload 工具升格为内置扩展**（b63f3a8）: 方案1 contextvar 导线 + handoff 跨进程续接；两段式隔离测试门禁（动态口令校验即焚）。
- **WebUI 光环背景改为可选开关**（eb8fbea）: 顶栏新增 ✨/💤 按钮（`#haloBtn`），关闭时 `#halo-bg` 置 `display:none` 并**停掉 halo 的 requestAnimationFrame 循环**（实测关闭后 0 帧/700ms，开启约 57fps），状态持久化于 `localStorage.webui_halo`（**默认关闭**，省 GPU）；`ui.js` 暴露 `window.setHaloEnabled/isHaloEnabled`，`app.js` 提供 `toggleHalo/applyHalo`，静态资源缓存参数 bump 至 `_t=20260923v9`。
- **任务图(taskmap): task 从线性清单升级为有向图**（fdfbae2）: 新增核心库 `fp_core/taskmap/`（models/store/graph/render/delta）：节点=状态、边=带结果语义的转移（`complete`/`exhausted`/`side_effect`/`blocked`/`partial`/`requires_decompose`），支持「拆图」生长与副作用支线；`TaskMapStore` 单文件 `.fp/tasks.json`（**原子写** + 旧 `{tasks:[]}` **惰性迁移**）；`task_*` 工具 4→6（新增 `task_read`/`task_edit`）。
- **agent_orchestrator 迁入核心**（fdfbae2）: 由 private 插件移入 `fp_core/plugins/agent_orchestrator/`。`agent_dispatch` 支持 `task_id`/`node_id`：worker 输出的 `[taskmap-delta]` 被解析、8 条校验、由编排器**单写者落图**（`dispatch_id` 幂等；outcome 一律落、propose 全有或全无）。黑板收窄为产物归档 `runs`（`{DATA}/runs/`，不随会话擦除）。
- **任务图可视化 + `/task` 控制台**（2f763fe, 694959f）: 新增核心库 `fp_core/taskmap/present.py`（`to_mermaid`/`to_tree`/`to_markdown`——确定性、形状随节点种类、颜色随状态、异常高亮：目标不可达/陈旧锁/环）；`task_system` 新增面向用户的 `/task` 命令（`list`/`show`/`view`/`new`/`approve`/`reject`/`answer`/`pause`/`resume`/`abort`/`clear`），其中**批、答、停**是人特有的权力（交付闸门 / 回应 `blocked` / 自治安全阀）；命令按 `state.io.frontend` 分支——终端出树形文本，其余前端出 md 内嵌 mermaid，**渲染交各显示模块**。webui 引入 mermaid.js 并在 `renderMarkdown` 后处理 `language-mermaid` 代码块（`securityLevel: strict`）。
- **Mermaid 点开预览 + 缩放/平移**（2a27620, c05ff71, 50c05b9）: 单击未缩放的图打开全屏预览浮层（Esc/✕/点空白关闭）；浮层内**滚轮缩放**（卡上与暗背景任意处均可，zoom-to-cursor 锚点，0.2~6×）与**双指捏合缩放**（pointer 双触点追踪，单指无缝转平移）、拖拽平移、双击复位（含暗背景）；**整卡作为变换目标**——底色/边框/阴影随内容平移缩放；卡片配色与内联统一（`#fbfbfb` + `--border` 描边 + brutal 阴影，替代纯白）；消息区内联同享滚轮缩放与平移（已缩放=平移模式）；事件委托挂稳定祖先、状态存 WeakMap，未缩放不劫持文字选择；容器 `overflow` 裁剪修复。
- **宪章（charter）v0.1 与宪章守卫**（d50cc53, 34161ca, 56c6bc7, c0b0a48）: 首次立宪；`scripts/check_charter.py` 把第 0 条从承诺做成 pre-commit 机制；自举索引与文档总索引接入宪章入口。
- **测试**: 新增 `test_agent_orchestrator_plugin.py`（fdfbae2）；重写 `test_task_system_plugin.py`；`conftest.py` 新增数据根隔离 fixture（隔离 fetched/public/private 三来源，防用户插件污染断言）；新增 `test_taskmap_present.py` / `test_task_command.py`（含插件 `ON_INIT` 注册与 `on_unregister` 清理接线）（2f763fe）。

### Changed

- **reload 架构统一到 execve 激活核心**（8a37a97, eb8fbea, 8074ff2, 05d3e40）: 删除原地重建僵尸路径与 webui 同进程 reload，全站统一命令面 `/reload`；`FP_LAUNCH_JSON` 捕获提升为三入口契约（修复 fp-webui 直启 `/reload` 被拒）；启动快照缺失时从 `/proc/self` 精确重建，存量实例可原地热重启。
- `task_system` 插件 2.0.0：`[task]` 提醒改为图摘要（`▶#id 标题 进行:<节点> · 待办:<n> · ❓<n>`）；整体状态机改为 `active`/`blocked`/`delivered`/`completed`/`superseded`。
- `MapStatus` 新增 `paused`（用户暂停，安全阀）；`render_full` 待澄清列表带下标与已答内容（供 `/task answer` 定位）。
- **edit_file 并行禁令 + subagent 超时语义**（2a27620）: `edit_file` 描述明示同一文件并行编辑禁令（防静默丢笔，多处修改须串行用新哈希）；`subagent` `timeout` 缺省/0 = 无限时长，显式正数仅钳下限 10s（原 300~900 钳制移除）。
- **核心提示词精简**（95ab08f）: 移除角色/准则/风格段，保留通用 agent 定位与自举索引。
- README / docs 同步：工具数 14→16；内置命令数 15→16（`/task` 由插件注入）；任务文件格式 v1→v2；内置插件清单增补 `agent_orchestrator`（后未落地，代码中不存在该插件；现行口径为 14 个内置命令 + `/sc`、`/task` 插件注入）。

### Fixed

- **webui 会话切换/新建摘要去 LLM 化**（839c83b）: 删除 create/switch 端点内嵌的 LLM 总结块（"起个5到10个汉字的名字"），改走核心 `save_and_summarize` 统一入口——取最后一条用户消息前 20 字符（`[:50]`→`[:20]` 全链路统一，含 subagent 派生兜底），切换/新建**零 LLM 调用**，消除切换卡顿；空会话保留 `empty_session` 回退；随附文档同步（WebUI手册 8.3、命令参考 /exit、会话模块/会话管理/工具系统）。
- **WS 断连不再终止 agent**（b1b538e）: 会话运行时上提 + 事件重放。
- **F3 工具耗时接线**（01c1a1d）: `latency_ms` 随 RESULT/ERROR/SUPPRESSED/PROPAGATED 出口回填。
- **`switch/create_session` 同步进程级 current_sid**（cfd4a32）。
- **斜杠补全词表惰性重载**（bfb82c5）: `/reload` 后注入的命令立即可见（Tab 补全回归）。
- **taskmap 旧任务迁移状态对齐**（ba7542a）: 迁移时目标节点状态随旧任务状态对齐。
- **`fp ext install` 标准形态落地**（ba715ec）: 按加载器标准形态落地，杜绝命令被目录化无法自发现。
- **测试存量失败清零**（2a27620）: 移除已废弃 `AgentReloader.reload` 原地重建路径测试（防复活断言保留），全量 532 通过 + 1 跳过，无存量失败。

## [0.1.13] — 2026-09-08

### Added

- **LLM 思考模式跨 provider 统一控制**（e8228a2）: `enable_thinking` 意图键按 provider 归一化（deepseek → `thinking:{type}`，qwen/其余保持原生布尔），`reasoning_effort` 透传至请求体顶层；`chat`/`chat_stream` 保留 `reasoning_content` 回传，带 tools 请求回传历史 CoT（DeepSeek v4 官方要求），不带 tools 时剥离省 token；`summarize` 强制关思考避免 API 报错。
- **shortcircuit 退化模式 degenerate**（d4fe2e5）: 删除块内工具调用/返回消息，将带 `tool_calls` 的 assistant 退化为纯文本记录；`protect_callsite` 保护进行中的调用点使 agent loop 不断开，连续纯文本 assistant 逆序合并消除非法结构；命令层 `-d`、工具层默认 mode 改为 degenerate。
- **任务状态机扩展 delivered / superseded**（5b20173）: 状态 3→5，`delivered`=交付待批挂起（LLM 停手等批准，`[task]` 显示 ⏸#N），`superseded`=用户推翻时作废旧交付，消除新旧完成记录叠加混淆；`task_clear` 清终态但不清 delivered。
- **bash 副作用检查**（7251712）: 执行前 BLOCK 高危命令（rm -rf 根/家/当前、pkill、磁盘操作、关机、fork 炸弹等），`force=true` 显式跳过；`timeout` 参数化（1~3600）；取消 WARN 层（事后提示在同步协议下无意义，调用记录本身透明可审计）。
- **插件对称注销 unregister_command / unregister_tool**（a88a5e3）: 插件禁用即清理其注入的命令与工具（文件命令受保护），shortcircuit / task_system 提供 `on_unregister` 成对清理。
- **system_prompt_append 多插件收集与重建重放**（5241cc0 / a41add3）: `apply_system_prompt_append` helper 归一化 str（旧覆盖式）与 `list[str]`（多插件收集），内置示范改 `setdefault().append()` 避免互相覆盖；webui 会话重建路径（新建/切换/恢复）消息组装后重放注入段，修复插件注入跨重建丢失。
- **IOChannel 前端身份标识**（b2e5949）: 新增 `frontend` 字段（terminal/webui/acp/rest），供扩展统一判断运行环境。
- **记忆系统自足性增强**（69bd923）: `memory_save` frontmatter 记录 `created`/`updated`（覆盖保留原创建时间）+ 可选 `hint` 参数存路径/命令等硬事实；`memory_read` 索引行内联 hint（免一次读取）、精确读取展示创建/更新时间、超 30 天未更新附 ⚠️ 过期提醒。
- **resume 会话列表倒序打印**（6db15fb）: 序号从大到小，`[1]`（最新）紧邻提示行，解决 600+ 会话时最新条目被顶出屏幕；`--main` 视图编号基于全量排序池，`[n]` 在两视图指向同一会话。

### Changed

- **LLM 供应点两级结构**（64a265e）: `LLM_PROVIDERS` 由一维 key 改为 `provider → {api_key, base_url, models → {model: 差异参数}}`，激活态收敛为 `ACTIVE_LLM="provider/model"` 唯一引用（取代顶层三键副本）；一供应商多模型不再需复制 key/base_url，同名模型天然消歧。模块加载时回填 `LLM_*` 常量使旧读者零改动，旧扁平格式内存兼容 + `/model` 侧一次性写回迁移，`TEMPERATURE`/`MAX_TOKENS` 回归全局默认语义。
- **`fp docs` 面向 agent 重设计**（ed93b7a）: 默认不再自动调用 xdg-open（曾阻塞工具调用）；空参/help 输出用法，`fp docs <相对路径>` 直接打印文档正文（realpath 越界防护 + difflib 相近文档候选），GUI 打开降级为显式 `--open`。
- **`fp ext` 参数错误友好化**（ed93b7a）: 空参显示完整帮助，错参只输出两行文档引导（去除 argparse 原始 error/usage 噪声）；`list` 各来源行尾打印资产目录绝对路径；子命令改由 main 前置路由（修复 `fp ext -h` 被顶层 argparse 劫持）。
- **shortcircuit 迁移至插件包**（7215600）: `/sc` 不再由 `commands/` 自动发现，改由插件 `ON_INIT` 注入注册，命令实现随插件包走，插件禁用时 `/sc` 一并消失；核心逻辑符号公共化，消除跨模块 cast hack。
- **全项目 pyright strict 类型债清零**（a8bff3c…606d186，18 个提交）: 2840 → 0 errors；5 包补 `py.typed` 标记；覆盖 core/prompts/tools/commands/plugins/cli/webui/acp/terminal 各层，`TypedDict` 精确 schema 去 `Any`。
- **工具调用显示优化**（9a5684d）: 参数改为每行一个，嵌套结构展开上限 400→4000。
- **bash 大输出预览结构化**（664e643）: 由「仅头部 200 字符」改为「头部 + 尾部 + stderr 摘要 + 行数统计」，避免漏掉通常在尾部/err 的关键信息。
- **工程卫生**（e860372）: 删除 `PROGRESS.md`（过程脚手架不应进 git 跟踪）。

### Fixed

- **task_update 永远匹配不到任务**（4b2173d）: `store.update` 用 `t.id == task_id` 严格比较，LLM 常把整数 `task_id` 序列化为字符串（`"2"`）导致恒 False，连带 `task_clear` 显示「没有已完成」；改为 `int()` 归一化 + 字符串兜底的双层宽容匹配。
- **任务管理语义与容错**（664e643）: `task_clear` 描述去除虚假的「更新 ID 序列」并返回被清明细；`task_update` 找不到任务给出补救提示；`store.load` JSON 损坏时告警 + 备份原文件（不静默清空），单条坏数据跳过保留好条目。
- **bash 在 dash 下的 Bad substitution**（6b689a6）: Linux 分支由 `create_subprocess_shell`（走 `/bin/sh`=dash）改为 `create_subprocess_exec(find_bash())`，根除 `${var:0:6}`/`[[ ]]`/heredoc 返工。
- **危险命令拦截器误拦与漏报**（6b689a6）: 命令位锚定 + 引号字面量剥离 + `rm` 危险目标收紧，引用性文本不再误拦，`sudo mkfs`/`shutdown` 等漏报兜住。
- **配置读取浅合并压制显式值**（e8228a2）: 兜底默认不再覆盖 model 级显式 `extra_body` 配置。
- **edit_file 缺参报错无引导**（6b689a6）: `ParamSpec.error_hint` 补「先 read_file 取哈希」提示。
- **测试跨用例状态污染**（6b689a6 / a23c752）: conftest autouse 还原 config 模块级 `LLM_*` 出厂常量，拦截 `set_active_llm_state()` 泄漏；`test_shortcircuit` 消除 7 处 `Any` 类型 warning。
- **`/model` 幽灵组件误报**（69bd923）: 实为 fp-ext 分发的用户级扩展命令而非仓库内置，`test_no_ghost_components` 增 `EXT_CMDS` 白名单消除 5 处误报。
- **memory_read_plugin.py 末尾重复残句**（69bd923）: 潜在语法错误清除。
- **配置优先级注释与实现不符**（507aa8f）: 修正为 config.json > 环境变量 > 默认值。
- **agent 提示词自举段新增 ext 资产说明**: `fp ext` 三来源（fetched/public/private，private 胜出）+ `list`/`info` 查询入口，agent 可自助定位扩展资产文件。
- **shortcircuit 迁移至插件包，命令层清空**: `/sc` 命令不再由 `commands/` 自动发现，改由 shortcircuit 插件在 `ON_INIT` 通过 `register_command("sc", command)` 注入——命令实现随插件包走（`plugins/shortcircuit/{core,command,plugin}.py`），`commands/shortcircuit.py` 删除；插件被禁用时 `/sc` 一并消失。核心逻辑符号公共化（`scan_components`/`degenerate`/`shortcircuit`/`parse_args`/`format_components_display`），插件层消除跨模块 cast hack；命令系统新增「插件注入命令」注册路径说明。

## [0.1.12] — 2026-08-04

### Added

- **`fp ext` 扩展分发系统（阶段一）**: 新增 `new`/`init`/`promote`/`demote`/`share`/`remove`/`fetch`/`install`/`info`/`list` 全命令体系，资产全生命周期管理；单仓库模型——promote 复制快照、share 全权管理 public 仓库（#42f9ad2, #a2eea4e）
- **promote/demote 移动模型 v3**: 分享=移动，全局单一版本（#b6d41f2）
- **三来源资产扫描**: option 命令支持 fetched/public/private 三种来源，自动去重（#af85c2c）
- **subagent 会话摘要与来源标记**: 子任务会话自动生成摘要并标记来源，支持 `/resume --main`（#d586b7f）
- **自举手册 `docs/self`**: 新增 agent 自举索引，提示词升级为"通用问题解决者 / 眼光长远 / 合作者姿态"（#bdf02dd）
- **文档同步门禁工具链**: 代码变更→文档跟进提醒（pre-commit 钩子 + skill 触发）+ 盲区审计 `--audit`（#86abc06, #bb1c965）
- **防漂移测试**: 文档一致性校验测试纳入 CI 门禁（#a37ab86, #3c2e00e）
- **fp ext 操作指南**: 新增完整使用文档（#adbe1db）

### Changed

- **fetch/install 两级抽象**: fetch 拉仓库扫描全部资产，install 提取资产本体（#693454f）
- **终端输入历史脱离资产库**: 历史记录迁移至 `terminal/`，废弃 MEMORY_DIR（#7a2837b）
- **默认 manifest 增加 license**: new/init 生成 GPL-3.0（copyleft 传染协议）声明（#9f88f55）
- **DOC_RULES 精细化**: 变更类型分层 + 模块精准映射 + 消除冗余（#12aacb5）
- **测试覆盖提升**: 修复过时断言，薄弱模块覆盖 41%→59%；pyright 60 错误清零（#2acd527, #5655d6f）
- **文档一致性修正**: 会话管理 / 命令参考 / 资产分发文档同步至最新代码行为（#67e4c25, #12f984c）

### Fixed

- **remove 精准删除 fetched 资产**: 按 registry 删除本体 + 识别孤儿资产，不误伤同名 public/private（#3b45d47, #e2fd0fc）
- **share 前置校验与幂等**: 资产须在 public + 分享仓库须有 fp.ext.json 清单 schema（#27834ef, #b469456）
- **资产查找支持 manifest 语义名**: 修复 list 不过滤 `__pycache__`（#ba3d7f3）
- **流式 usage 事件只发送一次**（#c5d88d0）
- **bash 工具防孤儿进程泄漏**（#0e49dbc）
- **ruff format 排除 markdown**: 统一本地与 CI 检查范围（#36c0e6b）

## [0.1.11] — 2026-07-31

### Added

- **`fp docs` 命令 + 离线文档随包分发**: 文档随包安装，支持 `fp docs` 直接查看，并接入 CI 发布流程（#4596aaa）
- **WebUI 快捷命令菜单**: 支持多级补全，命令面板数据源统一为后端动态接口（#333f194, #e686c6b）
- **WebUI 服务器日志改良**: 启动显示局域网地址，访问日志脱敏（#6bd1b32）
- **终端显示全面升级**: 工具调用覆盖思考、JSON 格式化 + 项目级截断、亮青 prompt、去双重横幅、输入块青色隔离线（#5fb8e8b, #e4fafd9, #2ee0844）

### Changed

- **rebrand: Five Pebbles/五块卵石 → FP**: 全仓库品牌更名，与 Rain World 角色切割（#b12fe98）
- **edit_file v3 — 哈希注册表 + 纯字符串替换**: 核心编辑工具升级，引入文件哈希注册表与陈旧检测，替换行号模式（#8cfe956）
- **core 四项改进**: 联合身份哈希 / ToolSpec 单一数据源 / 清理注册表 / 移除 bash 清扫（#5ec6dc7）
- **agent 提示词重构**: 精简为紧凑的角色/准则/风格结构，新增自举小节改用 `fp docs` 获取文档，弱化源码自修改；移除运行时状态信息的 system prompt 注入（#2414fe4, #63ee5d9, #6e5179d）
- **WebUI 重构**: 拆分 index.html + UI 全面升级 → 光环背景系统 + 混沌动画 + 登录页重构 → 精简装饰层恢复洁净基底（#e240ee5, #0fb4f3c, #5efffcb）

### Fixed

- **WebUI /reload 后 I/O 失效的根因修复**（#6901220）
- **安全加固**: 防御性过滤 system 消息污染、修复 WS 握手日志泄露 token 明文、expose 横幅清理（#ccbef33, #b6e1869, #cd76f9e）
- **会话摘要补齐**: 统一生成逻辑，修复 /resume 和 /reload 摘要缺失（#a095255）
- **Qwen API 流式响应 usage 字段丢失**（#53c066c）
- **终端**: 并行工具调用串行化输出、思考残留清理、_FP_SILENT 导入路径修复（#8b44298, #b0091f3）
- **`fp docs` 位置参数破坏子包参数透传**（#2c6610e）

## [0.1.10] — 2026-07-27

### Added

- **端到端流式输出管道**: 打通 LLM 调用层流式数据管道，配合 `rich.live.Live` 实现流式 Markdown 实时渲染，思考过程流式清除显示，终端体验全面升级（#7662567, #1055850, #47e267c）
- **`fp --update` 自动更新**: 新增 CLI 入口参数，支持一键自动更新到最新版本（#e78dfaa）
- **edit_file v2 — 行号替换模式**: 核心工具升级，新增行号定位替换、文件哈希陈旧检测、精简 22% 代码量（#d1d990b）

### Changed

- **权责重划 — 终端代码迁入 `fp-terminal`**: 将终端相关代码从 `fp-core` 迁移至 `fp-terminal`，职责边界更清晰（#750e25d）
- **启动 LOGO 替换为动态扫描光带**: 告别静态文字，改用动态光带动画作为启动面板，视觉冲击力更强（#25e3c8e）

### Fixed

- **流式降级状态正确显示**: 流式模式不显示 spinner，非流式降级时正确切换回 spinner 提示（#2c177bd）
- **`think()` 配色使用 rich Style 替代 ANSI 转义**: 修复在 rich 布局中 ANSI 转义序列配色失效的问题，正确渲染主题配色（#c2c71d6）
- **修复命名碰撞导致的类型错误**: 消除因模块间命名冲突引发的运行时类型错误（#6e87829）



## [0.1.9] — 2026-07-14

### Added

- **Token 用量追踪系统**: LLMService 返回 `LLMResult(message, usage)` 统一携带 token 用量；新增 `token_tracker` 模块管理调用统计；`shutdown_panel` 展示 `↑prompt ↓completion` 及缓存命中率；新增 `/token` 命令实时查看当前会话用量（#12666b6）
- **多智能体基础设施 — 角色系统**: Agent 新增 `role` 参数，支持按角色覆盖 system prompt、切换 LLM 模型/温度、工具白名单过滤。角色与 agent 实例分离，为 AgentPool 铺路（#55d0109）
- **动态命令注册**: 新增 `register_command()` 函数，供生命周期插件动态注册命令，支持别名与冲突检测（#55d0109）
- **热重载引擎 `AgentReloader` + `/reload` 命令**: 支持运行中热重载扩展代码，无需重启进程（#5d6de2c）
- **`/option` 命令**: 统一管理三种扩展机制（插件/命令/工具），支持编号操作和目录型插件的 enable/disable（#ebbfa98, #6ab0186, #49e78c9）
- **工具并行执行**: Agent 工具调用阶段支持并行执行多个工具，配合 `ON_TOOL_ERROR` 钩子增强容错（#c843ac3）
- **shortcircuit 工具 + 默认 crop 模式**: 新增 shortcircuit 独立工具，默认 crop 模式减少 token 消耗（#d1d5d7e）
- **CLI `--version` 参数**: 显示 `fp` 版本号后退出（#8f9a7d0）

### Changed

- **Agent 上帝类剥离**: 创建 State 大通道接口，将状态管理职责从 Agent 解耦，修复 7 项耦合问题（#ef466f5, #7710bec）
- **核心工具迁移至 `tools/` 包**: `compact`/`back`/`shortcircuit` 等策略逻辑从 core 迁移到命令层，完成工具从 core 到 tools 的完整迁移（#9de5c6e, #a9e98de）
- **`tools/plugins/` → `tools/extensions/` 语义重命名**: 消除"插件"与"扩展"的概念混淆，使类型层次更加正交（#79a9cd2）
- **旧 task 工具重构为生命周期插件**: 任务系统从独立工具转型为插件化的生命周期钩子，同步更新文档（#b3d06a3, #e3e4970）
- **移除旧 `model` 命令，新增 `/new` 命令**: 统一会话创建入口，修复 webui 会话切换（#53af2e1）
- **移除 IOChannel 废弃方法**: 清理 `hint`/`item` 等过期接口（#1ead158）
- **清理弃置类死代码**: 移除不再使用的类定义（#3b751ac）
- **清理过时的项目本地记忆文件**: fp-memory 遗留文件统一清理（#2d4c81c）

### Fixed

- **`/reload` 热重载后 Agent 引用未交换（严重）**: 热重载后请求仍走向已 shutdown 的旧 Agent，修复为正确交换引用（#bbce65a）
- **热重载后目录插件子模块残留导致钩子丢失**: 修复模块热替换时子模块对象未被清除的问题（#b2deff7）
- **清理 `sys.argv` 防止子包 parser 被顶层参数阻塞**: `fp` 入口未清理 `sys.argv`，导致 argparse 被子包调用时误读顶层参数（#339024c）
- **全项目类型错误修复**: 消除 mypy/pyright 零告警，覆盖 26+ 处类型问题（#a5f6e4a, #3d8d939）
- **多轮 LLM 调用时 `CLIIO._streamer` 为 None 导致崩溃**: 修复流式输出在第二次 LLM 调用时的空指针崩溃（#4657599）
- **显示层异常误报为 API/LLM 错误**: 修复 display 模块内异常被错误归类的问题 + 3 项残留 bug（#9d09513）

## [0.1.8] — 2026-06-26

### Added

- **项目原则文档**: 新增 `docs/项目原则.md`，记录关键架构决策与设计约束（如"先改 AST 后落地"、"零全局状态"、"外置扩展优先"），作为后续开发与评审的契约依据
- **`.fp/` 纳入版本管理**: 将 Agent 本地记忆目录加入 `.gitignore`，允许每个项目仓库独立维护本地 `.fp/` 而不被误提交

### Changed

- **记忆系统重构（双根树 + 三层结构）**: `memory_save`/`memory_read` 全新接口，按 root（`~/` 全局 / `./` 本地）、category、name 三层寻址；`prompt_builder` 索引从平铺改为分类分组显示，行数从 79+ 压缩至约 25 行，语义明确；记忆搜索支持跨分类全文检索；19 个 skill 文件统一整理（#74b9aaa）
- **shortcircuit 提炼提示词重写**: 从"重述对话"改为"第一人称操作日志"风格，新增 8 条结构化规则（保留关键产出、信息密度优先、过程精炼结果展开等），`max_tokens` 从 10000 调整为 8192，压缩质量显著提升
- **命令输出统一为 Markdown 单一通路**: 所有 15 个命令的 `execute()` 统一返回 Markdown 格式字符串，terminal 用 rich 渲染、webui/acp 各自消费，消除前端重复显示与双路输出的不一致问题（#71927ab）
- **工具钩子升级为 transform 型**: 工具执行阶段的 4 个钩子（`before_call`/`after_call`/`before_add_msg`/`after_add_msg`）升级为 transform 模式，支持拦截、修改返回值和人工审核流程
- **resume 命令重构**: 支持纯数字序号 → session ID 映射、Markdown 特殊字符转义、无参数时默认执行 list，提升交互流畅度
- **提示词与压缩策略优化**: 补充上下文管理提示词，优化压缩时机与策略，降低 token 消耗

### Fixed

- **shortcircuit 块重建乱序（严重）**: `#/sc N` 只对最后一个块生效——根源是 `shortcircuit()` Step 3 重建时递增遍历 user_idx，但最新块选中后 i 已越过老块的 user_idx，导致较早的块被跳过未压缩。修复：Step 2 处理前对 indices 按 user_idx 升序排序
- **WebSocket 协议空字段导致回复不渲染**: `llm_end` 事件收到 content 但未传递给前端；`done` 事件缺少 `final_content` 渲染入口，回复全部不显示；同步清理了永不触发的 `response` 分支死代码。附：修复 ACP 工具输出双倍行距问题
- **`process()` 缺失 io 上下文（安全隐蔽）**: CLI 调用 `process(msg)` 不传 io 参数时 `_current_io` 为 None，审计插件 `get_current_io()` 返回 None 后静默放行，拦截完全失效。修复：`_current_io.set(io or self._default_io)` 确保各通道统一路径

## [0.1.7] — 2026-06-20

### Fixed

- **空 session 文件爆炸**: `save_context()` 在 msg_count=0 时跳过文件创建，修复 Agent 初始化后未 process 就 shutdown 产生空 JSONL 文件的问题（153/385 个会话为空，占比 ~40%）

## [0.1.6] — 2026-06-20

### Added

- **PyPI 版本自动检测**: 每次运行 `fp` 时后台线程查询 PyPI JSON API，检测 fp-agent/fp-core/fp-terminal/fp-webui/fp-acp 五个包是否有新版本，发现即提示
- **`/sc` 命令**: 新增短路命令 `/sc`（Short Circuit），一键压缩已完成的对话连通块（连续 closed 消息），提升长会话可读性
- **编号前缀统一**: `/sc` 输出中任务编号使用 `#ID` 前缀，与 display 格式保持一致

### Changed

- **彻底铲除旧技能系统**: 删除 `skills/` 目录全部残留文件及 9 篇文档中对该系统的引用，完成向插件体系的迁移
- **`/sc` 命令主名**: 命令名改为简短 `sc`，移除冗余 aliases
- **`/sc` 范围压缩**: `@M-@N` 格式的连续范围合并为单一压缩符号 `~`

### Fixed

- **`/sc` refiner 数据重复**: 修复 refiner 过程中多次读取导致的数据重复问题
- **`read_file` 截断**: 添加默认截断行为（200 行），防止超大文件一次返回撑爆上下文
- **bash 混合输出策略**: 小输出直接返回，大输出（≥3K）自动保存文件+预览，避免终端缓冲区溢出

## [0.1.5] — 2026-06-17

### Added

- **自举内部文档**: 新增 `fp_core/_self_docs.py` 模块，包含 12 个章节的结构化架构知识（系统概览/生命周期/插件/命令/工具/技能/会话/自修改/配置/LLM抽象/主循环流程图/GitHub资源指引），`pip install fp-core` 后即用，提供 `find_tool()` / `find_command()` / `find_hook()` / `get_summary()` 等辅助函数
- **插件管理技能**: 新增 `plugin_management` 技能，通过重命名文件实现插件的启用/禁用

### Changed

- **docs**: 重命名 `plugins.md` → `文件命名约定.md`，新增四类扩展（插件/命令/工具/技能）对比表
- **docs(plugins)**: 插件输出示例统一使用 `display.info()` 替代 `print()`
- **skills(subagent)**: 精简技能描述，去除冗余内容
- **history**: `print()` 输出改为 `display.info()`/`display.item()`，静默模式下不泄漏输出
- **history**: 命令执行结果返回给 IDE 调用方而非仅打印到终端

### Fixed

- **core**: `rebuild_context()` 改用 `reset()` 替代 `set_system_prompt()`，修复上下文重建时历史残留导致的 prompt 错乱
- **core**: 核弹退出 (`exit!`) 不再残留会话文件
- **subagent**: 真正的静默模式 — 抑制 spinner / LLM 流等 UI 输出，工具结果纯文本化
- **acp**: 改用 `rawInput`/`rawOutput` 符合 ACP v1 规范
- **acp**: 修复并发 prompt 防护、session_id 快照、session-ping 等竞态问题
- **acp**: 修复取消失效、崩溃恢复、毁灭命令过滤等边缘情况

## [0.1.4] — 2026-06-16

### Changed

- **docs**: 快速开始文档初始化方式从"自动生成"改为显式 `fp --init` 命令，CLI 参数列表补全 `--init` 条目

### Fixed

- **config**: `init_config()` 写入 `config.json` 前递归创建父目录，修复配置目录不存在时 `FileNotFoundError` 崩溃（"爷目录不存在"问题）
- **platform_utils**: `find_bash()` 加模块级缓存避免重复扫描 PATH；WSL 空壳 bash 启动器检测（文件大小 + FileDescription）；`BASH_PATH` 配置优先级提升（`config.json` > PATH）；`ansi_supported()` 替换 `colorama` 为 Win32 `GetConsoleMode` API
- **tools/core**: cmd.exe 回退降级时先 `chcp 65001` 切换 UTF-8 代码页；UTF-8 解码出现 `\ufffd`（替换字符）时以 locale 编码重试
- **tools/python_plugin**: 子进程设置 `PYTHONIOENCODING=utf-8` 环境变量，防止 GBK/cp936 locale 下 Unicode 字符解码崩溃

## [0.1.3] — 2026-06-15

### Added

- **跨平台兼容框架**: 新增 `fp_core/platform_utils.py` 模块，统一检测平台类型、定位 Git Bash、适配路径格式
- **Windows 自动路由**: `tools/core.py` 在 Windows 上优先使用 Git Bash 执行命令，无 Git Bash 降级为 `cmd.exe` 并通知 LLM

### Changed

- **路径系统**: 替换全部 6 处硬编码 XDG 路径引用，使用 `platform_utils` 动态适配 Linux/macOS/Windows
- **文档**: 更新 6 份文档，要求 Windows 用户安装 Git for Windows

### Fixed

- **webui**: 修复 `os.chmod` 在 Windows 上不支持的兼容性问题

## [0.1.2] — 2026-06-15

### Fixed

- **版本格式**: `bump_docs.py` 正则改为 `v?[\d.]+`，兼容无 `v` 前缀的版本号
- **文档同步**: `bump_docs.py` 替换后不再残留 `v` 前缀，与 setuptools-scm 保持一致

## [2.0.0] — 2026-06-07

### 🎉 重大重构：生命周期驱动的 Agent 框架

#### 新增

- **生命周期系统**：重构项目为基于 `LifecycleManager` 的插件化架构，23 个生命周期钩子覆盖全流程
  - 初始化阶段：`ON_INIT`, `ON_CONFIG_LOADED`
  - 消息处理：`ON_MESSAGE_RECEIVED`, `ON_MESSAGE_PARSE`, `ON_MESSAGE_FILTER`
  - 执行阶段：`ON_BEFORE_THINK`, `ON_THINK`, `ON_AFTER_THINK`
  - LLM 交互：`ON_BEFORE_LLM_CALL`, `ON_LLM_CALL`, `ON_AFTER_LLM_CALL`
  - 响应阶段：`ON_BEFORE_RESPONSE`, `ON_RESPONSE`, `ON_AFTER_RESPONSE`
  - 工具执行：`ON_TOOL_SELECT`, `ON_TOOL_CALL`, `ON_TOOL_RESULT`, `ON_TOOL_ERROR`
  - 资源管理：`ON_SHUTDOWN`, `ON_CLEANUP`
- **插件自动扫描**："文件即开关"机制，通过文件系统命名约定控制插件启停
  - `name.py` → 启用，`name.py.disabled` → 停用，`_name.py` → 跳过
- **通知插件**：监听 lifecycle 事件，支持桌面通知和声音提醒
- **非流式调用 Spinner 动画**：LLM 响应等待期间显示旋转动画
- **`exit!` 核弹级退出命令**：强制退出而不保存会话

#### 修复

- **Ctrl+C 中断修复**：`signal.signal()` + `_stream_chat` CancelledError 优雅捕获
- **跨平台加固**：signal handler 双保险机制（`all_tasks` + 全局标志）
- **Pylance 类型错误清零**：25 errors → 0，全项目类型安全
- **人称视角混淆**：新增【自我认知规则】，修复第三人称/第二人称混淆
- **`_stream_chat` 非流式化**：修复未绑定变量警告

#### 重构

- **LLM 客户端重构**：外置 `llm/` 模块移至 `fp_core/core/llm_client.py`
- **`_stream_chat` 逻辑重构**：移除流式中间态，统一为整体返回
- **工具系统增强**：改进异常处理和字符串替换验证

### 依赖变更

- `httpx` → 核心依赖，替换 openai SDK
- 新增：`rich`, `wcwidth`（终端显示）
- 新增：`ddgs`（DuckDuckGo 搜索）
- 新增：`prompt_toolkit`（交互式 CLI）
- 新增：`PyYAML`（技能配置解析）

---

## [1.1.0] — 2026-06-01

### 新增

- **Subagent 派遣系统**：支持创建独立子 agent 执行离线任务，含输出契约（静默/调试/格式控制）
- **自我认知规则**：修复 agent 人称视角混淆，所有自言自语句强制使用第一人称
- **工具系统增强**：
  - `web_search` — DuckDuckGo 搜索
  - `web_fetch` — 网页内容抓取
  - 异常处理和字符串替换验证加强

### 修复

- `memory_save_plugin` 参数获取问题
- 自动驱动功能导致的问题（已注释）

### 变更

- 任务系统完全解耦为自包含插件
- 颜色/样式/截断配置移至 `~/.config/fp/config.json`

## [1.0.0] — 2026-05-28

### 重大变更：自实现 LLM 客户端

#### 新增

- **自实现 HTTP 客户端** (`fp_core/core/llm_client.py`)：替换 `openai` SDK，减少外部依赖
- **`display.py` 显示模块**：6 类输出函数 + Spinner + LLMStreamer
- **`<think>` 标签提取**：自动从 LLM 响应中提取 reasoning_content
- **配置管理系统**：三级优先级（JSON > 环境变量 > 默认值）
- **Rich 终端渲染**：替换自定义 Markdown 渲染，支持语法高亮和彩色输出
- **压缩功能**：对话历史智能压缩，控制 token 占用

#### 变更

- 全部 `print()` 替换为分类输出函数
- 配置从硬编码迁移至 `~/.config/fp/config.json` 文件管理

#### 修复

- 25 个 Pylance 类型错误全部修复
- 上下文持久化和工具调用处理重构

## [0.1.0] — 2026-05-27

### ✨ 初次发布

- FP 智能体基础框架
- 基于 openai SDK 的 LLM 客户端
- 基础对话历史管理
- 记忆管理模块 (`memory.py`)
- 技能系统 (`fp_core/skills/`)
- 工具调用系统 (`fp_core/tools/`)
- 命令系统 (`fp_core/commands/`)
- 对话修复与智能压缩

---

## 发布历史

| 版本 | 日期 | 摘要 |
|------|------|------|
| 0.3.0 | 2026-12-27 | addon 体系落地（ext 第四类资产 + webui 内化宿主 + host.emit 推送 + server 热重载 + 🧩 热开关） + 服务端工具接入（DeepSeek web search 模型自主触发，四包显示层同步） + 模型能力下沉内核（portal.run.set_model / model_changed） + 多模态 message.content parts 列表 + 单实例单轮闸门（修「回复完又继续回复」写坏会话） + WebUI 首屏去 CDN（vendor 自托管 + mermaid 懒加载，全量测试 >18min→300s） + zeta 已读回执与主循环活性探针 + 插件扫描不再 exec 验证脚本 / reload 环境复位 + **许可证 MIT → MITNC-1.0（Source-Available，非 OSI；排除 Anthropic 及其自动化管线，商业使用本身未被禁止——使用条款变更）** |
| 0.2.3 | 2026-11-21 | ACP 编辑器接入补齐 v1 稳定面（会话级 MCP 隔离 / 上下文改写通知 / 会话淘汰 / resume+delete / locations.line / 思考流 / configOptions / usage） + cwd 下沉为会话属性（多会话并存）+ WebUI 前端 ESM 四层重写（零构建）+ 指认式报障（core/diag 诊断环 + 长按冻结落 filehub） + WebUI 文件收发枢纽 filehub/inbox·outbox + shortcircuit 参数压到 action+target（BREAKING）+ wait 形忙实等 / alarm / peer_send(require) 三态 + token 用量每轮落盘 + 空闲泵并入末条 tool（缓存前缀零损失） |
| 0.2.2 | 2026-11-01 | 会话关键词索引与正文检索（`/resume` 按词筛选 + `-f` 正文搜索，`/find` 并入后删除）+ TUI 全键盘可达与可配置键位面板（ThinkCard 思考流）+ `ToolPlane` 工具面 API 与 `definition_filter` + WebUI Canvas 光环与思考栏流式修复 + 上下文改写后前端/消息区一致性对账 + LLM 超时与重试接线 |
| 0.2.1 | 2026-10-12 | 记忆树系统 + Textual TUI 输入架构（多行输入/外观面板 Ctrl+T/工具折叠卡）+ Windows 移植硬门禁（#170）+ WebUI 消息全量 ws 事件化 + 首跑配置向导 + 记忆收编单一插件 |
| 0.2.0 | 2026-10-05 | 唯一接口组 Portal 收口（中版本提升）+ 异步主动范式 ask/background/wait_job + Zeta 邻居协议 + ACP elicitation + 依赖声明与 CI 矩阵补齐 |
| 0.1.14 | 2026-09-28 | 生命周期埋点 49 钩子全链路落点 + reload 统一 execve 激活 + 任务图重构与 /task 控制台 + 宪章守卫 |
| 0.1.13 | 2026-09-08 | LLM 供应点两级结构 + 思考模式统一控制 + shortcircuit 退化模式 + 任务状态机扩展 + bash 副作用检查 + 全项目类型债清零 |
| 0.1.12 | 2026-08-04 | fp ext 扩展分发系统 + 文档同步门禁 + 测试覆盖提升 + 多项修复 |
| 0.1.11 | 2026-07-31 | rebrand→FP + fp docs 离线文档 + edit_file v3 + WebUI 重构与安全修复 + 终端显示升级 |
| 0.1.10 | 2026-07-27 | 端到端流式输出 + fp --update + edit_file v2 + 终端权责重划 |
| 0.1.9 | 2026-07-14 | Token 用量追踪 + 角色系统 + 热重载引擎 + 工具并行 |
| 0.1.8 | 2026-06-26 | 记忆系统重构 + shortcircuit 提示词重写 + 命令输出统一 |
| 0.1.7 | 2026-06-20 | 修复空 session 文件爆炸 |
| 0.1.6 | 2026-06-20 | PyPI 版本检测 + /sc 命令 + 旧技能系统清理 |
| 0.1.5 | 2026-06-17 | 自举内部文档 + 插件管理技能 + 多项修复 |
| 0.1.4 | 2026-06-16 | 待补充 |
| 0.1.3 | 2026-06-15 | 待补充 |
| 0.1.2 | 2026-06-15 | 待补充 |
| 2.0.0 | 2026-06-07 | 生命周期驱动的 Agent 框架重构 |
| 1.1.0 | 2026-06-01 | Subagent 派遣系统 |
| 1.0.0 | 2026-05-28 | 自实现 LLM 客户端 + 显示模块 |
| 0.1.0 | 2026-05-27 | 初始版本 |
