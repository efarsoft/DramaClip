"""BGM cue 表（0.2.8 E1）：纯函数，钉三条硬约束与两个回退。

硬约束来自方案 §7.3：连续同情绪合并、单 cue ≥8s、整片 ≤3 种情绪、首尾相接且
总长等于时间轴长。回退只有两条：该情绪无曲 → default；default 也无 → 留空静音
（**不拿别的情绪顶**，那是「悲伤段配热血曲」）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.bgm.library import BgmTrack
from dramaclip.engines.narration.models import PlanData, TimelineSegment


def _segment(index: int, emotion: str, start: float, end: float) -> TimelineSegment:
    return TimelineSegment(
        episode_id="ep1", start=start, end=end, audio="narration",
        subtitle_text="台词", emotion_label=emotion,  # type: ignore[arg-type]
    )


def _plan(labels: list[tuple[str, float]]) -> PlanData:
    """按 (情绪, 时长) 列表造一段连续时间轴。"""
    timeline: list[TimelineSegment] = []
    cursor = 0.0
    for index, (emotion, duration) in enumerate(labels):
        timeline.append(_segment(index, emotion, cursor, cursor + duration))
        cursor += duration
    return PlanData(mode="full_narration", timeline=timeline)


def _track(path: Path, emotion: str, *, bpm: float | None = 100.0) -> BgmTrack:
    return BgmTrack(
        file=path, emotion=emotion, duration_s=120.0, bpm=bpm,
        license="CC0", attribution="", source_url="",
    )


# 验收 §8 第 2 条的夹具：anger×3 → sadness×4 → triumph×3，每段 10s
_FIXTURE = [("anger", 10.0)] * 3 + [("sadness", 10.0)] * 4 + [("triumph", 10.0)] * 3


def test_fixture_gives_three_contiguous_full_length_cues() -> None:
    cues = cue_mod.build_cues(_plan(_FIXTURE))
    assert [cue.emotion for cue in cues] == ["anger", "sadness", "triumph"]
    for previous, current in zip(cues, cues[1:], strict=False):
        assert previous.end == current.start, "cue 之间不许有空隙或重叠"
    assert cues[0].start == 0.0
    assert cues[-1].end == 100.0
    total = sum(cue.end - cue.start for cue in cues)
    assert abs(total - 100.0) <= 0.05, f"总长应等于时间轴长：{total}"
    assert all(cue.end - cue.start >= cue_mod.MIN_CUE_S for cue in cues)


def test_short_cue_merges_into_its_neighbour() -> None:
    """4 秒的 suspense 挤在两段 anger 中间：并进前一段，不产生第二次换曲。"""
    plan = _plan([("anger", 12.0), ("suspense", 4.0), ("anger", 12.0)])
    cues = cue_mod.build_cues(plan)
    assert len(cues) == 1, f"短 cue 应被并掉：{[c.emotion for c in cues]}"
    assert cues[0].emotion == "anger" and cues[0].end == 28.0


def test_short_head_cue_merges_forward() -> None:
    """片头那 3 秒先并入后一段（没有「前一段」可用），情绪随更长的贡献方。"""
    plan = _plan([("suspense", 3.0), ("sadness", 15.0)])
    cues = cue_mod.build_cues(plan)
    assert len(cues) == 1 and cues[0].emotion == "sadness"
    assert cues[0].start == 0.0 and cues[0].end == 18.0


def test_four_emotions_collapse_to_three_by_weight() -> None:
    """占比最小的一档并到 bpm 最接近的保留档：不许多出第四种情绪。"""
    plan = _plan(
        [("anger", 12.0), ("sadness", 12.0), ("triumph", 12.0), ("suspense", 6.0)]
    )
    cues = cue_mod.build_cues(plan)
    assert len({cue.emotion for cue in cues}) <= 3
    assert len(cues) == 3, f"第六段应被并入相邻档而不是自成一段：{[c.emotion for c in cues]}"


def test_single_emotion_plan_stays_one_cue() -> None:
    """单一情绪不必分段：接线层据 len<=1 继续走旧的「一片一床」。"""
    assert len(cue_mod.build_cues(_plan([("anger", 10.0)] * 5))) == 1
    assert cue_mod.build_cues(PlanData(mode="full_narration", timeline=[])) == []


def test_missing_emotion_falls_back_to_default(tmp_path: Path) -> None:
    cues = cue_mod.build_cues(_plan(_FIXTURE))
    default_track = _track(tmp_path / "default_a.mp3", "default")
    chosen = cue_mod.attach_tracks(cues, [_track(tmp_path / "anger_a.mp3", "anger"), default_track])
    assert [cue.track for cue in chosen] == [
        (tmp_path / "anger_a.mp3"), default_track.file, default_track.file
    ]


def test_no_track_at_all_leaves_the_cue_silent(tmp_path: Path) -> None:
    """default 也没有：该 cue 留空，绝不用别的情绪顶。"""
    cues = cue_mod.attach_tracks(cue_mod.build_cues(_plan(_FIXTURE)), [])
    assert all(cue.track is None for cue in cues)


def test_fingerprint_follows_labels_and_tracks(tmp_path: Path) -> None:
    plan = _plan(_FIXTURE)
    left = cue_mod.build_cues(plan)
    track = _track(tmp_path / "anger_a.mp3", "anger")
    spans = [cue.end - cue.start for cue in left]
    base = cue_mod.fingerprint(left, spans)
    assert cue_mod.fingerprint(left, spans) == base, "同输入必须同内容摘要"
    # 改一段情绪标签：内容摘要必须变（缓存要重拼）
    changed = list(plan.timeline)
    changed[3] = changed[3].model_copy(update={"emotion_label": "triumph"})
    other = cue_mod.build_cues(PlanData(mode="full_narration", timeline=changed))
    assert cue_mod.fingerprint(other, [cue.end - cue.start for cue in other]) != base
    # 换曲目文件：内容摘要也要变
    assert cue_mod.fingerprint(cue_mod.attach_tracks(left, [track]), spans) != base


def test_film_spans_use_measured_offsets_not_ratio(tmp_path: Path) -> None:
    """成片坐标按段实测偏移换算：jitter 让源秒与成片秒不是比例关系。"""
    cues = cue_mod.attach_tracks(cue_mod.build_cues(_plan(_FIXTURE)), [])
    offsets = [
        {"seq": index, "film_start": index * 9.6}
        for index in range(len(_FIXTURE))
    ]
    spans = cue_mod.film_spans(cues, offsets, film_duration=96.0)
    assert spans == pytest.approx([28.8, 38.4, 28.8])
    assert sum(spans) == 96.0
