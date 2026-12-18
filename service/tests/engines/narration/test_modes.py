"""engines.narration.modes：编排纯函数。"""

from __future__ import annotations

import pytest

from dramaclip.engines.narration import pipeline
from dramaclip.engines.narration.casting import stamp
from dramaclip.engines.narration.models import RawClipOptions, StrategySpec
from dramaclip.engines.narration.modes import build_intro, build_raw_clip
from dramaclip.engines.semantic.models import ConflictScore, HighlightSegment
from tests.engines.narration.conftest import assert_slots_paired

_STRATEGY = StrategySpec()


def _scenes() -> list[ConflictScore]:
    return [
        ConflictScore(scene_index=0, start=0, end=6, score=80),
        ConflictScore(scene_index=1, start=6, end=12, score=40),
        ConflictScore(scene_index=2, start=12, end=18, score=85),
        ConflictScore(scene_index=3, start=18, end=24, score=50),
        ConflictScore(scene_index=4, start=24, end=30, score=90),
        ConflictScore(scene_index=5, start=30, end=36, score=45),
        ConflictScore(scene_index=6, start=36, end=42, score=72),
    ]


def test_supported_modes_equal_labels_and_retired_are_gone() -> None:
    """契约：可供应白名单 == 全量标签表；下线名单上的名字不得出现在两张表里。

    高光混剪的两段史锁在这：合并退役时它还留在标签表里「供旧方案渲染」，结果
    从推荐菜单漏出去被 LLM 选中、缓存、出片页自动勾上，生成方案即「模式暂未
    支持」（2026-11-12 真机实锤）；当天业主裁决完全清除。此后下线即干净摘除，
    名单只留名字给推荐缓存净化用。
    """
    from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES

    assert not (set(pipeline.MODE_LABELS) & pipeline.RETIRED_MODES), (
        "下线名单上的名字不得残留在标签表里"
    )
    assert set(SUPPORTED_MODES) == set(pipeline.MODE_LABELS)


def test_raw_clip_follows_episode_order() -> None:
    """真机 2026-10-20 业主否掉预告式前置：无解说模式里异集孤插开场=莫名其妙。

    纯时间序连播（邻接合并后），不再把最高冲突场景挪到最前——预告式开场需要
    旁白兜底（片头解说有），本模式卖点是「原声台词高光合集」。
    """
    plan = build_raw_clip(stamp([(1, "ep1", _scenes())]), [], _STRATEGY)
    assert plan.mode == "raw_clip"
    starts = [seg.start for seg in plan.timeline]
    assert starts == sorted(starts), "纯原片按原片时间线连播，无前置孤插"
    total = sum(seg.end - seg.start for seg in plan.timeline)
    assert total >= 24, "冲突够的场景要讲完，不再按 30s 预算腰斩"


def test_raw_clip_prefers_voiced_scenes_when_material_given() -> None:
    """「原声台词高光合集」不得选进哑段：material 可注入时过滤无台词场景。

    真机 2026-10-20：开场被排进 EP6 一段 3.6s 无台词动作戏（全剧最高分 78）。
    过滤后 voiced ≥3 才生效；不足三条回退全候选（可用性优先）。
    """
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=95),   # 哑段：应被过滤
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=80),
        ConflictScore(scene_index=2, start=12.0, end=18.0, score=75),
        ConflictScore(scene_index=3, start=18.0, end=24.0, score=70),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=6.0, end=24.0, text="有台词的段落")],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    spans = [(seg.start, seg.end) for seg in plan.timeline]
    assert (0.0, 6.0) not in spans, "无台词的 95 分哑段不得入选"
    assert spans == [(6.0, 24.0)], "三条有声场景邻接合并成一个连续块"


def test_raw_clip_all_original_audio() -> None:
    plan = build_raw_clip(stamp([(1, "ep1", _scenes())]), [], _STRATEGY)
    assert all(seg.audio == "original" for seg in plan.timeline)


def _spaced_scenes(score: int = 80, count: int = 6) -> list[ConflictScore]:
    """间隔 5 秒的 5 秒高分窗，避免邻接合并把预算测试变成单个长窗。"""
    return [
        ConflictScore(scene_index=i, start=i * 10, end=i * 10 + 5, score=score)
        for i in range(count)
    ]


def test_raw_clip_target_duration_selects_complete_windows() -> None:
    strategy = StrategySpec(raw=RawClipOptions(target_duration_s=10))
    plan = build_raw_clip(stamp([(1, "ep1", _spaced_scenes())]), [], strategy)

    total = sum(seg.end - seg.start for seg in plan.timeline)
    assert total == 10
    assert [(seg.start, seg.end) for seg in plan.timeline] == [(0.0, 5.0), (10.0, 15.0)]


def test_raw_clip_single_source_prefers_one_episode() -> None:
    ep1 = _spaced_scenes(score=80)
    ep2 = _spaced_scenes(score=90)
    strategy = StrategySpec(raw=RawClipOptions(source_mode="single"))
    plan = build_raw_clip(
        stamp([(1, "ep1", ep1), (2, "ep2", ep2)]), [], strategy
    )

    assert plan.timeline
    assert {seg.episode_id for seg in plan.timeline} == {"ep2"}


def test_raw_clip_history_windows_are_soft_avoided() -> None:
    strategy = StrategySpec(raw=RawClipOptions(avoid_history=True))
    history = {"ep1": [(0.0, 5.0), (10.0, 15.0)]}
    plan = build_raw_clip(
        stamp([(1, "ep1", _spaced_scenes())]),
        [],
        strategy,
        history_spans=history,
    )

    starts = {seg.start for seg in plan.timeline}
    assert 0.0 not in starts
    assert 10.0 not in starts
    assert 20.0 in starts


def test_raw_clip_history_avoidance_relaxes_when_too_few_fresh_windows() -> None:
    strategy = StrategySpec(raw=RawClipOptions(avoid_history=True))
    # 6 个候选里 4 个都在历史中；若硬过滤只剩 2 条，应放宽保可用。
    history = {"ep1": [(i * 10, i * 10 + 5) for i in range(4)]}
    plan = build_raw_clip(
        stamp([(1, "ep1", _spaced_scenes())]),
        [],
        strategy,
        history_spans=history,
    )

    assert len(plan.timeline) >= 3


# ---- 3.2 窗级画面加成（v0.2.5）：门槛吃综合分（冲突+画面项），排序仍纯时间序 ----


def _material_with_frames(
    scores_at: dict[float, int], asr_spans: list[tuple[float, float]]
) -> dict:
    """一集带画面轨的取材原料：台词段显式给（对齐场景边界防吸附挪窗），帧按表给分。

    scores_at: 帧时刻 → watch_score（画面加成的分布来源）；asr_spans: 台词覆盖面
    （has_dialogue voiced 过滤的输入，须与被测场景对齐，不然过滤路径喧宾夺主）。
    """
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    frames = tuple(
        {"t": t, "watch_score": score, "scene": "画", "action": "", "mood": ""}
        for t, score in sorted(scores_at.items())
    )
    asr = [
        AsrSegment(start=float(start), end=float(end), text="该场景台词")
        for start, end in asr_spans
    ]
    return {"ep1": EpisodeMaterial(number=1, asr=asr, frames=frames)}


def test_raw_clip_visual_bonus_rescues_marginal_window() -> None:
    """画面炸的边缘窗（冲突 62 + 加成 10 = 72）过线入选；无画面轨时同窗落选。

    冲突分仍是主导：加成上界 ±10（权重 2.0 × 偏离 5），低冲突窗不能靠画面硬灌。
    场景集给足 4 个（≥3 过线即无 fallback 回捞），边缘窗的进出才看得见。
    """
    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=80),
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=62),
        ConflictScore(scene_index=2, start=12.0, end=18.0, score=90),
        ConflictScore(scene_index=3, start=18.0, end=24.0, score=85),
    ]
    baseline = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY)
    assert [(seg.start, seg.end) for seg in baseline.timeline] == [(0.0, 6.0), (12.0, 24.0)]

    material = _material_with_frames(
        {7.0: 10, 9.0: 10},
        [(0.0, 6.0), (6.0, 12.0), (12.0, 18.0), (18.0, 24.0)],
    )
    boosted = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    assert [(seg.start, seg.end) for seg in boosted.timeline] == [(0.0, 24.0)], (
        "窗内 watch_score 均值 10 → 加成 +10，62 分边缘窗过线后四窗邻接合并成块"
    )


def test_raw_clip_visual_bonus_demotes_flat_window() -> None:
    """画面平淡（均值 1 → 加成 -8）把 74 分窗压到线下：画面项是双向的，不是白送分。"""
    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=90),
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=74),
        ConflictScore(scene_index=2, start=12.0, end=18.0, score=88),
        ConflictScore(scene_index=3, start=18.0, end=24.0, score=86),
    ]
    baseline = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY)
    assert [(seg.start, seg.end) for seg in baseline.timeline] == [(0.0, 24.0)]

    material = _material_with_frames(
        {7.0: 1, 9.0: 1},
        [(0.0, 6.0), (6.0, 12.0), (12.0, 18.0), (18.0, 24.0)],
    )
    demoted = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    assert [(seg.start, seg.end) for seg in demoted.timeline] == [(0.0, 6.0), (12.0, 24.0)], (
        "均值 1 的画面 −8 分，74 分窗跌出 70 线且不触发兜底回捞（余 3 窗过线）"
    )


def test_raw_clip_visual_bonus_neutral_without_frames() -> None:
    """无画面轨的集加成恒 0：选段与 3.2 之前逐字节一致（黄金集零漂移的机制）。"""
    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=69),
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=71),
        ConflictScore(scene_index=2, start=12.0, end=18.0, score=88),
        ConflictScore(scene_index=3, start=18.0, end=24.0, score=90),
    ]
    no_frames = _material_with_frames(
        {}, [(0.0, 6.0), (6.0, 12.0), (12.0, 18.0), (18.0, 24.0)]
    )
    both = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, no_frames)
    assert [(seg.start, seg.end) for seg in both.timeline] == [(6.0, 24.0)], (
        "无帧=中性 5.0=加成 0：69 分窗照样落选，行为与改动前一致"
    )


def test_raw_clip_window_boundaries_snap_to_sentence_bounds() -> None:
    """剪口不落在句子中间（业主 2026-10-27 立案：成品 14 窗 7 切句，还在说话就跳场）。

    止点切句收进整句（把话说完再跳）；起点切句退到句首（从话头听起）。
    """
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=6.0, end=12.0, score=90),
        ConflictScore(scene_index=1, start=18.0, end=24.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=8.0, end=12.9, text="止点切句：收进整句"),
                AsrSegment(start=17.2, end=21.0, text="起点切句：退到句首"),
            ],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    assert [(seg.start, seg.end) for seg in plan.timeline] == [
        (6.0, 12.9),  # 止点 12.0 切在 [8.0,12.9] 句中 → 延到句尾
        (17.2, 24.0),  # 起点 18.0 切在 [17.2,21.0] 句中 → 退到句首
    ]


def test_raw_clip_snap_yields_when_extension_hits_next_window() -> None:
    """收进整句会撞下一窗起点：止点退到句前（不切句也不侵占下一窗）。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=6.0, end=12.0, score=90),
        ConflictScore(scene_index=1, start=14.2, end=19.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=8.0, end=14.5, text="收进整句会撞下一窗")],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    assert (plan.timeline[0].start, plan.timeline[0].end) == (6.0, 8.0)


def test_intro_prefers_paradox_scene_for_opening_frame() -> None:
    """冲突分与视觉分都并列时，优先「视觉悖论」帧的场景做首帧。

    依据（2026-12-08 调研）：抖音/快手短剧推广的开场共识是前两秒先给最强视觉反差；
    VL 的 hook_strategy=视觉悖论 就是这个信号。等式其它项拉平时才由它定胜负。
    """
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=80),
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=80),
    ]
    asr = [
        AsrSegment(start=1.0, end=4.0, text="甲"),
        AsrSegment(start=7.0, end=10.0, text="乙"),
    ]

    def _frame(t: float, strategy: str) -> dict:
        return {
            "t": t, "shot": "中景", "scene": "客厅", "people": "两人",
            "action": "对话", "mood": "平静", "watch_score": 6,
            "hook_strategy": strategy,
        }

    plain = {"ep1": EpisodeMaterial(number=1, asr=asr)}
    paradox = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=asr,
            frames=(_frame(2.0, "无"), _frame(8.0, "视觉悖论")),
        )
    }

    fallback = build_intro(stamp([(1, "ep1", scenes)]), _STRATEGY, plain)
    assert fallback.timeline[0].start == 0.0, "无画面轨：并列取首个，行为与之前一致"

    plan = build_intro(stamp([(1, "ep1", scenes)]), _STRATEGY, paradox)
    assert plan.timeline[0].start == 6.0, "有悖论帧：把那个场景提到首帧"


def test_intro_filters_mute_body_scenes() -> None:
    """片头正片哑段过滤：最高冲突是无声动作戏也不得占黄金 3 秒后的第一段正片。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=95),  # 哑段
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=80),
        ConflictScore(scene_index=2, start=12.0, end=18.0, score=75),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=6.0, end=11.0, text="甲"),
                AsrSegment(start=12.0, end=17.0, text="乙"),
            ],
        )
    }
    plan = build_intro(stamp([(1, "ep1", scenes)]), _STRATEGY, material)
    assert plan.timeline[0].audio == "narration"
    assert (plan.timeline[0].start, plan.timeline[0].end) == (6.0, 12.0), (
        "哑段被过滤后片头旁白落在第一个有声场景，不吸台词（渲染期实测重排）"
    )
    assert (plan.timeline[1].start, plan.timeline[1].end) == (12.0, 18.0)


def test_intro_marks_first_segment_as_narration() -> None:
    plan = build_intro(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    assert plan.mode == "intro_narration"
    assert_slots_paired(plan, "intro_narration")
    assert plan.timeline[0].narration_id == "intro-1"
    assert plan.timeline[0].audio == "narration"
    assert plan.timeline[0].end - plan.timeline[0].start <= 30
    assert plan.timeline[-1].narration_id == "cta-1"
    assert plan.timeline[-1].audio == "narration"
    assert all(seg.audio == "original" for seg in plan.timeline[1:-1])


def test_intro_brief_puts_conflict_first() -> None:
    """7.3：intro-1 首句必须是冲突/反差本体，行为指令句式降位第二句起。

    rhythm 病灶实锤（7.3）：氛围指令占黄金首句位，钩子前置不足。
    """
    plan = build_intro(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    intro = [t for t in plan.narration_texts if t.id == "intro-1"][0]
    assert "第一句必须是冲突/反差本体" in intro.brief
    assert "禁止氛围铺垫或行为指令占首句" in intro.brief
    assert "第二句起" in intro.brief


def test_intro_opens_with_highest_conflict() -> None:
    """B 项：片头画面=最高冲突镜（与 raw_clip 同构的预告式开场）。

    信息流里用户先看到画面：旁白讲「最大冲突」而画面是时间序的平淡开场
    就是音画各说各话。_scenes() 最高分 90 在 24-30s。
    """
    plan = build_intro(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    assert plan.timeline[0].start == 24 and plan.timeline[0].end == 30
    # 其余段保持时间序（预告式开场：先闪高潮、再回叙事）
    starts = [seg.start for seg in plan.timeline[1:-1]]
    assert starts == sorted(starts)


def test_intro_keeps_order_when_first_scene_is_already_the_best() -> None:
    """最高冲突镜本就是时间序第一镜：不重排（`is` 身份比较，与 raw_clip 同判据）。"""
    scenes = [
        ConflictScore(scene_index=0, start=0, end=6, score=95),
        ConflictScore(scene_index=1, start=6, end=12, score=40),
        ConflictScore(scene_index=2, start=12, end=18, score=85),
    ]
    plan = build_intro(stamp([(1, "ep1", scenes)]), _STRATEGY)
    assert plan.timeline[0].start == 0


def test_intro_teaser_swap_survives_a_scene_index_collision() -> None:
    """跨集 `scene_index` 碰撞：最高分在 ep2 且 index 与 ep1 首镜相同，
    按 index 比较会误认「开场已是最高分」而不前置——必须按身份前置。"""
    scenes = stamp(
        [
            (1, "ep1", [ConflictScore(scene_index=1, start=0.0, end=8.0, score=60)]),
            (2, "ep2", [ConflictScore(scene_index=1, start=30.0, end=40.0, score=95)]),
        ]
    )
    plan = build_intro(scenes, _STRATEGY)
    assert plan.timeline[0].episode_id == "ep2"
    assert plan.timeline[0].start == 30


def test_intro_empty_scenes() -> None:
    """无素材 ⇒ 无槽位：否则等于叫编剧对着空时间轴凭空写。"""
    plan = build_intro([], _STRATEGY)
    assert plan.timeline == [] and plan.narration_texts == []


def test_highlights_not_required() -> None:
    plan = build_raw_clip(
        stamp([(1, "ep1", _scenes())]),
        [HighlightSegment(start=0, end=6, score=80)],
        _STRATEGY,
    )
    assert plan.timeline


def test_build_plan_refuses_dialogue_rule_arrangement() -> None:
    """剧情解说只走剧本链：规则编排这条路已封死，误闯必须当场报错而不是出一版。"""
    with pytest.raises(ValueError, match="剧本驱动"):
        pipeline.build_plan(
            "dialogue_narration", stamp([(1, "ep1", _scenes())]), [], {}, {}
        )


def test_build_plan_clamps_narration_windows_at_the_episode_tail() -> None:
    """规则模式的旁白占位窗也不许越集尾（S3）：末场景贴到集尾时 CTA 槽改锚收回。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration import casting

    scenes = stamp(
        [(1, "ep1", [ConflictScore(scene_index=0, start=30.0, end=40.0, score=95)])]
    )
    material = {
        "ep1": casting.EpisodeMaterial(
            number=1, asr=[AsrSegment(start=30.0, end=40.0, text="最后一句台词")]
        )
    }
    plan = pipeline.build_plan(
        "intro_narration",
        scenes,
        [],
        material,
        {},
        source_durations={"ep1": 40.0},
    )

    narration = [seg for seg in plan.timeline if seg.audio == "narration"]
    assert narration, "集尾避让不许把整条方案清空"
    for segment in narration:
        assert segment.end <= 40.0 + 1e-6, (
            f"{segment.narration_id} 越出集尾：{segment.start}→{segment.end} / 集 40.0"
        )
    # 集尾让位而不是丢段：末场景撑到集尾时，上一条旁白窗收回自己尾巴给 CTA 腾位置
    slots = [seg.narration_id for seg in plan.timeline]
    assert "cta-1" in slots, "CTA 被集尾避让吃掉了——收尾卡是留人最后一步"
    assert narration[-1].start >= narration[0].end - 1e-6, "两条旁白不许叠着念"


def test_raw_clip_merges_adjacent_high_scores_into_one_block() -> None:
    """邻接合并：间隙 ≤1.5s 的相邻高分场景成连续块播放，块内不再跳场。

    跳场根源（真机 raw_clip 20 段 11 跳场）是纯冲突分排序让时间轴在相邻高分
    场景间横跳；合并后选中集不变、块边界只在真间隙处。
    """
    from dramaclip.engines.semantic.models import ConflictScore

    scenes = [
        ConflictScore(scene_index=0, start=0.0, end=6.0, score=85),   # ┐ 间隙 0：合并
        ConflictScore(scene_index=1, start=6.0, end=12.0, score=90),  # ┘
        ConflictScore(scene_index=2, start=20.0, end=26.0, score=88),  # 间隙 8s：独立成段
    ]
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY)
    assert [(seg.start, seg.end) for seg in plan.timeline] == [
        (0.0, 12.0),  # 相邻两场景合成的连续块
        (20.0, 26.0),
    ], "相邻高分合并成块，块内零跳场；真间隙处保留分段节奏"
    assert len(plan.timeline) == 2, "三条候选合并为两块，选中集一秒不少"


def test_raw_clip_extends_openings_over_discourse_connectives() -> None:
    """因果接缝的剪辑版（业主 2026-10-28 实锤「没有原因，就到所以了么」）：
    下一窗首句以「所以」开头时，向前扩窗把前因句包进来，非连接词句即停。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=30.0, end=35.0, score=90),
        ConflictScore(scene_index=1, start=38.0, end=44.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=30.7, end=31.5, text="首富之子汪大少要结婚了"),
                AsrSegment(start=31.6, end=34.5, text="我作为未婚妻，不该过来看看吗"),
                AsrSegment(start=35.0, end=36.5, text="你猜他为了谁悔婚"),
                AsrSegment(start=36.6, end=38.5, text="就是为了我们家的生意"),
                AsrSegment(
                    start=38.8, end=40.9,
                    text="所以，跟你这位江城第一总裁的婚约，也自动取消了",
                ),
            ],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    windows = [(seg.start, seg.end) for seg in plan.timeline if seg.audio == "original"]
    assert windows[1][0] == 36.6, (
        f"「所以」窗该回溯前因到 36.6s（非连接词句「就是为了…」包进来即停），"
        f"实得 {windows}"
    )
    assert windows[1][1] == 44.0  # 窗尾=场景自然边界，不随台词收缩


def test_raw_clip_dialogue_snap_refines_to_acoustic_silence() -> None:
    """声学精修（T1 质批）：句界 ±0.35s 内有真实静音区间就吸到区间中点——
    剪口落在真实停顿上，句尾拖音不进下一窗。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=30.0, end=35.0, score=90),
        ConflictScore(scene_index=1, start=42.0, end=50.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=30.7, end=31.5, text="首富之子汪大少要结婚了"),
                AsrSegment(start=31.6, end=34.5, text="我作为未婚妻，不该过来看看吗"),
                AsrSegment(start=43.0, end=46.0, text="他红着眼吼"),
            ],
            silences=((34.7, 35.4),),  # 句界 35.0 落在静音区间 ±0.35s 内
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    windows = [(seg.start, seg.end) for seg in plan.timeline if seg.audio == "original"]
    assert windows[0] == (30.0, 35.05), (
        f"窗尾吸到静音中点 35.05；起点 30.0 不在句中不吸：{windows}"
    )


def test_raw_clip_retracts_unanswered_question_endings() -> None:
    """去尾问（业主体感「吊胃口吊得莫名其妙」）：窗尾切在悬念问句上、答案在
    窗外=问而不答，退到问句前剪——宁可不问，不可问而不答。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=30.0, end=35.0, score=90),
        ConflictScore(scene_index=1, start=60.0, end=68.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=30.7, end=31.5, text="首富之子汪大少要结婚了"),
                AsrSegment(start=33.0, end=34.8, text="她到底想干什么？"),
                AsrSegment(start=35.4, end=37.0, text="凭什么，就凭我们家的生意"),
                AsrSegment(start=61.0, end=66.0, text="后来的事谁都没想到"),
            ],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    windows = [(seg.start, seg.end) for seg in plan.timeline if seg.audio == "original"]
    # 窗1 尾 35.0 落在答句（35.4 起）之前的空档：问句 33.0-34.8 的答案被切在
    # 窗外且句界吸附够不着 → 退到问句前（33.0），宁可不问不吊胃口
    assert windows[0] == (30.0, 33.0), f"问而不答须退到问句前：{windows}"


def test_raw_clip_extends_endings_over_dialogue_chains() -> None:
    """对话链完整（T1 质批延续）：窗尾之后 0.6s 内下一句接上=同一番对话没说完，
    沿台词链延窗到真停顿为止——话不说一半换画面。"""
    from dramaclip.engines.analysis.models import AsrSegment
    from dramaclip.engines.narration.casting import EpisodeMaterial

    scenes = [
        ConflictScore(scene_index=0, start=30.0, end=36.0, score=90),
        ConflictScore(scene_index=1, start=60.0, end=70.0, score=85),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=31.0, end=33.0, text="她把婚书拍在桌上"),
                AsrSegment(start=33.2, end=35.0, text="这婚我不结了"),  # 窗尾 36 之后 0.2s 接上
                AsrSegment(start=35.3, end=38.0, text="汪家必须给个说法"),  # 链继续
                # 38.0 之后到下一场景 60s 是 >0.6s 的真停顿：话说完了
            ],
        )
    }
    plan = build_raw_clip(stamp([(1, "ep1", scenes)]), [], _STRATEGY, material)
    windows = [(seg.start, seg.end) for seg in plan.timeline if seg.audio == "original"]
    assert windows[0] == (30.0, 38.0), (
        f"窗尾 36.0 切在对话链中段，该延到 38.0（真停顿）；实得 {windows}"
    )
