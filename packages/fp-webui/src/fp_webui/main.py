"""
FP — WebUI 服务器
================================

插件模式的 Web 用户界面，不修改 core/ 中的任何代码。

架构：
  ┌─────────────┐   生命周期钩子    ┌───────────┐   WebSocket   ┌──────────┐
  │  Agent 核心  │ ──────────────→ │  EventBus  │ ────────────→ │  前端 UI  │
  │             │                  │ (pub/sub)  │               │ (浏览器)  │
  └─────────────┘                  └───────────┘               └──────────┘

用法：
  cd /path/to/fp-agent
  python3 -m app.webui.main

  或：
  python3 app/webui/main.py

  然后打开浏览器访问 http://localhost:8765
"""

import argparse
import ast
import asyncio
import json
import logging
import os
import re
import secrets
import socket
import sys
import tempfile as _tempfile
import time
import traceback
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit

from fp_core.platform_utils import get_data_dir, restrict_file_permissions

# ── FastAPI / WebSocket ─────────────────────────────────
try:
    import uvicorn
    from fastapi import FastAPI, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles
except ImportError as e:
    print(f"[WebUI] 缺少依赖: {e}")
    print("  → 请安装: pip install -r app/webui/requirements.txt")
    print("  → 或:     pip install .[webui]")
    sys.exit(1)

# ── 唯一接口组导入（协议 §5：前端只许 fp_core.api + 纯工具模块） ──
from fp_core.api import (
    KW_SHOW,
    SUMMARY_LIMIT,
    ExitReason,
    RestIO,
    TurnBusyError,
    WebSocketIO,
    portal,
)
from fp_core.logger import get_logger
from fp_webui import addons
from fp_webui.bridge import WebUIBridge
from fp_webui.protocol import SCHEMA

# EventBus 类已下沉至 core（fp_core.api.EventBus），webui 直接用 portal.events
# （transport 层的 seq/run_id 断连续传语义原样保留）。
event_bus = portal.events

# ── 消息级生命周期桥：ON_CTX_APPEND(op=user)/ON_COMMAND → user_message ──
# 一切用户消息（直发/泵注入/排队消费/命令回显）统一经 ws 事件广播渲染，
# 多设备单端口看到同一份消息流（见 fp_webui/bridge.py 模块 docstring）
_WEBUI_BRIDGE = WebUIBridge(event_bus)

# ════════════════════════════════════════════════════════════
# 1a. SessionRuntime — 会话级运行时（与 WS 连接解耦）
# ════════════════════════════════════════════════════════════


class SessionRuntime:
    """
    会话级运行时：agent 处理任务与 IO 通道的归属方。

    L1 改造的核心：任务/IO 原先是 /ws/chat 连接函数的局部变量，
    WebSocket 断开（浏览器关闭/休眠）时 finally 会 cancel 处理任务，
    导致 agent 中途停止。现上提为模块级单例：
      - 断开只清理传输层（push_task + 订阅），不碰处理任务
      - 重连的任意连接可继续 feed ask 回复 / 发 cancel / 收事件
      - 任务的取消只来自：用户显式 cancel、服务 shutdown、任务自身结束
    """

    def __init__(self):
        self.active_task: asyncio.Task[None] | None = None
        self.current_io: WebSocketIO | None = None
        # 本轮起点 seq（本轮第一件事之前的序号）。新页面(seq=0) / resync 重连时，
        # 服务端据此把「本轮至今的全部事件」重放给这个连接——会话文件在轮次结束前
        # 不落盘，REST 历史里没有本轮，只有重放能让刷新后的页面看见本轮提问、
        # 已生成正文与工具行，并接上后续流式（见 websocket_chat 的重放协商）。
        self.turn_base_seq: int | None = None

    @property
    def is_running(self) -> bool:
        """是否仍有处理任务在运行"""
        return self.active_task is not None and not self.active_task.done()

    def start(self, io: WebSocketIO, coro: Any) -> asyncio.Task[None]:
        """启动处理任务并登记 IO 通道（会话级唯一活跃任务）"""
        self.current_io = io
        # 本轮起点：此刻的序号之后才有本轮事件（user_message 是本轮第一件）。
        # 必须在 create_task 之前取——任务一旦开始跑，首个 await 就可能发布事件。
        self.turn_base_seq = event_bus.current_seq
        self.active_task = asyncio.create_task(coro)
        return self.active_task

    def feed_reply(self, text: str, ask_id: str | None = None) -> bool:
        """把用户回复注入当前等待 ask 的 IO（协议面：经 portal.run.reply 转发）"""
        return portal.run.reply(text, ask_id)

    def cancel_active(self) -> bool:
        """打断当前处理（含**唤醒轮**）；返回是否命中任何在跑轮。

        腿一：``portal.run.cancel(force=True)`` —— core 自己记着在跑轮的 task，
        能打中空闲泵**内联**起的唤醒轮；本类的 ``active_task`` 对它一无所知
        （旧实现只打 active_task，于是泵轮根本停不下来，用户点"停止"后它继续
        跑到产出下一条 assistant 消息 —— 这就是"无法停止"的观感来源）。
        腿二：兜底取消本类登记的 WS 直发任务（双保险，幂等）。
        """
        hit = False
        with suppress(Exception):
            hit = bool(portal.run.cancel(force=True))
        if self.is_running and self.active_task is not None:
            self.active_task.cancel()
            hit = True
        return hit

    def release(self) -> None:
        """任务结束后释放登记（由处理任务的 finally 调用）"""
        self.current_io = None
        self.turn_base_seq = None

    async def shutdown(self) -> None:
        """服务端关闭：取消活跃任务并等待其收尾（唯一非用户主动的取消点）"""
        if self.active_task is not None and not self.active_task.done():
            self.active_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.active_task
        self.release()
        self.active_task = None

    def snapshot(self) -> dict[str, Any]:
        """供重连 connected 事件携带的运行时状态快照

        pending_ask 直接问 IOChannel（`pending_ask_snapshot()`），拿回等待中
        ask 的**元数据 dict** —— 前端 v2 据此重建整张 ask 卡片。
        旧实现读 `getattr(io, "_pending_reply")`（单数旧字段），而 io 早已重构为
        `_pending_replies: dict`，恒返 None → 恒 False → 重连后 ask 卡片只能
        降级成 placeholder。见 fp_webui/protocol.py 协议契约。

        `is_run_active` 与 `processing` 的口径不同（见下），前端**必须**用前者
        判断「要不要取在途快照」：本模块的 is_running 只覆盖经 SessionRuntime
        登记的轮（WS 直发 / reload 续接），而唤醒轮（后台任务终态、邻居消息、
        排队消费）由 portal 内部起，根本没有 active_task——只认 processing
        就会在真忙时答「空闲」。
        """
        io = self.current_io
        pending: Any = None
        if io is not None and hasattr(io, "pending_ask_snapshot"):
            pending = io.pending_ask_snapshot()
        run_active = False
        try:
            run_active = bool(portal.run.status.is_run_active)
        except Exception:
            run_active = self.is_running
        return {
            "processing": self.is_running or run_active,
            # 权威「有没有一轮在跑」（含命令轮与唤醒轮，见 agent.is_run_active）
            "is_run_active": run_active,
            # dict = 等待中的 ask 元数据（v2 对象恢复）；无则 False 保持旧布尔语义
            "pending_ask": pending if pending is not None else False,
        }


# 全局会话运行时
session_runtime = SessionRuntime()


# ════════════════════════════════════════════════════════════
# 1b. 认证 — 自生成启动 Token（幂等）
# ════════════════════════════════════════════════════════════

_TOKEN_DIR: str = os.path.join(
    get_data_dir(),
)
_TOKENS_DIR: str = os.path.join(_TOKEN_DIR, "tokens")
os.makedirs(_TOKENS_DIR, exist_ok=True)
_TOKEN_FILE: str = os.path.join(_TOKENS_DIR, ".webui_token")


def _load_or_create_token() -> str:
    """
    读取已有 token 文件，或生成新 token 写入文件。
    幂等设计：无论模块被 import 多少次，都返回同一 token。
    """
    try:
        if os.path.exists(_TOKEN_FILE):
            with open(_TOKEN_FILE) as f:
                stored = f.read().strip()
                if stored and len(stored) >= 32:
                    return stored
    except OSError:
        pass
    # 文件不存在或内容无效 → 生成新 token
    new_token = secrets.token_urlsafe(32)
    try:
        with open(_TOKEN_FILE, "w") as f:
            f.write(new_token)
        restrict_file_permissions(_TOKEN_FILE, 0o600)  # Windows 上是 no-op
    except OSError:
        pass
    return new_token


_WEBUI_TOKEN: str = _load_or_create_token()


# ════════════════════════════════════════════════════════════
# 1c. 文件集散点（file hub）— inbox/outbox 双向通道
# ════════════════════════════════════════════════════════════
# 哑管道设计：hub 是多对多的文件副本集散点，无冲突处理、无清理策略，
# 删了就删了（都是副本，不丢真身）。智能（找文件/挪文件/决策）在端点侧。
#
# 跨平台：默认落在当前平台的临时目录下（Windows=%TEMP%，Termux=...
# /usr/tmp，POSIX=/tmp），可用环境变量 FP_FILEHUB_DIR 覆盖。
# 协议约定：消息中的引用一律使用相对格式 [filehub:inbox/<name>] /
# [filehub:outbox/<name>]，物理路径由各端按本机规则解析。

_FILEHUB_DIR: str = os.environ.get("FP_FILEHUB_DIR") or _tempfile.gettempdir()
_FILEHUB_INBOX: str = os.path.join(_FILEHUB_DIR, "fp_inbox")
_FILEHUB_OUTBOX: str = os.path.join(_FILEHUB_DIR, "fp_outbox")

# 仅允许出现在引用中的盒子名 → 实际目录（下载端点的唯一合法根）
_FILEHUB_BOXES: dict[str, str] = {
    "inbox": _FILEHUB_INBOX,
    "outbox": _FILEHUB_OUTBOX,
}


def _ensure_filehub() -> None:
    """确保集散点目录存在（幂等；默认权限，配合多对多集散语义）"""
    for d in (_FILEHUB_INBOX, _FILEHUB_OUTBOX):
        os.makedirs(d, exist_ok=True)


def _safe_hub_path(box: str, name: str) -> str:
    """解析 box+name 为集散点内的绝对路径，防路径穿越。

    校验 realpath 严格落在目标盒子目录内（拒绝 ../、符号链接逃逸）。
    抛 HTTPException(404/400)。
    """
    root = _FILEHUB_BOXES.get(box)
    if root is None:
        raise HTTPException(status_code=400, detail=f"未知盒子: {box}")
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        raise HTTPException(status_code=400, detail="非法文件名")
    root_real = os.path.realpath(root)
    target = os.path.join(root_real, name)
    if os.path.realpath(target) != target:
        raise HTTPException(status_code=400, detail="非法文件名")
    return target


# ════════════════════════════════════════════════════════════
# 3. FastAPI 应用
# ════════════════════════════════════════════════════════════

_agent_lock = asyncio.Lock()


async def ensure_agent() -> None:
    """确保实例已开启（延迟初始化，双检锁）

    实例生命周期归 portal.ctl；webui 不再持有 Agent 引用。
    """
    if portal.is_open:
        return
    async with _agent_lock:
        if portal.is_open:
            return
        await portal.ctl.open(
            enable_log=False,
            resume=os.environ.get("FP_RELOAD_SID") or None,
            plugins=(_WEBUI_BRIDGE,),
        )
        get_logger().info(f"[WebUI] 实例已初始化 (model={portal.run.status.model})")


async def _run_reload_continuation() -> None:
    """reload 后启动续接（机制契约见 fp_core.core.handoff，webui 入口适配）。

    续接事件全部进 EventBus 环形缓冲；客户端重连时凭 run_id 变化触发
    resync 全量重拉——因此即使续接先于重连完成，结果也不丢。
    并发由 session_runtime 守住：续接运行期间用户消息会被 is_running 拒绝。
    """
    if not os.environ.get("FP_RELOAD_HANDOFF"):
        return
    try:
        await ensure_agent()
        _directive = portal.ctl.take_reload()
        if _directive.notice:
            get_logger().info(f"[WebUI] {_directive.notice}")
            # 复用既有 reload_done 事件（前端 app.js 已渲染"重载完成"状态行）
            _st = portal.run.status
            await event_bus.publish({
                "type": "reload_done",
                "session_id": _st.session_id,
                "model": _st.model,
            })
        if not _directive.should_continue:
            return
    except Exception as e:
        get_logger().error(f"[WebUI] reload handoff 消费失败，跳过续接: {e}")
        os.environ.pop("FP_RELOAD_HANDOFF", None)
        os.environ.pop("FP_RELOAD_SID", None)
        return

    ws_io = WebSocketIO(event_bus)
    ws_io.is_running = True

    async def _run() -> None:
        try:
            response = await portal.run.continue_(io=ws_io)
            _st = portal.run.status
            all_msgs = portal.run.transcript
            non_sys_count = sum(1 for m in all_msgs if m.get("role") != "system")
            await event_bus.publish({
                "type": "done",
                "session_id": _st.session_id,
                "final_content": response.content,
                "non_system_count": non_sys_count,
                # 命令输出不落盘 → 前端据此以 ephemeral 渲染（不计索引、无回溯按钮）
                "from_command": bool(response.metadata.get("from_command")),
            })
        except asyncio.CancelledError:
            await event_bus.publish({"type": "cancelled"})
        except Exception as e:
            await event_bus.publish({"type": "error", "error": str(e)})
            await event_bus.publish({"type": "done", "error": str(e)})
        finally:
            ws_io.is_running = False
            if session_runtime.current_io is ws_io:
                session_runtime.release()

    session_runtime.start(ws_io, _run())
    get_logger().info("[WebUI] 🔄 reload 续接任务已启动")


# ── 生命周期管理 ─────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI 生命周期：启动时初始化 Agent，关闭时清理"""
    get_logger().info("[WebUI] 🚀 FP WebUI 启动中...")

    # 文件集散点目录（幂等）
    _ensure_filehub()

    # ── reload handoff：进程重启后续接上一轮对话（不阻塞启动，
    #    任务进后台，事件由环形缓冲 + run_id 重放/resync 兜底） ──
    await _run_reload_continuation()

    # Agent 延迟初始化，第一次请求时创建
    yield

    # 关闭
    get_logger().info("[WebUI] 🛑 正在关闭...")
    # 服务端决定终止 → 这是 WS 断连之外唯一合法的取消时机
    await session_runtime.shutdown()
    await portal.ctl.close()  # FINAL：保存+摘要+静默收尾（幂等，未开启时 no-op）
    await event_bus.shutdown()
    get_logger().info("[WebUI] ✅ 已关闭")


# ── FastAPI 实例 ─────────────────────────────────────────

app = FastAPI(
    title="FP WebUI",
    description="FP AI Agent 的 Web 界面",
    version="1.0.0",
    lifespan=lifespan,
)


# ── 认证中间件 ──────────────────────────────────────────

# /api/build：只回一个 mtime 整数（前端构建戳），不含任何会话/模型信息，
# 且必须在登录前就能取——那正是它当基准的时刻（见 core/build.js）。
_AUTH_WHITELIST = {"/api/auth", "/api/health", "/api/build"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """拦截 /api/* 请求，验证 Bearer Token（白名单除外）"""
    path = request.url.path
    if path.startswith("/api/") and path not in _AUTH_WHITELIST:
        expected = f"Bearer {_WEBUI_TOKEN}"
        if request.headers.get("authorization", "") != expected:
            return JSONResponse(status_code=401, content={"detail": "未授权，请先登录"})
    return await call_next(request)


# ── 静态资源强制重验证 ──────────────────────────────────


@app.middleware("http")
async def static_revalidate_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """``/static/*`` 一律 ``Cache-Control: no-cache``（配 ETag 走 304，代价近零）。

    为什么不能只靠 ``?_t=`` 缓存戳：前端是 **ESM import 图**，模块 URL 由
    ``import ... from './features/sessions.js'`` 写死，无法像 index.html 那样
    逐个改写；StaticFiles 默认又不发 Cache-Control，浏览器对"没有 Cache-Control"
    的响应按启发式新鲜期缓存（≈(now - Last-Modified) 的 10%，文件越旧缓存越久）。
    实测后果：改了 ``features/sessions.js``（kw 3→5 个），磁盘与 /static 已一致，
    用户刷新后页面仍跑旧模块，界面上永远停在 3 个。
    """
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ── 访问日志（URL 脱敏，防止 token 明文泄露） ────────────

_SENSITIVE_QUERY_KEYS = {"token", "key", "secret", "password", "access_token"}


def _sanitize_url(url: str) -> str:
    """脱敏 URL：将 query 中的敏感参数（token 等）打码，防止日志泄露"""
    parts = urlsplit(url)
    params = parse_qsl(parts.query, keep_blank_values=True)
    masked = [(k, "***" if k.lower() in _SENSITIVE_QUERY_KEYS else v) for k, v in params]
    query = urlencode(masked)
    return parts.path + (f"?{query}" if query else "")


def _get_lan_ip() -> str:
    """获取本机局域网 IP（0.0.0.0 监听时用于展示可访问地址）"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect 不真正发包，仅让内核选择路由并返回本机 IP
        s.connect(("192.168.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    return "127.0.0.1"


@app.middleware("http")
async def access_log_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """记录访问日志，URL 脱敏（不暴露 query 中的 token）"""
    start = time.monotonic()
    method = request.method
    path = _sanitize_url(str(request.url))
    is_ws = request.headers.get("upgrade", "").lower() == "websocket"

    if is_ws:
        # WebSocket 握手：立即记录（避免阻塞到连接关闭）
        get_logger().info(f"[WebUI] {method} {path}（WS 连接）")
        response = await call_next(request)
        return response

    response = await call_next(request)
    duration_ms = (time.monotonic() - start) * 1000
    get_logger().info(f"[WebUI] {method} {path} → {response.status_code}（{duration_ms:.0f}ms）")
    return response


# ════════════════════════════════════════════════════════════
# 4. REST API 端点
# ════════════════════════════════════════════════════════════

# ── 简单限流：每 IP 每 10 秒最多 5 次**失败**尝试 ──────────
# 只记失败：成功登录不计入配额 —— 否则连着刷新几次页面（每次刷新都要 POST
# /api/auth）就把自己锁死了，e2e 套件里 20+ 个用例连续登录必撞 429（实测根因）。
_AUTH_LIMIT_WINDOW = 10  # 窗口秒数
_AUTH_LIMIT_MAX = int(os.environ.get("FP_WEBUI_AUTH_LIMIT_MAX", "5"))  # 窗口内最大失败次数
_auth_attempts: dict[str, list[float]] = {}  # ip → [失败时间戳列表]


def _check_auth_rate_limit(client_ip: str) -> None:
    """失败次数超限 → 抛 429（暴力破解防护；成功登录不占配额）。"""
    now = time.time()
    window_start = now - _AUTH_LIMIT_WINDOW
    records = [t for t in _auth_attempts.get(client_ip, []) if t > window_start]
    _auth_attempts[client_ip] = records
    if len(records) >= _AUTH_LIMIT_MAX:
        raise HTTPException(
            status_code=429,
            detail="认证尝试过于频繁，请稍后再试",
        )


def _record_auth_failure(client_ip: str) -> None:
    """记一次失败尝试（限流判据）。"""
    _auth_attempts.setdefault(client_ip, []).append(time.time())


@app.post("/api/auth")
async def auth_login(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    """验证 Token 并登录（失败次数每 IP 限频）"""
    client_ip = request.client.host if request.client else request.headers.get("x-forwarded-for", "unknown")
    _check_auth_rate_limit(client_ip)
    token = body.get("token", "").strip()
    if secrets.compare_digest(token, _WEBUI_TOKEN):
        return {"status": "ok", "message": "验证通过"}
    _record_auth_failure(client_ip)
    raise HTTPException(status_code=401, detail="Token 无效")


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    """健康检查端点"""
    await ensure_agent()
    _st = portal.run.status
    return {
        "status": "ok",
        "agent": _st.model,
        "session": _st.session_id,
        "subscribers": event_bus.subscriber_count,
        # 忙判据必须含 core 侧的轮（唤醒轮/排队消费轮不经 SessionRuntime 登记），
        # 否则外部探针在真忙时答「空闲」——与轮闸门同一口径。
        "processing": session_runtime.is_running or bool(_st.is_run_active),
        "run_id": event_bus.run_id,
    }


# ── 前端构建戳（"我改了代码，你的页面还是老模块"要能被看见）──────────
# ESM import 图的模块 URL 是写死的相对路径，改文件不会改 URL；只靠 no-cache
# 也只在**重新导航**时生效——agent 热重启、WS 断线重连、手机端 bfcache 回前台
# 都不会重新下载模块。于是"改完没生效"极易被误读成"没改好"（发生过多轮）。
# 前端启动时取一次、每次 WS 连上再取一次：戳变了就在状态栏露一个「点击刷新」。
_BUILD_STAMP_CACHE: dict[str, float | int] = {"at": 0.0, "value": 0}


def _compute_build_stamp() -> int:
    """static 树内前端资产（js/css/html）的最大 mtime，秒级。"""
    newest = 0.0
    for root, _dirs, files in os.walk(_static_dir):
        for fn in files:
            if fn.endswith((".js", ".css", ".html")):
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, fn)))
                except OSError:
                    continue
    return int(newest)


def _tree_stamp() -> int:
    """``_compute_build_stamp`` 的 1 秒缓存版。

    调用点有两处且都高频：``/api/build`` 探询（启动 + 每次连上）与 ``/`` 的
    资源版本改写（每次导航）。缓存住，避免反复 walk 磁盘。
    """
    now = time.time()
    if now - float(_BUILD_STAMP_CACHE["at"]) > 1.0:
        _BUILD_STAMP_CACHE["value"] = _compute_build_stamp()
        _BUILD_STAMP_CACHE["at"] = now
    return int(_BUILD_STAMP_CACHE["value"])


@app.get("/api/build")
async def build_stamp() -> dict[str, Any]:
    """前端构建戳（"本页是不是老模块"的权威信号）。"""
    return {"stamp": _tree_stamp()}


@app.post("/api/files")
async def upload_file(file: UploadFile) -> dict[str, Any]:
    """上传文件到集散点 inbox（扁平、原名落盘、撞名覆盖）。

    返回落盘绝对路径与协议引用格式，供前端拼进消息。
    """
    _ensure_filehub()
    if not file.filename:
        raise HTTPException(status_code=400, detail="缺少文件名")
    # 仅取 basename，拒绝任何路径成分（永不信任客户端路径）
    name = os.path.basename(file.filename.replace("\\", "/"))
    if not name or name in {".", ".."}:
        raise HTTPException(status_code=400, detail="非法文件名")
    target = os.path.join(_FILEHUB_INBOX, name)
    size = 0
    try:
        with open(target, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                f.write(chunk)
                size += len(chunk)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"落盘失败: {e}") from e
    finally:
        await file.close()
    get_logger().info(f"[WebUI] 📥 上传 {name}（{size} 字节）→ {target}")
    return {
        "status": "ok",
        "name": name,
        "path": target,
        "size": size,
        "ref": f"[filehub:inbox/{name}]",
    }


@app.get("/api/files/download")
async def download_file(box: str = "outbox", name: str = "") -> Response:
    """从集散点盒子取文件（仅 inbox/outbox，realpath 校验防穿越）"""
    _ensure_filehub()
    target = _safe_hub_path(box, name)
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="文件不存在")
    media_type = _guess_media_type(name)
    return FileResponse(target, media_type=media_type, filename=name)


_MIME_OVERRIDES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".zip": "application/zip",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
}


def _guess_media_type(name: str) -> str:
    import mimetypes

    ext = os.path.splitext(name)[1].lower()
    media = _MIME_OVERRIDES.get(ext) or (mimetypes.guess_type(name)[0] or "application/octet-stream")
    # 文本类 MIME 必须显式声明 charset，否则浏览器按本地编码解码导致中文乱码
    if media.startswith("text/") and "charset" not in media:
        media += "; charset=utf-8"
    return media


@app.post("/api/chat")
async def send_message(body: dict[str, Any]) -> dict[str, Any]:
    """
    发送消息并获取回复（非流式）

    请求体:
      {"message": "你好"}

    返回:
      {"response": "...", "session_id": "..."}
    """
    message = body.get("message", "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="消息不能为空")

    await ensure_agent()

    # 单实例单轮：忙时明确拒绝（REST 无排队语义，交调用方决定重试/轮询）。
    # 只判本端点是错的——唤醒轮同样占用实例，外部 REST 调用必须看见它。
    if portal.run.status.is_run_active:
        raise HTTPException(status_code=409, detail="实例正有一轮在跑，请稍后重试")

    # 发送消息时启动一个独立的后台任务来处理
    # 前端通过 WebSocket 接收实时更新
    # 使用 RestIO 避免交互式命令（如 /back 无参数）阻塞
    response = await portal.run.send(message, io=RestIO())

    return {
        "response": response.content,
        "session_id": portal.run.status.session_id,
    }


def _kw_show() -> int:
    """主卡展示的关键词个数（单一真相源 = ``session_keywords.TOP_SHOW``）。

    前端曾把这个数字写死成 3，而终端 ``kw_suffix`` 跟随后端 ``TOP_SHOW=5``——
    同一份数据两处各写一份，改一处必漂另一处（实测终端 5 个、webui 3 个）。
    故由后端下发，前端只读。
    """
    return KW_SHOW


def _summary_limit() -> int:
    """重命名输入框的长度上限（单一真相源 = ``session.SUMMARY_LIMIT``）。

    与 ``_kw_show`` 同一条纪律：数字核内定义一份、下发前端，JS 不写死第二份。
    前端把它当 input 的 maxlength——用户输入时就看得见边界，而不是保存后
    才发现被后端截断。
    """
    return SUMMARY_LIMIT


def _fmt_tokens(n: int) -> str:
    """token 数的紧凑写法（卡片二级菜单一行放得下）。

    与终端 ``TokenUsage.short_str`` 同口径的「人读优先」取舍：过千折 k、
    过百万折 M，保留一位有效小数并去掉无意义的 ``.0``。
    """
    if n < 1000:
        return str(n)
    if n < 999_950:  # 留出四舍五入余量，免得 999_999 显示成 "1000k"
        v = f"{n / 1000:.1f}"
        return (v[:-2] if v.endswith(".0") else v) + "k"
    v = f"{n / 1_000_000:.2f}"
    if v.endswith("0"):
        v = v[:-1]
    if v.endswith(".0"):
        v = v[:-2]
    return v + "M"


def _token_summary(raw: Any) -> dict[str, Any] | None:
    """会话 meta 的 ``token_usage`` → 前端可直接展示的摘要（无用量 → ``None``）。

    展示串在**后端**拼好下发，前端只做插值——与 ``kw_show``/``summary_limit``
    同一条纪律（前端不写死第二份口径）。``call_count == 0`` 的陈旧记录不返回，
    免得卡片显示一行「0 tokens」的假数据。

    ``rows`` 是卡片二级菜单的**成品行**（图标/数值/标签/悬浮说明），前端逐行
    插值即可：菜单要的是「输入未命中 / 输入命中 / 输出 / 命中率」四行明细，
    行内容与顺序在此一处定义，JS 不再自己拼第二份。

    缓存细分的诚实处理：部分厂商/模型不上报 ``cache_hit_tokens``
    （``cache_hit + cache_miss == 0``），此时命中率未知——硬填 0% 是假数据，
    故退化成「输入」（= prompt 全量）一行 + 命中率 ``—``。
    """
    if not isinstance(raw, dict):
        return None
    # isinstance 窄化后仍是 dict[Unknown, Unknown]（meta 来自 json.loads），
    # 显式 cast 一次，免得 Any/Unknown 扩散到后续每一处 .get()（pyright strict）。
    data = cast("dict[str, Any]", raw)
    raw_total = data.get("total")
    if not isinstance(raw_total, dict):
        return None
    total = cast("dict[str, Any]", raw_total)
    calls = int(total.get("call_count") or 0)
    total_tokens = int(total.get("total_tokens") or 0)
    if calls <= 0 or total_tokens <= 0:
        return None
    prompt = int(total.get("prompt_tokens") or 0)
    completion = int(total.get("completion_tokens") or 0)
    reasoning = int(total.get("reasoning_tokens") or 0)
    hit = int(total.get("cache_hit_tokens") or 0)
    miss = int(total.get("cache_miss_tokens") or 0)
    cache_base = hit + miss
    has_cache = cache_base > 0

    # ── 二级菜单成品行（顺序即用户要的阅读次序） ──
    rows: list[dict[str, str]] = [
        {
            "k": "🪙",
            "v": _fmt_tokens(total_tokens),
            "l": "总计",
            "tip": f"输入 + 输出 = {total_tokens:,} tokens · {calls} 次调用",
        }
    ]
    if has_cache:
        rows.append({
            "k": "📥",
            "v": _fmt_tokens(miss),
            "l": "输入未命中",
            "tip": f"{miss:,} tokens —— 未命中缓存的全价输入",
        })
        rows.append({
            "k": "🎯",
            "v": _fmt_tokens(hit),
            "l": "输入命中",
            "tip": f"{hit:,} tokens —— 命中提示缓存，单价更低",
        })
    else:
        rows.append({
            "k": "📥",
            "v": _fmt_tokens(prompt),
            "l": "输入",
            "tip": f"{prompt:,} tokens（该模型未上报缓存命中/未命中细分）",
        })
    out_tip = f"{completion:,} tokens"
    if reasoning:
        # 思考 token 已含在 completion 内，单列提示避免「输出」被误读为可见文本量
        out_tip += f"，其中思考 {reasoning:,}"
    # 图标选择有实测依据：📥(收件盒) 与 📤(出件盒) 在 12px 卡片字号下**无法
    # 一眼区分**（截图交叉验证时被认成同一个托盘），故「输出」改用 ⬇ ——
    # 与终端 TokenUsage 的 ↑prompt/↓completion 口径同源，纯色字形小字号更清晰。
    rows.append({"k": "⬇", "v": _fmt_tokens(completion), "l": "输出", "tip": out_tip})
    if has_cache:
        rows.append({
            "k": "⚡",
            "v": f"{hit / cache_base:.0%}",
            "l": "命中率",
            "tip": f"输入命中 {hit:,} / 输入合计 {cache_base:,}",
        })
    else:
        rows.append({
            "k": "⚡",
            "v": "—",
            "l": "命中率",
            "tip": "该模型未上报缓存细分，命中率未知（不填 0% 以免误读）",
        })

    # 明细串只给悬浮提示（title）的总入口，不占卡片行宽
    detail = f"↑{_fmt_tokens(prompt)} ↓{_fmt_tokens(completion)} ×{calls} 次调用"
    if has_cache:
        detail += f" · 缓存命中 {hit / cache_base:.0%}"
    raw_models = data.get("per_model")
    if isinstance(raw_models, dict):
        models = cast("dict[str, Any]", raw_models)
        # 调用次数最多的模型排前面，让「这轮用的是哪个模型」一眼可见
        used: list[tuple[str, int]] = []
        for name, m in models.items():
            if not isinstance(m, dict):
                continue
            used.append((str(name), int(cast("dict[str, Any]", m).get("call_count") or 0)))
        used.sort(key=lambda kv: kv[1], reverse=True)
        if used:
            detail += " · " + ", ".join(name for name, _ in used[:3])
    return {
        "total": total_tokens,
        "prompt": prompt,
        "completion": completion,
        "calls": calls,
        "hit": hit,
        "miss": miss,
        "hit_rate": (hit / cache_base) if has_cache else None,
        "short": _fmt_tokens(total_tokens),
        "detail": detail,
        "rows": rows,
    }


@app.get("/api/sessions")
async def list_sessions() -> dict[str, Any]:
    """列出所有历史会话"""
    await ensure_agent()
    sessions = portal.ctl.sessions.list()
    current_sid = portal.run.status.session_id

    result: list[dict[str, Any]] = []
    for sid, info in sorted(sessions.items(), key=lambda x: x[1].get("created", ""), reverse=True):
        result.append({
            "id": sid,
            "message_count": info.get("message_count", 0),
            "created": info.get("created", ""),
            "updated": info.get("updated", ""),  # 菜单 meta 层级用（卡片二级菜单展示）
            "summary": info.get("summary", ""),
            # 用户手工改过名（meta.summary_locked）→ 前端据此预填输入框并提示
            # "已锁定"，否则预填自动摘要会让用户误以为那是自己起的名字。
            "summary_locked": bool(info.get("summary_locked")),
            # 会话创建时的工作目录（meta.cwd，切会话会随之切换相对路径基准）。
            # 前端在二级菜单首行展示，长路径不截断——这是"这条对话在哪个项目里"的唯一线索。
            # 老会话（早期版本没记 cwd）→ 空串，前端据此不渲染该行（不造假数据）。
            "cwd": info.get("cwd", ""),
            "kw": info.get("kw") or [],  # KL 管线预算好的区分性关键词，前端只读
            # token 消耗（卡片二级菜单一行）：摘要串由后端拼好，前端只插值。
            # 无用量（老会话只在退出时结算过 / 未调用过 LLM）→ None，前端不渲染该行。
            "token_usage": _token_summary(info.get("token_usage")),
            "is_current": sid == current_sid,
        })

    return {"sessions": result, "kw_show": _kw_show(), "summary_limit": _summary_limit()}


@app.get("/api/sessions/search")
async def search_sessions(q: str = "", limit: int = 30) -> dict[str, Any]:
    """按**正文内容**搜索历史会话（与终端 /resume -f 同一套语义，经 api 层暴露）"""
    await ensure_agent()
    current_sid = portal.run.status.session_id
    results: list[dict[str, Any]] = []
    for item in portal.ctl.sessions.search(q, limit=limit):
        raw_meta = item.get("meta")
        meta: dict[str, Any] = cast("dict[str, Any]", raw_meta) if isinstance(raw_meta, dict) else {}
        results.append({
            "id": item["id"],
            "summary": meta.get("summary", ""),
            "summary_locked": bool(meta.get("summary_locked")),
            "kw": meta.get("kw") or [],
            "message_count": meta.get("message_count", 0),
            # 与 /api/sessions 同口径（同一张卡片两种来源，字段不许漂）
            "cwd": meta.get("cwd", ""),
            "token_usage": _token_summary(meta.get("token_usage")),
            "created": meta.get("created", ""),  # 与 created 列表端点对齐，菜单 meta 层级用
            "updated": item.get("updated", ""),
            "is_current": item["id"] == current_sid,
            "snippets": item.get("snippets") or [],
        })
    return {"query": q, "results": results, "kw_show": _kw_show(), "summary_limit": _summary_limit()}


async def _recompute_kw(sid: str) -> dict[str, Any]:
    """重算指定会话的 ``meta.kw`` 并返回新关键词。

    经接口组正门 ``portal.ctl.sessions.refresh_keywords``（算并写回，
    失败静默空列表）——**纯本地 KL 统计，零 LLM 调用**（session_keywords
    模块铁律1），单会话实测约 18ms（core/session.py _refresh_keywords
    注释），故同步完成即可，无需异步任务。
    """
    path = portal.ctl.sessions.path(sid)
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail="会话文件不存在（新会话尚无关键词可算）")
    kws = portal.ctl.sessions.refresh_keywords(sid)
    return {"status": "refreshed", "sid": sid, "kw": kws}


@app.post("/api/sessions/refresh")
async def refresh_current_keywords() -> dict[str, Any]:
    """刷新按钮语义：重算**当前会话**关键词（POST；同步，见 _recompute_kw）。"""
    await ensure_agent()
    sid = portal.run.status.session_id
    if not sid:
        raise HTTPException(status_code=400, detail="无当前会话")
    return await _recompute_kw(sid)


@app.post("/api/sessions/{session_id}/refresh")
async def refresh_session_keywords(session_id: str) -> dict[str, Any]:
    """重算**指定会话**关键词（单卡菜单「⟳ 重算 kw」入口）。"""
    await ensure_agent()
    return await _recompute_kw(session_id)


@app.post("/api/sessions/{session_id}/rename")
async def rename_session(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """重命名**任意**会话（侧栏会话卡「✎ 重命名」入口）

    语义在核内（``portal.ctl.sessions.rename`` → ``SessionManager.set_summary``）：
    写入即锁定（``meta.summary_locked``），三条自动派生路径（含退出/切换落盘）
    全体让路——否则用户刚起的名字会被下一条消息改回自动摘要。``summary`` 传空串
    = 撤销自定义名，回到「最后一条用户消息」派生值；不改 ``updated``（排序不动）。
    """
    await ensure_agent()
    raw = body.get("summary")
    if raw is not None and not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="summary 必须是字符串")
    if "summary" not in body:
        # 缺字段 ≠ 撤销：撤销必须显式传空串（否则前端 bug 会静默清名）
        raise HTTPException(status_code=400, detail="缺少 summary 字段")
    value = raw or ""
    final = portal.ctl.sessions.rename(session_id, value)
    if final is None:
        raise HTTPException(status_code=404, detail=f"会话 {session_id} 不存在或重命名失败")
    return {
        "status": "renamed",
        "session_id": session_id,
        "summary": final,
        "renamed": bool(value.strip()),  # False = 已撤销，回到自动摘要
    }


@app.get("/api/commands")
async def list_commands():
    """返回快捷命令列表（从 fp-core 命令注册表动态获取，自动适配新增命令）"""
    cmds = portal.run.commands
    return {"commands": [{"name": f"/{name}", "desc": desc} for name, desc in cmds.items()]}


def _tool_cards() -> list[dict[str, Any]]:
    """工具卡元信息（动态，源自工具注册表）—— 自举的关键。

    旧实现：每个工具怎么展示写死在 ui.js 里，新增工具必须改前端源码。
    现在：后端把元信息下发，前端退化为解释器 —— 新增工具的卡片展示
    只需后端（插件）提供元信息，前端源码零改动。

    与 /api/commands 同一模式：动态读注册表，自动适配新增工具。
    """
    # 正门 = portal.tools.definitions()（ToolPlane，api/portal.py），
    # 含过滤链应用结果，语义比直连 registry 更正确。
    # （历史误判：曾误调 portal.run.definitions() → AttributeError 被
    # except 吞成 []，误以为"RunPlane 无工具定义"，遂翻墙直连
    # fp_core.tools.registry 违反协议 §5。正门一直在手边。）
    # 实例未开时 definitions() 抛 InstanceNotOpenError，由此处既有
    # try/except → warning 回空表兜底 —— 静默降级会掩盖真实故障，
    # 故必须记日志。
    try:
        defs = portal.tools.definitions()
    except Exception as e:
        logging.warning("tool_cards 生成失败（回退空表，参数区将走 JSON 兜底）: %s", e)
        return []
    cards: list[dict[str, Any]] = []
    for d in defs:  # defs: list[OpenAISchema]（TypedDict），无需 isinstance
        fn = d.get("function") or {}
        name = fn.get("name")
        if not name:
            continue
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        required = params.get("required") or []
        cards.append({
            "name": name,
            "desc": (fn.get("description") or "").strip(),
            # 参数摘要：前端据此渲染参数区（有元信息画结构化，没有退回 JSON）
            "params": [
                {
                    "name": pn,
                    "required": pn in required,
                    "type": (props.get(pn) or {}).get("type", ""),
                    "desc": ((props.get(pn) or {}).get("description") or "")[:120],
                }
                for pn in props
            ],
        })
    return cards


@app.get("/api/ui/schema")
async def ui_schema():
    """WS 协议契约 + UI 描述 —— 前端的单一事实源。

    前端启动时拉取本接口，据此建立事件分发表与工具卡渲染；
    未知 type / 未知工具一律走通用卡而非静默丢弃。
    契约定义在 `fp_webui/protocol.py`，新增事件只做加法。
    `ui` 段为后端驱动的 UI 描述（工具卡元信息等），动态生成。
    """
    schema = dict(SCHEMA)
    schema["ui"] = {
        "tool_cards": _tool_cards(),
        # 面板清单：前端据此后端驱动地决定挂载哪些面板
        "panels": [
            {"id": "sessions", "label": "会话"},
            {"id": "halo", "label": "光环"},
        ],
    }
    return JSONResponse(content=schema)


# ════════════════════════════════════════════════════════════
# 4a. 实例替换核心逻辑（新建 / 重载共享）
# ════════════════════════════════════════════════════════════


async def _replace_agent() -> dict[str, Any]:
    """
    替换全局实例的核心逻辑（/api/agent/new 专用）。

    进程级代码热重启已统一到命令面 `/reload`（fp_core.core.handoff：
    落盘 → execve 原启动命令重启）——本函数只负责"内存状态清空、
    新建实例"，不再做同进程 importlib 原地重载。

    安全保证：
      - 如果实例正在处理请求，返回 409 拒绝
      - 替换期间 portal.is_open 为 False，ensure_agent() 自动创建新实例
      - 活跃的 WebSocket 连接经 portal.run.* 自动指向新实例
    """
    # is_run_active 覆盖工具执行期；is_processing 只覆盖 LLM 调用期，会漏拒
    if portal.is_open and portal.run.status.is_run_active:
        raise HTTPException(status_code=409, detail="Agent 正在处理请求，请稍后重试")

    async with _agent_lock:
        # ── 落盘旧会话并关闭旧实例（RECYCLE：保存+摘要，静默） ──
        if portal.is_open:
            with suppress(Exception):
                await portal.ctl.close(reason=ExitReason.RECYCLE)

        # ── 通知前端准备重连 ──
        await event_bus.publish({
            "type": "reload",
            "message": "🔄 Agent 正在新建，连接即将断开",
        })

        # ── 创建新实例 ──
        try:
            await portal.ctl.open(enable_log=False, plugins=(_WEBUI_BRIDGE,))
        except Exception as e:
            get_logger().error(f"[WebUI] ❌ 新实例创建失败: {e}")
            raise HTTPException(status_code=500, detail=f"新 Agent 创建失败: {e}") from e

        # ── 会话管理：新建会话 ──
        # （恢复旧会话分支已随命令面统一删除：会话恢复语义在
        #   fp_core.core.handoff 的 execve 热重启里，由 resume=FP_RELOAD_SID 完成）
        try:
            info = portal.ctl.sessions.new()
            get_logger().info(f"[WebUI] 🆕 已使用新会话: {info.session_id}")
        except Exception as e:
            get_logger().error(f"[WebUI] ❌ 新会话初始化失败: {e}")
            raise HTTPException(status_code=500, detail=f"新会话初始化失败: {e}") from e

        _st = portal.run.status
        get_logger().info(f"[WebUI] 🆕 实例新建完成 (model={_st.model}, session={_st.session_id})")

        # ── 稍等片刻，让前端收到 reload 事件后再推送 done ──
        await asyncio.sleep(0.3)
        await event_bus.publish({
            "type": "reload_done",
            "session_id": _st.session_id,
            "model": _st.model,
        })

    _st = portal.run.status
    return {
        "status": "ok",
        "session_id": _st.session_id,
        "model": _st.model,
    }


@app.post("/api/agent/new")
async def new_agent():
    """
    创建全新 Agent 实例（不重载模块、不恢复旧会话）。

    相当于 Agent 刚启动时的状态，所有内存状态被清空。
    """
    return await _replace_agent()


@app.post("/api/sessions")
async def create_new_session():
    """创建新会话并切换到它"""
    await ensure_agent()
    info = portal.ctl.sessions.new()
    return {"session_id": info.session_id, "status": "created"}


@app.delete("/api/sessions/{session_id}")
async def delete_session_endpoint(session_id: str):
    """删除指定会话（不能是当前会话）"""
    await ensure_agent()

    # 检查是不是当前会话
    if session_id == portal.run.status.session_id:
        raise HTTPException(status_code=400, detail="不能删除当前正在使用的会话")

    if not portal.ctl.sessions.delete(session_id):
        raise HTTPException(status_code=404, detail=f"会话 {session_id} 不存在或删除失败")

    return {"status": "deleted", "session_id": session_id}


def _current_session_id_safe() -> str:
    """当前会话 id（实例未开/未就绪 → ""，不抛）"""
    try:
        return str(portal.run.status.session_id or "")
    except Exception:
        return ""


def _run_active_safe() -> bool:
    """是否有一轮在跑（权威口径：含命令轮与唤醒轮；未就绪 → False）"""
    try:
        return bool(portal.run.status.is_run_active)
    except Exception:
        return False


def _empty_live_block() -> dict[str, Any]:
    """无消息时的 live 块（形状恒定，前端不必判空）"""
    return {
        "seq": event_bus.current_seq,
        "processing": _run_active_safe(),
        "streaming": None,
        "queued": _pending_human_inputs(),
    }


def _entries_from_raw(raw: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """原始消息 → 带 index 的条目（唯一编号规则：只对非 system 编号）

    与 ConversationState.get_non_system_messages() / /back 的索引体系一致：
    compact 摘要、原始 system prompt、repair 出的孤儿 tool 消息都不计索引。
    """
    result: list[dict[str, Any]] = []
    non_system_idx = 0
    for msg in raw:
        role = msg.get("role", "")
        entry = {
            "index": None,  # system 消息 index 为 None
            "role": role,
            "content": msg.get("content", ""),
            "tool_calls": msg.get("tool_calls"),
            "tool_call_id": msg.get("tool_call_id"),
            # 思考模型跨轮产物：已随 to_serializable 落盘，此处透出供
            # 前端历史回看渲染折叠思考块（无则 None）
            "reasoning_content": msg.get("reasoning_content"),
            # 服务端工具（DeepSeek 搜索等）产物：同样已随 to_serializable
            # 落盘。历史回看必须一并透出，否则刷新后「搜索卡片 + 参考来源
            # 面板」两个渲染分支都拿不到数据 —— 磁盘上有、页面上没有。
            #   server_tool_calls → history.js 的 🔍 搜索行（queries/sources）
            #   annotations       → buildCitationsEl/extractCitations 引用面板
            "server_tool_calls": msg.get("server_tool_calls"),
            "annotations": msg.get("annotations"),
        }
        if role != "system":
            non_system_idx += 1
            entry["index"] = non_system_idx
        result.append(entry)
    return result, non_system_idx


def _live_stream_published() -> dict[str, Any] | None:
    """在途流式的已发布累计（无在途 → None）

    通道取自 portal.run.active_io —— 它可能是 WebUI 自己起的轮，也可能是
    唤醒轮（后台任务/邻居消息），后者本模块没有引用，只有 portal 知道。
    """
    try:
        io = portal.run.active_io
    except Exception:
        return None
    fn = getattr(io, "live_stream_published", None)
    if fn is None:
        return None
    try:
        snap = fn()
    except Exception:
        return None
    if not snap.get("content") and not snap.get("thinking"):
        return None
    return snap


def _pending_human_inputs() -> list[str]:
    """排队中（尚未被环顶消费）的人类消息 → 重连后重建 ⏳ 气泡用

    走接口组正门（``portal.run.pending_human_inputs``）：本层不许直接碰
    ``fp_core.core``（`test_api_surface.py::test_frontend_import_whitelist` 会拦）。
    """
    try:
        return portal.run.pending_human_inputs
    except Exception:
        return []


@app.get("/api/sessions/{session_id}/messages")
async def get_session_messages(session_id: str, include_live: int = 0) -> dict[str, Any]:
    """
    获取指定会话的完整消息列表。

    两种数据来源，**同一套编号规则、同一套渲染**（前端只认 index 不信自增）：
      · include_live=0（默认）：直接读落盘文件，不碰 Agent 状态。
      · include_live=1：当前会话改读**内存 transcript**，并在末尾追加
        「本轮在途」的条目（正在流式生成的助手消息）。为什么不读文件：会话
        在轮次结束前不落盘，文件里没有本轮——忙时重连只能靠事件流重演，而
        事件是增量命令，重放半截就错配（丢帧/双渲染/编号偏移）。内存
        transcript 本身是一份**完整消息列表**，形状与文件行一致，于是
        「已落盘的历史」与「未落盘的本轮」可以用同一套编号与渲染路径画出来。

    返回的 `live` 块（仅 include_live=1）：
      seq       —— 取快照那一刻的总线序号。前端据此把本地 lastSeq 对齐，
                   快照之后到达的帧才接得上（≤ seq 的帧都已包含在快照里）。
      processing—— 是否有一轮在跑（portal.run.status.is_run_active，含唤醒轮）。
      streaming —— {index, content_ofs, think_ofs}：在途正文卡片的索引与
                   已计入的字符偏移。随后到达的 chunk/thinking_content 帧
                   各带 ofs，前端裁掉快照已包含的前缀即可无缝续接。
      queued    —— 排队中的人类消息（前端重建 ⏳ 气泡，消费时照常转正）。

    ⚠️ index = 非 system 消息的 1-based 索引（与 /back 命令的索引体系一致）。
    跳过 role=system 的消息（如 compact 产生的摘要），因为 /back 命令
    使用的是 get_non_system_messages()，两类 system 消息不计入：
      1. 原始 system prompt
      2. compact 产生的摘要 system 消息
      3. repair_tool_ordering 转化的孤儿 tool 消息
    """
    raw: list[dict[str, Any]] | None = None
    live_block: dict[str, Any] | None = None

    # ── 在途快照（仅在「就是当前会话」时可选）──
    # 整个函数体无 await：读内存/读文件都是同步的，所以「transcript 切片 +
    # 在途累计 + current_seq」三者取自同一时刻，不会出现「快照内容与游标
    # 不同步」的竞态。
    if include_live and session_id == _current_session_id_safe():
        try:
            raw = [m for m in portal.run.transcript if not m.get("__meta__")]
        except Exception:
            raw = None

    if raw is None:
        path = portal.ctl.sessions.path(session_id)
        if not os.path.exists(path):
            # 会话可能只存在于内存、尚未落盘（首登 / 刚新建 / 尚无消息）。此时
            # `connected` 已把 session_id 告诉前端，前端据此回拉历史——对它而言
            # "还没有消息"是**合法状态**而非错误，返 404 只会在浏览器控制台留一条
            # 无法抑制的 Failed to load resource。故返空列表，语义为
            # "该会话当前没有消息"。
            return {
                "session_id": session_id,
                "total": 0,
                "non_system_count": 0,
                "messages": [],
                **({"live": _empty_live_block()} if include_live else {}),
            }

        raw = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg: dict[str, Any] = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("__meta__"):
                    continue
                raw.append(msg)

    result, non_system_idx = _entries_from_raw(raw)

    if include_live:
        # ── 在途流式正文：追加成一条「还在写」的助手条目 ──
        # 它尚未落进 transcript（llm_end 后由 agent 追加），故不占 non_system_count；
        # 编号留给它将要得到的那个位置（count+1），前端据此把后续正文接在它身上。
        streaming_entry: dict[str, Any] | None = None
        stream_index: int | None = None
        snap = _live_stream_published()
        if snap is not None:
            non_system_idx += 1
            stream_index = non_system_idx
            streaming_entry = {
                "index": stream_index,
                "role": "assistant",
                "content": snap.get("content", ""),
                "tool_calls": None,
                "tool_call_id": None,
                "reasoning_content": snap.get("thinking") or None,
                "streaming": True,
            }
            result.append(streaming_entry)
        live_block = {
            "seq": event_bus.current_seq,
            "processing": _run_active_safe(),
            "streaming": (
                {
                    "index": stream_index,
                    "content_ofs": snap.get("content_ofs", 0),
                    "think_ofs": snap.get("think_ofs", 0),
                }
                if snap is not None
                else None
            ),
            "queued": _pending_human_inputs(),
        }

    payload: dict[str, Any] = {
        "session_id": session_id,
        "total": len(result),
        # 已落盘（含本轮已落定的轮）的非 system 消息数 —— 不含在途那条
        "non_system_count": non_system_idx - (1 if include_live and live_block and live_block["streaming"] else 0),
        "messages": result,
    }
    if live_block is not None:
        payload["live"] = live_block
    return payload


# ════════════════════════════════════════════════════════════
# 4a. 文本搜索接口 — 通过内容片段定位消息
# ════════════════════════════════════════════════════════════


@app.post("/api/sessions/{session_id}/search")
async def search_session_messages(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """
    通过文本内容片段搜索消息，返回消息的真实文件行号和非 system 索引。

    请求体:
      {"query": "搜索关键词"}            ← 简单文本片段匹配
      {"query": "...", "regex": true}    ← 正则表达式匹配
      {"query": "...", "limit": 10}      ← 最多返回条数（默认 20）

    返回:
      {
        "session_id": "...",
        "total_matches": 3,
        "results": [
          {
            "index": 5,           # 非 system 索引（与 /back 一致）
            "line_number": 7,     # 文件行号（从 1 开始，含 meta 行）
            "role": "assistant",
            "content_preview": "前 200 字符...",
            "tool_calls": [...],
            "tool_call_id": "..."
          }
        ]
      }

    说明：
      - index=null 表示 system 消息，不可用 /back 回溯
      - line_number 可用于文件定位
      - 匹配方式：简单子串匹配（默认）或正则表达式
    """
    path = portal.ctl.sessions.path(session_id)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"会话 {session_id} 不存在")

    query = body.get("query", "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="查询内容不能为空")

    import re

    use_regex = cast(bool, body.get("regex", False))
    limit = min(body.get("limit", 20), 100)

    # ── 编译匹配模式 ──
    pattern: re.Pattern[Any] | None = None
    query_lower: str | None = None
    if use_regex:
        try:
            pattern = re.compile(query)
        except re.error as e:
            raise HTTPException(status_code=400, detail=f"正则表达式无效: {e}") from e
    else:
        query_lower = cast(str, query.lower())

    # ── 逐行扫描文件 ──
    results: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"读取会话文件失败: {e}") from e

    non_system_idx = 0
    for line_no, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            msg: dict[str, Any] = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("__meta__"):
            continue

        role = msg.get("role", "")
        content = cast(str, msg.get("content", ""))

        # 计算非 system 索引（与 /back 一致）
        is_system = role == "system"
        if not is_system:
            non_system_idx += 1

        # ── 匹配检测 ──
        matched = (use_regex and pattern is not None and pattern.search(content)) or (
            not use_regex and query_lower is not None and query_lower in content.lower()
        )

        if matched:
            preview = content[:200]
            if len(content) > 200:
                preview += "..."

            results.append({
                "index": non_system_idx if not is_system else None,
                "line_number": line_no,
                "role": role,
                "content_preview": preview,
                "content_length": len(content),
                "tool_calls": msg.get("tool_calls"),
                "tool_call_id": msg.get("tool_call_id"),
                "file_line": line_no,
            })

            if len(results) >= limit:
                break

    return {
        "session_id": session_id,
        "query": query,
        "total_matches": len(results),
        "results": results,
    }


@app.post("/api/sessions/{session_id}/switch")
async def switch_session_endpoint(session_id: str):
    """切换到指定会话

    返回 `cwd` / `cwd_changed`：cwd 是**会话属性**，切换会带着相对路径基准一起换。
    前端据此提示「工作目录已切到 X」——否则用户的文件会静默写进另一个项目。
    """
    await ensure_agent()
    info = portal.ctl.sessions.load(session_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"会话 {session_id} 不存在")
    return {
        "session_id": info.session_id,
        "status": "switched",
        "cwd": info.cwd,
        "cwd_changed": bool(info.cwd and info.cwd != info.previous_cwd),
    }


@app.post("/api/sessions/clear")
async def clear_current_session():
    """清空当前会话"""
    await ensure_agent()
    portal.ctl.sessions.clear()
    return {"status": "cleared"}


# ════════════════════════════════════════════════════════════
# 4b. （已删除）原 /api/reload 同进程 importlib 热重载
#     热重启已统一到命令面 /reload：fp_core.core.handoff
#     （落盘 → handoff → execve 原启动命令重启，入口续接见
#       _run_reload_continuation）；前端「🔄 重载」按钮转发聊天命令。
# ════════════════════════════════════════════════════════════


# ════════════════════════════════════════════════════════════
# 5. WebSocket 端点 — 流式聊天
# ════════════════════════════════════════════════════════════


_WS_RE_LINE_COMMENT = re.compile(r"(?m)^\s*//.*$")
_WS_RE_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def _parse_ws_json(raw: str) -> dict[str, Any] | None:
    """宽松解析客户端 JSON（debug 场景：手滑尾逗号/注释/单引号不再整条断连）

    严格 json.loads 先行；失败后依次尝试「去行注释 + 去尾逗号」与
    ast.literal_eval（安全子集：不执行代码，仅字面量）。
    全部失败返回 None（调用方回错误事件而非抛异常踢连接）。
    """
    for attempt in range(3):
        try:
            return cast(dict[str, Any], json.loads(raw))
        except (json.JSONDecodeError, ValueError):
            if attempt == 0:
                raw = _WS_RE_TRAILING_COMMA.sub(r"\1", _WS_RE_LINE_COMMENT.sub("", raw))
            elif attempt == 1:
                try:
                    return cast(dict[str, Any], json.loads(json.dumps(ast.literal_eval(raw))))
                except (ValueError, SyntaxError, MemoryError, RecursionError):
                    return None
    return None


@app.websocket("/ws/chat")
async def websocket_chat(
    websocket: WebSocket,
    token: str | None = Query(None),
    seq: int = Query(0),
    run_id: str = Query(""),
    live: int = Query(0),
):
    """
    WebSocket 流式聊天

    查询参数（重连协商）：
      seq / run_id — 已消费序号与服务端实例代际（决定能否增量重放）
      live=1       — 本前端会自己取「在途快照」（?include_live=1），服务端因此
                     **不发任何重放**，只回 connected 让前端去拉快照。
                     旧前端不带此参数 → 完全走旧的重放语义（向后兼容）。

    连接后，前端可发送 JSON 消息：
      {"type": "message", "content": "你好"}

    服务器通过 WebSocket 推送实时事件：
      {"type": "connected", "run_id", "seq", "session_id",
       "processing", "is_run_active", "pending_ask", "replay", "resync",
       "replay_base", "live", ...}
        ← 连接确认 + 运行时快照 + 重放协商
        ← replay=true 时随后紧跟重放缓冲事件（带 seq）
        ← resync=true 表示缓冲溢出/服务端已重启，前端应 REST 全量重拉
        ← replay_base 非 null：随后补发**本轮**（尚未落盘，REST 历史里没有）
          的事件，前端须把 lastSeq 退回该值，否则会被去重器整批丢弃
        ← live=true：本连接的视图完全由 include_live 快照重建（无重放）。
      {"type": "llm_start", "ts": ...}
      {"type": "llm_end", "content": "...", "has_tool_calls": ..., "tool_names": [...]}
      {"type": "chunk", "content": "...", "ofs": 1234}
        ← ofs = 本批首字符在本轮正文里的偏移（轮内从 0 起，stream_end 归零）。
           重连快照会带回"已包含的前缀长度"，前端据此裁掉重复前缀——这是
           「快照 + 增量」能无缝拼接的关键，见 onboarding 的 live_stream_published。
      {"type": "thinking_content", "token": "...", "ofs": 1234}   ← 同上（思考）
      {"type": "tool_call", "name": "...", "args": "..."}
      {"type": "tool_result", "name": "...", "result": "..."}
      {"type": "response", "content": "..."}
      {"type": "ask", "prompt": "选择: "}          ← 命令等待用户输入
      {"type": "user_message", "content": "...", "ephemeral?": true}
        ← 一切用户消息的显示触发源（直发/泵注入/排队消费经 ON_CTX_APPEND、
           命令回显经 ON_COMMAND 发 ephemeral）——前端只凭此事件渲染用户气泡，
           多设备单端口同步、与历史 REST 视图一致
      {"type": "info", "content": "..."}          ← IO 通道输出
      {"type": "hint", "content": "..."}
      {"type": "error", "error": "..."}
      {"type": "queued", "content": "..."}       ← 运行中 submit 入队回执（总线广播，
                                                    全设备渲染 ⏳ 气泡，消费时经
                                                    user_message 就地转正）
      {"type": "queue_error", "error": "..."}    ← 排队被拒（如运行中斜杠），不动 processing 态
      {"type": "item", "content": "..."}
      {"type": "done", "session_id": "...", "final_content": "..."}

    断连语义（L1）：连接只是传输层。断开只清理 push_task/订阅，
    agent 处理任务（session_runtime）继续运行；重连后续传。
    """
    await websocket.accept()

    # live 参数的规范化：经 FastAPI 注入时是 int(0/1)，但单测/内部直接调用
    # websocket_chat(...) 时拿到的是 Query 对象（恒真）——那样会让本连接被误判
    # 成「自带快照」，进而把重放全部掐掉（turn_replay 测试就是这么被抓到的）。
    # 只认真正的 1，其余一律按旧语义处理。
    live = 1 if live == 1 else 0

    # ── 验证 Token ──
    if not token or not secrets.compare_digest(token, _WEBUI_TOKEN):
        await websocket.send_json({"type": "error", "error": "未授权，请先登录"})
        await websocket.close(code=4001)
        return

    # 记录连接（不打印 token）
    client_ip = websocket.client.host if websocket.client else "unknown"
    get_logger().info(f"[WebUI] WS 连接: {client_ip} → /ws/chat（已认证）")

    # 确保实例已开启（connected 快照需要 session_id）
    await ensure_agent()

    # ── 断连续传协商（L2）──
    # 「快照重放区间」与「订阅」必须落在同一个同步块内：publish 只在 await 点
    # 之间穿插，块内无 await → 重放与队列既无 gap 也无重复。
    #   · replay 列表：seq ≤ 快照点，只从缓冲重放
    #   · 队列事件：seq > 快照点，由 push_task 实时推送
    replay: list[dict[str, Any]] | None = None
    resync = False
    if seq > 0:
        if run_id == event_bus.run_id:
            replay = event_bus.events_since(seq)
            resync = replay is None  # 缓冲溢出（gap）→ 前端降级 REST 全量重拉
        else:
            resync = True  # 服务端已重启，seq 空间不同，无法重放
    if live:
        # live=1（新前端）：重连一律走「取快照 → 整体重建」（见
        # /api/sessions/{id}/messages?include_live=1），增量重放全部不发——
        # 快照已覆盖到当下 seq，随后再补一截旧事件只是让前端去重丢弃。
        replay = None
    will_replay = replay is not None

    # ── 本轮重放（新页面 seq=0 / resync 重连）────────────────────────
    # 会话文件在轮次结束前不落盘 → REST 历史里没有本轮（实测：第 2 轮进行中，
    # /messages 只返回到第 1 轮）。于是新开页面或 resync 重连会丢掉本轮提问、
    # 已生成正文与工具行：用户看到「刷新后卡在一条消息上，等 agent 空闲再刷新
    # 会话才完整」。这里把「本轮至今」的事件补给它，起点取自 SessionRuntime
    # 在 start() 时记下的 turn_base_seq；前端凭 replay_base 对齐本地序号，
    # 因此这批事件不会被去重器丢掉，也不会被当成「全量重放」。
    turn_replay: list[dict[str, Any]] | None = None
    replay_base: int | None = None
    if not live and session_runtime.is_running and (seq == 0 or resync):
        base = session_runtime.turn_base_seq
        if base is not None:
            events = event_bus.events_since(base)
            # None = 缓冲溢出（本轮起点已被挤出环形缓冲）：放弃本轮重放，
            # 退回「历史-only」的老行为——比拿半截事件重建出残缺卡片更诚实。
            if events:
                turn_replay, replay_base = events, base

    sub_id, event_queue = event_bus.subscribe()

    # 客户端读活性时间戳（休眠/静默断链检测，由主接收循环刷新）
    activity: dict[str, float] = {"ts": time.monotonic()}

    # 后台任务跟踪（初始化后供 finally 安全清理）
    push_task: asyncio.Task[None] | None = None

    try:
        # ── 连接确认：传输信息 + 运行时快照 + 重放协商 ──
        await websocket.send_json({
            "type": "connected",
            "sub_id": sub_id,
            "run_id": event_bus.run_id,
            "seq": event_bus.current_seq,
            "session_id": portal.run.status.session_id,
            "replay": will_replay,
            "resync": resync,
            # 本轮重放的起点 seq：非 null 时随后会补发 (replay_base, 快照点] 的本轮
            # 事件。前端必须把本地 lastSeq 退回 replay_base（而不是对齐到 data.seq），
            # 否则这批事件的 seq 全 ≤ lastSeq，会被去重器整批丢掉。
            "replay_base": replay_base,
            # live=true = 本连接声明「我会自己取在途快照」（?live=1）。此时服务端
            # 不发任何重放，前端在收到本帧后立刻
            # GET /api/sessions/{id}/messages?include_live=1 重建整份视图
            # （历史 + 未落盘的本轮 + 在途正文），并把 lastSeq 对齐快照的 seq。
            "live": bool(live),
            **session_runtime.snapshot(),
        })
        if replay:
            for ev in replay:
                await websocket.send_json(ev)
        if turn_replay:
            for ev in turn_replay:
                await websocket.send_json(ev)

        # 后台任务：读取 EventBus 并推送至 WebSocket
        async def push_events():
            while True:
                try:
                    event = await asyncio.wait_for(event_queue.get(), timeout=30)
                    await websocket.send_json(event)
                except TimeoutError:
                    # 客户端读活性检查：90s 无任何上行（休眠/网络静默断链）
                    # → 主动关闭，逼前端走 onclose 快速重连
                    if time.monotonic() - activity["ts"] > 90:
                        break
                    # 心跳保活
                    try:
                        await websocket.send_json({"type": "ping"})
                    except Exception:
                        break
                except Exception:
                    break
            # 推送通道死亡 → 关传输层让主循环退出。
            # 只动连接，不碰 session_runtime（处理任务继续跑）。
            with suppress(Exception):
                await websocket.close()

        push_task = asyncio.create_task(push_events())

        while True:
            raw = await websocket.receive_text()
            activity["ts"] = time.monotonic()
            data = _parse_ws_json(raw)
            if data is None:
                await websocket.send_json({
                    "type": "error",
                    "error": "消息解析失败：请发送合法 JSON（尾逗号/注释已容错）",
                })
                continue

            # 实例热替换由 portal 内部消化：run.* 永远指向当前实例，
            # 旧 WS 连接无需切换引用（reload/new_agent 后无缝续传）。

            if data.get("type") == "message":
                content = data.get("content", "").strip()
                if not content:
                    await websocket.send_json({"type": "error", "error": "消息不能为空"})
                    continue

                # ── 如果 IO 通道正在等待用户输入，直接注入回复 ──
                # （会话级 runtime → 跨连接可注入，断连重连后 ask 不再卡死）
                if session_runtime.feed_reply(content):
                    continue

                # ── 运行中：不拒绝，走 submit 入队（环顶穿插，同 CLI 协议）──
                # 忙判据 = session_runtime.is_running **或** core 的 is_run_active。
                # 前者只覆盖经本模块登记的轮（WS 直发 / reload 续接）；唤醒轮
                # （后台任务终态 / 邻居消息 / 排队消费）由 portal 内部起，这里恒
                # False —— 旧判据下"泵轮跑到一半 + 用户直发"会两条轮并行（回归
                # 现场：两条 LLM 调用同时在飞，assistant 终答后又续一条）。
                if session_runtime.is_running or portal.run.status.is_run_active:
                    result = await portal.run.submit(content)
                    if result == "queued":
                        # 总线广播（非直发）：全部设备渲染 ⏳ 气泡，
                        # 消费时经 user_message 事件就地转正（对账见前端 _queuedPending）
                        await event_bus.publish({"type": "queued", "content": content})
                    else:
                        _err = {
                            "rejected_command": "运行中斜杠命令已禁用，轮次结束后再执行",
                            "rejected_empty": "消息不能为空",
                            "not_open": "实例未开启",
                        }.get(result, f"入队失败：{result}")
                        await websocket.send_json({"type": "queue_error", "error": _err})
                    continue

                # ── 正常处理：创建新 IO 通道并启动处理任务 ──
                ws_io = WebSocketIO(event_bus)
                ws_io.is_running = True

                async def process_and_notify(msg: str, io: WebSocketIO):
                    """处理消息并通过 EventBus 推送结果"""
                    try:
                        response = await portal.run.send(msg, io=io)
                        # 检查是否被用户主动中断（工具执行中 task.cancel()）
                        # 打断标记在 core _process_inner 的 except 块中置位，
                        # send() 返回后经 status.cancelled 观测。
                        # 用这种方式而非重新抛出 CancelledError，是为了不破坏
                        # CLI 模式——CLI 的 except CancelledError: break 会退出程序。
                        if portal.run.status.cancelled:
                            portal.run.reset_cancelled()
                            await event_bus.publish({"type": "cancelled"})
                        else:
                            # 从后端获取权威的非 system 消息计数，传递给前端
                            # 前端据此校准 liveMsgIndex，消除前端自增计数器漂移
                            all_msgs = portal.run.transcript
                            non_sys_count = sum(1 for m in all_msgs if m.get("role") != "system")
                            await event_bus.publish({
                                "type": "done",
                                "session_id": portal.run.status.session_id,
                                "final_content": response.content,
                                "non_system_count": non_sys_count,
                                # 命令输出不落盘 → 前端据此以 ephemeral 渲染（不计索引、无回溯按钮）
                                "from_command": bool(response.metadata.get("from_command")),
                            })
                    except asyncio.CancelledError:
                        await event_bus.publish({"type": "cancelled"})
                    except TurnBusyError as e:
                        # 单实例单轮闸门兜底：判据复查与起轮之间被挤进了一轮。
                        # 明确报错而不是静默并行——两条轮会写坏上下文序列
                        # （assistant 终答后紧跟 assistant(tool_calls)）。
                        await event_bus.publish({"type": "error", "error": str(e)})
                        await event_bus.publish({"type": "done", "error": str(e)})
                    except Exception as e:
                        await event_bus.publish({"type": "error", "error": str(e)})
                        await event_bus.publish({"type": "done", "error": str(e)})
                    finally:
                        io.is_running = False
                        # 归还会话级登记（仅当仍是当前任务的 IO，避免误清新任务）
                        if session_runtime.current_io is io:
                            session_runtime.release()

                # 任务归属会话级 runtime，与 WS 连接解耦（L1 核心）
                session_runtime.start(ws_io, process_and_notify(content, ws_io))

            elif data.get("type") == "cancel":
                # 用户请求中断 → 取消会话级处理任务（可由任意连接发起）
                # task.cancel() 注入 CancelledError → agent._process_inner 的
                # tool 执行 except 块捕获 → 标记 _cancelled_by_user = True
                # → process() 正常返回 → process_and_notify 检查标记 → 发布 cancelled。
                # 不重新抛出异常，避免 CLI 的 except CancelledError: break 误退出。
                hit = session_runtime.cancel_active()
                # 打中的若是**核心侧的轮**（空闲泵起的唤醒轮 / 排队消费轮），
                # 本模块没登记任何任务 → process_and_notify 不会跑 → "cancelled"
                # 事件没人发，前端气泡会一直转。此处补发（WS 直发轮由
                # process_and_notify 的 CancelledError 分支负责，不重复）。
                if hit and not session_runtime.is_running:
                    await event_bus.publish({"type": "cancelled"})

            elif data.get("type") == "ping":
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        with suppress(Exception):
            await websocket.send_json({"type": "error", "error": str(e)})
    finally:
        # ── 只清理传输层 ──（L1：处理任务归属 session_runtime，断连不取消）
        # 浏览器关闭/休眠导致的断开，agent 继续运行；
        # 重连后通过 connected 快照 + seq 重放续传。
        if push_task is not None:
            push_task.cancel()
        event_bus.unsubscribe(sub_id)


# ════════════════════════════════════════════════════════════
# 6. 静态文件服务 + 前端路由
# ════════════════════════════════════════════════════════════

# 挂载静态文件
_static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(_static_dir, exist_ok=True)

if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")


# ════════════════════════════════════════════════════════════
# 6b. 客户端插件包（addons）—— ext 资产类型 addons 的宿主面
# ════════════════════════════════════════════════════════════
#
# addon 是 ext 体系的资产类型（fp ext 管理，不碰 core），包布局：
#   {DATA}/{fetched,public,private}/addons/<name>/
#       addon.json   ext 兼容 manifest（唯一注册信息）
#       client/      前端 ESM（宿主 import 后 activate/deactivate）
#       server/      服务端 Python 包（可选；__init__.py 导出 register(host) + rpc 表）
#
# webui 只做三件事（能力都在 fp_webui.addons 里）：
#   GET  /api/addons                     清单（三来源覆盖序，只读磁盘）
#   POST /api/addons/{name}/rpc/{method}  服务端能力桥（路由恒定，不随开关变化）
#   GET  /addons/{name}/{path}           client/ 静态资源（免鉴权，同 /static 待遇——
#                                        <script type="module"> / import() 带不了 Authorization）
#
# 开关状态只在浏览器 localStorage（fp_addons_enabled），服务端**没有**状态文件：
# 代码即真相。webui 启动即加载全部 server 部件，开关只决定前端是否 activate/调用。
# 管理器面板是 webui 自己的组件（static/js/features/addons.js），不再是某个 addon。

# 静态资源扩展名白名单：不在表里的扩展名一律 404。
# 用白名单而非黑名单：目录在 DATA 下，任何文件都可能被放进来（.env / .bak /
# .py），漏一个就是整目录可下载。**server/ 的 .py 因此天然不会被静态通道吐出**。
_ADDON_MIME: dict[str, str] = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
}

# 服务端部件在进程启动时全量加载；之后改 server/*.py 自动热重载（mtime 判据，
# 见 addons._maybe_hot_reload），也可显式 POST /api/addons/{name}/reload。
addons.load_server_addons()


@app.get("/api/addons")
async def list_addons() -> dict[str, Any]:
    """列出 addon 包（只读磁盘；不持有任何开关状态）。"""
    return {"addons": addons.discover()}


@app.post("/api/addons/{name}/reload")
async def addon_reload(name: str) -> dict[str, Any]:
    """显式重载某个 addon 的 server 部件（清 sys.modules 后重新导入）。"""
    ok = addons.reload_server(name)
    return {"ok": ok, "server_loaded": ok, "server_error": addons.server_error(name)}


@app.post("/api/addons/{name}/rpc/{method}")
async def addon_rpc(name: str, method: str, request: Request) -> dict[str, Any]:
    """服务端 addon 的能力桥：body = {"params": {...}}，回 {"result": ...}。

    单一参数化入口 → 路由表恒定：开关只翻前端的布尔，不需要挂/卸路由。
    鉴权由 auth_middleware 统一覆盖（/api/ 前缀）。
    """
    try:
        payload: Any = await request.json()
    except Exception:
        payload = {}
    params = cast(dict[str, Any], payload).get("params") if isinstance(payload, dict) else None
    try:
        result = await addons.call_rpc(name, method, params)
    except addons.AddonRpcNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except addons.AddonRpcBadRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — addon 自己的异常变成 500，不拖垮 webui
        get_logger().warning(f"[addons] rpc {name}.{method} 失败: {exc}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc
    return {"result": result}


@app.get("/addons/{name}/{path:path}")
async def addon_asset(name: str, path: str, request: Request) -> Response:
    """addon 前端静态资源（<pkg>/client/<path>）：realpath 校验防穿越 + 扩展名白名单。"""
    media_type = _ADDON_MIME.get(os.path.splitext(path)[1].lower())
    if media_type is None:
        raise HTTPException(status_code=404, detail="未找到")
    cdir = addons.client_dir(name)
    if not cdir or not os.path.isdir(cdir):
        raise HTTPException(status_code=404, detail="未找到")

    root = os.path.realpath(cdir)
    target = os.path.realpath(os.path.join(root, path))
    # 必须真落在 root 之内：挡住 ../ 以及指向外部的符号链接
    if not target.startswith(root + os.sep) or not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="未找到")

    # no-cache + ETag：插件改一行、F5 即生效（与 /static 同一取舍）
    st = os.stat(target)
    etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
    headers = {"Cache-Control": "no-cache", "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(target, media_type=media_type, headers=headers)


# ── 主页 ──────────────────────────────────────────────────

_T_RE = re.compile(r'([A-Za-z0-9_./-]+\.(?:css|js|png|svg|ico))\?_t=([^"\'\s>&]*)')


def _stamp_cache(html: str) -> str:
    """把静态引用的 ?_t= 缓存戳改写为对应文件的 mtime（改动即失效）。

    取代人肉 bump index.html 里的版本号——浏览器缓存永远按最新 mtime 失效，
    谁改了 ui.js/app.js/tokens.css 等都自动生效，无需记得同步版本串。
    """

    def _sub(m: re.Match[str]) -> str:
        # 用**完整相对路径**解析。曾误取文件名（split("/")[-1]）去 static/ 根目录找，
        # 而实际文件都在 css/ js/ 子目录 → 一律 OSError 静默回退，于是这套机制
        # 自 CSS/JS 分目录起就从未生效过（实测 index.html 里恒为 ?_t=1）。
        rel = m.group(1).lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/") :]
        path = os.path.join(_static_dir, rel)
        try:
            if rel.endswith(".js"):
                # 模块入口打**整棵树**的戳：ESM import 图里 index.html 只引 main.js，
                # 而实际改动十有八九落在叶子（features/wire.js、components/*.js）。
                # 按文件自身 mtime 打戳时 version 串恒定 → 前端的"资产版本自检"
                # （core/build.js 信号②）对这类改动完全瞎掉，又回到"改了没生效"。
                return f"{m.group(1)}?_t={_tree_stamp()}"
            return f"{m.group(1)}?_t={int(os.path.getmtime(path))}"
        except OSError:
            return m.group(0)

    return _T_RE.sub(_sub, html)


@app.get("/")
async def index():
    """返回聊天界面 HTML"""
    index_path = os.path.join(_static_dir, "index.html")
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as f:
            return HTMLResponse(_stamp_cache(f.read()), headers={"Cache-Control": "no-cache"})
    # 如果前端文件不存在，返回说明页面
    return HTMLResponse("""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"><title>FP WebUI</title></head>
    <body style="background:#1a1a2e;color:#e0e0e0;font-family:sans-serif;
          display:flex;align-items:center;justify-content:center;height:100vh;">
      <div style="text-align:center">
        <h1> FP WebUI</h1>
        <p>API 服务器已启动。</p>
        <p>访问 <a href="/api/health" style="color:#00bcd4">/api/health</a> 检查状态</p>
        <p>前端文件位于: <code>app/static/index.html</code></p>
        <hr style="border-color:#333;width:50%">
        <p style="color:#888">使用 WebSocket 连接: <code>ws://localhost:8765/ws/chat</code></p>
      </div>
    </body>
    </html>
    """)


# ════════════════════════════════════════════════════════════
# 7. 启动入口
# ════════════════════════════════════════════════════════════


class _UvicornBannerFilter(logging.Filter):
    """过滤 uvicorn 自带的启动横幅（会显示监听地址 0.0.0.0，改用自定义横幅）"""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        # 过滤三类噪音：启动横幅（0.0.0.0）、WS 握手日志（token 明文）、
        # websockets 库连接开关（经 uvicorn.error 透传）
        return not (
            "Uvicorn running on" in msg or '"WebSocket ' in msg or msg in ("connection open", "connection closed")
        )


# 定制 uvicorn 日志：保留错误/访问日志，去掉启动横幅
_UVICORN_LOG_CONFIG: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"no_banner": {"()": _UvicornBannerFilter}},
    "formatters": {
        "default": {
            "()": "uvicorn.logging.DefaultFormatter",
            "fmt": "%(levelprefix)s %(message)s",
            "use_colors": None,
        },
        "access": {
            "()": "uvicorn.logging.AccessFormatter",
            "fmt": '%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s',
        },
    },
    "handlers": {
        "default": {
            "formatter": "default",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "filters": ["no_banner"],
        },
        "access": {
            "formatter": "access",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
        },
    },
    "loggers": {
        "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"handlers": ["default"], "level": "INFO", "propagate": False},
        # uvicorn.access 拉高到 WARNING：其访问日志含 token 明文，交自研脱敏中间件
        "uvicorn.access": {"handlers": ["access"], "level": "WARNING", "propagate": False},
        # websockets 库的 "connection open/closed" 噪音
        "websockets.server": {"handlers": ["default"], "level": "WARNING", "propagate": False},
    },
}


def main():
    """启动 WebUI 服务器"""
    # ── 捕获原始启动命令（reload 激活核心 execve 重启用，新入口契约第 0 步）──
    from fp_core.api import portal as _portal

    _portal.ctl.bootstrap()

    parser = argparse.ArgumentParser(description="FP WebUI")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--reload", action="store_true", help="启用热重载（开发用）")
    parser.add_argument("--expose", action="store_true", help="监听 0.0.0.0，允许局域网设备访问")
    args = parser.parse_args()

    if args.expose:
        args.host = "0.0.0.0"

    # 确定对外展示的地址（0.0.0.0 → 探测局域网 IP，浏览器才能访问）
    display_ip = _get_lan_ip() if args.host == "0.0.0.0" else args.host
    base_url = f"http://{display_ip}:{args.port}/"

    print()
    print("🤖 FP WebUI")
    print()
    if args.host == "0.0.0.0":
        print("  ⚠️  已监听 0.0.0.0，局域网设备可访问此服务")
        print("  ⚠️  请妥善保管 Token，建议使用 HTTPS 反向代理")
        print()
    print(f"  🌐  WebUI: {base_url}")
    print(f"  🔌  WS:    ws://{display_ip}:{args.port}/ws/chat")
    print(f"  📡  API:   {base_url}api/health")
    print()
    # 显示 Token（从文件读，确保与文件一致）
    display_token = _load_or_create_token()
    print(f"  🔑  启动 Token: ...{display_token[-4:]}")
    print(f"  📄  Token 文件: {_TOKEN_FILE}  （cat 查看完整 Token）")
    print()

    uvicorn.run(
        "fp_webui.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        # 注意：不传 log_level！uvicorn 会用它把 uvicorn.error/access
        # 强制覆盖回 INFO，导致 WS 握手日志（含 token 明文）重新出现。
        # 日志级别完全由 _UVICORN_LOG_CONFIG 控制。
        access_log=False,  # 关闭 uvicorn 默认访问日志，改由脱敏中间件记录
        log_config=_UVICORN_LOG_CONFIG,  # 过滤启动横幅 + WS token 明文
    )


if __name__ == "__main__":
    main()
