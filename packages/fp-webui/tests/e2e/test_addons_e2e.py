"""客户端插件通道（实验 · 暂行）e2e：`/api/addons` + `/addons/*` + 引导插件菜单。

权责提醒：宿主只提供**文件通道**（清单 + 静态资源）和 main.js 里一行硬编码 import；
菜单/开关/样式全部在插件自己里。所以本文件分两层断言：

  n1 通道层（不依赖任何插件存在）：鉴权、扩展名白名单、路径穿越、ETag。
  n2 菜单层（依赖装了引导插件 protocol-draft）：按钮挂在 #themeBtn 左侧、能开关插件。

n2 的插件来自本机真实数据目录——e2e 用隔离数据目录起服务，插件必然缺席，
所以缺席时 skip 而不是假绿（与 fp-core/tests/test_subagent_asset.py 同一取舍）。
"""

from __future__ import annotations

import json
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

PROBE = "e2e-probe"
REAL_DATA_DIR = os.environ.get("FP_TEST_REAL_DATA_DIR", "")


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


@pytest.fixture()
def probe_pkg():
    """在**隔离数据目录**里造一个探针插件 + 一个 .py（验证白名单拒绝）。

    必须在 `server` 之前实例化：插件目录是服务进程启动时按同一份 env 算出来的
    路径，服务起来后再写文件当然也能读到（清单是每次请求现扫），但 n2 的
    import 也会立刻生效——这里先写，两类断言都稳。
    """
    addons = Path(os.environ["XDG_DATA_HOME"]) / "fp" / "private" / "addons"
    d = addons / PROBE
    d.mkdir(parents=True, exist_ok=True)
    (d / "addon.json").write_text(
        json.dumps({"name": PROBE, "title": "探针插件", "version": "0.0.1", "api": 1, "icon": "🔬"}),
        encoding="utf-8",
    )
    (d / "index.js").write_text(
        "let el = null;\n"
        "export function activate() {\n"
        "  el = document.createElement('div');\n"
        "  el.id = 'e2eAddonMarker';\n"
        "  el.textContent = 'probe active';\n"
        "  document.body.appendChild(el);\n"
        "}\n"
        "export function deactivate() {\n"
        "  if (el && el.parentNode) el.parentNode.removeChild(el);\n"
        "  el = null;\n"
        "}\n",
        encoding="utf-8",
    )
    (d / "notes.py").write_text("raise SystemExit('never served')\n", encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


# ── n1 通道层 ────────────────────────────────────────────────


def test_addon_manifest_requires_token(probe_pkg, server):
    """清单是 /api/ 下的接口 → 必须鉴权；否则同网段可枚举本机插件名。"""
    assert probe_pkg.is_dir()
    code, _, _ = _get(server.base_url, "/api/addons")
    assert code == 401

    code, body, _ = _get(server.base_url, "/api/addons", server.token)
    assert code == 200
    names = [a["name"] for a in json.loads(body)["addons"]]
    assert PROBE in names


def test_addon_static_whitelist_and_traversal(probe_pkg, server):
    """静态资源免鉴权（<script type=module> 带不了头），但扩展名白名单 + realpath 拦穿越。"""
    code, body, headers = _get(server.base_url, f"/addons/{PROBE}/index.js")
    assert code == 200
    assert "javascript" in headers.get("Content-Type", "")
    assert "activate" in body
    assert "no-cache" in headers.get("Cache-Control", "")

    # .py 不在白名单：目录在 DATA 下，漏一个扩展名就是整目录可下载
    assert _get(server.base_url, f"/addons/{PROBE}/notes.py")[0] == 404
    # 穿越：编码与未编码都试，必须 404 且不吐文件内容
    for path in (f"/addons/{PROBE}/../../../tokens/.webui_token", f"/addons/{PROBE}/..%2f..%2f..%2ftokens"):
        code, body, _ = _get(server.base_url, path)
        assert code == 404, f"{path} 竟然返回 {code}"
        assert server.token not in body
    # 不存在的插件
    assert _get(server.base_url, "/addons/nosuch/index.js")[0] == 404


def test_addon_etag_304(probe_pkg, server):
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


# ── n2 菜单层（需要本机装了引导插件）─────────────────────────


@pytest.fixture()
def manager_pkg(probe_pkg):
    """把本机真实的引导插件复制进隔离目录；没装就 skip（缺席是合法状态）。"""
    src = Path(REAL_DATA_DIR) / "private" / "addons" / "protocol-draft" if REAL_DATA_DIR else None
    if not src or not (src / "index.js").is_file():
        pytest.skip("本机未安装引导插件 protocol-draft，跳过菜单层断言")
    dst = probe_pkg.parent / "protocol-draft"
    shutil.copytree(src, dst, dirs_exist_ok=True)
    yield dst
    shutil.rmtree(dst, ignore_errors=True)


def test_addon_menu_left_of_theme_and_toggle(manager_pkg, page):
    """按钮在 #themeBtn 左侧；面板列出磁盘插件；开关能 activate/deactivate（C 语义的前半）。"""
    btn = page.locator("#fpAddonBtn")
    expect(btn).to_be_visible(timeout=20000)
    assert page.evaluate(
        "() => document.getElementById('fpAddonBtn').nextElementSibling === document.getElementById('themeBtn')"
    ), "插件按钮必须紧挨在 #themeBtn 之前（用户要的位置）"

    btn.click()
    panel = page.locator(".fp-addon-panel")
    expect(panel).to_be_visible()
    row = panel.locator(".fp-addon-row", has_text="探针插件")
    expect(row).to_be_visible(timeout=10000)

    sw = row.locator(".fp-addon-switch")
    if sw.get_attribute("aria-checked") != "true":  # 默认启用，兜底
        sw.click()
    expect(page.locator("#e2eAddonMarker")).to_be_visible(timeout=10000)

    sw.click()  # 关：deactivate 立即生效
    expect(page.locator("#e2eAddonMarker")).to_have_count(0, timeout=10000)
    assert json.loads(page.evaluate("() => localStorage.getItem('fp_addons_enabled')"))[PROBE] is False

    sw.click()  # 再开：activate 重跑（模块体不重跑，命中 ESM 缓存）
    expect(page.locator("#e2eAddonMarker")).to_be_visible(timeout=10000)
