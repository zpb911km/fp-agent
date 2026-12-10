"""
IO 通道抽象 — 解耦 CLI / WebUI 的输入输出

架构：
  ┌──────────────┐    命令层使用      ┌──────────────┐
  │  命令/Agent  │ ──────────────→   │  IOChannel   │
  │  (业务逻辑)   │ ←──────────────  │  (抽象协议)   │
  └──────────────┘                  └──────┬───────┘
                                           │
                              ┌────────────┼────────────┐
                              ▼            ▼            ▼
                         ┌────────┐  ┌──────────┐  ┌────────────┐
                         │ CLIIO │  │WSIO      │  │ 测试 Mock  │
                         │(term) │  │EventBus  │  │  (注入用)  │
                         │       │  │+ Queue   │  │            │
                         └────────┘  └──────────┘  └────────────┘

职责：
  - info/warning/error: 输出各类级别文本消息
  - thinking_start/stop: LLM 思考中的动画/状态指示
  - stream_think: 流式输出 LLM 思考过程 token（灰色）
  - stream_write/end: 流式输出 LLM 回复内容
  - tool_call/tool_result: 显示工具调用和结果

CLIIO 实现已在 fp-terminal/packages/fp_cli/cli_io.py 中。
"""

import asyncio
import uuid
from typing import Any

from fp_core.core.events import EventBus


class IOChannel:
    """
    IO 通道抽象基类。

    命令和 Agent 内部方法通过此接口与用户交互，
    不直接依赖 input() 或 display 模块。
    """

    # 前端身份标识。子类覆盖：
    #   CLIIO → "terminal" / WebSocketIO → "webui" / ACPIO → "acp"
    # 供扩展（命令/插件/工具）判断运行环境，避免各自 hack 检测。
    frontend: str = "unknown"

    # ── 文本输出 ─────────────────────────────────────

    def info(self, text: str):
        """输出信息"""

    def warning(self, text: str):
        """输出警告（黄色）"""

    def error(self, text: str):
        """输出错误（红色）"""

    # ── 思考动画（Spinner） ──────────────────────────

    async def thinking_start(self, streaming: bool = False):
        """开始思考动画

        Args:
            streaming: True 表示后续会通过 stream_write/think 流式输出 token，
                       此时不应显示 spinner（token 本身就是进度指示）；
                       False 表示非流式（如 backward compat），应显示 spinner。
        """

    async def thinking_stop(self):
        """停止思考动画"""

    # ── 流式输出（LLMStreamer） ──────────────────────

    def stream_think(self, token: str):
        """写入思考过程 token（灰色/着色）"""

    def stream_write(self, content: str):
        """写入流式内容片段"""

    def stream_end(self):
        """结束流式输出"""

    def round_committed(self):
        """本轮流式正文已写入对话 transcript（默认无操作）

        与 `stream_end` 的分工：`stream_end` 只表示「不再有 token 了」，此后
        agent 还要过生命周期门、可能被插件改写、最后才 `add_assistant_message`，
        中间有若干 await（`drain` 等）。**在那之前作废在途累计是不对的**：正文
        既不在 transcript 里、也不在累计里，重连快照会整段丢失（历史症状正是
        「内容凭空少一段」）。所以累计只在这里——正文确实进 transcript 之后——
        作废，否则快照又会把同一段正文算两遍。
        """

    def stream_reset(self):
        """异常恢复：强制重置流式输出状态（默认无操作）"""

    async def drain(self) -> None:
        """等待「已排队但未落地」的输出全部发送完毕（默认无操作）。

        为什么需要：本类通道多为**异步投递**（WebSocketIO 的 _pub 是
        `ensure_future`，见下），调用方把 token 交出去的那一刻它们只是"排队"。
        若调用方紧接着用**同步落地**的通道发布收尾事件（EventBridge 的
        llm_end 就是 `await publish`），收尾事件会越过还在排队的 token 先到达
        前端：实测真机帧序曾是 `llm_end → done → thinking_content → chunk →
        stream_end`，前端只能把迟到的正文并进"当前轮"，跨轮时就成了同一条
        回复显示两次。由生产者在自己交棒前 `await drain()`，可把顺序钉成
        逻辑顺序（token → stream_end → llm_end → done）。
        """

    # ── 工具调用展示 ─────────────────────────────────

    def tool_call(self, name: str, args: dict[str, Any]):
        """显示工具调用"""

    def tool_result(self, result: str):
        """显示工具执行结果"""

    # ── 服务端工具展示（服务端已执行，仅透传展示） ─────────────

    def server_tool_call(self, queries: list[str]):
        """显示服务端工具调用（如服务端搜索的查询词列表）"""

    def server_tool_result(self, sources: list[dict[str, Any]]):
        """显示服务端工具结果（来源列表：title/url/snippet）"""

    # ── 交互式输入 ───────────────────────────────────

    # ask 语义标记（子类覆盖）：
    #   False = 同步阻塞等待回答（CLI / WebUI）
    #   True  = 无带内回复通道：ask() 把问题**展示**给用户后立即返回 ""，
    #            回答将作为用户的下一条消息在新轮次到达（ACP）。
    # _ask_user 据此区分"用户未回答(空)"与"deferred 已展示待下轮"。
    ask_deferred: bool = False

    async def ask(
        self,
        prompt: str,
        *,
        options: list[str] | None = None,
        suggest: str = "",
        ask_id: str | None = None,
    ) -> str:
        """向用户提问，获取文本回复（结构化契约 v2）

        Args:
            prompt: 问题文本（清晰、自包含）
            options: 可选项列表 — 前端渲染为选择按钮/编号列表；
                     用户输入编号时由**展示层**解析为选项文本
            suggest: 推荐默认值 — 前端展示为推荐徽章，空回车采纳；
                     展示层在空输入时直接返回该值
            ask_id: 关联 id（收据/注入对账用）；缺省由实现生成

        返回用户原文（已是最终文本，调用方不再做编号/默认值解析）。
        空串 = 用户未回答 / 无交互通道（语义由调用方结合 ask_deferred 判定）。
        """
        raise NotImplementedError

    def reply(self, text: str, ask_id: str | None = None) -> bool:
        """带内 ask 应答注入（portal.run.reply 的底层协议）

        Returns:
            True = 已唤醒某个 pending ask；False = 无 pending ask/无应答通道
            （调用方按普通消息处理）。
        """
        return False


class WebSocketIO(IOChannel):
    """
    WebSocket 通道 — 通过 EventBus 推送输出，等待用户回复。

    与 WebSocket 处理器配合使用：
      - WebSocketIO.thinking_start/stop 推送 thinking 事件
      - WebSocketIO.stream_write/end 推送 content 块事件
      - WebSocketIO.ask() 发布 "ask" 事件，阻塞等待 feed_reply()
      - WebSocket 处理器收到用户消息后调用 feed_reply()
    """

    frontend = "webui"

    # token 合并参数（n2）：单 token 单事件会以「每 token 一个 seq」冲爆
    # EventBus 环形缓冲（2000）并挤占订阅队列（1024，丢最旧）——长思考
    # 必然触发重连 gap 与关键事件（llm_end/done）丢失。合并为批：
    # 攒满 _BATCH_CHARS 或距首个未刷 token _BATCH_SECONDS 秒即发一批。
    _BATCH_CHARS = 512
    _BATCH_SECONDS = 0.05
    # drain() 等待「在途投递落地」的总预算：正常情况只需几毫秒（一批 flush），
    # 超预算即视为有订阅者卡死，放手继续（见 drain 文档）。
    _DRAIN_BUDGET_S = 2.0

    def __init__(self, event_bus: EventBus):
        # EventBus 已下沉至 core（fp_core.core.events），此处为强类型引用；
        # 历史上 EventBus 定义在 fp-webui 导致分层倒挂，曾以 Any 兜底。
        self._event_bus = event_bus
        # ask_id → Future（v2：多 ask 对账 + 重连快照；旧单 future 已废）
        self._pending_replies: dict[str, asyncio.Future[str]] = {}
        # 当前等待中的 ask 元数据（供 snapshot 跨连接恢复）
        self._pending_ask_meta: dict[str, Any] | None = None
        self.is_running = False  # WebSocket 处理器用来判断当前是否有任务在处理
        # token 合并缓冲（stream_think / stream_write 各自独立）
        self._think_buf: list[str] = []
        self._write_buf: list[str] = []
        self._flush_handle: asyncio.TimerHandle | None = None
        # 在途投递：_pub 的 fire-and-forget 任务登记在此，供 drain() 等待。
        # 不登记就无法回答「我刚才交出去的 token 到底落地了没有」，
        # 收尾事件（llm_end/done）于是可能越过它们先到前端（见 drain 文档）。
        self._pending_pubs: set[asyncio.Task[Any]] = set()
        # ── 本轮**已发布**的流式累计（重连快照的唯一数据来源）──────────
        # 本轮在落盘前不存在于任何文件里，只存在于事件流中；而事件流是增量
        # 命令（chunk/tool_call…），重连的前端要重建「本轮现状」需要一份累计
        # 全文。_write_buf/_think_buf 只有**未发布**的尾巴，已发布的正文原本
        # 没有任何累计处——这里补上（纯书签，不参与事件流语义）。
        # ofs = 这一批首字符在本轮正文里的偏移：随 chunk/thinking_content 一起
        # 发出，前端据此把「快照里已经包含的前缀」从随后的批次裁掉——快照与
        # 增量的无缝拼接全靠它（否则落位后同一段尾巴会被追加第二遍）。
        self._round_write_pub: list[str] = []
        self._round_think_pub: list[str] = []
        self._round_write_ofs = 0
        self._round_think_ofs = 0

    # ── 供 WebSocket 处理器调用 ─────────────────────────

    def feed_reply(self, text: str, ask_id: str | None = None) -> bool:
        """
        注入用户回复。
        ask_id 指定 → 精确唤醒对应 ask（幂等：已答复/不存在 → False）；
        ask_id 缺省 → 唤醒最新的未答复 ask。
        若当前无等待者 → False（调用方按普通消息处理）。
        """
        if ask_id is not None:
            fut = self._pending_replies.get(ask_id)
            if fut is None or fut.done():
                return False
            fut.set_result(text)
            return True
        # 无 ask_id → 最新未答复者
        for fut in reversed(list(self._pending_replies.values())):
            if not fut.done():
                fut.set_result(text)
                return True
        return False

    def reply(self, text: str, ask_id: str | None = None) -> bool:
        """协议级应答入口（= feed_reply；portal.run.reply 经此转发）"""
        return self.feed_reply(text, ask_id)

    def pending_ask_snapshot(self) -> dict[str, Any] | None:
        """供 session_runtime.snapshot：等待中的 ask 元数据（跨连接恢复组件）"""
        if self._pending_ask_meta is None:
            return None
        live = [f for f in self._pending_replies.values() if not f.done()]
        if not live:
            return None
        return dict(self._pending_ask_meta)

    # ── IO 接口 ─────────────────────────────────────────

    def _pub(self, type_: str, **data: Any) -> None:
        """向 EventBus 发布事件（fire-and-forget，但在途任务登记供 drain 等待）"""
        task = asyncio.ensure_future(self._event_bus.publish({"type": type_, **data}))
        self._pending_pubs.add(task)

        def _retire(t: asyncio.Task[Any]) -> None:
            self._pending_pubs.discard(t)
            if not t.cancelled():
                t.exception()  # 取走异常，免得报 "Task exception was never retrieved"

        task.add_done_callback(_retire)

    async def drain(self) -> None:
        """等待已排队但未落地的输出全部发送完毕（见 IOChannel.drain 的缘由）。

        EventBus.publish 内部还会再广播给订阅者，等待期间可能排入新任务，所以按轮
        清空而不是 gather 一次。**必须有总预算**：某个订阅者若永久挂起（卡住的
        WebSocket 写、死锁的插件订阅），无限等会把整轮对话一起拖死——宁可漏等，
        也不能卡住生产者，故超预算就放手（未完成的任务留在背景继续，不影响本轮）。
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._DRAIN_BUDGET_S
        while self._pending_pubs:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            batch = list(self._pending_pubs)
            await asyncio.wait(batch, timeout=remaining)
            self._pending_pubs.difference_update(batch)

    def info(self, text: str):
        self._pub("info", content=text)

    def warning(self, text: str):
        self._pub("warning", content=text)

    def error(self, text: str):
        self._pub("error", error=text)

    async def thinking_start(self, streaming: bool = False):
        # 每次 LLM 调用 = 一条新的助手消息 → 在途累计的天然边界。上一条若已
        # 正常入库，round_committed 早就清过了，这里清的是「异常结束、永远进
        # 不了 transcript」的残累计（不清就会在重连快照里多出一张幽灵卡）。
        self._reset_round_pub()
        self._pub("thinking", status="start")

    async def thinking_stop(self):
        # 先冲刷残余思考 token 再发 stop——保证 stop 之后不再有 thinking_content
        self._flush_think()
        self._pub("thinking", status="stop")

    def stream_write(self, content: str):
        if not content:
            return  # 空帧不入缓冲：免得伪造出「正文已到」（前端据此折叠思考栏）
        self._write_buf.append(content)
        if sum(len(t) for t in self._write_buf) >= self._BATCH_CHARS:
            self._flush_write()
        else:
            self._schedule_flush()

    def stream_think(self, token: str):
        if not token:
            return  # 空帧不入缓冲：免得前端凭空长出 0 字思考块
        self._think_buf.append(token)
        if sum(len(t) for t in self._think_buf) >= self._BATCH_CHARS:
            self._flush_think()
        else:
            self._schedule_flush()

    def _schedule_flush(self):
        """首个未刷 token 起 50ms 后冲刷一批（同 loop 定时器，勿阻塞）"""
        if self._flush_handle is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                self._flush_all()  # 无事件循环（测试/降级）→ 同步冲刷
                return
            self._flush_handle = loop.call_later(self._BATCH_SECONDS, self._flush_all)

    def _flush_all(self):
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self._flush_think()
        self._flush_write()

    def _flush_think(self):
        if self._think_buf:
            batch = "".join(self._think_buf)
            self._think_buf.clear()
            if batch:
                self._pub("thinking_content", token=batch, ofs=self._round_think_ofs)
                self._round_think_pub.append(batch)
                self._round_think_ofs += len(batch)

    def _flush_write(self):
        if self._write_buf:
            batch = "".join(self._write_buf)
            self._write_buf.clear()
            if batch:
                self._pub("chunk", content=batch, ofs=self._round_write_ofs)
                self._round_write_pub.append(batch)
                self._round_write_ofs += len(batch)

    def stream_end(self):
        # 冲刷残余 token 再发结束事件——前端凭 stream_end 收尾，
        # 顺序颠倒会导致末尾 token 丢失
        self._flush_all()
        self._pub("stream_end")
        # 注意：**不在这里**清在途累计。正文此刻还没进 transcript（agent 要过
        # 生命周期门 + drain 才 add_assistant_message），清掉就出现一个「快照
        # 取不到正文」的窗口——重连正好落在其中时整段内容消失。清理由
        # round_committed() 负责。

    def round_committed(self) -> None:
        """正文已进 transcript → 在途累计让位（见 IOChannel.round_committed）"""
        self._reset_round_pub()

    def stream_reset(self):
        """异常恢复：清空未刷缓冲并作废定时器"""
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self._think_buf.clear()
        self._write_buf.clear()
        self._reset_round_pub()

    def _reset_round_pub(self) -> None:
        """在途累计归零（下一段正文从 ofs=0 重新计）

        三个触发点，都表达同一件事——「这段正文从此由别处负责」：
          1. `round_committed()`：正文已写进 transcript（正常路径，agent 在
             add_assistant_message 之后调用）。此时若不清，快照会把同一段正文
             算两遍。
          2. `thinking_start()`：每次 LLM 调用 = 一条新助手消息的边界。清的是
             上一条「异常结束、永远进不了 transcript」的残累计（LLM 报错/取消
             在入库前抛出），留着会让快照凭空多出一张「还在写」的幽灵卡。
          3. `stream_reset()`：异常恢复，连缓冲一起丢。
        """
        self._round_write_pub.clear()
        self._round_think_pub.clear()
        self._round_write_ofs = 0
        self._round_think_ofs = 0

    def live_stream_published(self) -> dict[str, Any]:
        """本轮**已发布**的流式累计（重连快照用；只读、幂等、可随时重取）

        只含已进事件流的文本，**不含**未刷缓冲：快照自带的游标是「当下 seq」，
        而未刷尾巴随后会作为普通事件带着它的 ofs 到达——前端按 ofs 拼接即可。
        若把未刷尾巴也算进快照，那条事件在快照之后到达时就会被追加第二遍。
        """
        return {
            "content": "".join(self._round_write_pub),
            "thinking": "".join(self._round_think_pub),
            "content_ofs": self._round_write_ofs,
            "think_ofs": self._round_think_ofs,
        }

    def tool_call(self, name: str, args: dict[str, Any]):
        self._pub("tool_call", name=name, args=args)

    def tool_result(self, result: str):
        self._pub("tool_result", result=result)

    def server_tool_call(self, queries: list[str]):
        self._pub("server_tool_call", queries=list(queries))

    def server_tool_result(self, sources: list[dict[str, Any]]):
        self._pub("server_tool_result", sources=list(sources))

    async def ask(
        self,
        prompt: str,
        *,
        options: list[str] | None = None,
        suggest: str = "",
        ask_id: str | None = None,
    ) -> str:
        ask_id = ask_id or uuid.uuid4().hex[:8]
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending_replies[ask_id] = fut
        self._pending_ask_meta = {
            "ask_id": ask_id,
            "prompt": prompt,
            "options": list(options or []),
            "suggest": suggest,
            "version": 2,
        }
        # 事件 schema v2：结构化 ask（version 字段供旧前端兼容分支）
        await self._event_bus.publish({"type": "ask", **self._pending_ask_meta})
        try:
            return await fut
        finally:
            self._pending_replies.pop(ask_id, None)
            if self._pending_ask_meta and self._pending_ask_meta.get("ask_id") == ask_id:
                self._pending_ask_meta = None


class RestIO(IOChannel):
    """
    REST 通道 — 无交互能力的静默通道。

    REST 请求是单次请求-响应模式，无法做多轮交互。
    若命令触发了 ask()（如 /back 无参数交互模式），
    直接返回空字符串触发"已取消"分支，不会阻塞。
    """

    frontend = "rest"

    async def ask(
        self,
        prompt: str,
        *,
        options: list[str] | None = None,
        suggest: str = "",
        ask_id: str | None = None,
    ) -> str:
        return ""

    # 所有显示方法都是 no-op
    def info(self, text: str):
        pass

    def warning(self, text: str):
        pass

    def error(self, text: str):
        pass

    async def thinking_start(self, streaming: bool = False):
        pass

    async def thinking_stop(self):
        pass

    def stream_write(self, content: str):
        pass

    def stream_think(self, token: str):
        pass

    def stream_end(self):
        pass

    def stream_reset(self):
        """静默通道，无需操作"""

    def tool_call(self, name: str, args: dict[str, Any]):
        pass

    def tool_result(self, result: str):
        pass
