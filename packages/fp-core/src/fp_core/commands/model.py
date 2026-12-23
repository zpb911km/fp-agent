"""model 命令 — 查看/切换 LLM 供应商·模型（**薄壳**）

内核实现在 ``fp_core.core.model_ops.switch_model``（换芯 + 落盘 + 同步内存态 +
广播 ``model_changed``）。本命令只做三件事：

  1. 解析人话：序号 / ``provider/model`` / 供应商名 / 裸模型名 → kid
  2. 调内核：``switch_model(state, provider, model)``（或 ``portal.run.set_model(kid)``）
  3. 排版文本：列表、注记、结果说明

不 import 内核私有面、不改 ``svc._client`` / ``agent.client``、不自己写盘。

用法：
  /model                有序列表（带序号）+ 当前激活
  /model <序号>         按列表序号切换并持久化（如 /model 2）
  /model provider/model 精确指定；模型名可含 "/"（如 silicon-flow/zai-org/GLM-5.3-Flash）
  /model <模型名>       全局唯一时可用裸名
"""

from __future__ import annotations

from typing import Any

from fp_core import config
from fp_core.core.model_ops import switch_model
from fp_core.core.state import State

name = "model"
aliases: list[str] = []
description = "查看/切换 LLM 供应商·模型（两级结构，持久化，重启后保持）"


# ── 人话解析（壳的职责） ─────────────────────────────────────────


def _resolve_target(arg: str, entries: list[dict[str, Any]]) -> tuple[str, Any]:
    """把用户输入解析为 kid。

    Returns:
        ("ok", kid) | ("err", 消息) | ("warn", 消息)  —— 后两者不改动任何状态
    """
    arg_s = arg.strip()
    if not arg_s:
        return ("err", "")
    low = arg_s.lower()
    kids = [e["kid"] for e in entries]
    if not kids:
        return ("err", "尚无可用模型。到 config.json 的 LLM_PROVIDERS 里加供应商/模型。")

    # 0. 纯数字 → 列表序号（与渲染同序，所见即所用）
    if arg_s.isdigit():
        idx = int(arg_s)
        if 1 <= idx <= len(kids):
            return ("ok", kids[idx - 1])
        return ("err", f"序号越界：有效范围 1~{len(kids)}。`/model` 查看列表。")

    # A. provider/model 精确（按首个 "/" 分隔，模型名允许含斜杠）
    if arg_s in kids:
        return ("ok", arg_s)
    if "/" in arg_s:
        provider = arg_s.partition("/")[0]
        if any(e["provider"] == provider for e in entries):
            return (
                "err",
                f"找不到 `{arg_s}`（应为 `provider/model`，且两者都需存在于 LLM_PROVIDERS）。`/model` 查看全部。",
            )

    # B. 供应商名：精确 → 唯一包含
    pk = [p for p in {e["provider"] for e in entries} if low == p.lower()] or [
        p for p in {e["provider"] for e in entries} if low in p.lower()
    ]
    if len(pk) == 1:
        models = [e for e in entries if e["provider"] == pk[0]]
        if len(models) == 1:
            return ("ok", models[0]["kid"])
        names = "、".join(e["model"] for e in models)
        return ("warn", f"供应商 `{pk[0]}` 下有多个模型：{names}。请用 `{pk[0]}/<model>` 指定。")
    if len(pk) > 1:
        return ("err", f"`{arg_s}` 同时匹配多个供应商：{'、'.join(sorted(pk))}。请用 `provider/model` 精确指定。")

    # C. 模型名：精确 → 包含
    mh = [e for e in entries if low == e["model"].lower()] or [e for e in entries if low in e["model"].lower()]
    if len(mh) == 1:
        return ("ok", mh[0]["kid"])
    if len(mh) > 1:
        names = "、".join(f"`{e['kid']}`" for e in mh)
        return ("err", f"模型名 `{arg_s}` 在多个供应商下存在：{names}。请用 `provider/model` 消歧。")
    return ("err", f"找不到匹配 `{arg_s}` 的供应商或模型。`/model` 查看全部。")


# ── 渲染（壳的职责） ────────────────────────────────────────────


def _current(entries: list[dict[str, Any]], state: State) -> tuple[str | None, str]:
    """当前 (kid, 运行态模型名)。运行态优先：徽章与列表高亮必须同源。"""
    runtime = ""
    try:
        runtime = str(getattr(state.llm, "model", "") or "")
    except Exception:  # noqa: BLE001 — 只读展示，读不到就当空
        runtime = ""
    active = config.resolve_active_llm() or {}
    if active.get("provider") and active.get("model"):
        kid = f"{active['provider']}/{active['model']}"
        if any(e["kid"] == kid for e in entries) and (not runtime or runtime == active["model"]):
            return kid, runtime
    for e in entries:
        if runtime and e["model"] == runtime:
            return e["kid"], runtime
    return None, runtime


def _render(entries: list[dict[str, Any]], state: State) -> str:
    cur_kid, runtime = _current(entries, state)
    lines = ["## 🔌 LLM 供应商 / 模型", ""]
    if not entries:
        lines.append("> 配置中无 `LLM_PROVIDERS`。可在 `~/.config/fp/config.json` 添加：")
        lines.append("```json")
        lines.append(
            '"LLM_PROVIDERS": { "my": { "api_key": "sk-…", "base_url": "https://…/v1", "models": { "my-model": {} } } }'
        )
        lines.append("```")
    else:
        width = max(1, len(str(len(entries))))
        providers: list[str] = []
        for e in entries:
            if e["provider"] not in providers:
                providers.append(e["provider"])
            mark = "✅ " if e["kid"] == cur_kid else ""
            note = f"  ·  {e['note']}" if e.get("note") else ""
            lines.append(f"{e['i']:>{width}}. {mark}`{e['kid']}`{note}")
        table = config.get_llm_providers()
        conn = "；".join(f"`{p}` → `{table.get(p, {}).get('base_url') or '?'}`" for p in providers)
        lines += ["", f"接口：{conn}"]
    cur_desc = f"`{cur_kid}`" if cur_kid else (f"`{runtime}`（不在供应点表内）" if runtime else "未初始化")
    lines += ["", f"当前：{cur_desc}", ""]
    lines += [
        "用法：`/model <序号>` 按上面列表序号切换并持久化（如 `/model 2`）",
        "  id 也支持 `provider/model`、供应商名（供应商下仅 1 个模型时）、模型名（全局唯一时）",
    ]
    return "\n".join(lines)


# ── 入口 ───────────────────────────────────────────────────────


async def execute(state: State, arg: str) -> tuple[bool, str]:
    # 盘上旧格式一次性归一（写盘后 config 内存态由 set_active_llm_state 同步）
    cfg = config.load_user_config()
    changed, note = config.migrate_user_config(cfg)
    migration_note = ""
    if changed:
        try:
            config.save_user_config(cfg)
            migration_note = f"\n\n> ♻️ {note}（已写回 config.json）"
        except OSError as e:
            migration_note = f"\n\n> ♻️ {note}（⚠️ 写回失败：{e}）"

    entries = config.list_models()
    if not arg.strip():
        return (True, _render(entries, state) + migration_note)

    status, payload = _resolve_target(arg, entries)
    if status != "ok":
        return (True, str(payload) + migration_note)

    kid: str = payload
    provider, _, model = kid.partition("/")
    try:
        res = await switch_model(state, provider, model)
    except (ValueError, TypeError) as e:
        return (True, f"❌ 切换失败（未改动当前状态）：{e}" + migration_note)

    if res.get("persisted"):
        persist_note = "已持久化，重启后保持此供应点。"
    else:
        persist_note = f"⚠️ 已切换但持久化失败（{res.get('persist_error', '')}），重启后可能回退。"

    note_role = ""
    role = getattr(getattr(state, "agent", None), "_role", None)
    if role is not None and getattr(role, "llm_model", None):
        note_role = "\n\n> ℹ️ 当前为角色模式，本切换会覆盖角色指定的模型（仅本次运行）"

    return (
        True,
        f"✅ 已切换到 `{provider}/{res['model']}`\n\n"
        f"- 模型：`{res['model']}`\n"
        f"- 接口：`{res['base_url']}`\n"
        f"- 温度 / 上限：{res['temperature']} / {res['max_tokens']}\n"
        f"- extra_body：{res['extra_body']}\n\n"
        f"{persist_note}{note_role}{migration_note}",
    )
