"""候选段表（S4）：编号 → 真实段，门槛/合并/单段上限三条规则。"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.candidates import (
    DEFAULT_MIN_SCORE,
    as_table,
    build_candidates,
    candidates_from_inputs,
    min_score_from_settings,
)
from dramaclip.engines.narration.casting import EpisodeMaterial, EpisodeScene


def _scene(
    number: int, start: float, end: float, score: float, *, index: int = 0, episode_id: str = ""
) -> EpisodeScene:
    return EpisodeScene(
        episode_id=episode_id or f"ep{number}",
        number=number,
        scene_index=index,
        start=start,
        end=end,
        score=score,
    )


def _material(number: int, lines: list[tuple[float, float, str]]) -> EpisodeMaterial:
    return EpisodeMaterial(
        number=number,
        asr=[AsrSegment(start=a, end=b, text=t) for a, b, t in lines],
    )


def test_below_threshold_scenes_are_not_candidates() -> None:
    """门槛是硬门：59 分不进表，60 分进。表里只许有真实可铺的段。"""
    scenes = [
        _scene(1, 0.0, 5.0, 59.0, index=0),
        _scene(1, 20.0, 26.0, 60.0, index=1),
    ]
    candidates = build_candidates(scenes)

    assert [c.score for c in candidates] == [60.0]
    assert (candidates[0].start, candidates[0].end) == (20.0, 26.0)


def test_adjacent_scenes_merge_but_a_long_span_breaks() -> None:
    """同集间隙 ≤1.5s 合并成一段；合并后超 20s 就断开，不长尾。"""
    scenes = [
        _scene(1, 0.0, 6.0, 80.0, index=0),
        _scene(1, 7.0, 13.0, 70.0, index=1),  # 间隙 1.0 → 合并
        _scene(1, 14.0, 20.0, 75.0, index=2),  # 合并后 20.0s，仍可合
        _scene(1, 21.5, 27.0, 65.0, index=3),  # 合并后 27.0s > 20 → 断开
    ]
    candidates = build_candidates(scenes)

    assert [c.scene_count for c in candidates] == [3, 1]
    assert [(c.start, c.end) for c in candidates] == [(0.0, 20.0), (21.5, 27.0)]
    assert all(c.duration_s <= 20.0 for c in candidates)


def test_cross_episode_scenes_never_merge() -> None:
    """不同集的首尾相接不是连续剧情：绝不合并，否则一段画面跨两个源文件。"""
    scenes = [
        _scene(1, 90.0, 96.0, 80.0, episode_id="ep-a"),
        _scene(2, 0.0, 6.0, 80.0, episode_id="ep-b"),
    ]
    candidates = build_candidates(scenes)

    assert [(c.episode_number, c.episode_id) for c in candidates] == [(1, "ep-a"), (2, "ep-b")]


def test_numbering_is_monotonic_by_episode_then_time() -> None:
    """编号是模型引用的唯一凭据：按（集号, 起点）升序、从 1 连续不跳号。"""
    scenes = [
        _scene(2, 30.0, 36.0, 90.0, episode_id="ep-b"),
        _scene(1, 40.0, 46.0, 85.0, episode_id="ep-a"),
        _scene(1, 10.0, 16.0, 70.0, episode_id="ep-a"),
    ]
    candidates = build_candidates(scenes)

    assert [c.number for c in candidates] == [1, 2, 3]
    assert [(c.episode_number, c.start) for c in candidates] == [(1, 10.0), (1, 40.0), (2, 30.0)]


def test_quote_comes_from_lines_inside_the_window() -> None:
    """摘要只取窗口内的台词：窗口外的句子不能引，否则模型会写进没画面的剧情。"""
    scenes = [_scene(1, 10.0, 18.0, 82.0)]
    material = {"ep1": _material(1, [(2.0, 6.0, "窗口前的台词"), (11.0, 15.0, "窗口里的一句")])}
    candidates = build_candidates(scenes, material)

    assert candidates[0].quote == "窗口里的一句"


def test_require_dialogue_spares_scenes_when_material_is_missing() -> None:
    """要求「有声可放」时缺原料不误杀：整份原料没有（None）与缺该集一样保留，不当哑段剔掉。"""
    scenes = [_scene(1, 10.0, 18.0, 82.0)]
    silent = {"ep1": _material(1, [(30.0, 34.0, "窗口外的台词")])}

    assert len(build_candidates(scenes, None, require_dialogue=True)) == 1
    assert len(build_candidates(scenes, {}, require_dialogue=True)) == 1
    assert build_candidates(scenes, silent, require_dialogue=True) == []


def test_table_rows_carry_everything_the_prompt_needs() -> None:
    scenes = [_scene(1, 10.0, 18.0, 82.0)]
    row = as_table(build_candidates(scenes, {"ep1": _material(1, [(11.0, 15.0, "一句")])}))[0]

    assert row == {
        "no": 1,
        "episode": 1,
        "start": 10.0,
        "end": 18.0,
        "seconds": 8.0,
        "score": 82.0,
        "quote": "一句",
    }


def test_threshold_is_configurable_but_clamped() -> None:
    """阈值可调（50~70）：写 600 是打错字，夹到 70 后行为仍可解释；空值回默认 60。"""
    assert DEFAULT_MIN_SCORE == 60.0
    assert min_score_from_settings({}) == 60.0
    assert min_score_from_settings({"narration.candidates.min_score": "52"}) == 52.0
    assert min_score_from_settings({"narration.candidates.min_score": "600"}) == 70.0
    assert min_score_from_settings({"narration.candidates.min_score": "10"}) == 50.0
    assert min_score_from_settings({"narration.candidates.min_score": "abc"}) == 60.0

def test_candidates_from_inputs_uses_conflict_windows_and_lines() -> None:
    """编剧入参里本来就带着冲突窗与台词：不用再让上游多造一层对象。"""
    inputs = [
        {
            "number": 1,
            "episode_id": "ep1",
            "duration": 60.0,
            "segments": [
                {"start": 20.0, "end": 23.0, "text": "你到底瞒了我什么"},
                {"start": 23.0, "end": 26.0, "text": "药是我换的"},
            ],
            "conflict_scores": [
                {"scene_index": 0, "start": 20.0, "end": 26.0, "score": 88.0},
                {"scene_index": 1, "start": 40.0, "end": 44.0, "score": 55.0},
            ],
        }
    ]
    candidates = candidates_from_inputs(inputs)

    assert len(candidates) == 1
    assert candidates[0].number == 1
    assert (candidates[0].start, candidates[0].end) == (20.0, 26.0)
    assert "药是我换的" in candidates[0].quote


def test_candidates_from_inputs_empty_without_conflict_scores() -> None:
    """素材没算过冲突分就等于没有候选表：回旧链路，不编造。"""
    inputs = [{"number": 1, "duration": 60.0, "segments": [], "conflict_scores": []}]
    assert candidates_from_inputs(inputs) == []
