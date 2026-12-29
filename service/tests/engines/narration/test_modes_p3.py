"""engines.narration.modes_p3：长剧情（连续集窗口连播）。"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import EpisodeMaterial, stamp
from dramaclip.engines.narration.models import (
    PlanData,
    StoryBeat,
    Storyline,
    StrategySpec,
)
from dramaclip.engines.narration.modes_p3 import MAX_EPISODES_PER_PLAN, build_long_story
from dramaclip.engines.narration.pipeline import build_plan
from dramaclip.engines.semantic.models import ConflictScore

_STRATEGY = StrategySpec()


def _conflicts() -> dict[int, list[ConflictScore]]:
    """三集，每集两个峰；集号故意打乱传入，编排必须按集号重新排序。"""
    return {
        3: [
            ConflictScore(scene_index=0, start=0.0, end=8.0, score=80),
            ConflictScore(scene_index=1, start=20.0, end=28.0, score=70),
        ],
        1: [
            ConflictScore(scene_index=0, start=5.0, end=13.0, score=90),
            ConflictScore(scene_index=1, start=30.0, end=38.0, score=60),
        ],
        2: [
            ConflictScore(scene_index=0, start=10.0, end=18.0, score=75),
            ConflictScore(scene_index=1, start=40.0, end=48.0, score=85),
        ],
    }


def _stamped() -> list:
    return stamp([(number, f"ep{number}", scenes) for number, scenes in _conflicts().items()])


def _material() -> dict[str, EpisodeMaterial]:
    asr = [AsrSegment(start=6.0, end=10.0, text="这钱我一分不要，人我带走")]
    return {f"ep{number}": EpisodeMaterial(number=number, asr=asr) for number in (1, 2, 3)}


def _blocks(plan: PlanData) -> list[str]:
    order: list[str] = []
    for segment in plan.timeline:
        if not order or order[-1] != segment.episode_id:
            order.append(segment.episode_id)
    return order


def test_long_story_runs_episodes_in_broadcast_order() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material())
    assert plan.mode == "long_story"
    assert _blocks(plan) == ["ep1", "ep2", "ep3"], "连播必须按集号推进，不能按冲突分重排"


def test_long_story_each_episode_opens_with_an_intro() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material())
    firsts = {}
    for segment in plan.timeline:
        firsts.setdefault(segment.episode_id, segment)
    assert all(s.audio == "ducked" and s.narration_id for s in firsts.values()), (
        "每个集块第一段必须是压底导语，否则第二集开头观众接不上"
    )
    assert len(plan.narration_texts) == 3, "三集三句导语"
    assert "开场导语" in plan.narration_texts[0].brief
    assert all("承接导语" in text.brief for text in plan.narration_texts[1:])


def test_long_story_body_is_original_and_not_overlapping() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material())
    raw = [segment for segment in plan.timeline if segment.audio == "original"]
    assert raw, "正文必须是原声，不能靠旁白讲戏"
    by_episode: dict[str, list[tuple[float, float]]] = {}
    for segment in plan.timeline:
        by_episode.setdefault(segment.episode_id, []).append((segment.start, segment.end))
    for episode_id, windows in by_episode.items():
        windows.sort()
        for previous, current in zip(windows, windows[1:], strict=False):
            assert current[0] >= previous[1] - 1e-6, (
                f"{episode_id} 段窗口重叠：{previous}/{current}"
            )


def test_long_story_caps_episode_count() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material())
    assert len(_blocks(plan)) <= MAX_EPISODES_PER_PLAN


def test_long_story_empty_safe() -> None:
    plan = build_long_story([], _STRATEGY, None)
    assert plan.timeline == [] and plan.narration_texts == []


def test_long_story_without_material_still_produces_plan() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, None)
    assert plan.timeline, "缺台词表也要出得了片（降级，不是报错）"
    assert all(segment.audio in {"ducked", "original"} for segment in plan.timeline)
    assert plan.storyline is not None and len(plan.storyline.beats) == 3


def _five_episodes() -> list:
    scene = [ConflictScore(scene_index=0, start=0.0, end=8.0, score=80)]
    return stamp([(number, f"ep{number}", scene) for number in range(1, 6)])


def test_long_story_storyline_is_a_cross_episode_arc() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material())
    arc = plan.storyline
    assert arc is not None, "长剧情必须带一条跨集故事弧，不能只是每集独立拼盘"
    assert [beat.episode for beat in arc.beats] == [1, 2, 3], "拍点按播出序每集一拍"
    assert arc.beats[0].quote == "这钱我一分不要，人我带走", "拍点金句接地到该集最强场景"
    assert arc.climax is not None and arc.climax.episode == 1, "冲突最高的一集是爆点"
    assert arc.ending is not None and arc.ending.episode == 3, "收尾落在最后一集"


def test_long_story_closing_hook_is_kept_last() -> None:
    scenes = stamp(
        [
            (
                1,
                "ep1",
                [
                    ConflictScore(scene_index=0, start=0.0, end=8.0, score=90),
                    ConflictScore(scene_index=1, start=20.0, end=28.0, score=50),
                ],
            ),
            (2, "ep2", [ConflictScore(scene_index=0, start=0.0, end=8.0, score=70)]),
        ]
    )
    asr = [
        AsrSegment(start=5.0, end=8.0, text="今天谁也别想走。"),
        AsrSegment(start=25.0, end=27.0, text="你敢不敢再说一遍？"),
    ]
    material = {
        "ep1": EpisodeMaterial(number=1, asr=asr),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    plan = build_long_story(scenes, _STRATEGY, material)
    ep1_original = [
        seg for seg in plan.timeline if seg.episode_id == "ep1" and seg.audio == "original"
    ]
    assert len(ep1_original) >= 2, "集尾悬念场景必须被收进来"
    assert ep1_original[-1].end >= 25.0, "集尾悬念必须落在该集最后，不能停在中间"
    assert ep1_original[0].start <= 8.0, "集首钩子仍在前"


def test_long_story_bridge_keeps_causal_scene() -> None:
    scenes = stamp(
        [
            (
                1,
                "ep1",
                [
                    ConflictScore(scene_index=0, start=0.0, end=8.0, score=90),
                    ConflictScore(scene_index=1, start=20.0, end=28.0, score=55),
                    ConflictScore(scene_index=2, start=40.0, end=48.0, score=80),
                ],
            ),
            (2, "ep2", [ConflictScore(scene_index=0, start=0.0, end=8.0, score=70)]),
        ]
    )
    plan = build_long_story(scenes, _STRATEGY, None)
    ep1_original = [
        seg for seg in plan.timeline if seg.episode_id == "ep1" and seg.audio == "original"
    ]
    assert [round(seg.start) for seg in ep1_original] == [5, 20, 40], (
        "两个已选冲突段之间未选的因果过场（过线分）要补回来"
    )


def test_long_story_respects_configured_window_width() -> None:
    scenes = _five_episodes()
    default = build_long_story(scenes, _STRATEGY, None)
    assert _blocks(default) == ["ep1", "ep2", "ep3"], "默认窗口 3 集"
    short = build_long_story(
        scenes, _STRATEGY, None, settings={"narration.cost.long_max_episodes": "2"}
    )
    assert _blocks(short) == ["ep1", "ep2"], "窗口可配 2 集"
    long = build_long_story(
        scenes, _STRATEGY, None, settings={"narration.cost.long_max_episodes": "5"}
    )
    assert _blocks(long) == ["ep1", "ep2", "ep3", "ep4", "ep5"], "窗口可配 5 集"
    clamped = build_long_story(
        scenes, _STRATEGY, None, settings={"narration.cost.long_max_episodes": "9"}
    )
    assert len(_blocks(clamped)) == 5, "超上限夹回 5 集"


def test_long_story_selects_only_requested_consecutive_episodes() -> None:
    plan = build_long_story(_stamped(), _STRATEGY, _material(), episode_numbers=[2, 3])
    assert _blocks(plan) == ["ep2", "ep3"], "只排给定的连续集，且按播出序"
    assert plan.storyline is not None
    assert [beat.episode for beat in plan.storyline.beats] == [2, 3]


def _anchor_fixture() -> tuple[list, dict, Storyline]:
    scenes = stamp(
        [
            (
                1,
                "ep1",
                [
                    ConflictScore(scene_index=0, start=0.0, end=8.0, score=90),
                    ConflictScore(scene_index=1, start=20.0, end=28.0, score=80),
                    ConflictScore(scene_index=2, start=40.0, end=48.0, score=70),
                    ConflictScore(scene_index=3, start=60.0, end=68.0, score=40),
                ],
            ),
            (
                2,
                "ep2",
                [
                    ConflictScore(scene_index=0, start=0.0, end=8.0, score=90),
                    ConflictScore(scene_index=1, start=20.0, end=28.0, score=80),
                    ConflictScore(scene_index=2, start=40.0, end=48.0, score=70),
                    ConflictScore(scene_index=3, start=60.0, end=68.0, score=40),
                ],
            ),
        ]
    )
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=62.0, end=66.0, text="第一集真正的锚点台词")],
        ),
        "ep2": EpisodeMaterial(
            number=2,
            asr=[AsrSegment(start=62.0, end=66.0, text="第二集真正的锚点台词")],
        ),
    }
    storyline = Storyline(
        beats=[
            StoryBeat(episode=1, quote="第一集真正的锚点台词"),
            StoryBeat(episode=2, quote="第二集真正的锚点台词"),
        ],
        climax=StoryBeat(episode=2, quote="第二集真正的锚点台词"),
        ending=StoryBeat(episode=2, quote="第二集真正的锚点台词"),
    )
    return scenes, material, storyline


def test_long_story_arc_first_anchors_scene_selection() -> None:
    scenes, material, storyline = _anchor_fixture()
    plan = build_long_story(scenes, _STRATEGY, material, storyline=storyline)
    ep1_original = [
        seg for seg in plan.timeline if seg.episode_id == "ep1" and seg.audio == "original"
    ]
    assert any(seg.start >= 60.0 and seg.end <= 68.0 for seg in ep1_original), (
        "故事弧拍点所在场景必须被选进来，即使它不是冲突前三名"
    )
    assert plan.storyline == storyline, "外部故事弧覆盖整窗时应原样作为方案戏弧"


def test_pipeline_passes_storyline_to_long_story() -> None:
    scenes, material, storyline = _anchor_fixture()
    plan = build_plan("long_story", scenes, [], material, {}, storyline=storyline)
    assert plan.storyline == storyline
    assert any(
        seg.episode_id == "ep1" and seg.audio == "original" and seg.start >= 60.0
        for seg in plan.timeline
    )


def test_long_story_closing_hook_falls_back_to_low_score_scene() -> None:
    """集尾有钩子标点的场景即使分数低于一半也收进来，不能为保高分丢掉集尾钩。"""
    scenes = stamp(
        [
            (
                1,
                "ep1",
                [
                    ConflictScore(scene_index=0, start=0.0, end=8.0, score=90),
                    ConflictScore(scene_index=1, start=10.0, end=18.0, score=85),
                    ConflictScore(scene_index=2, start=20.0, end=28.0, score=80),
                    ConflictScore(scene_index=3, start=40.0, end=48.0, score=20),
                ],
            ),
            (2, "ep2", [ConflictScore(scene_index=0, start=0.0, end=8.0, score=70)]),
        ]
    )
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=45.0, end=47.0, text="你敢不敢再说一遍？")],
        ),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    plan = build_long_story(scenes, _STRATEGY, material)
    ep1_original = [
        seg for seg in plan.timeline if seg.episode_id == "ep1" and seg.audio == "original"
    ]
    assert any(seg.start >= 40.0 and seg.end <= 48.0 for seg in ep1_original), (
        "低分但有集尾钩子的场景必须被兜底收进，否则集尾停在平铺直叙"
    )
