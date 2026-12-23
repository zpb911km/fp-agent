"""addons 宿主单元测试（不起服务器）

覆盖两块此前只有 e2e 兜底、且是这次新加/改动的行为：
  · AddonHost.emit：server → client 推送（经 portal.events 扇出 addon_event 帧）
  · server 部件热重载：改 server/*.py 后下一次 RPC 自动重载（mtime 判据）
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import pytest

from fp_webui import addons


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def publish(self, ev: dict[str, Any]) -> None:
        self.events.append(ev)


class _FakePortal:
    def __init__(self) -> None:
        self.events = _FakeBus()


def test_host_emit_publishes_addon_event() -> None:
    portal = _FakePortal()
    host = addons.AddonHost(name="demo", dir="/tmp/demo", manifest={}, portal=portal)
    asyncio.run(host.emit("model.changed", {"kid": "a/b"}))

    assert len(portal.events.events) == 1
    ev = portal.events.events[0]
    assert ev["type"] == "addon_event"
    assert ev["addon"] == "demo"
    assert ev["event"] == "model.changed"
    assert ev["payload"] == {"kid": "a/b"}


def test_host_emit_without_bus_is_noop() -> None:
    """portal 没有 events（测试替身/异常场景）→ 静默丢弃，绝不炸 addon。"""
    host = addons.AddonHost(name="demo", dir="/tmp/demo", manifest={}, portal=object())
    asyncio.run(host.emit("x", {}))  # 不抛即通过


def _write_pkg(root: str, name: str, body_version: int) -> str:
    pkg = os.path.join(root, "private", "addons", name)
    os.makedirs(os.path.join(pkg, "server"), exist_ok=True)
    with open(os.path.join(pkg, "addon.json"), "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "name": name, "type": "addons", "client": {"entry": "index.js"}}, f)
    src = f"def register(host):\n    host.rpc['version'] = lambda params: {{'v': {body_version}}}\n"
    with open(os.path.join(pkg, "server", "__init__.py"), "w", encoding="utf-8") as f:
        f.write(src)
    return pkg


@pytest.fixture
def _isolated_addons(tmp_path: Any, monkeypatch: Any):
    """把 addons 的数据根指到临时目录，并保存/恢复模块级状态。"""
    root = str(tmp_path)
    monkeypatch.setattr(addons, "data_dir", lambda: root)
    saved_server = dict(addons._SERVER)
    saved_loaded = dict(addons._LOADED_SNAPSHOT)
    saved_err = dict(addons._SERVER_ERRORS)
    saved_mtime = dict(addons._SERVER_MTIME)
    addons._SERVER.clear()
    addons._LOADED_SNAPSHOT.clear()
    addons._SERVER_ERRORS.clear()
    addons._SERVER_MTIME.clear()
    try:
        yield root
    finally:
        addons._SERVER.clear()
        addons._SERVER.update(saved_server)
        addons._LOADED_SNAPSHOT.clear()
        addons._LOADED_SNAPSHOT.update(saved_loaded)
        addons._SERVER_ERRORS.clear()
        addons._SERVER_ERRORS.update(saved_err)
        addons._SERVER_MTIME.clear()
        addons._SERVER_MTIME.update(saved_mtime)
        addons._forget_module("hotdemo")


def test_server_hot_reload_on_rpc(_isolated_addons: str) -> None:
    root = _isolated_addons
    pkg = _write_pkg(root, "hotdemo", 1)
    addons.load_server_addons()
    assert "hotdemo" in addons._SERVER

    first = asyncio.run(addons.call_rpc("hotdemo", "version"))
    assert first == {"v": 1}

    # 改 server/ 源码并推进 mtime（有的文件系统 mtime 精度粗）
    time.sleep(0.01)
    _write_pkg(root, "hotdemo", 2)
    newer = os.stat(os.path.join(pkg, "server", "__init__.py")).st_mtime + 5
    os.utime(os.path.join(pkg, "server", "__init__.py"), (newer, newer))

    second = asyncio.run(addons.call_rpc("hotdemo", "version"))
    assert second == {"v": 2}, "server/ 有改动 → 下一次 RPC 应自动重载"


def test_reload_server_records_error_without_crashing(_isolated_addons: str) -> None:
    """重载到坏代码 → 只记 server_error，函数返回 False，不抛。"""
    root = _isolated_addons
    pkg = _write_pkg(root, "hotdemo", 1)
    addons.load_server_addons()
    with open(os.path.join(pkg, "server", "__init__.py"), "w", encoding="utf-8") as f:
        f.write("raise RuntimeError('boom')\n")
    assert addons.reload_server("hotdemo") is False
    assert addons.server_error("hotdemo") is not None
    assert "boom" in str(addons.server_error("hotdemo"))
