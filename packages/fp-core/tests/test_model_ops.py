"""模型切换的内核能力契约测试

锁死三件事（此前都长在 public/commands/model.py 这一个壳里）：
  1. config.list_models()  有序展平（i 从 1 起）+ find_model 精确查
  2. model_ops.switch_model()  换芯 → 同步 agent.client → 落盘 → 同步内存态
  3. 换完发 ON_MODEL_CHANGED（EventBridge 据此广播 model_changed）
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("XDG_CONFIG_HOME", os.path.join(tempfile.gettempdir(), "fp_test_config"))
os.environ.setdefault("XDG_DATA_HOME", os.path.join(tempfile.gettempdir(), "fp_test_data"))
os.environ.setdefault("APPDATA", os.path.join(tempfile.gettempdir(), "fp_test_appdata"))
os.environ.setdefault("LOCALAPPDATA", os.path.join(tempfile.gettempdir(), "fp_test_localappdata"))

from fp_core import config  # noqa: E402
from fp_core.core import model_ops  # noqa: E402
from fp_core.core.lifecycle import HookContext, LifecycleHook, LifecycleManager  # noqa: E402

PROVIDERS: dict[str, Any] = {
    "p1": {
        "api_key": "k1",
        "base_url": "https://a.example.com/v1",
        "models": {"m1": {}, "m2": {"temperature": 0.2, "max_tokens": 100}},
    },
    "p2": {"api_key": "k2", "base_url": "https://b.example.com/v1", "models": {"m3": {}}},
}


class FakeClient:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeLLM:
    """最小 LLMService 替身：switch_model 只碰 _client / _config。"""

    def __init__(self) -> None:
        self._client: Any = FakeClient()
        self._config = SimpleNamespace(model="m1")

    @property
    def model(self) -> str:
        return str(self._config.model)

    def apply(self, client: Any, config: Any) -> None:
        self._client = client
        self._config = config


def _state(lm: LifecycleManager | None = None) -> Any:
    llm = FakeLLM()
    agent = SimpleNamespace(client=llm._client)
    return SimpleNamespace(llm=llm, agent=agent, lifecycle=lm or LifecycleManager())


def _patch_config(monkeypatch: Any, tmp_path: Any, *, active: str = "p1/m1") -> str:
    config._json_cfg = {"LLM_PROVIDERS": PROVIDERS, "ACTIVE_LLM": active, "LLM_MODEL": "m1"}
    cfg_path = str(tmp_path / "config.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"LLM_PROVIDERS": PROVIDERS, "ACTIVE_LLM": active, "LLM_MODEL": "m1"}, f)
    monkeypatch.setattr(config, "USER_CONFIG_PATH", cfg_path)
    return cfg_path


# ── 1. 模型目录 ────────────────────────────────────────────────


def test_list_models_ordered_and_numbered(monkeypatch: Any, tmp_path: Any) -> None:
    _patch_config(monkeypatch, tmp_path)
    entries = config.list_models()
    assert [e["kid"] for e in entries] == ["p1/m1", "p1/m2", "p2/m3"]
    assert [e["i"] for e in entries] == [1, 2, 3]  # 序号即行号，所见即所用
    assert entries[1]["note"] == "temp=0.2 · max_tokens=100"
    assert entries[0]["note"] == ""


def test_find_model_exact_only(monkeypatch: Any, tmp_path: Any) -> None:
    _patch_config(monkeypatch, tmp_path)
    assert config.find_model("p1/m2") is not None
    assert config.find_model("m2") is None  # 只认 provider/model 精确形
    assert config.find_model("p1/nope") is None


def test_list_models_empty_when_no_providers(monkeypatch: Any, tmp_path: Any) -> None:
    config._json_cfg = {"LLM_API_KEY": "k", "LLM_API_BASE_URL": "u", "LLM_MODEL": "m"}
    assert config.list_models() == []


# ── 2. 换芯 ────────────────────────────────────────────────────


def test_switch_model_swaps_and_persists(monkeypatch: Any, tmp_path: Any) -> None:
    cfg_path = _patch_config(monkeypatch, tmp_path)
    st = _state()
    old_client = st.llm._client

    res = asyncio.run(model_ops.switch_model(st, "p1", "m2"))

    assert res["ok"] is True and res["kid"] == "p1/m2" and res["model"] == "m2"
    assert res["persisted"] is True
    # 换芯
    assert st.llm._client is not old_client
    assert st.llm._config.model == "m2"
    assert st.llm._config.temperature == 0.2
    # agent.client 同步（shutdown 才关得到新连接）
    assert st.agent.client is st.llm._client
    # 旧连接关掉
    assert old_client.closed is True
    # 落盘：ACTIVE_LLM 真源 + 顶层三键镜像
    with open(cfg_path, encoding="utf-8") as f:
        saved = json.load(f)
    assert saved["ACTIVE_LLM"] == "p1/m2"
    assert saved["LLM_MODEL"] == "m2"
    assert saved["LLM_API_BASE_URL"] == "https://a.example.com/v1"
    # 内存态同步
    assert config.LLM_MODEL == "m2"


def test_switch_model_unknown_provider_raises_and_keeps_state(monkeypatch: Any, tmp_path: Any) -> None:
    _patch_config(monkeypatch, tmp_path)
    st = _state()
    client = st.llm._client
    try:
        asyncio.run(model_ops.switch_model(st, "nope", "x"))
        raise AssertionError("应当抛 ValueError")
    except ValueError:
        pass
    assert st.llm._client is client  # 构造失败不动当前状态


def test_switch_model_rejects_foreign_llm(monkeypatch: Any, tmp_path: Any) -> None:
    _patch_config(monkeypatch, tmp_path)
    st = SimpleNamespace(llm=SimpleNamespace(), agent=None, lifecycle=LifecycleManager())
    try:
        asyncio.run(model_ops.switch_model(st, "p1", "m1"))
        raise AssertionError("应当抛 TypeError")
    except TypeError:
        pass


# ── 3. 事件 ────────────────────────────────────────────────────


def test_switch_model_emits_model_changed(monkeypatch: Any, tmp_path: Any) -> None:
    _patch_config(monkeypatch, tmp_path)
    lm = LifecycleManager()
    seen: list[dict[str, Any]] = []

    def cb(ctx: HookContext, **kw: Any) -> None:
        seen.append(dict(ctx.data))

    lm.register(LifecycleHook.ON_MODEL_CHANGED, cb, name="t_model_changed")
    st = _state(lm)

    asyncio.run(model_ops.switch_model(st, "p2", "m3"))

    assert len(seen) == 1
    assert seen[0]["kid"] == "p2/m3"
    assert seen[0]["provider"] == "p2"
    assert seen[0]["model"] == "m3"
