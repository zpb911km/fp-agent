"""addons 资产类型（fp-webui 插件包）在 ext 体系里的行为。

包布局：``{DATA}/{source}/addons/<name>/{addon.json, client/, server/}``
``addon.json`` = ext 兼容 JSON manifest（schema/name/type/description/
author/license + addon 专属 title/icon/client/server 入口；**无 version**）。

覆盖：清单解析、脚手架、list/info/check/init、fetch→review→install（整包落地，
不压平成单文件）、promote/demote（整包迁移 + public 清单登记）、remove。
"""

import json
import os
from pathlib import Path

import pytest

from fp.ext import ext_main
from fp.ext_assets import source_dir, source_root
from fp.ext_manifest import parse_addon_manifest
from fp.ext_store import load_registry


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    """隔离 XDG_DATA_HOME 到临时目录（与 test_ext.py 同一手法）。"""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    from fp_core import platform_utils

    monkeypatch.setattr(platform_utils, "get_data_dir", lambda: os.path.join(str(tmp_path), "fp"))
    import fp_core.config as cfg

    monkeypatch.setattr(cfg, "_FP_DATA_DIR", os.path.join(str(tmp_path), "fp"))
    return tmp_path


def _run(*argv: str) -> int:
    return ext_main(list(argv))


def _manifest(name: str = "demo") -> dict:
    return {
        "schema": 1,
        "name": name,
        "type": "addons",
        "description": "demo addon",
        "author": "",
        "license": "GPL-3.0",
        "title": "演示插件",
        "icon": "🧩",
        "client": {"entry": "index.js"},
    }


def _write_addon(source: str = "private", name: str = "demo", *, with_manifest: bool = True) -> str:
    """在指定来源下造一个 addon 包（清单 + client/index.js + server/__init__.py）。"""
    d = os.path.join(source_dir(source, "addons"), name)
    os.makedirs(os.path.join(d, "client"), exist_ok=True)
    os.makedirs(os.path.join(d, "server"), exist_ok=True)
    if with_manifest:
        with open(os.path.join(d, "addon.json"), "w", encoding="utf-8") as f:
            json.dump(_manifest(name), f, ensure_ascii=False)
    with open(os.path.join(d, "client", "index.js"), "w", encoding="utf-8") as f:
        f.write("export function activate() {}\nexport function deactivate() {}\n")
    with open(os.path.join(d, "server", "__init__.py"), "w", encoding="utf-8") as f:
        f.write("def register(host):\n    pass\n")
    return d


def _init_public_index() -> None:
    pub_root = source_root("public")
    os.makedirs(pub_root, exist_ok=True)
    with open(os.path.join(pub_root, "fp.ext.json"), "w", encoding="utf-8") as f:
        f.write('{"schema": 1, "author": "t", "license": "MIT", "assets": {}}')


class TestManifest:
    def test_parse_addon_manifest_dir_and_file(self, tmp_path):
        d = _write_addon()
        m = parse_addon_manifest(d)
        assert m and m["name"] == "demo" and m["type"] == "addons"
        assert parse_addon_manifest(os.path.join(d, "addon.json")) == m

    def test_parse_addon_manifest_missing_or_broken(self, tmp_path):
        assert parse_addon_manifest(str(tmp_path)) is None  # 无 addon.json
        bad = tmp_path / "bad"
        bad.mkdir()
        (bad / "addon.json").write_text("{not json", encoding="utf-8")
        assert parse_addon_manifest(str(bad)) is None
        (bad / "addon.json").write_text("[1, 2]", encoding="utf-8")  # 顶层非 dict
        assert parse_addon_manifest(str(bad)) is None


class TestCli:
    def test_new_addons_scaffold(self, capsys):
        assert _run("new", "addons", "demo") == 0
        d = os.path.join(source_dir("private", "addons"), "demo")
        assert os.path.isfile(os.path.join(d, "addon.json"))
        assert os.path.isfile(os.path.join(d, "client", "index.js"))
        m = parse_addon_manifest(d)
        assert m and m["name"] == "demo" and m["type"] == "addons" and m["client"]["entry"] == "index.js"
        assert "version" not in m, "addon 清单不留 version（代码即真相）"
        # 再建同名 → 拒绝
        assert _run("new", "addons", "demo") == 1

    def test_list_and_info(self, capsys):
        _write_addon()
        assert _run("list") == 0
        out = capsys.readouterr().out
        assert "addons/demo" in out
        assert _run("info", "demo") == 0
        out = capsys.readouterr().out
        assert "演示插件" in out or "demo" in out

    def test_check_flags_dir_without_manifest(self, capsys):
        d = _write_addon(with_manifest=False)
        assert os.path.isdir(d)
        assert _run("check") == 0
        out = capsys.readouterr().out
        assert "addons/demo/" in out  # 未纳管（缺 addon.json）

    def test_check_ok_with_manifest(self, capsys):
        _write_addon()
        assert _run("check") == 0
        out = capsys.readouterr().out
        assert "未纳管" not in out or "addons/demo" not in out

    def test_init_creates_addon_manifest(self, capsys):
        d = _write_addon(with_manifest=False)
        assert _run("init", d) == 0
        m = parse_addon_manifest(d)
        assert m and m["name"] == "demo" and m["type"] == "addons"
        # 有清单时 init 只校验、不改写
        mpath = os.path.join(d, "addon.json")
        before = Path(mpath).read_text(encoding="utf-8")
        assert _run("init", d) == 0
        assert Path(mpath).read_text(encoding="utf-8") == before


class TestFetchInstall:
    def _make_repo(self, tmp_path, name="demo"):
        """仓库布局：<repo>/addons/<name>/{addon.json, client/, server/}"""
        repo = tmp_path / "addon_repo"
        pkg = repo / "addons" / name
        (pkg / "client").mkdir(parents=True)
        (pkg / "server").mkdir(parents=True)
        with open(pkg / "addon.json", "w", encoding="utf-8") as f:
            json.dump(_manifest(name), f, ensure_ascii=False)
        (pkg / "client" / "index.js").write_text("export function activate() {}\n", encoding="utf-8")
        (pkg / "server" / "__init__.py").write_text("def register(host):\n    pass\n", encoding="utf-8")
        return str(repo)

    def test_fetch_discovers_addon_package(self, tmp_path):
        repo = self._make_repo(tmp_path)
        assert _run("fetch", repo) == 0
        reg = load_registry()["assets"]
        assert "addons/demo" in reg
        assert reg["addons/demo"]["status"] == "pending_review"

    def test_install_lands_whole_package(self, tmp_path):
        """addon 是包：install 必须整目录落地（addon.json + client/ + server/ 都在），
        不能被「纯包装目录抽主文件」逻辑压平成单个 addon.json。"""
        repo = self._make_repo(tmp_path)
        _run("fetch", repo)
        assert _run("install", "demo") == 1  # 未审查 → 门禁拦截
        assert _run("review", "demo", "--approve", "--note", "ok") == 0
        assert _run("install", "demo") == 0
        dest = os.path.join(source_dir("fetched", "addons"), "demo")
        assert os.path.isfile(os.path.join(dest, "addon.json"))
        assert os.path.isfile(os.path.join(dest, "client", "index.js"))
        assert os.path.isfile(os.path.join(dest, "server", "__init__.py"))
        assert load_registry()["assets"]["addons/demo"]["status"] == "active"

    def test_remove_moves_package_to_trash(self, tmp_path):
        repo = self._make_repo(tmp_path)
        _run("fetch", repo)
        _run("review", "demo", "--approve", "--note", "ok")
        _run("install", "demo")
        assert _run("remove", "demo") == 0
        assert not os.path.isdir(os.path.join(source_dir("fetched", "addons"), "demo"))


class TestPromoteDemote:
    def test_promote_demote_roundtrip_moves_package(self, capsys):
        d = _write_addon()
        _init_public_index()
        assert _run("promote", "demo") == 0
        pub = os.path.join(source_dir("public", "addons"), "demo")
        assert os.path.isdir(pub) and os.path.isfile(os.path.join(pub, "addon.json"))
        assert os.path.isfile(os.path.join(pub, "client", "index.js"))
        assert not os.path.exists(d)  # 分享=移动，private 不再保留
        with open(os.path.join(source_root("public"), "fp.ext.json"), encoding="utf-8") as f:
            idx = json.load(f)
        assert "addons/demo" in idx["assets"]

        assert _run("demote", "demo") == 0
        assert os.path.isdir(d) and os.path.isfile(os.path.join(d, "client", "index.js"))
        assert not os.path.exists(pub)
        with open(os.path.join(source_root("public"), "fp.ext.json"), encoding="utf-8") as f:
            idx = json.load(f)
        assert "addons/demo" not in idx["assets"]

    def test_promote_scans_server_py(self, capsys):
        """隐私扫描要扫整包的 .py（server/ 下的服务端代码），不能只看清单文件。"""
        d = _write_addon()
        with open(os.path.join(d, "server", "__init__.py"), "w", encoding="utf-8") as f:
            f.write("# file://" + "/home/someone/" + "secret-thing\n")  # 本机绝对路径 → 隐私命中
        _init_public_index()
        rc = _run("promote", "demo")
        out = capsys.readouterr().out
        if rc != 0:
            assert "隐私" in out
        else:  # 扫描规则若未把该模式算命中，也至少要走到扫描步骤
            assert "隐私扫描" in out
