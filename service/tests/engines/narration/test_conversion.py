"""转化门禁：CTA 非必填（2026-12-08 业主裁决），空喊关注仍然拦。"""

from __future__ import annotations

from dramaclip.engines.narration.conversion import (
    advisories,
    blockers,
    defects,
    grade,
)
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment


def _plan(*, mode: str = "full_narration", last: str, first_end: float = 3.0) -> PlanData:
    return PlanData(
        mode=mode,
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=first_end, audio="ducked", narration_id="a"
            ),
            TimelineSegment(
                episode_id="ep1",
                start=first_end,
                end=first_end + 2.0,
                audio="ducked",
                narration_id="b",
            ),
        ],
        narration_texts=[
            NarrationText(id="a", text="开场钩子"),
            NarrationText(id="b", text=last),
        ],
    )


def test_cta_pointing_at_full_series_passes() -> None:
    assert defects(_plan(last="后面更狠——点进去看全集")) == []


def test_missing_cta_is_not_a_defect() -> None:
    """收尾不喊看全集也成立：靠剧情与吸引力让人自己点（2026-12-08 业主裁决）。"""
    assert defects(_plan(last="今天就讲到这里")) == []


def test_banned_follow_cta_is_a_defect() -> None:
    issues = defects(_plan(last="关注我看全集"))
    assert "收尾禁止关注/点赞/二维码" in issues


def test_raw_clip_skips_cta_copy() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")],
    )
    assert defects(plan) == []


def test_empty_timeline_fails() -> None:
    assert defects(PlanData(mode="full_narration")) == ["空时间轴"]


def test_grade_is_ready_only_when_defects_empty() -> None:
    from dramaclip.engines.narration.conversion import grade

    assert grade(_plan(last="后面更狠——点进去看全集")) == "ready"
    assert grade(_plan(last="今天就讲到这里")) == "ready", "没有 CTA 不算缺陷"
    assert grade(PlanData(mode="raw_clip", timeline=[
        TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")
    ])) == "ready"


def test_intro_hook_cta_does_not_pass_for_the_ending() -> None:
    """片头写了看全集，不等于片尾有 CTA——但片尾没有 CTA 现在也不拦。

    这条只剩一个作用：片头 CTA 不会被误当成片尾文案去顶替。"""
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="narration", narration_id="intro"
            ),
            TimelineSegment(episode_id="ep1", start=3.0, end=20.0, audio="original"),
        ],
        narration_texts=[
            NarrationText(id="intro", text="开场钩子，后面更狠——点进去看全集"),
        ],
    )
    assert defects(plan) == []


def test_last_segment_subtitle_cta_passes() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="original", subtitle_text="金句"
            ),
            TimelineSegment(
                episode_id="ep1",
                start=3.0,
                end=6.0,
                audio="original",
                subtitle_text="后面更狠——点进去看全集",
            ),
        ],
    )
    assert defects(plan) == []


# ------------------------------------------------------------- 时间轴合法性缺陷（批次一 A2）
# 纯 plan 数据可判的幻觉时间戳：负起点、end<=start、同集段区间重叠。
# 此前只有 CTA/禁用词缺陷——LLM 剧本链坏时间轴一路放行到渲染期才暴雷。


def _good_tail() -> tuple[list[TimelineSegment], list[NarrationText]]:
    """结尾两段带合法 CTA，让新缺陷是断言里唯一新增项。"""
    return (
        [
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="a"
            ),
            TimelineSegment(
                episode_id="ep1", start=3.0, end=6.0, audio="ducked", narration_id="b"
            ),
        ],
        [
            NarrationText(id="a", text="开场钩子"),
            NarrationText(id="b", text="后面更狠——点进去看全集"),
        ],
    )


def test_negative_start_is_a_defect() -> None:
    timeline, texts = _good_tail()
    timeline[0] = timeline[0].model_copy(update={"start": -1.0})
    plan = PlanData(mode="full_narration", timeline=timeline, narration_texts=texts)
    assert any("起点为负" in issue for issue in defects(plan))


def test_end_before_start_is_a_defect() -> None:
    timeline, texts = _good_tail()
    timeline[1] = timeline[1].model_copy(update={"end": 1.0})  # start=3.0 > end
    plan = PlanData(mode="full_narration", timeline=timeline, narration_texts=texts)
    assert any("结束不晚于开始" in issue for issue in defects(plan))


def test_overlap_within_episode_is_a_defect_for_llm_timelines() -> None:
    """dialogue_narration（唯一 LLM 产时间轴的模式）同集两段画面区间重叠＝
    成片重播同一段素材（业主立案③），门禁必须拦。"""
    timeline, texts = _good_tail()
    timeline[1] = timeline[1].model_copy(update={"start": 2.0, "end": 6.0})  # 与 [0,3) 重叠
    plan = PlanData(mode="dialogue_narration", timeline=timeline, narration_texts=texts)
    assert any("重叠" in issue for issue in defects(plan))


def test_rule_arranged_designed_overlaps_are_not_defects() -> None:
    """规则模式的 CTA 卡/旁白桥重叠是**设计**（尾卡叠在既有画面上），不是幻觉：
    批次一把重叠检查扩到全部模式，四个规则模式恒 draft、生产线全断（真回归）。
    形状取自 build_intro 与旧超短方案的真实构造：尾段是前段的真子区间。"""
    timeline, texts = _good_tail()
    # intro 形状：CTA 卡复用最后场景尾部画面（_CTA_FALLBACK_S=2s）
    timeline[1] = timeline[1].model_copy(update={"start": 1.0, "end": 3.0})  # ⊂ [0,3) 同集
    plan = PlanData(mode="intro_narration", timeline=timeline, narration_texts=texts)
    assert not any("重叠" in issue for issue in defects(plan))
    # raw_clip 同样豁免重叠（规则编排），但时间轴合法性照查
    raw = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0.0, end=8.0, audio="original"),
            TimelineSegment(episode_id="ep1", start=6.0, end=8.0, audio="original"),
        ],
    )
    assert not any("重叠" in issue for issue in defects(raw))


def test_rule_modes_still_reject_corrupt_spans() -> None:
    """重叠豁免不豁免合法性：规则模式出现负起点/结束不晚于开始照样拦
    （生产上写不出这种段，出现即存储损坏或代码 bug）。"""
    timeline, texts = _good_tail()
    timeline[0] = timeline[0].model_copy(update={"start": -1.0})
    plan = PlanData(mode="intro_narration", timeline=timeline, narration_texts=texts)
    assert any("起点为负" in issue for issue in defects(plan))


def test_same_span_in_different_episodes_is_not_overlap() -> None:
    """跨集本来就会重复用相似时间码：只有同集内两两比才算重叠。"""
    timeline, texts = _good_tail()
    timeline[1] = timeline[1].model_copy(update={"episode_id": "ep2", "start": 2.0})
    plan = PlanData(mode="dialogue_narration", timeline=timeline, narration_texts=texts)
    assert not any("重叠" in issue for issue in defects(plan))


def test_touching_ends_are_not_overlap() -> None:
    """首尾相接（前段 end == 后段 start）是连续推进，不是重叠。"""
    timeline, texts = _good_tail()
    plan = PlanData(mode="full_narration", timeline=timeline, narration_texts=texts)
    assert defects(plan) == []


def test_raw_clip_still_checks_timeline_legality() -> None:
    """raw_clip 豁免的是 CTA 文案检查（无旁白），时间轴合法性照查——
    现有口径就是「raw_clip 无旁白，只查时间轴」。"""
    plan = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(episode_id="ep1", start=5.0, end=3.0, audio="original"),
        ],
    )
    assert any("结束不晚于开始" in issue for issue in defects(plan))


def test_legacy_ultra_short_thin_copy_is_not_rejected_for_length() -> None:
    """旧 ultra_short_hook 方案行仍按通用缺陷口径判：篇幅由内容与 TTS 实测决定。"""
    plan = PlanData(
        mode="ultra_short_hook",
        timeline=[
            TimelineSegment(episode_id="ep-1", start=0.0, end=3.0, audio="narration"),
            TimelineSegment(episode_id="ep-1", start=3.0, end=9.0, audio="original"),
            TimelineSegment(episode_id="ep-1", start=9.0, end=12.0, audio="narration"),
        ],
        narration_texts=[
            NarrationText(id="hook-1", text="他杀妻夺产，殊不知她是龙王"),
            NarrationText(id="cta-1", text="点击左下角看全集"),
        ],
    )
    assert defects(plan) == []
    assert grade(plan) == "ready"


def test_legacy_ultra_short_dense_copy_passes() -> None:
    """旧 ultra_short_hook 方案行可读、可判级（兼容期不抛未知模式）。"""
    plan = PlanData(
        mode="ultra_short_hook",
        timeline=[
            TimelineSegment(
                episode_id="ep-1", start=0.0, end=12.0, audio="narration", narration_id="hook-1"
            ),
            TimelineSegment(episode_id="ep-1", start=12.0, end=20.0, audio="original"),
            TimelineSegment(
                episode_id="ep-1", start=20.0, end=26.0, audio="narration", narration_id="cta-1"
            ),
        ],
        narration_texts=[
            NarrationText(
                id="hook-1",
                text="花几百万两买凶杀妻，八年后她以龙王之尊踏浪归来——当年沉海的弃妇，如今执掌四海生杀。",
            ),
            NarrationText(
                id="cta-1",
                text="寿宴上他还在等她跪下，却不知龙魂已醒。点击左下角，免费观看全集。",
            ),
        ],
    )
    # _cta_text 认最后一段旁白：时间轴尾段的 narration_id 必须接上 cta-1（与真实编排同形）
    assert defects(plan) == []


# ------------------------------------------------------------- 缺陷分级（advisory vs blocker）
# 开场偏短 / 违禁 CTA / 长剧情缺导语是 advisory：不决定 grade、不挡导出；
# 只有时间轴硬伤（blockers）才把方案打回 draft。defects() 仍返回并集兼容旧消费者。


def test_short_opening_is_not_scored_by_old_shape_rule() -> None:
    plan = _plan(last="后面更狠——点进去看全集", first_end=0.4)
    assert blockers(plan) == []
    assert not any("开场不足" in item for item in advisories(plan)), (
        "开场质量由 Q1 前 3 秒钩子判定，旧的 0.5 秒形状判据已删除"
    )
    assert grade(plan) == "ready"
    assert not any("开场不足" in item for item in defects(plan))


def test_banned_cta_is_advisory_not_a_blocker() -> None:
    plan = _plan(last="关注我看全集")
    assert blockers(plan) == []
    assert any("收尾禁止" in item for item in advisories(plan))
    assert grade(plan) == "ready"
    assert any("收尾禁止" in item for item in defects(plan))


def test_corrupt_span_remains_a_blocker_and_draft() -> None:
    timeline, texts = _good_tail()
    timeline[0] = timeline[0].model_copy(update={"start": -1.0})
    plan = PlanData(mode="full_narration", timeline=timeline, narration_texts=texts)
    assert any("起点为负" in item for item in blockers(plan))
    assert grade(plan) == "draft"
    assert not any("起点为负" in item for item in advisories(plan))


def test_dialogue_overlap_remains_a_blocker() -> None:
    timeline, texts = _good_tail()
    timeline[1] = timeline[1].model_copy(update={"start": 2.0, "end": 6.0})
    plan = PlanData(mode="dialogue_narration", timeline=timeline, narration_texts=texts)
    assert any("重叠" in item for item in blockers(plan))
    assert grade(plan) == "draft"


def test_long_story_without_narration_slots_missing_intro_is_advisory() -> None:
    """纯原声长剧情没有旁白槽：缺导语只是提醒。

    若时间轴上存在引用空文本的旁白槽，导出守卫的 MISSING_COPY 会独立拦截，
    不依赖这条 advisory（见 test_export_submit）。
    """
    plan = PlanData(
        mode="long_story",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")],
    )
    assert blockers(plan) == []
    assert any("导语" in item for item in advisories(plan))
    assert grade(plan) == "ready"

