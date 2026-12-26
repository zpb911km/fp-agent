"""PluginRegistry.scan 的卫生边界：验证脚本不得被执行。

背景（2026-12-26 实证，非假说）：scan 对插件目录里每个 ``*.py`` 走
``exec_module``——**执行顶层代码**，不是静态检查。用户扩展目录里放验证脚本
是常见习惯，而脚本顶层常有 ``os.environ`` 注入 / ``sys.path`` 改写 / 立即跑断言。
真实事故：``private/plugins/test_python_guard.py`` 顶层
``os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(...)`` 被 scan 执行，
整个活进程的数据目录被劫持到 /tmp —— reflection 工具报「空库」（磁盘 50 条）、
journal / token 等运行产物写进临时目录。

因此 scan 必须按文件名把验证脚本挡在 exec 之外：``test_*.py`` / ``conftest.py``。
本测试用「副作用探针」证伪：脚本若被执行，marker 文件与环境变量必然出现。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fp_core.core.lifecycle import LifecycleManager
from fp_core.plugins.base.plugin import PluginRegistry

CANARY_ENV = "FP_SCAN_HYGIENE_CANARY"

_GOOD_PLUGIN = """
from fp_core.plugins.base.plugin import Plugin


class GoodPlugin(Plugin):
    name = "good"

    def on_register(self, lifecycle):
        pass

    def on_unregister(self):
        pass
"""


def _booby_source(marker: Path) -> str:
    """顶层带副作用的「验证脚本」：被执行就会留下两处痕迹。"""
    return f"import os\nos.environ[{CANARY_ENV!r}] = 'executed'\nopen({str(marker)!r}, 'w').write('executed')\n"


@pytest.fixture(autouse=True)
def _clean_canary():
    os.environ.pop(CANARY_ENV, None)
    yield
    os.environ.pop(CANARY_ENV, None)


def _scan(pdir: Path) -> list[str]:
    return PluginRegistry(LifecycleManager()).scan(str(pdir))


def test_scan_does_not_exec_test_scripts(tmp_path: Path):
    """test_*.py 与真插件同目录：插件照常注册，脚本顶层副作用零发生。"""
    marker = tmp_path / "booby_ran.txt"
    (tmp_path / "good.py").write_text(_GOOD_PLUGIN, encoding="utf-8")
    (tmp_path / "test_booby.py").write_text(_booby_source(marker), encoding="utf-8")

    registered = _scan(tmp_path)

    assert "good" in registered, "真插件必须照常加载"
    assert "test_booby" not in registered
    assert not marker.exists(), "test_*.py 被 exec 了（副作用探针命中）"
    assert CANARY_ENV not in os.environ, "test_*.py 改了活进程环境变量"


def test_scan_does_not_exec_conftest(tmp_path: Path):
    marker = tmp_path / "conftest_ran.txt"
    (tmp_path / "conftest.py").write_text(_booby_source(marker), encoding="utf-8")

    assert _scan(tmp_path) == []
    assert not marker.exists()
    assert CANARY_ENV not in os.environ


def test_prefix_wins_even_if_script_defines_plugin(tmp_path: Path):
    """test_*.py 里即便定义了 Plugin 子类也不加载——命名约定优先于内容。"""
    marker = tmp_path / "plugin_script_ran.txt"
    (tmp_path / "test_with_plugin.py").write_text(_booby_source(marker) + _GOOD_PLUGIN, encoding="utf-8")

    assert _scan(tmp_path) == []
    assert not marker.exists()
    assert CANARY_ENV not in os.environ


def test_existing_switches_still_work(tmp_path: Path):
    """回归护栏：.disabled / _内部文件 / 无 __init__.py 的目录仍被跳过。"""
    (tmp_path / "good.py").write_text(_GOOD_PLUGIN, encoding="utf-8")
    (tmp_path / "off.py.disabled").write_text(_GOOD_PLUGIN, encoding="utf-8")
    (tmp_path / "_internal.py").write_text(_GOOD_PLUGIN, encoding="utf-8")
    (tmp_path / "notapkg").mkdir()  # 目录但无 __init__.py

    assert _scan(tmp_path) == ["good"]
