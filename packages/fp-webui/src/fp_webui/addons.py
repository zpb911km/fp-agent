"""webui addon 宿主：发现（三来源）+ 清单 + 服务端加载 + RPC 桥 + 静态资源定位。

addon 是 **ext 体系的资产类型 ``addons``**（由 fp 入口的 ``fp ext`` 管理，
webui 不碰 core）。包布局::

    {DATA}/{fetched,public,private}/addons/<name>/
        addon.json      ext 兼容 manifest —— 唯一注册信息（代码即真相）
        client/         前端（浏览器 ESM；宿主按 manifest.client.entry import）
        server/         服务端（webui 进程内 Python 包；__init__.py 导出 register(host) + rpc 表）

清单字段（addon.json）::

    {
      "schema": 1,
      "name": "<包名，= 目录名>",      "type": "addons",
      "description": "...", "author": "...", "license": "...",
      "title": "面板显示名", "icon": "🧩",
      "client": {"entry": "index.js"}, # 相对 client/
      "server": {"entry": "__init__.py"}  # 可选；无 server/ 就是纯前端 addon
    }

    **没有 version 字段**：代码即真相，addon 的版本由 git/仓库承担。

权责（重要，改动前先读）：
  · 发现/加载归 webui（不再由某个 addon 自己充当管理器）；管理器面板是 webui 自己的组件
  · **启用开关只存在于浏览器 localStorage（fp_addons_enabled）**，服务端没有任何状态文件
    ——「代码即真相」：多一份状态就是多一个自称真相的真相
  · 因此 webui 启动即加载全部 server 部件、RPC 路由恒挂；开关只决定前端是否
    activate / 是否调用，不改变服务端可见性
  · 单一通用 RPC 入口 ``/api/addons/{name}/rpc/{method}``：路由表恒定（不需要卸载路由）
  · 服务端 → 前端推送：``host.emit(event, payload)`` 经 EventBus 扇出成一条
    ``{"type": "addon_event", "addon": <name>, "event": ..., "payload": ...}``；
    前端 ``host.on(event, cb)`` 订阅（多订阅者，互不覆盖）
  · 三来源是覆盖序：private > public > fetched（同名取高优先级那份）

server/ 代码改动**自动热重载**（mtime 判据，下一次 RPC 时生效；也可 POST /api/addons/{name}/reload）；
client/ 改一行刷新即可（no-cache + ETag）。
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

from fp_core.api import portal
from fp_core.logger import get_logger
from fp_core.platform_utils import get_data_dir

# 三来源（优先级低 → 高）。与 fp.ext_assets.SOURCES 同序；webui 不 import fp 包
# （同为 L3 入口包，跨包互依不允许），故此处按同一路径约定自行解析。
ADDON_SOURCES: tuple[str, ...] = ("fetched", "public", "private")

ADDON_MANIFEST_NAME = "addon.json"

# 服务端模块的合成父包名：fp_webui_addons.<name> → 让包内相对 import 可用
_PKG_ROOT = "fp_webui_addons"


def data_dir() -> str:
    """fp 数据目录（经模块属性调用，便于测试 monkeypatch）。"""
    return get_data_dir()


def addons_root(source: str) -> str:
    """某来源的 addons 目录：{DATA}/{source}/addons。"""
    return os.path.join(data_dir(), source, "addons")


def _read_manifest(pkg_dir: str) -> dict[str, Any] | None:
    """读 addon.json（缺失/损坏 → None，只降级不抛错）。"""
    try:
        import json

        with open(os.path.join(pkg_dir, ADDON_MANIFEST_NAME), encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, ValueError):
        return None
    return cast(dict[str, Any], loaded) if isinstance(loaded, dict) else None


def addon_dir(name: str) -> str | None:
    """按三来源覆盖序定位 addon 包目录（含 addon.json 才算）。"""
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        return None
    for source in reversed(ADDON_SOURCES):  # private 优先
        d = os.path.join(addons_root(source), name)
        if os.path.isfile(os.path.join(d, ADDON_MANIFEST_NAME)):
            return d
    return None


def client_dir(name: str) -> str | None:
    """addon 的前端静态根（<pkg>/client）；包不存在 → None。"""
    d = addon_dir(name)
    return os.path.join(d, "client") if d else None


# ── 服务端加载 ───────────────────────────────────────────────


@dataclass
class AddonHost:
    """递给 server/__init__.py 的 host 面：够用即可，不暴露 webui 内部。

    name / dir / manifest：本包身份信息
    portal：fp_core.api.portal（工具/模型/会话等唯一接口组）
    logger：fp_core.logger 的 logger
    rpc：register() 里可往 host.rpc 注册方法（或直接 export rpc 表）
    """

    name: str
    dir: str
    manifest: dict[str, Any]
    portal: Any = field(default=portal)
    logger: Any = field(default_factory=get_logger)
    rpc: dict[str, Callable[..., Any]] = field(default_factory=dict[str, Callable[..., Any]])

    async def emit(self, event: str, payload: dict[str, Any] | None = None) -> None:
        """向所有已连前端广播一条本 addon 的事件（server → client 的唯一通道）。

        走 portal.events（与 llm_start / tool_call 同一条总线）→ 每个 WS 连接各自
        订阅 → 浏览器 ``host.on(event, cb)``。前端据 ``addon`` 字段分发给对应 addon。

        形状：``{"type": "addon_event", "addon": <name>, "event": <event>, "payload": {...}}``
        """
        bus = getattr(self.portal, "events", None)
        if bus is None:  # 极端情况（portal 未就绪）：宁可丢事件也不炸 addon
            return
        await bus.publish({
            "type": "addon_event",
            "addon": self.name,
            "event": str(event),
            "payload": payload or {},
        })


@dataclass
class _ServerRec:
    host: AddonHost
    module: Any
    rpc: dict[str, Callable[..., Any]]


_SERVER: dict[str, _ServerRec] = {}
_SERVER_ERRORS: dict[str, str] = {}
_LOADED_SNAPSHOT: dict[str, str] = {}  # name → 已加载的包目录（防重复 import）
_SERVER_MTIME: dict[str, float] = {}  # name → 加载时 server/ 里最新文件的 mtime（热重载判据）


def _server_mtime(pkg_dir: str) -> float:
    """server/ 目录里最新 .py 文件的 mtime（无 server → 0）。改文件即变。"""
    root_dir = os.path.join(pkg_dir, "server")
    newest = 0.0
    for cur, _dirs, files in os.walk(root_dir):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            try:
                newest = max(newest, os.stat(os.path.join(cur, fn)).st_mtime)
            except OSError:
                continue
    return newest


def _ensure_pkg_root() -> None:
    if _PKG_ROOT in sys.modules:
        return
    import types

    root = types.ModuleType(_PKG_ROOT)
    root.__path__ = []  # 合成父包：只为让 fp_webui_addons.<name> 的相对 import 能解析
    sys.modules[_PKG_ROOT] = root


def _import_server_pkg(name: str, pkg_dir: str) -> Any:
    """按路径把 <pkg>/server 作为真包（fp_webui_addons.<name>）导入。

    addons 目录不在 sys.path，必须用 spec_from_file_location 造包；不设
    submodule_search_locations 的话包内相对 import（from . import x）全挂。
    """
    _ensure_pkg_root()
    modname = f"{_PKG_ROOT}.{name}"
    pkg_path = os.path.join(pkg_dir, "server")
    init_file = os.path.join(pkg_path, "__init__.py")
    spec = importlib.util.spec_from_file_location(modname, init_file, submodule_search_locations=[pkg_path])
    if spec is None or spec.loader is None:
        raise ImportError(f"无法为 {init_file} 构造模块 spec")
    module = importlib.util.module_from_spec(spec)
    sys.modules[modname] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(modname, None)
        raise
    return module


def _forget_module(name: str) -> None:
    """把 fp_webui_addons.<name> 及其子模块从 sys.modules 清掉（重载前置）。"""
    prefix = f"{_PKG_ROOT}.{name}"
    for mod_name in [m for m in sys.modules if m == prefix or m.startswith(prefix + ".")]:
        sys.modules.pop(mod_name, None)


def server_error(name: str) -> str | None:
    """某个 addon 最近一次 server 部件加载/重载失败的原因（无错 → None）。"""
    return _SERVER_ERRORS.get(name)


def reload_server(name: str) -> bool:
    """重载某个 addon 的 server 部件（改 server/*.py 后不必重启 webui）。

    失败只记 ``server_error`` 并返回 False，不影响 webui 与其它 addon。
    """
    pkg_dir = _LOADED_SNAPSHOT.get(name)
    if not pkg_dir or not os.path.isfile(os.path.join(pkg_dir, "server", "__init__.py")):
        return False
    manifest = _read_manifest(pkg_dir) or {}
    _SERVER.pop(name, None)
    _load_one(name, pkg_dir, manifest, force=True)
    return name in _SERVER


def _maybe_hot_reload(name: str) -> None:
    """server/ 里的 .py 改过 → 自动重载（mtime 判据；stat 失败就跳过）。"""
    rec = _SERVER.get(name)
    pkg_dir = _LOADED_SNAPSHOT.get(name)
    if rec is None or not pkg_dir:
        return
    cur = _server_mtime(pkg_dir)
    if cur > _SERVER_MTIME.get(name, 0.0):
        get_logger().info(f"[addons] {name} server/ 有改动 → 热重载")
        reload_server(name)


def _load_one(name: str, pkg_dir: str, manifest: dict[str, Any], *, force: bool = False) -> None:
    """加载单个 addon 的 server 部件（失败只记错，绝不让 webui 起不来）。

    ``force=True`` 用于热重载：先清 sys.modules 里的旧模块再重新导入。
    """
    if not force and (name in _SERVER or _LOADED_SNAPSHOT.get(name) == pkg_dir):
        return
    _LOADED_SNAPSHOT[name] = pkg_dir
    _SERVER_ERRORS.pop(name, None)
    if force:
        _forget_module(name)
    try:
        module = _import_server_pkg(name, pkg_dir)
        host = AddonHost(name=name, dir=pkg_dir, manifest=manifest)
        rpc: dict[str, Callable[..., Any]] = {}
        exported = getattr(module, "rpc", None)
        if isinstance(exported, dict):
            rpc.update(cast(dict[str, Callable[..., Any]], exported))
        register = getattr(module, "register", None)
        if callable(register):
            register(host)
        rpc.update(host.rpc)  # register() 里注册的方法（后写覆盖 export 表）
        _SERVER[name] = _ServerRec(host=host, module=module, rpc=rpc)
        _SERVER_MTIME[name] = _server_mtime(pkg_dir)
    except Exception as exc:  # noqa: BLE001 — 任何一个 addon 炸了都不能拖垮 webui
        _SERVER_ERRORS[name] = f"{type(exc).__name__}: {exc}"
        get_logger().warning(f"[addons] server 部件加载失败 {name}: {exc}\n{traceback.format_exc()}")


def load_server_addons() -> None:
    """扫描三来源，加载全部带 server/ 的 addon（幂等；webui 启动时调一次）。

    不看 localStorage 开关：开关是**前端**的事，服务端加载与 RPC 路由恒存。
    """
    seen: dict[str, tuple[str, dict[str, Any]]] = {}
    for source in ADDON_SOURCES:  # 低 → 高，后者覆盖
        root = addons_root(source)
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if name.startswith("."):
                continue
            pkg_dir = os.path.join(root, name)
            if not os.path.isfile(os.path.join(pkg_dir, ADDON_MANIFEST_NAME)):
                continue
            manifest = _read_manifest(pkg_dir) or {}
            seen[name] = (pkg_dir, manifest)
    for name, (pkg_dir, manifest) in seen.items():
        if os.path.isfile(os.path.join(pkg_dir, "server", "__init__.py")):
            _load_one(name, pkg_dir, manifest)
        else:
            _LOADED_SNAPSHOT.setdefault(name, pkg_dir)  # 纯前端 addon：无需加载


# ── 清单（给 /api/addons） ────────────────────────────────────


def discover() -> list[dict[str, Any]]:
    """列出三来源的 addon（按名排序，同名取高优先级来源）。

    返回 [{name, manifest, source, has_server, server_loaded, server_error}]。
    manifest 缺失或损坏**不隐藏**该包（manifest=None）：让前端能显示成坏包。
    """
    found: dict[str, dict[str, Any]] = {}
    for source in ADDON_SOURCES:  # 低 → 高，后者覆盖
        root = addons_root(source)
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if name.startswith("."):
                continue
            pkg_dir = os.path.join(root, name)
            if not os.path.isdir(pkg_dir):
                continue
            has_manifest = os.path.isfile(os.path.join(pkg_dir, ADDON_MANIFEST_NAME))
            if not has_manifest and not os.path.isdir(os.path.join(pkg_dir, "client")):
                continue  # 既无清单也无 client：不是 addon 包（如 .trash 残渣）
            manifest = _read_manifest(pkg_dir) if has_manifest else None
            found[name] = {
                "name": name,
                "manifest": manifest,
                "source": source,
                "has_server": os.path.isfile(os.path.join(pkg_dir, "server", "__init__.py")),
                "server_loaded": name in _SERVER,
                "server_error": _SERVER_ERRORS.get(name),
            }
    return [found[k] for k in sorted(found)]


# ── RPC 桥 ────────────────────────────────────────────────────


class AddonRpcNotFoundError(KeyError):
    """addon 或方法不存在（→ 404）。"""


class AddonRpcBadRequestError(ValueError):
    """参数不合法（→ 400）。"""


async def call_rpc(name: str, method: str, params: Any = None) -> Any:
    """调用 addon 的 server rpc 方法；同步/异步函数都支持，返回值需 JSON 可序列化。

    ``params`` 来自 JSON body（类型不可信），故运行时校验必须是对象。
    """
    _maybe_hot_reload(name)
    rec = _SERVER.get(name)
    if rec is None:
        raise AddonRpcNotFoundError(f"addon 无 server 部件或未加载: {name}")
    fn = rec.rpc.get(method)
    if fn is None or not callable(fn):
        raise AddonRpcNotFoundError(f"addon {name} 未注册 rpc 方法: {method}")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise AddonRpcBadRequestError("params 必须是对象")
    result = fn(cast(dict[str, Any], params))
    if inspect.isawaitable(result):
        result = await result
    return result
