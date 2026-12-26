"""reload 的 exec 环境不得继承运行期污染（2026-12-26 实证）。

事故：插件扫描 exec 了验证脚本顶层的 ``os.environ["XDG_DATA_HOME"]=mkdtemp(...)``，
活进程数据目录被劫持到 /tmp。而 handoff 用 ``dict(os.environ)`` 组 exec 环境 →
污染跟着重启走，reload 也治不好。sanitize_reexec_env 按启动快照复位路径类键。
"""

from __future__ import annotations

from fp_core.core.handoff import read_launch_env, sanitize_reexec_env


def test_reverts_runtime_injected_key():
    env = {"XDG_DATA_HOME": "/tmp/python_guard_test_x", "PATH": "/usr/bin"}
    out, reverted = sanitize_reexec_env(env, {"PATH": "/usr/bin"})
    assert "XDG_DATA_HOME" not in out, "启动时不存在的键必须删掉，而不是带进新进程"
    assert reverted == ["XDG_DATA_HOME"]
    assert out["PATH"] == "/usr/bin"
    assert "XDG_DATA_HOME" in env, "不得原地修改入参"


def test_restores_overwritten_value():
    env = {"XDG_DATA_HOME": "/tmp/hijack"}
    out, reverted = sanitize_reexec_env(env, {"XDG_DATA_HOME": "/home/u/.local/share"})
    assert out["XDG_DATA_HOME"] == "/home/u/.local/share"
    assert reverted == ["XDG_DATA_HOME"]


def test_untouched_when_clean():
    env = {"XDG_DATA_HOME": "/home/u/.local/share", "FP_RELOAD_SID": "s1"}
    out, reverted = sanitize_reexec_env(env, dict(env))
    assert out == env
    assert reverted == []


def test_no_baseline_means_no_guessing():
    env = {"XDG_DATA_HOME": "/tmp/whatever"}
    out, reverted = sanitize_reexec_env(env, None)
    assert out == env and reverted == []


def test_non_path_keys_are_left_alone():
    """只复位路径类键：运行期设的代理/开关不属本函数管辖。"""
    env = {"HTTPS_PROXY": "http://127.0.0.1:7890", "FP_SOMETHING": "1"}
    out, reverted = sanitize_reexec_env(env, {})
    assert out == env and reverted == []


def test_read_launch_env_shape():
    """真实 proc 读取：能拿到就必含 PATH，且不含运行期注入的探针键。"""
    import os

    os.environ["FP_ENV_HYGIENE_PROBE"] = "runtime-only"
    try:
        baseline = read_launch_env()
        if baseline is not None:  # 非 Linux 无 proc → 跳过断言
            assert "PATH" in baseline
            assert "FP_ENV_HYGIENE_PROBE" not in baseline
    finally:
        os.environ.pop("FP_ENV_HYGIENE_PROBE", None)
