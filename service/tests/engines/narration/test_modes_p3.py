"""engines.narration.modes_p3：长剧情（连续集窗口连播）。"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import EpisodeMaterial, stamp
from dramaclip.engines.narration.models import PlanData, StrategySpec
from dramaclip.engines.narration.modes_p3 import MAX_EPISODES_PER_PLAN, build_long_story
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
