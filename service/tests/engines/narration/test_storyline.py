"""纯原片故事线（2026-12-23）：选题接地 / 线内选窗 / 三形态 / 审计豁免 / 长剧情窗口悬念。

钉住的都是本轮新契约里最容易静默退化的口径：
- 零文案故事线引文必须逐字接地（enforce 对不上判死，旧形状放行退回老路径）；
- build_raw_clip 带 storylin 时按线选场、按交付形态重排（投流切片爆点前置、
  结尾钩子片时间序收在 ending、二创回顾按冲突分降序）；
- mode_audit 只给按设计重排的两种形态免「同集倒序」，结尾钩子片仍要查；
- 长剧情窗口排序会给「收官集停在钩子上」的窗口加权。
"""

from __future__ import annotations

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import angles, mode_audit
from dramaclip.engines.narration.angles import AngleBrief, EvidencePolicy
from dramaclip.engines.narration.casting import EpisodeMaterial, stamp
from dramaclip.engines.narration.models import (
    PlanData,
    StoryBeat,
    Storyline,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.modes import build_raw_clip
from dramaclip.engines.semantic.models import ConflictScore

_STRATEGY = StrategySpec()


def _episode_input(number: int, lines: list[tuple[float, float, str]]) -> dict:
    return {
        "number": number,
        "episode_id": f"ep{number}",
        "segments": [{"start": s, "end": e, "text": t, "speaker": "角色A"} for s, e, t in lines],
    }


def _brief(
    *,
    beats: list[StoryBeat] | None = None,
    climax: StoryBeat | None = None,
    ending: StoryBeat | None = None,
    numbers: list[int] | None = None,
) -> AngleBrief:
    return AngleBrief(
        name="药方调包",
        reason="身世与药方两条线撞在一起",
        episode_numbers=numbers if numbers is not None else [1, 2],
        beats=beats or [],
        climax=climax,
        ending=ending,
    )


# ---------------------------------------------------------------- 选题期接地


def test_storyline_quotes_grounded_against_episode_transcript() -> None:
    inputs = [
        _episode_input(1, [(0.5, 3.0, "他把药方藏进袖口，谁也没看见")]),
        _episode_input(2, [(10.5, 13.0, "这份药方是假的，你被调包了！")]),
    ]
    transcripts = angles._episode_transcripts_of(inputs)
    candidate = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口"),
            StoryBeat(episode=2, quote="你被调包了"),
        ],
        climax=StoryBeat(episode=2, quote="这份药方是假的"),
        ending=StoryBeat(episode=2, quote="你被调包了！"),
    )
    storyline, warnings = angles._validate_storyline(
        candidate,
        numbers=[1, 2],
        episode_transcripts=transcripts,
        policy=EvidencePolicy(),
    )
    assert warnings == []
    assert storyline is not None
    # 拍点集号/时间都由接地句定位；整句引文命中时保留原句
    assert storyline.beats[0].quote == "他把药方藏进袖口"
    assert storyline.beats[1].episode == 2
    assert storyline.climax is not None and "这份药方是假的" in storyline.climax.quote
    assert storyline.ending is not None and storyline.ending.episode == 2
    assert "你被调包了" in storyline.ending.quote


def test_storyline_fuzzy_asr_variant_backfills_transcript_sentence() -> None:
    """同音/虚词差异（ASR 转写与模型引文差一两个字）回填转写原句。"""
    inputs = [_episode_input(1, [(0.5, 3.0, "他把药方藏进袖口，谁也没看见啊")])]
    transcripts = angles._episode_transcripts_of(inputs)
    candidate = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口，谁也没看见"),
            StoryBeat(episode=1, quote="谁也没看见啊"),
        ],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口，谁也没看见"),
        ending=StoryBeat(episode=1, quote="谁也没看见啊"),
    )
    storyline, _warnings = angles._validate_storyline(
        candidate, numbers=[1], episode_transcripts=transcripts, policy=EvidencePolicy()
    )
    assert storyline is not None
    assert any("谁也没看见啊" in beat.quote for beat in storyline.beats)


def test_storyline_rejects_ungrounded_quote_and_missing_parts() -> None:
    inputs = [_episode_input(1, [(0.5, 3.0, "他把药方藏进袖口，谁也没看见")])]
    transcripts = angles._episode_transcripts_of(inputs)
    policy = EvidencePolicy(mode="strict")
    ungrounded = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口"),
            StoryBeat(episode=1, quote="这句台词根本没出现过"),
        ],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口"),
        ending=StoryBeat(episode=1, quote="他把药方藏进袖口"),
    )
    with pytest.raises(ValueError, match="对不上"):
        angles._validate_storyline(
            ungrounded, numbers=[1], episode_transcripts=transcripts, policy=policy
        )
    missing_ending = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口"),
            StoryBeat(episode=1, quote="谁也没看见"),
        ],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口"),
    )
    with pytest.raises(ValueError, match="ending"):
        angles._validate_storyline(
            missing_ending, numbers=[1], episode_transcripts=transcripts, policy=policy
        )
    too_few = _brief(
        beats=[StoryBeat(episode=1, quote="他把药方藏进袖口")],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口"),
        ending=StoryBeat(episode=1, quote="谁也没看见"),
    )
    with pytest.raises(ValueError, match="beats"):
        angles._validate_storyline(
            too_few, numbers=[1], episode_transcripts=transcripts, policy=policy
        )
    # 集号不在本条 episode_numbers 里
    out_of_scope = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口"),
            StoryBeat(episode=2, quote="他把药方藏进袖口"),
        ],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口"),
        ending=StoryBeat(episode=1, quote="谁也没看见"),
    )
    with pytest.raises(ValueError, match="不在 episode_numbers"):
        angles._validate_storyline(
            out_of_scope, numbers=[1], episode_transcripts=transcripts, policy=policy
        )


def test_storyline_legacy_shape_without_new_fields_passes_through() -> None:
    """旧冻结 briefs / 自定义提示词不给 beats:不判死，返回 None 退回老路径。"""
    storyline, warnings = angles._validate_storyline(
        _brief(), numbers=[1, 2], episode_transcripts={}, policy=EvidencePolicy()
    )
    assert storyline is None and warnings == []


def test_storyline_warn_policy_drops_ungrounded_beat_with_warning() -> None:
    inputs = [_episode_input(1, [(0.5, 3.0, "他把药方藏进袖口，谁也没看见")])]
    transcripts = angles._episode_transcripts_of(inputs)
    candidate = _brief(
        beats=[
            StoryBeat(episode=1, quote="他把药方藏进袖口"),
            StoryBeat(episode=1, quote="这句台词根本没出现过"),
        ],
        climax=StoryBeat(episode=1, quote="他把药方藏进袖口"),
        ending=StoryBeat(episode=1, quote="谁也没看见"),
    )
    storyline, warnings = angles._validate_storyline(
        candidate,
        numbers=[1],
        episode_transcripts=transcripts,
        policy=EvidencePolicy(mode="warn"),
    )
    assert storyline is not None
    assert len(storyline.beats) == 1
    assert any("未能在第 1 集转写中核实" in item for item in warnings)


# ---------------------------------------------------------------- 线内选窗 × 三形态


def _line_fixture() -> tuple[list[ConflictScore], list[ConflictScore], dict, Storyline]:
    scenes = [
        ConflictScore(scene_index=0, start=0, end=6, score=80),
        ConflictScore(scene_index=1, start=10, end=16, score=65),
        ConflictScore(scene_index=2, start=20, end=26, score=60),
    ]
    scenes2 = [
        ConflictScore(scene_index=0, start=0, end=6, score=70),
        ConflictScore(scene_index=1, start=10, end=16, score=96),
        ConflictScore(scene_index=2, start=20, end=26, score=75),
    ]
    ep1_lines = [
        (0.5, 5.5, "她把药方藏进袖口，谁也没看见"),
        (10.5, 15.5, "族长当众拦人，不准她进祠堂"),
        (20.5, 25.5, "她把证据塞给沈修远"),
    ]
    ep2_lines = [
        (0.5, 5.5, "沈修远被关进柴房"),
        (10.5, 15.5, "这份药方是假的，你被调包了"),
        (20.5, 25.5, "那真药方到底在谁手里？"),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1, asr=[AsrSegment(start=s, end=e, text=t) for s, e, t in ep1_lines]
        ),
        "ep2": EpisodeMaterial(
            number=2, asr=[AsrSegment(start=s, end=e, text=t) for s, e, t in ep2_lines]
        ),
    }
    storyline = Storyline(
        beats=[
            StoryBeat(episode=1, quote="她把药方藏进袖口"),
            StoryBeat(episode=1, quote="族长当众拦人，不准她进祠堂"),
        ],
        climax=StoryBeat(episode=2, quote="这份药方是假的，你被调包了"),
        ending=StoryBeat(episode=2, quote="那真药方到底在谁手里？"),
    )
    return scenes, scenes2, material, storyline


def _build(promo_task: str) -> PlanData:
    ep1, ep2, material, storyline = _line_fixture()
    return build_raw_clip(
        stamp([(1, "ep1", ep1), (2, "ep2", ep2)]),
        [],
        _STRATEGY,
        material,
        storyline=storyline,
        promo_task=promo_task,
    )


def test_pull_new_opens_with_climax_and_stops_at_ending() -> None:
    plan = _build("pull_new")
    assert plan.timeline, "投流切片不应为空"
    assert plan.timeline[0].episode_id == "ep2" and abs(plan.timeline[0].start - 10) <= 1.5, (
        "投流切片 climax 前置开场（hook-first）"
    )
    assert plan.timeline[-1].episode_id == "ep2" and abs(plan.timeline[-1].start - 20) <= 1.5, (
        "投流切片结尾停在 ending 悬念窗"
    )
    assert plan.storyline is not None
    roles = {window.role for window in plan.storyline.windows}
    assert {"beat", "climax", "ending"} <= roles, "线内取场窗口应带角色供卡片摘要"


def test_follow_next_keeps_chronological_and_ends_on_ending() -> None:
    plan = _build("follow_next")
    order = [(seg.episode_id, round(seg.start)) for seg in plan.timeline]
    assert order == sorted(order), "结尾钩子片时间序"
    assert plan.timeline[-1].episode_id == "ep2" and abs(plan.timeline[-1].start - 20) <= 1.5, (
        "结尾钩子片最后一段卡在 ending"
    )
    assert plan.storyline is not None and plan.storyline.windows


def test_retain_orders_line_highlights_by_conflict_score() -> None:
    plan = _build("retain")
    order = [(seg.episode_id, round(seg.start)) for seg in plan.timeline]
    assert order[0] == ("ep2", 10), "二创回顾按冲突分降序：96 分的爆点排第一"
    assert order != sorted(order), "二创回顾跳时间序，不回时间序排"
    assert order[1] == ("ep1", 0), "80 分的高光排第二（跨集高光混剪）"


def test_storyline_one_line_three_forms_produce_different_edits() -> None:
    pull = _build("pull_new")
    follow = _build("follow_next")
    retain = _build("retain")
    seqs = {
        promo: [(seg.episode_id, round(seg.start)) for seg in plan.timeline]
        for promo, plan in (("pull_new", pull), ("follow_next", follow), ("retain", retain))
    }
    assert len({tuple(seq) for seq in seqs.values()}) == 3, (
        f"同一条线的三种交付形态必须剪出三种不同的片：{seqs}"
    )


def test_storyline_quotes_not_in_material_falls_back_to_legacy_timeline() -> None:
    """引文对不上素材时不判空：退回老的时间序高光合集，故事线仍保留在方案上。"""
    ep1, ep2, material, _storyline = _line_fixture()
    unmatched = Storyline(
        beats=[StoryBeat(episode=1, quote="根本找不到的一句")],
        climax=StoryBeat(episode=2, quote="也找不到的爆点"),
        ending=StoryBeat(episode=2, quote="还是找不到"),
    )
    plan = build_raw_clip(
        stamp([(1, "ep1", ep1), (2, "ep2", ep2)]),
        [],
        _STRATEGY,
        material,
        storyline=unmatched,
        promo_task="pull_new",
    )
    assert plan.timeline, "回落老路径仍产出时间轴"
    starts = [(seg.episode_id, seg.start) for seg in plan.timeline]
    assert starts == sorted(starts), "回落老路径=时间序连播"


# ---------------------------------------------------------------- 审计按形态豁免


def _seg(episode_id: str, start: float, end: float) -> TimelineSegment:
    return TimelineSegment(episode_id=episode_id, start=start, end=end, audio="original")


def _order_inverted_rules(plan: PlanData) -> list[str]:
    report = mode_audit.audit_mode(plan)
    return [
        f.rule_id
        for f in report.findings
        if not f.passed and f.rule_id == "MODE_ORDER_INVERTED"
    ]


def test_mode_audit_allows_reordered_forms_but_not_follow_next() -> None:
    reordered = [
        _seg("ep2", 10, 16),
        _seg("ep1", 0, 6),
        _seg("ep2", 0, 6),
    ]
    pull = PlanData(mode="raw_clip", timeline=reordered, promo_task="pull_new")
    retain = PlanData(mode="raw_clip", timeline=reordered, promo_task="retain")
    follow = PlanData(mode="raw_clip", timeline=reordered, promo_task="follow_next")
    assert _order_inverted_rules(pull) == []
    assert _order_inverted_rules(retain) == []
    assert _order_inverted_rules(follow), "结尾钩子片仍是时间序，同集倒序照查"


# ---------------------------------------------------------------- 长剧情窗口悬念加权


def test_binge_windows_prefers_window_ending_on_suspense() -> None:
    from dramaclip.flows.narration import _binge_windows

    profile = {1: (80, True), 2: (80, True), 3: (80, True), 4: (80, True)}
    suspense = {1: 0.0, 2: 0.0, 3: 0.0, 4: 90.0}
    # 两个等分窗口 [1,2,3] 与 [2,3,4] 只取一个：收官集 4 有悬念尾劲 → 选 [2,3,4]
    chosen = _binge_windows(profile, 1, suspense)
    assert chosen == [[2, 3, 4]]
    # 不给悬念分时按起始集号排（稳定）：仍取 [1,2,3]
    assert _binge_windows(profile, 1) == [[1, 2, 3]]
