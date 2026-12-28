"""成片转化门禁：钩子站得住、收尾指向看全集。不过关不能进作品库。"""

from __future__ import annotations

from dramaclip.engines.narration.models import PlanData

# 与 audit._FORBIDDEN_CTA_RE 同表收敛（「收藏」曾漏：审查挂了门禁却放行）；
# audit 侧「关注」宽匹配是有意的——审查比发布门禁严一档，两边不许再各自漂移。
_BANNED = ("关注我", "点赞", "收藏", "二维码")
#: 收尾里认作「指向看全集」的词。审查（copy_audit）与门禁共用这一份，
#: 各自再写一套正则就会出现「审查放行、门禁拦截」的双标准。
CTA_TOKENS = ("全集", "点进去", "后面更狠")
_CTA_OK = CTA_TOKENS


def _opening_issue(plan: PlanData) -> str | None:
    first = plan.timeline[0]
    if first.end - first.start < 0.5:
        return "开场不足半秒，钩子站不住"
    return None


def _copy_advisories(plan: PlanData) -> list[str]:
    """文案层软提醒（不影响可渲染性）。分支与历史 defects 逐字一致。

    raw_clip 零旁白零 CTA；long_story 缺导语时只报导语这一条（不再落到 CTA 检查）；
    其余模式仅在写了违禁导看时提醒——收尾 CTA 本身非必填（2026-12-08 裁决）。
    """
    if plan.mode == "raw_clip":
        return []
    if plan.mode == "long_story" and not plan.narration_texts:
        # 长剧情收尾是原声（连放的最后一集），它该提醒的是导语有没有出。
        return ["长剧情没有导语文案"]
    last = _cta_text(plan)
    if last.strip() and any(token in last for token in _BANNED):
        return ["收尾禁止关注/点赞/二维码"]
    return []


def blockers(plan: PlanData) -> list[str]:
    """硬伤：空时间轴、幻觉时间戳、LLM 模式同集素材重叠——渲出来是坏片，必须拦。

    逐段缺旁白槽位不在此判定：它依赖时间轴↔文案映射，由导出守卫按段抛
    MISSING_COPY（api/export.py），纯 plan 审查器不重复这套映射。
    """
    if not plan.timeline:
        return ["空时间轴"]
    return _timeline_defects(plan)


def advisories(plan: PlanData) -> list[str]:
    """提醒项：默认不阻断 grade、卡片勾选与导出，只在方案卡打标。

    开场偏短、长剧情缺导语、收尾违禁 CTA 归为提醒而非硬门禁：它们不阻止渲染，
    自动导出/无人值守不应被这类可返修的吸引力问题卡死；但仍透传到界面，人工可见。
    """
    if not plan.timeline:
        return []
    issues: list[str] = []
    opening = _opening_issue(plan)
    if opening:
        issues.append(opening)
    issues.extend(_copy_advisories(plan))
    return issues


def defects(plan: PlanData) -> list[str]:
    """历史审查器：开场提醒 → 时间轴硬伤 → 文案提醒 的并集（保序，兼容旧消费者）。

    新调用方请直接用 blockers()/advisories()；grade 与导出守卫已改看 blockers。
    """
    if not plan.timeline:
        return ["空时间轴"]
    issues: list[str] = []
    opening = _opening_issue(plan)
    if opening:
        issues.append(opening)
    issues.extend(_timeline_defects(plan))
    issues.extend(_copy_advisories(plan))
    return issues


def cta_missing(text: str) -> bool:
    """收尾是否缺「看全集」转化指令（门禁与填词定向重试共用的同一判定）。"""
    return not any(token in text for token in _CTA_OK)


def structural_defects(plan: PlanData) -> list[str]:
    """渲染不可容忍的结构缺陷：负起点 / 结束不晚于开始。

    这两条是与模式设计无关的硬不变量（任何成片时间轴都不许有）；同集重叠
    另论——多数规则模式的重叠是设计行为（见 _timeline_defects docstring），
    不在这层。配音后重铺链（_layout_cross/_patch_timeline 产出的最终时间轴）
    用这层做最终防线：重铺产物不回写 plan_data，export 门的 defects 查的
    仍是占位时间轴，结构坏窗若不在这一步拦下就直接进 ffmpeg。
    """
    issues: list[str] = []
    for index, segment in enumerate(plan.timeline):
        if segment.start < 0:
            issues.append(f"第 {index + 1} 段起点为负（{segment.start:g}s）")
        if segment.end <= segment.start:
            issues.append(
                f"第 {index + 1} 段结束不晚于开始（{segment.start:g}s → {segment.end:g}s）"
            )
    return issues


def _timeline_defects(plan: PlanData) -> list[str]:
    """纯 plan 数据可判的时间轴合法性：负起点、结束不晚于开始、同集区间重叠。

    负起点/结束不晚于开始对所有方案照查：规则编排器也写不出这种段，出现即
    存储损坏或未来代码 bug，便宜且必须拦。

    **同集重叠只查 dialogue_narration**——它是唯一时间轴由 LLM 剧本产出的模式
    （`build_from_script_episodes`），重叠检查防的就是 LLM 幻觉时间戳这个形状
    （scriptwriter 清洗层已先挡一道：重叠段推 start 并计数 segments_clamped，
    这里是第二道闸；新的 LLM 时间轴模式出现时必须加进这个判据）。

    其余八个模式的时间轴由规则编排器**确定性**产出，它们的重叠全是设计行为，
    不是幻觉（真机核验过四种形状）：
    - intro / 旧超短方案的 CTA 卡复用最后场景尾部画面（`_CTA_FALLBACK_S`，
      结尾卡叠在既有画面上，不新取素材）；
    - cross 的场景间旁白桥「画面延续到下一场景开头」（modes_w5 注释原文）；
    - 片头解说的结尾 CTA 卡同款复用（original 音频 + subtitle_text）。
    把设计当缺陷的后果是四个规则模式**恒为 draft、永远不能出片**（批次一引入
    的真回归：draft 不能渲，规则模式生产线全断；当时单测夹具全是手搓的
    full_narration 时间轴、无 CTA 卡形状，所以没兜住）。
    注意 `planner` 不能当判据：copywriter 给所有带旁白槽的方案填文案后都会置
    planner=llm_script（「文案来源」语义，test_plan_variants 钉死），grade 时
    规则模式的 planner 早已不是 "rule"。
    raw_clip 同样受查——它豁免的是 CTA 文案（无旁白），不是时间轴本身。
    """
    issues = structural_defects(plan)
    by_episode: dict[str, list[tuple[float, float]]] = {}
    for segment in plan.timeline:
        by_episode.setdefault(segment.episode_id, []).append((segment.start, segment.end))
    if plan.mode != "dialogue_narration":
        return issues  # 规则编排的重叠是设计（CTA 卡复用画面/旁白桥），见 docstring
    for episode_id, spans in by_episode.items():
        ordered = sorted(spans)
        for (prev_start, prev_end), (next_start, _) in zip(ordered, ordered[1:], strict=False):
            if next_start < prev_end:
                issues.append(
                    f"{episode_id} 内段区间重叠"
                    f"（{prev_start:g}-{prev_end:g}s 与 {next_start:g}s 起）"
                )
                break  # 每集报一次就够：方案卡要的是「哪里坏了」，不是重叠全名录
    return issues


def grade(plan: PlanData) -> str:
    """三态：硬伤 → draft（坏片不能渲）；质量门未过/未测 → needs_review；否则 ready。

    质量行来自 plan.defects（target="quality"）；无质量行的旧行/手工构造方案视为通过，
    兼容旧行为。延迟 import 防环（quality_gate 在模块级读本文件的收尾判定）。
    """
    if blockers(plan):
        return "draft"
    from dramaclip.engines.narration import quality_gate

    if quality_gate.state_of(plan.defects) != "pass":
        return "needs_review"
    return "ready"


def _cta_text(plan: PlanData) -> str:
    """收尾文案看时间轴最后一段，不看旁白列表末条。

    intro_narration 的钩子在片头：若用 ``narration_texts[-1]``，片头写了「看全集」
    也会过门禁，成片最后两秒仍是原声。无旁白模式的 CTA 在 ``subtitle_text``。
    """
    last = plan.timeline[-1]
    if last.narration_id:
        for item in plan.narration_texts:
            if item.id == last.narration_id:
                return item.text.strip()
        # 原声收尾卡（CTA：original + narration_id=cta-1，无旁白槽位）
        # 回退字幕文本——收尾文案在字幕上，不在旁白列表里
        return (last.subtitle_text or "").strip()
    return (last.subtitle_text or "").strip()
