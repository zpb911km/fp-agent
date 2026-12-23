"""
Agent v2 配置管理
优先级: ~/.config/fp/config.json > 环境变量 > 内置硬编码默认值
"""

import json
import os
from typing import Any, cast

from fp_core.logger import get_logger
from fp_core.platform_utils import get_config_dir, get_data_dir

# 用户配置（跨平台：Linux XDG 标准 / Windows %APPDATA%）
USER_CONFIG_PATH = os.path.join(get_config_dir(), "config.json")


def _load_json_config() -> dict[str, Any]:
    """加载用户配置，不存在则返回空 dict（回退到 Python 硬编码默认值）"""
    if os.path.isfile(USER_CONFIG_PATH):
        try:
            with open(USER_CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                return cast(dict[str, Any], cfg)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


_json_cfg: dict[str, Any] = _load_json_config()

# ═══════════════════════════════════════════════════════════════
# 配置 Schema 验证
# ═══════════════════════════════════════════════════════════════
# 格式: key -> (期望类型, 最小值, 最大值, 是否必填, 描述)
_CONFIG_SCHEMA: dict[str, tuple[type, Any, Any, bool, str]] = {
    "LLM_API_KEY": (str, None, None, True, "API 密钥"),
    "LLM_API_BASE_URL": (str, None, None, True, "API 基础地址"),
    "LLM_MODEL": (str, None, None, True, "模型名称"),
    "TEMPERATURE": (float, 0.0, 2.0, False, "生成温度"),
    "MAX_TOKENS": (int, 1, 131072, False, "最大输出 token 数"),
    "TIMEOUT": (int, 5, 600, False, "请求超时秒数"),
    "RETRY_COUNT": (int, 0, 10, False, "失败重试次数"),
    "MAX_ITERATIONS": (int, 1, 500, False, "最大迭代轮次"),
    "MAX_CONTEXT_TOKENS": (int, 256, 131072, False, "上下文窗口 token 数"),
}


def _validate_value(key: str, value: Any, verbose: bool = False) -> list[str]:
    """验证单个配置项，返回错误/警告信息列表。"""
    if key not in _CONFIG_SCHEMA:
        return []

    expected_type, lo, hi, required, desc = _CONFIG_SCHEMA[key]
    issues: list[str] = []

    # 1. 必填性检查
    if required and (value is None or (isinstance(value, str) and not value.strip())):
        issues.append(f"[!] {key} ({desc})：必填项未设置")
        return issues  # 后续检查无意义

    if value is None:
        return issues  # 非必填且为 None，跳过后续检查

    # 2. 类型检查
    if not isinstance(value, expected_type):
        # 允许 int 兼容 float（用户可能在 JSON 中写 TEMPERATURE: 1 而非 1.0）
        if expected_type is float and isinstance(value, int):
            pass  # 隐式转换，不报错
        else:
            actual = type(value).__name__
            issues.append(f"[!] {key} ({desc})：期望 {expected_type.__name__} 类型，实际为 {actual}（值: {value!r}）")
            return issues

    # 3. 数值范围检查
    if lo is not None and hi is not None and isinstance(value, (int, float)) and (value < lo or value > hi):
        issues.append(f"[!] {key} ({desc})：值 {value} 超出有效范围 [{lo}, {hi}]")

    return issues


def validate_config(verbose: bool = False) -> list[str]:
    """验证所有配置项，返回所有问题的汇总列表。

    同时检查 JSON 和模块级常量，确保：
    - 必填项已设置
    - 类型正确
    - 数值在合理范围内

    返回 [(严重级别, key, 消息), ...] 列表，空列表表示全部合法。
    """
    all_issues: list[str] = []

    for key in _CONFIG_SCHEMA:
        # 从 JSON 中获取值
        json_val = _json_cfg.get(key) if key in _json_cfg else None
        issues = _validate_value(key, json_val, verbose=verbose)
        all_issues.extend(issues)

    return all_issues


# 模块加载时自动验证配置（结果由 check_llm_config() 报告，此处静默）
_validation_issues = validate_config()


def _value(key: str, default: Any = None) -> Any:
    """三优先级取值: JSON > 环境变量 > default"""
    # JSON 中显式指定且不为 null
    if key in _json_cfg and _json_cfg[key] is not None:
        return _json_cfg[key]
    # 环境变量
    env_val = os.getenv(key)
    if env_val is not None:
        # 类型转换
        if key in ("TEMPERATURE",):
            return float(env_val)
        if key in ("MAX_TOKENS", "MAX_ITERATIONS", "TIMEOUT", "RETRY_COUNT", "MAX_CONTEXT_TOKENS"):
            return int(env_val)
        return env_val
    return default


# ═══════════════════════════════════════════════════════════════
# LLM 供应商/模型两级结构
# ═══════════════════════════════════════════════════════════════
# 旧版把「供应商」与「模型」焊死为一维 key（LLM_PROVIDERS 每个 value 直接带一个
# model 字段），导致：
#   - 一个供应商多个模型 → 复制 api_key/base_url，违反 DRY
#   - 不同供应商模型同名 → 只能靠人为造合成 key（aliyun-qwen）消歧，匹配脆弱
# 新版为两级命名空间：
#   LLM_PROVIDERS = {
#     "<provider>": {
#       "api_key": ..., "base_url": ...,
#       "timeout"?: ..., "retry_count"?: ...,        # 连接类（provider 级）
#       "temperature"?: ..., "max_tokens"?: ...,     # 生成类（provider 级默认）
#       "extra_body"?: {...},
#       "models": { "<model>": { temperature/max_tokens/extra_body 等差异 } }
#     }
#   }
# 激活 = ACTIVE_LLM 键，值为 "provider/model"（唯一引用，取代顶层三键副本）。
# 兼容：顶层三键 LLM_API_KEY/BASE_URL/MODEL 仍保留，作为「无表时的直连配置」，
#       也作为激活态的兼容镜像（/model 切换时同步更新，供旧读者读取）。

ACTIVE_LLM_KEY = "ACTIVE_LLM"
LLM_PROVIDERS_KEY = "LLM_PROVIDERS"

# 模型级差异参数（迁移旧格式时从 provider 对象上剥出这些键下沉到模型）
_LLM_MODEL_KEYS = ("temperature", "max_tokens", "extra_body")


def normalize_providers(raw: Any) -> dict[str, dict[str, Any]]:
    """把 LLM_PROVIDERS 值规范化为两级结构（纯函数，无副作用）。

    - 新格式（value.models 为 dict）→ 原样（坏 models 条目丢弃）
    - 旧格式（value.model 为 str）→ 包装为 {"models": {model: 差异参数}}，
      api_key/base_url/连接参数留在 provider 级，生成参数下沉为模型级差异
    - 无表 / 非 dict / 无任何有效模型 / provider 名含斜杠 → 丢弃
      （模型名允许含 "/"：HuggingFace 风格 org/model，如 silicon-flow 的
        zai-org/GLM-5.3-Flash；ACTIVE_LLM 只按首个 "/" 分隔，provider 名
        已在下方禁斜杠，故解析无歧义）

    Returns:
        规范化后的 dict[str, dict]；空 dict 表示未配置或全部无效。
    """
    if not isinstance(raw, dict):
        return {}
    # isinstance 把 Any 收窄成 dict[Unknown, Unknown]，后续 .items()/.get() 会级联
    # Unknown —— 立刻 cast 回 dict[str, Any] 切断（strict 模式下注解不足以切断）。
    table = cast(dict[str, Any], raw)
    out: dict[str, dict[str, Any]] = {}
    for pname, pval in table.items():
        if not isinstance(pval, dict):
            continue
        pobj = cast(dict[str, Any], pval)
        name = str(pname)
        if "/" in name:  # 斜杠是 ACTIVE_LLM 的分隔符，provider 名不得含斜杠
            continue
        models_raw = pobj.get("models")
        if isinstance(models_raw, dict) and models_raw:
            models: dict[str, dict[str, Any]] = {}
            mraw = cast(dict[str, Any], models_raw)
            for mname, mval in mraw.items():
                mkey = str(mname)
                models[mkey] = cast(dict[str, Any], mval) if isinstance(mval, dict) else {}
            if not models:
                continue
            p = {k: v for k, v in pobj.items() if k != "models"}
        else:
            # ── 旧格式：model → models.{model} ──
            legacy_model = pobj.get("model")
            if not isinstance(legacy_model, str) or not legacy_model.strip():
                continue
            mkey = legacy_model.strip()
            legacy_diff = {k: v for k, v in pobj.items() if k in _LLM_MODEL_KEYS}
            p = {k: v for k, v in pobj.items() if k != "model" and k not in _LLM_MODEL_KEYS}
            models = {mkey: legacy_diff}
        out[name] = {**p, "models": models}
    return out


def get_llm_providers() -> dict[str, dict[str, Any]]:
    """返回规范化后的 LLM_PROVIDERS 表（空 dict = 未配置/全部无效）。"""
    return normalize_providers(_json_cfg.get(LLM_PROVIDERS_KEY))


def infer_active_from_top(
    providers: dict[str, dict[str, Any]],
    top_model: str,
    top_base: str = "",
    top_key: str = "",
) -> str | None:
    """顶层三键兼容推导：在表中找 model/base_url/api_key 全部命中的 provider。

    旧格式 / 新格式但缺 ACTIVE_LLM 时，顶层三键 = 上次切换留下的激活镜像，
    据此推导 "provider/model"。找不到 → None（调用方决定兜底行为）。
    """
    if not top_model or not providers:
        return None
    top_base = top_base.rstrip("/")
    for pname, p in providers.items():
        if top_model not in p.get("models", {}):
            continue
        if top_base and top_base != str(p.get("base_url", "") or "").rstrip("/"):
            continue
        if top_key and top_key != p.get("api_key", ""):
            continue
        return f"{pname}/{top_model}"
    return None


def _split_active(active: str) -> tuple[str, str] | None:
    """拆分 'provider/model' 为二元组（按**首个** "/" 分隔）；格式不合法 → None。

    模型名允许含 "/"（HuggingFace 风格 org/model，如 zai-org/GLM-5.3-Flash）：
    provider 名在 normalize_providers 中已禁斜杠，故首段必为 provider，无歧义。
    """
    provider, sep, model = active.partition("/")
    if not sep or not provider or not model:
        return None
    return provider, model


def _merge_extra_body(*bodies: Any) -> dict[str, Any]:
    """浅合并 extra_body：靠后的覆盖同名键；非 dict 输入忽略。"""
    merged: dict[str, Any] = {}
    for b in bodies:
        if isinstance(b, dict):
            merged.update(cast(dict[str, Any], b))
    return merged


# ── 思考开关跨 provider 归一化 ────────────────────────────────
# 翻译逻辑已收口到 core/adapters.py（纯函数、无配置依赖，厂商知识唯一落点）。
# config 只负责读出当前激活 provider / 兜底 base_url 推断，然后委托翻译。
from fp_core.core.adapters import no_thinking_body_for  # noqa: E402  # 委托厂商翻译适配层
from fp_core.core.adapters import normalize_thinking_params as _normalize_thinking_params  # noqa: E402
from fp_core.core.adapters import provider_hint_from_base as _provider_hint_from_base  # noqa: E402


def no_thinking_body() -> dict[str, Any]:
    """返回"关闭思考"的 extra_body（按当前激活 provider 的原生格式）。

    供轻量任务（会话标题、摘要等）显式禁用思考，避免：
      - thinking 模型非流式 + 小 max_tokens 直接报错/截断
      - 无谓的思考 token 开销
    """
    active = str(_value(ACTIVE_LLM_KEY, "") or "")
    provider = active.split("/", 1)[0] if "/" in active else ""
    if not provider:
        # 无 ACTIVE_LLM → 退化到顶层 base_url 推断
        provider = _provider_hint_from_base(str(_value("LLM_API_BASE_URL", "") or ""))
    return no_thinking_body_for(provider)


def _default_extra_body_from_top() -> dict[str, Any]:
    """无 providers 表（顶层三键直连）时的默认思考 extra_body。

    按顶层 base_url 推断 provider 后复用统一的关思考翻译——
    否则直连 bigmodel 时默认 `enable_thinking:false` 会触发 GLM 400 1210。
    """
    return no_thinking_body_for(_provider_hint_from_base(str(_value("LLM_API_BASE_URL", "") or "")))


def resolve_llm_params(provider: str, model: str) -> dict[str, Any] | None:
    """解析 (provider, model) 的完整 LLM 参数。

    覆盖链（低→高）：内置默认 → 顶层全局键(TEMPERATURE/…) → provider 级
    → model 级（extra_body 为浅合并：provider 打底，model 覆盖）。
    表内无此 provider/model → None。
    """
    p = get_llm_providers().get(provider)
    if p is None:
        return None
    m = p.get("models", {}).get(model)
    if m is None:
        return None

    def pick(*cands: Any) -> Any:
        for c in cands:
            if c is not None:
                return c
        return None

    temperature = pick(m.get("temperature"), p.get("temperature"), _value("TEMPERATURE", 0.8))
    max_tokens = pick(m.get("max_tokens"), p.get("max_tokens"), _value("MAX_TOKENS", 32768))
    timeout = pick(p.get("timeout"), _value("TIMEOUT", 300))
    retry_count = pick(p.get("retry_count"), _value("RETRY_COUNT", 3))
    extra_body = _merge_extra_body(p.get("extra_body"), m.get("extra_body"))
    # 兜底注入用 setdefault（而非 update）：provider/model 任一级已显式声明思考
    # 意图键或原生 thinking 格式时，绝不覆盖用户意图
    if "enable_thinking" not in extra_body and "thinking" not in extra_body:
        extra_body["enable_thinking"] = False
    extra_body = _normalize_thinking_params(provider, extra_body)

    return {
        "provider": provider,
        "model": model,
        "api_key": p.get("api_key", ""),
        "base_url": str(p.get("base_url", "") or ""),
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "timeout": int(timeout),
        "retry_count": int(retry_count),
        "extra_body": dict(extra_body),
    }


# ── 配置写盘 / 模型目录（内核能力；壳只调用，不自己实现） ─────────────


def load_user_config() -> dict[str, Any]:
    """重新读盘上的用户 config.json（→ dict；文件缺失/损坏 → {}）。

    与模块级 ``_json_cfg`` 的区别：那个是加载时的**内存态**（含运行期改动），
    这里要的是「盘上现状」，供写入前的读-改-写使用。
    """
    return _load_json_config()


def save_user_config(cfg: dict[str, Any]) -> None:
    """原子写回用户 config.json（tmp + os.replace）。失败抛 OSError，由调用方处置。"""
    parent = os.path.dirname(USER_CONFIG_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = USER_CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, USER_CONFIG_PATH)


def _model_note(md: Any) -> str:
    """模型级差异参数的紧凑注记（无差异 → ""）。"""
    if not isinstance(md, dict):
        return ""
    d = cast(dict[str, Any], md)
    bits: list[str] = []
    if d.get("temperature") is not None:
        bits.append(f"temp={d['temperature']}")
    if d.get("max_tokens") is not None:
        bits.append(f"max_tokens={d['max_tokens']}")
    if d.get("extra_body"):
        bits.append("extra_body")
    return " · ".join(bits)


def list_models() -> list[dict[str, Any]]:
    """有序展平 LLM_PROVIDERS → ``[{i, kid, provider, model, note}]``（``i`` 从 1 起）。

    顺序 = 表内配置顺序（所见即所用）。/model 命令、ACP、webui addon 三个壳
    都从这一个函数取模型目录，不再各自写一份展平（此前有四份，顺序语义会漂）。
    """
    out: list[dict[str, Any]] = []
    for pname, p in get_llm_providers().items():
        raw_models = p.get("models")
        if not isinstance(raw_models, dict):
            continue
        mdict = cast(dict[str, Any], raw_models)
        for mname in mdict:
            out.append({
                "i": len(out) + 1,
                "kid": f"{pname}/{mname}",
                "provider": pname,
                "model": mname,
                "note": _model_note(mdict[mname]),
            })
    return out


def find_model(kid: str) -> dict[str, Any] | None:
    """按 ``provider/model`` 精确查一条模型目录项；查无 → None。"""
    for e in list_models():
        if e["kid"] == kid:
            return e
    return None


def migrate_user_config(cfg: dict[str, Any]) -> tuple[bool, str]:
    """就地规范化 cfg 的 LLM_PROVIDERS（旧扁平 → 两级）；缺 ACTIVE_LLM 时由顶层三键推导。

    纯内存操作（不写盘）：写盘与否由调用方决定。返回 (是否发生写盘级变更, 说明)。
    """
    notes: list[str] = []
    changed = False
    raw = cfg.get(LLM_PROVIDERS_KEY)
    if isinstance(raw, dict):
        table = cast(dict[str, Any], raw)
        legacy = any(
            isinstance(v, dict)
            and isinstance(cast(dict[str, Any], v).get("model"), str)
            and not isinstance(cast(dict[str, Any], v).get("models"), dict)
            for v in table.values()
        )
        if legacy:
            cfg[LLM_PROVIDERS_KEY] = normalize_providers(raw)
            notes.append("LLM_PROVIDERS 已从旧扁平格式迁移为两级结构（provider/models）")
            changed = True
    if not cfg.get(ACTIVE_LLM_KEY):
        top_model = str(cfg.get("LLM_MODEL", "") or "")
        if top_model:
            norm = normalize_providers(cfg.get(LLM_PROVIDERS_KEY))
            inferred = infer_active_from_top(
                norm,
                top_model,
                str(cfg.get("LLM_API_BASE_URL", "") or ""),
                str(cfg.get("LLM_API_KEY", "") or ""),
            )
            if inferred:
                cfg[ACTIVE_LLM_KEY] = inferred
                notes.append(f"ACTIVE_LLM 已由顶层三键推导为 `{inferred}`")
                changed = True
    return changed, "；".join(notes)


def _resolve_fp_model(spec: str, providers: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """把 FP_MODEL（fp --model 传入）解析为完整 LLM 参数；未命中 → None。

    支持 "provider/model" 精确形式与裸模型名。裸名的消歧次序：
    ① 当前激活 provider 命中 → 用之；② 全表唯一命中 → 用之；
    ③ 查无 / 多义 → None（由调用方回退配置激活项并告警，绝不猜）。
    含 "/" 的 spec 先按首段 provider 精确解析；未命中再整串当裸模型名
    查全表（兼容 HuggingFace 风格 org/model 裸名，如 zai-org/GLM-5.3-Flash）。
    """
    if "/" in spec:
        pair = _split_active(spec)
        if pair is not None:
            resolved = resolve_llm_params(*pair)
            if resolved is not None:
                return resolved
        hits = [p for p, pd in providers.items() if spec in pd.get("models", {})]
        if len(hits) == 1:
            return resolve_llm_params(hits[0], spec)
        return None
    active = _split_active(str(_value(ACTIVE_LLM_KEY, "") or ""))
    if active is not None and spec in providers.get(active[0], {}).get("models", {}):
        return resolve_llm_params(active[0], spec)
    hits = [p for p, pd in providers.items() if spec in pd.get("models", {})]
    if len(hits) == 1:
        return resolve_llm_params(hits[0], spec)
    return None


# FP_MODEL 命中失败的暂存（config 模块加载早于 Logger 注入，延迟到
# check_llm_config 统一告警）。空串 = 无未决告警。
_fp_model_miss: str = ""


def get_active_provider_name() -> str | None:
    """当前激活 LLM 的 provider 名（供 provider 级功能开关用，如服务端工具注入）。

    解析优先级与 resolve_active_llm 一致：FP_MODEL（"provider/model" 精确形式；
    裸模型名按激活项/全表唯一命中消歧）→ ACTIVE_LLM → 顶层三键推导。
    解析失败 / 无 providers 表 → None（调用方按"无服务端工具"处理，请求不变）。
    """
    providers = get_llm_providers()
    if not providers:
        return None
    fp_spec = os.environ.get("FP_MODEL", "").strip()
    if fp_spec:
        if "/" in fp_spec:
            pair = _split_active(fp_spec)
            if pair and pair[0] in providers:
                return pair[0]
        else:
            active = _split_active(str(_value(ACTIVE_LLM_KEY, "") or ""))
            if active and fp_spec in providers.get(active[0], {}).get("models", {}):
                return active[0]
            hits = [p for p, pd in providers.items() if fp_spec in pd.get("models", {})]
            if len(hits) == 1:
                return hits[0]
    active = _split_active(str(_value(ACTIVE_LLM_KEY, "") or ""))
    if active and active[0] in providers:
        return active[0]
    inferred = infer_active_from_top(
        providers,
        str(_value("LLM_MODEL", "") or ""),
        str(_value("LLM_API_BASE_URL", "") or ""),
        _value("LLM_API_KEY", ""),
    )
    if inferred:
        pair = _split_active(inferred)
        if pair and pair[0] in providers:
            return pair[0]
    return None


def resolve_active_llm() -> dict[str, Any] | None:
    """解析当前激活 LLM 的完整参数。

    优先级（高→低）：FP_MODEL（fp --model，进程级覆盖）→ ACTIVE_LLM 键
    （"provider/model"）→ 顶层三键推导（兼容旧配置，不写盘）。
    无 providers 表 → None（调用方走顶层直连逻辑）。
    """
    global _fp_model_miss
    providers = get_llm_providers()
    if not providers:
        return None
    fp_spec = os.environ.get("FP_MODEL", "").strip()
    if fp_spec:
        resolved = _resolve_fp_model(fp_spec, providers)
        if resolved is not None:
            return resolved
        _fp_model_miss = fp_spec
    active = _value(ACTIVE_LLM_KEY, "")
    if active:
        pair = _split_active(str(active))
        if pair:
            resolved = resolve_llm_params(*pair)
            if resolved is not None:
                return resolved
    inferred = infer_active_from_top(
        providers,
        str(_value("LLM_MODEL", "") or ""),
        str(_value("LLM_API_BASE_URL", "") or ""),
        _value("LLM_API_KEY", ""),
    )
    if inferred:
        pair = _split_active(inferred)
        if pair:
            resolved = resolve_llm_params(*pair)
            if resolved is not None:
                return resolved
    return None


def set_active_llm_state(
    provider: str,
    model: str,
    api_key: str,
    base_url: str,
    temperature: float,
    max_tokens: int,
    extra_body: dict[str, Any] | None = None,
    timeout: int | None = None,
    retry_count: int | None = None,
) -> None:
    """把模块内存态同步到新激活项（供 /model 热切换成功后调用）。

    更新：
    - _json_cfg["ACTIVE_LLM"] = "provider/model"（唯一真源）
    - _json_cfg 顶层三键 LLM_API_KEY/BASE_URL/MODEL = 激活镜像（兼容旧读者）
    - LLM_* 模块常量（LLM_MODEL/TEMPERATURE/MAX_TOKENS/…）→ 生效值

    注意：顶层 TEMPERATURE/MAX_TOKENS 是「用户全局默认」，不做镜像写回
    （避免上次激活的生效值污染后续无自定义参数模型的解析兜底）。
    """
    _json_cfg[ACTIVE_LLM_KEY] = f"{provider}/{model}"
    _json_cfg["LLM_API_KEY"] = api_key
    _json_cfg["LLM_API_BASE_URL"] = base_url
    _json_cfg["LLM_MODEL"] = model
    globals()["LLM_ACTIVE_ID"] = f"{provider}/{model}"
    globals()["LLM_API_KEY"] = api_key
    globals()["LLM_API_BASE_URL"] = base_url
    globals()["LLM_MODEL"] = model
    globals()["LLM_TEMPERATURE"] = float(temperature)
    globals()["LLM_MAX_TOKENS"] = int(max_tokens)
    globals()["LLM_EXTRA_BODY"] = dict(extra_body) if extra_body else no_thinking_body()
    if timeout is not None:
        globals()["LLM_TIMEOUT"] = int(timeout)
    if retry_count is not None:
        globals()["LLM_RETRY_COUNT"] = int(retry_count)


# ═══════════════════════════════════════════════════════════════
# LLM 配置
# ═══════════════════════════════════════════════════════════════

# ── 两级结构：解析激活 & 回填 LLM_* 常量 ────────────────────────
# 有 LLM_PROVIDERS 表时，顶层三键仅是兼容镜像，真源 = ACTIVE_LLM 引用
# （或从顶层三键推导出的 "provider/model"）。模块加载时解析一次，把激活项的
# 完整参数回填到 LLM_* 常量 —— agent.py 等既读常量者零改动即获正确激活。
# 注意：模块级大写名只允许赋值一次（pyright reportConstantRedefinition），
# 故此处用「_resolved_active 三元」一次性定值，而非先赋默认值再在分支里回填。
_resolved_active: dict[str, Any] | None = resolve_active_llm()
LLM_ACTIVE_ID: str = (
    f"{_resolved_active['provider']}/{_resolved_active['model']}" if _resolved_active is not None else ""
)
LLM_EXTRA_BODY: dict[str, Any] = (
    dict(_resolved_active["extra_body"]) if _resolved_active is not None else _default_extra_body_from_top()
)
LLM_API_KEY: str = _resolved_active["api_key"] if _resolved_active is not None else _value("LLM_API_KEY", "")
LLM_API_BASE_URL: str = _resolved_active["base_url"] if _resolved_active is not None else _value("LLM_API_BASE_URL", "")
# 旧版扁平配置（无 LLM_PROVIDERS 表）时 resolve_active_llm 返回 None，
# 此处仍让 FP_MODEL 覆盖模型名（provider 前缀在无表场景无意义，取 / 后段）。
_fp_model_legacy = os.environ.get("FP_MODEL", "").strip()
LLM_MODEL: str = (
    _resolved_active["model"]
    if _resolved_active is not None
    else (_fp_model_legacy.rsplit("/", 1)[-1] or _value("LLM_MODEL", ""))
)
LLM_TEMPERATURE: float = (
    float(_resolved_active["temperature"]) if _resolved_active is not None else _value("TEMPERATURE", 0.8)
)
LLM_MAX_TOKENS: int = (
    int(_resolved_active["max_tokens"]) if _resolved_active is not None else _value("MAX_TOKENS", 32768)
)
LLM_TIMEOUT: int = int(_resolved_active["timeout"]) if _resolved_active is not None else _value("TIMEOUT", 300)
LLM_RETRY_COUNT: int = (
    int(_resolved_active["retry_count"]) if _resolved_active is not None else _value("RETRY_COUNT", 3)
)


# ═══════════════════════════════════════════════════════════════
# Agent 配置
# ═══════════════════════════════════════════════════════════════

MAX_ITERATIONS: int = _value("MAX_ITERATIONS", 50)
MAX_CONTEXT_TOKENS: int = _value("MAX_CONTEXT_TOKENS", 8000)


# ═══════════════════════════════════════════════════════════════
# Shell 配置
# ═══════════════════════════════════════════════════════════════

BASH_PATH: str = _value("BASH_PATH", "")
"""用户显式指定的 bash 路径（Windows 专用）。

优先级：config.json > 环境变量 > 空字符串（自动检测）。
示例：BASH_PATH = "G:\\Git\\bin\\bash.exe"
"""


# ═══════════════════════════════════════════════════════════════
# 路径配置（跨平台：Linux XDG 标准 / Windows %APPDATA%）
# ═══════════════════════════════════════════════════════════════

_FP_DATA_DIR = get_data_dir()


def data_dir() -> str:
    """当前用户数据目录（运行期读取模块变量——测试 monkeypatch _FP_DATA_DIR 后保持一致）。"""
    return _FP_DATA_DIR


SESSIONS_DIR = os.path.join(_FP_DATA_DIR, "sessions")
MEMORY_DIR_LOCAL = os.path.join(".fp", "memory")
# 终端输入历史（运行时状态，不属于资产，独立于三来源目录）
INPUT_HISTORY_FILE = os.path.join(_FP_DATA_DIR, "terminal", "_input_history")
PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "prompts")

# ── 记忆系统禁用分类（不可作为 category 使用） ─────────────────────
FORBIDDEN_CATEGORIES = {"core", "misc", "other", "uncategorized"}

# ═══════════════════════════════════════════════════════════════
# 三来源目录（ext 资产分发系统）
# ═══════════════════════════════════════════════════════════════
# 来源优先级（低→高）：fetched → public → private。
# user_dirs() 返回顺序即加载顺序：后加载覆盖先加载（private 胜出），
# 加载器遇同名冲突时需打警告。
EXT_SOURCES = ("fetched", "public", "private")
EXT_LAYOUTS = {
    "tools": ("tools", "extensions"),
    "commands": ("commands",),
    "plugins": ("plugins",),
    "memory": ("memory",),
}


def user_dirs(kind: str) -> list[str]:
    """返回某资产类型的三来源目录（优先级低→高，加载顺序 fetched→public→private）。

    Args:
        kind: "tools" | "commands" | "plugins" | "memory"

    Returns:
        [fetched_dir, public_dir, private_dir]（均基于 {DATA} 根）
    """
    if kind not in EXT_LAYOUTS:
        raise ValueError(f"未知资产类型: {kind}（可选 {list(EXT_LAYOUTS)}）")
    return [os.path.join(_FP_DATA_DIR, s, *EXT_LAYOUTS[kind]) for s in EXT_SOURCES]


# ═══════════════════════════════════════════════════════════════
# 配置检查
# ═══════════════════════════════════════════════════════════════


# required 连接键：缺失即无法联网。与 _CONFIG_SCHEMA 中 required=True 的三项一致。
_REQUIRED_LLM_KEYS: tuple[str, ...] = ("LLM_API_KEY", "LLM_API_BASE_URL", "LLM_MODEL")


def missing_llm_keys() -> list[str]:
    """返回当前缺失（未设 / 空串 / 纯空白）的 required 连接键。"""
    out: list[str] = []
    for key in _REQUIRED_LLM_KEYS:
        val = globals().get(key)
        if not (isinstance(val, str) and val.strip()):
            out.append(key)
    return out


def llm_setup_hint(missing: list[str] | None = None) -> str:
    """面向终端用户的配置修复指引（门禁 / 向导 / fp_cli 共用的单一文案源）。"""
    missing = missing_llm_keys() if missing is None else missing
    lines = ["LLM 配置不完整，无法启动。"]
    if missing:
        lines.append(f"  缺少：{'、'.join(missing)}")
    lines += [
        "  配置方式（任选其一）：",
        "    ① 交互式向导：在终端直接运行 `fp`，按提示完成配置",
        f"    ② 编辑配置文件：{USER_CONFIG_PATH}",
        "         填入以下三键（均为必填）：LLM_API_KEY / LLM_API_BASE_URL / LLM_MODEL",
        "    ③ 设置环境变量：LLM_API_KEY / LLM_API_BASE_URL / LLM_MODEL",
        "  详见：fp docs guide/配置指南.md",
    ]
    return "\n".join(lines)


def check_llm_config(quiet: bool = False) -> bool:
    """检查 LLM 配置是否完整。

    Args:
        quiet: True 时只返回结果、不输出任何信息（供首跑门禁静默探测复用）。

    Returns:
        True = 三键齐备、可联网调用 LLM；False = 存在致命缺失（无法联网）。
        非 quiet 时经 Logger 输出面向用户的修复指引（含配置文件绝对路径）。
    """
    missing = missing_llm_keys()
    ok = not missing

    if quiet:
        return ok

    log = get_logger()
    if missing:
        log.warning(llm_setup_hint(missing))

    # 打印所有 Schema 验证发现的问题
    global _validation_issues
    if _validation_issues:
        log.warning("配置文件存在问题：\n  - " + "\n  - ".join(_validation_issues))

    # fp --model 未命中 LLM_PROVIDERS 表 → 已回退配置激活项，这里如实告警
    global _fp_model_miss
    if _fp_model_miss:
        log.warning(
            f"--model {_fp_model_miss} 未在 LLM_PROVIDERS 表中命中（查无此模型，或裸模型名跨 provider 歧义），"
            f"已回退到配置激活项 {LLM_ACTIVE_ID or '(顶层三键直连)'}；"
            "请改用 provider/model 精确指定"
        )
        _fp_model_miss = ""

    # LLM_PROVIDERS 表存在但激活解析失败 → 顶层三键兜底（提示，不阻断）
    if _json_cfg.get(LLM_PROVIDERS_KEY) and not LLM_ACTIVE_ID:
        log.warning(
            "ACTIVE_LLM 无法解析（指向的 provider/model 不在 LLM_PROVIDERS 表中），"
            "当前按顶层 LLM_API_KEY/BASE_URL/MODEL 直连运行。"
        )

    return ok


if __name__ == "__main__":
    # 打印当前配置（诊断用；配置缺失时 check_llm_config 会给出面向用户的修复指引）
    print("=== FP 配置 ===")
    print(f"LLM_API_KEY: {'***' + LLM_API_KEY[-8:] if LLM_API_KEY else 'NOT SET'}")
    print(f"LLM_API_BASE_URL: {LLM_API_BASE_URL}")
    print(f"LLM_MODEL: {LLM_MODEL}")
    print(f"TEMPERATURE: {LLM_TEMPERATURE}")
    print(f"MAX_TOKENS: {LLM_MAX_TOKENS}")
    print(f"MAX_ITERATIONS: {MAX_ITERATIONS}")
    print()
    check_llm_config()
