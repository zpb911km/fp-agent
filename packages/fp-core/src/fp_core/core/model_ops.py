"""model_ops — 模型切换的内核能力（换芯 + 落盘 + 同步内存态 + 发事件）

为什么要独立成内核模块：换模型的三步（替换运行中 LLMService 的 client/config、
写回 ACTIVE_LLM、同步 config 模块内存态）此前长在 ``public/commands/model.py``
这一个**壳**里，并且直接改 ``svc._client`` / ``agent.client`` 私有字段。结果是：

  · 能力只在命令里 —— 任何别的壳（ACP、webui addon）想换模型只能
    ``portal.run.command("/model <kid>")`` 把机器意图拼成人话命令行；
  · 两份代码两套判据 —— 调用方只能靠比对 ``portal.run.status.model`` 猜成败；
  · 换完没人通知 —— 模型变了内核不广播，前端只能盯徽章 DOM。

现在：本模块是唯一实现；``portal.run.set_model(kid)`` 是唯一公开入口；
``/model`` 命令退化为「人话解析 + 文本排版」。

调用纪律（与 agent 侧一致，别改顺序）：
  1. 先构造新 client / LLMConfig（构造失败 → 当前状态原样，不丢）
  2. 再换 svc._client / svc._config，并同步 agent.client（shutdown 才能关到新连接）
  3. 关旧 client（失败不影响切换结果）
  4. 落盘 ACTIVE_LLM + 顶层三键镜像；写盘失败不回滚运行态（但如实上报）
  5. config.set_active_llm_state 同步内存态
  6. 发 ON_MODEL_CHANGED（EventBridge → EventBus → 前端）
"""

from __future__ import annotations

from typing import Any

from fp_core import config
from fp_core.core.lifecycle import LifecycleHook
from fp_core.core.llm_client import Client
from fp_core.core.llm_service import LLMConfig
from fp_core.core.state import State

__all__ = ["switch_model", "close_client"]


async def close_client(client: Any) -> None:
    """关掉一个旧 LLM client（同步/异步 close 都吃；失败静默 —— 旧连接不关不影响切换）。"""
    if client is None:
        return
    close = getattr(client, "close", None)
    if close is None:
        return
    try:
        result = close()
        if hasattr(result, "__await__"):
            await result
    except Exception:  # noqa: BLE001 — 关闭失败绝不该让切换失败
        pass


async def switch_model(state: State, provider: str, model: str) -> dict[str, Any]:
    """把运行中的模型就地切到 ``provider/model`` 并持久化。

    Raises:
        ValueError: 供应点不在 LLM_PROVIDERS 表中（无法解析参数）
        TypeError:  state.llm 不是可运行时换芯的 LLMService 实例

    Returns:
        ``{ok, kid, provider, model, base_url, temperature, max_tokens,
        extra_body, persisted, persist_error}``
    """
    params = config.resolve_llm_params(provider, model)
    if params is None:
        raise ValueError(f"供应点 `{provider}/{model}` 无法解析（不在 LLM_PROVIDERS 表中）")

    svc = state.llm
    if not (hasattr(svc, "_client") and hasattr(svc, "_config")):
        raise TypeError("当前 LLM 服务对象不支持运行时切换（非 LLMService 实例）")

    # 1. 先造新的：构造抛异常时下面两步还没执行 → 当前状态原样
    new_client = Client(
        api_key=params["api_key"],
        base_url=params["base_url"],
        timeout=params["timeout"],
    )
    new_config = LLMConfig(
        model=params["model"],
        temperature=params["temperature"],
        max_tokens=params["max_tokens"],
        extra_body=params["extra_body"],
    )

    # 2. 就地换芯 + 同步 agent.client（agent shutdown 时关的是它）
    old_client = getattr(svc, "_client", None)
    svc.apply(new_client, new_config)
    agent = getattr(state, "agent", None)
    if agent is not None and hasattr(agent, "client"):
        agent.client = new_client

    # 3. 换完再关旧的（旧连接池关闭失败不影响切换结果）
    await close_client(old_client)

    # 4. 落盘：ACTIVE_LLM 真源 + 顶层三键镜像（温度/上限不镜像，保留全局默认）
    cfg = config.load_user_config()
    cfg[config.ACTIVE_LLM_KEY] = f"{provider}/{model}"
    cfg["LLM_API_KEY"] = params["api_key"]
    cfg["LLM_API_BASE_URL"] = params["base_url"]
    cfg["LLM_MODEL"] = params["model"]
    persisted = True
    persist_error = ""
    try:
        config.save_user_config(cfg)
    except OSError as e:  # 只读文件系统 / 权限：运行态已切，如实上报
        persisted = False
        persist_error = str(e)

    # 5. 同步模块内存态（config.LLM_* / ACTIVE_LLM 不再滞后）
    config.set_active_llm_state(
        provider=provider,
        model=params["model"],
        api_key=params["api_key"],
        base_url=params["base_url"],
        temperature=params["temperature"],
        max_tokens=params["max_tokens"],
        extra_body=params["extra_body"],
        timeout=params["timeout"],
        retry_count=params["retry_count"],
    )

    kid = f"{provider}/{model}"
    # 6. 广播：模型是进程级状态，所有前端/订阅者都要跟着走
    await state.lifecycle.emit(
        LifecycleHook.ON_MODEL_CHANGED,
        kid=kid,
        provider=provider,
        model=params["model"],
        base_url=params["base_url"],
    )

    return {
        "ok": True,
        "kid": kid,
        "provider": provider,
        "model": params["model"],
        "base_url": params["base_url"],
        "temperature": params["temperature"],
        "max_tokens": params["max_tokens"],
        "extra_body": dict(params["extra_body"]),
        "persisted": persisted,
        "persist_error": persist_error,
    }
