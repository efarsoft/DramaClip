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


def defects(plan: PlanData) -> list[str]:
    """返回缺陷列表；空列表 = 过关。raw_clip 无旁白，只查时间轴。"""
    issues: list[str] = []
    if not plan.timeline:
        return ["空时间轴"]
    first = plan.timeline[0]
    if first.end - first.start < 0.5:
        issues.append("开场不足半秒，钩子站不住")
    issues.extend(_timeline_defects(plan))
    # 纯剪辑（raw_clip）零旁白零 CTA：只查时间轴。
    if plan.mode == "raw_clip":
        return issues
    if plan.mode == "long_story" and not plan.narration_texts:
        # 长剧情收尾是原声（连放的最后一集），它该查的是导语有没有出。
        issues.append("长剧情没有导语文案")
        return issues
    # 收尾 CTA 非必填（2026-12-08 业主裁决）：多数片子靠剧情与悬念本身留人，
    # 收尾自然停在最高点就成立，不要求喊「看全集」。只有写了导看才查合规。
    last = _cta_text(plan)
    if last.strip() and any(token in last for token in _BANNED):
        issues.append("收尾禁止关注/点赞/二维码")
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
    - intro / ultra_short 的 CTA 卡复用最后场景尾部画面（`_CTA_FALLBACK_S`，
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
    if plan.mode == "ultra_short_hook":
        # 超短的命就是密度：全稿 60 字 ≈ 14 秒以下，钩子没展开就收尾
        # （首版实测 24 字/6 秒——brief 要求薄 + 模型照办，双重薄）。宁可 draft
        # 重掷，不交付 6 秒残件。
        chars = sum(len(text.text) for text in plan.narration_texts)
        if 0 < chars < 60:
            issues.append(f"超短文案仅 {chars} 字（≈{chars // 4} 秒），钩子没展开就收尾")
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
    """过关 → ready（可出片）；有缺陷 → draft（能看不能渲）。"""
    return "draft" if defects(plan) else "ready"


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
