"""check_docs_sync 的 changelog 覆盖度召回 —— 关键词提取的判别力测试

背景（2026-12-27 发版对账实测）：旧实现「取首个语义段的第一个词」取到的常是
动词/量词（「增加」「可为」「名片加」），7 条**已写进 changelog** 的提交全被误召回。
召回是提醒，假阳性一多就被当噪声无视 = 机制失效。

本测试锁两件事，缺一不可：
① 真已覆盖的提交必须命中（用真实提交主语 + 真实 CHANGELOG 顶部，不打桩）
② 真缺口必须仍被召回，且泛词不得把缺口掩盖成「已覆盖」
"""

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "check_docs_sync.py"


def _mod():
    spec = importlib.util.spec_from_file_location("check_docs_sync_kw", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# 这 7 条在 2026-12-27 全部已写进 CHANGELOG，却被旧实现误召回（逐条查因：首词是泛词/短词）
COVERED_SUBJECTS = [
    "fix(zeta): 名片加 last_active 主循环活性探针（反射 #43 活性盲区）",
    "fix(multimodal): message.content 可为 parts 列表——加 plain_text 归一化",
    "fix(e2e): /api/auth 限频根因 + 自带 _login 补等待；协议文档同步",
    "feat(webui): addon server→client 推送（host.emit/host.on）+ server 部件热重载 + 事件契约",
    "feat(addons): 实验性 addon 功能落地——ext 新资产类型 + webui 宿主 + 热开关",
    "fix(webui): 解耦原始JSON详情与工具行折叠态，展开原始JSON不再误折叠所在行",
    "feat(scripts): check_docs_sync 增加 --changelog 覆盖度召回（按类型分诊，只召回 feat/fix，提醒不阻断）",
]


def test_real_covered_subjects_hit_real_changelog():
    """①判别力：真实已覆盖提交 × 真实 CHANGELOG 顶部 → 全部命中（旧实现在此 7 条全 miss）"""
    mod = _mod()
    low = mod._changelog_top_sections(REPO_ROOT).lower()
    assert low, "CHANGELOG 顶部段为空——测试前提不成立"
    misses = [s for s in COVERED_SUBJECTS if not any(mod._kw_hit(k, low) for k in mod._changelog_keywords(s))]
    assert not misses, f"已写进 changelog 仍被误召回: {misses}"


def test_keywords_scan_whole_subject_not_first_segment():
    """②取词范围：判别性的标识符在后半句也要取到（旧实现只看第一段）"""
    mod = _mod()
    kws = mod._changelog_keywords("fix(multimodal): message.content 可为 parts 列表——加 plain_text 归一化")
    assert "plain_text" in kws
    assert "message.content" in kws


def test_genuine_gap_still_recalled():
    """③反向：CHANGELOG 里没有的东西必须召回（否则召回器成了恒真断言）"""
    mod = _mod()
    low = mod._changelog_top_sections(REPO_ROOT).lower()
    subj = "feat(core): 量子隧穿传送门 zzqqxx_portal"
    kws = mod._changelog_keywords(subj)
    assert kws, "应能取到关键词"
    assert not any(mod._kw_hit(k, low) for k in kws)


def test_generic_words_do_not_mask_gaps():
    """④泛词护栏：只有动词/包名的主语 → 取不到判别词 → 列候选交人类，不得判「已覆盖」"""
    mod = _mod()
    assert mod._changelog_keywords("fix(webui): 修复若干问题") == []
    assert mod._changelog_keywords("feat(core): 增加支持") == []


def test_scope_and_type_stripped():
    """⑤类型/scope 不当关键词（否则 fix/core 满天飞，谁都命中）"""
    mod = _mod()
    kws = mod._changelog_keywords("fix(core)!: 单实例单轮闸门")
    assert "fix" not in kws and "core" not in kws
    assert any("单实例单轮闸门" in k for k in kws)
