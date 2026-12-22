"""addon（ext 资产类型 addons）e2e：发现 / 静态通道 / 服务端 RPC 桥 / 宿主管理器面板。

权责（改动前先读 `fp_webui/addons.py` 的模块文档）：
  · 发现、加载、开关**全是 webui 宿主的事**（`fp_webui/addons.py` + `features/addons.js`），
    面板是宿主自己的组件（顶栏 🧩，紧挨 #themeBtn 左侧）——不再是某个 addon 兼职。
  · 开关只存在浏览器 localStorage（`fp_addons_enabled`）：服务端没有状态文件，
    webui 启动即加载全部 server 部件、RPC 路由恒挂。

分层：
  n1 通道层  —— /api/addons 鉴权、静态白名单、路径穿越、ETag、坏包的 server_error
  n2 服务端桥 —— POST /api/addons/{name}/rpc/{method}：鉴权 / 同步 / 异步 / 异常码
  n3 面板层  —— 🧩 位置、清单渲染、开关热 activate/deactivate、localStorage 记账

探针 addon 包在 e2e/conftest.py 的 session 级 autouse 夹具里落盘（必须早于
server 子进程：server 部件只在启动时加载）。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

PROBE = "e2e-probe"
BROKEN = "e2e-broken"


def _get(base: str, path: str, token: str | None = None):  # -> (status, body, headers)
    req = urllib.request.Request(base + path)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers  # HTTPMessage: 大小写不敏感
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read().decode("utf-8", "replace"), e.headers


def _post(base: str, path: str, body: object, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"raw": raw}


# ── n1 通道层 ────────────────────────────────────────────────


def test_addon_manifest_requires_token(addon_probes, server):  # noqa: ARG001
    """清单是 /api/ 下的接口 → 必须鉴权；否则同网段可枚举本机 addon 名。"""
    code, _, _ = _get(server.base_url, "/api/addons")
    assert code == 401

    code, body, _ = _get(server.base_url, "/api/addons", server.token)
    assert code == 200
    items = {a["name"]: a for a in json.loads(body)["addons"]}
    assert PROBE in items
    assert items[PROBE]["manifest"]["title"] == "探针插件"
    assert items[PROBE]["has_server"] is True
    assert items[PROBE]["server_loaded"] is True
    assert items[PROBE]["server_error"] is None


def test_addon_static_whitelist_and_traversal(addon_probes, server):  # noqa: ARG001
    """静态资源免鉴权（<script type=module> 带不了头），但扩展名白名单 + realpath 拦穿越。

    静态根是 <pkg>/client/：server 的 .py 与包根的 addon.json 都不该被吐出。
    """
    code, body, headers = _get(server.base_url, f"/addons/{PROBE}/index.js")
    assert code == 200
    assert "javascript" in headers.get("Content-Type", "")
    assert "activate" in body
    assert "no-cache" in headers.get("Cache-Control", "")

    # .py 不在白名单：目录在 DATA 下，漏一个扩展名就是整目录可下载
    assert _get(server.base_url, f"/addons/{PROBE}/notes.py")[0] == 404
    # 服务端源码 / 包根清单（在 client/ 之外）→ 进不去
    for path in (
        f"/addons/{PROBE}/server/__init__.py",
        f"/addons/{PROBE}/addon.json",
        f"/addons/{PROBE}/%2e%2e/addon.json",
    ):
        code, body, _ = _get(server.base_url, path)
        assert code == 404, f"{path} 竟然返回 {code}"
        assert "probe_ping" not in body and '"schema"' not in body
    # 穿越：编码与未编码都试，必须 404 且不吐文件内容
    for path in (f"/addons/{PROBE}/../../../tokens/.webui_token", f"/addons/{PROBE}/..%2f..%2f..%2ftokens"):
        code, body, _ = _get(server.base_url, path)
        assert code == 404, f"{path} 竟然返回 {code}"
        assert server.token not in body
    # 不存在的 addon
    assert _get(server.base_url, "/addons/nosuch/index.js")[0] == 404


def test_addon_etag_304(addon_probes, server):  # noqa: ARG001
    """改一行插件 → F5 即生效：no-cache + ETag，命中即 304。"""
    _, _, headers = _get(server.base_url, f"/addons/{PROBE}/index.js")
    etag = headers.get("ETag", "")
    assert etag.startswith("W/")
    req = urllib.request.Request(server.base_url + f"/addons/{PROBE}/index.js")
    req.add_header("If-None-Match", etag)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 304
    except urllib.error.HTTPError as e:
        with e:
            assert e.code == 304


def test_broken_server_addon_is_reported_not_fatal(addon_probes, server):  # noqa: ARG001
    """一个 addon 的 server 部件 import 期就炸 → 只记错，不能拖垮 webui。

    清单里带 server_error（面板据此显示「失败」），webui 照常健康。
    """
    assert _get(server.base_url, "/api/health")[0] == 200
    code, body, _ = _get(server.base_url, "/api/addons", server.token)
    assert code == 200
    items = {a["name"]: a for a in json.loads(body)["addons"]}
    broken = items[BROKEN]
    assert broken["has_server"] is True
    assert broken["server_loaded"] is False
    assert broken["server_error"] and "RuntimeError" in broken["server_error"]


# ── n2 服务端桥（RPC）─────────────────────────────────────────


def test_addon_rpc_requires_token(addon_probes, server):  # noqa: ARG001
    """RPC 桥在 /api/ 下 → 同样必须鉴权（否则等于开了个免鉴权的能力入口）。"""
    code, _ = _post(server.base_url, f"/api/addons/{PROBE}/rpc/probe.ping", {"params": {"msg": "x"}})
    assert code == 401


def test_addon_rpc_roundtrip(addon_probes, server):  # noqa: ARG001
    """同步方法、async 方法、模块级 rpc 表、参数透传，都经单一入口。"""
    code, data = _post(server.base_url, f"/api/addons/{PROBE}/rpc/probe.ping", {"params": {"msg": "hi"}}, server.token)
    assert code == 200, data
    assert data["result"]["pong"] == "hi"
    assert data["result"]["addon"] == PROBE

    code, data = _post(
        server.base_url, f"/api/addons/{PROBE}/rpc/probe.async", {"params": {"nums": [1, 2, 3]}}, server.token
    )
    assert code == 200, data
    assert data["result"] == {"sum": 6}

    # 模块级 rpc 表（不写 register() 也能被桥到）
    code, data = _post(server.base_url, f"/api/addons/{PROBE}/rpc/probe.echo", {"params": {"a": 1}}, server.token)
    assert code == 200, data
    assert data["result"] == {"echo": {"a": 1}}


def test_addon_rpc_errors_are_contained(addon_probes, server):  # noqa: ARG001
    """错误码：方法/包不存在 404、params 非对象 400、addon 自己炸 500（且 webui 还活着）。"""
    base = server.base_url
    assert _post(base, f"/api/addons/{PROBE}/rpc/nosuch.method", {"params": {}}, server.token)[0] == 404
    assert _post(base, "/api/addons/nosuch/rpc/x", {"params": {}}, server.token)[0] == 404

    # 参数形态不对：params 必须是对象
    code, _ = _post(base, f"/api/addons/{PROBE}/rpc/probe.ping", {"params": [1, 2]}, server.token)
    assert code == 400

    # addon 自己抛异常 → 500，detail 带类型名；但 webui 进程不受影响
    code, data = _post(base, f"/api/addons/{PROBE}/rpc/probe.boom", {"params": {}}, server.token)
    assert code == 500
    assert "RuntimeError" in data.get("detail", "")
    assert _get(base, "/api/health")[0] == 200
    code, _ = _post(base, f"/api/addons/{PROBE}/rpc/probe.ping", {"params": {"msg": "still alive"}}, server.token)
    assert code == 200


# ── n3 面板层（宿主自己的管理器：🧩 顶栏按钮 + 下拉面板）──────────


def test_addon_panel_lists_and_toggles(page):
    """🧩 按钮在 #themeBtn 左侧；面板列出磁盘 addon；开关热 activate/deactivate 且写 localStorage。"""
    btn = page.locator("#fpAddonBtn")
    expect(btn).to_be_visible(timeout=20000)
    assert page.evaluate(
        "() => document.getElementById('fpAddonBtn').nextElementSibling === document.getElementById('themeBtn')"
    ), "addon 按钮必须紧挨在 #themeBtn 之前（用户要的位置）"

    # 默认启用 → 探针在登录后已被 activate（它只写全局，不碰 DOM）
    page.wait_for_function("() => !!window.__e2eAddonProbe", timeout=20000)
    assert page.evaluate("() => window.__e2eAddonProbe.title") == "探针插件"

    btn.click()
    panel = page.locator(".fp-addon-panel")
    expect(panel).to_be_visible()
    row = panel.locator(".fp-addon-row", has_text="探针插件")
    expect(row).to_be_visible(timeout=10000)
    # 坏包的 server_error 要看得见（面板显示「失败」）
    expect(panel.locator(".fp-addon-row", has_text="坏探针")).to_contain_text("失败", timeout=10000)

    sw = row.locator(".fp-addon-switch")
    assert sw.get_attribute("aria-checked") == "true"

    sw.click()  # 关：deactivate 立即生效（不刷新）
    page.wait_for_function("() => typeof window.__e2eAddonProbe === 'undefined'", timeout=10000)
    assert json.loads(page.evaluate("() => localStorage.getItem('fp_addons_enabled')"))[PROBE] is False

    sw.click()  # 再开：activate 重跑（ESM 模块体不重跑，命中缓存）
    page.wait_for_function("() => !!window.__e2eAddonProbe", timeout=10000)
    assert json.loads(page.evaluate("() => localStorage.getItem('fp_addons_enabled')"))[PROBE] is True


def test_addon_panel_closes_on_escape(page):
    """面板是宿主的下拉浮层：Esc 关掉（与 🧩 的点击开合同一套）。"""
    btn = page.locator("#fpAddonBtn")
    expect(btn).to_be_visible(timeout=20000)
    btn.click()
    panel = page.locator(".fp-addon-panel")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
