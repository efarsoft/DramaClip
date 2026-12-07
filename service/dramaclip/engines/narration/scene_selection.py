"""TTS 实测时长驱动选景：在槽位绑定的候选窗里找可行时间轴。

编排期只存候选，不按估算秒数砍故事；TTS 实测后这里才决定每段旁白压哪段画面。
旧方案没有完整槽位候选池时由调用方退回原布局兜底。
"""

from __future__ import annotations

from functools import cache
from typing import Any

from dramaclip.engines.narration.layout import (
    _SOURCE_FIT_TOL_S,
    _fit_start_to_dialogue,
    _layout_cross,
    _layout_ultra_short,
    _patch_timeline,
    _snap_start,
)
from dramaclip.engines.narration.models import PlanData, SceneCandidate, TimelineSegment
from dramaclip.engines.narration.synthesis import LogFn, _emit

Voiced = dict[str, tuple[str, str, float]]
Choice = tuple[int, float, int]  # segment/bridge index, start, candidate index


def _candidates_by_slot(plan: PlanData) -> dict[str, list[SceneCandidate]]:
    grouped: dict[str, list[SceneCandidate]] = {}
    for candidate in plan.scene_pool:
        if candidate.slot_id:
            grouped.setdefault(candidate.slot_id, []).append(candidate)
    for candidates in grouped.values():
        candidates.sort(key=lambda item: (item.priority, item.order, item.start, item.end))
    return grouped


def has_slot_pool(plan: PlanData) -> bool:
    """存在槽位候选窗就启用新选景；缺失候选的槽位如实进入 unplaced。"""
    if plan.mode not in {"full_narration", "cross_narration"}:
        return False
    return bool(_candidates_by_slot(plan))


def _full_start_options(
    segment: TimelineSegment,
    candidate: SceneCandidate,
    duration: float,
    cursor: float,
    source_limit: float,
    scene_cuts: dict[str, list[float]] | None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None,
) -> list[float]:
    window_lower = max(0.0, candidate.start, cursor)
    window_upper = min(candidate.end, source_limit)
    if window_upper - window_lower + _SOURCE_FIT_TOL_S < duration:
        return []
    # 宽候选窗只能围绕槽位原绑定画面向前后扩展，不能漂到无关剧情。
    lower = max(window_lower, float(segment.start) - duration)
    latest = min(window_upper - duration, float(segment.end))
    if latest < lower - 1e-6:
        return []
    preferred = min(max(float(segment.start), lower), latest)
    starts: list[float] = []
    for raw in (preferred, lower, latest):
        start = _snap_start(
            raw,
            duration,
            window_lower,
            window_upper,
            (scene_cuts or {}).get(segment.episode_id, []),
        )
        start = _fit_start_to_dialogue(
            start,
            duration,
            window_lower,
            window_upper,
            (dialogue_spans or {}).get(segment.episode_id, []),
        )
        if (
            start < lower - 1e-6
            or start > latest + 1e-6
            or start + duration > window_upper + _SOURCE_FIT_TOL_S
        ):
            continue
        rounded = round(start, 3)
        if rounded not in starts:
            starts.append(rounded)
    return starts


def _cross_start_options(
    candidate: SceneCandidate,
    duration: float,
    last_end: float,
    source_limit: float,
    scene_cuts: dict[str, list[float]] | None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None,
) -> list[tuple[float, float]]:
    lower = max(0.0, candidate.start, last_end)
    upper = min(candidate.end, source_limit)
    if upper - lower + _SOURCE_FIT_TOL_S < duration:
        return []
    preferred = upper - duration if candidate.align == "right" else lower
    options: list[tuple[float, float]] = []
    for raw in (preferred, lower, upper - duration):
        start = _snap_start(
            raw,
            duration,
            lower,
            upper,
            (scene_cuts or {}).get(candidate.episode_id, []),
        )
        start = _fit_start_to_dialogue(
            start,
            duration,
            lower,
            upper,
            (dialogue_spans or {}).get(candidate.episode_id, []),
        )
        if start < lower - 1e-6 or start + duration > upper + _SOURCE_FIT_TOL_S:
            continue
        rounded = round(start, 3)
        option = (rounded, abs(rounded - preferred))
        if option not in options:
            options.append(option)
    return options


def select_full(
    plan: PlanData,
    voiced: Voiced,
    source_durations: dict[str, float],
    log: LogFn | None = None,
    scene_cuts: dict[str, list[float]] | None = None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """全片解说：按实测时长在每个槽位的候选窗里选可行组合。"""

    grouped = _candidates_by_slot(plan)
    segments = plan.timeline
    for segment in segments:
        if segment.narration_id and source_durations.get(segment.episode_id, 0.0) <= 0:
            raise RuntimeError(
                f"无法为槽位 {segment.narration_id} 选景：集 {segment.episode_id} 没有源时长"
            )

    @cache
    def solve(index: int, cursors: tuple[tuple[str, float], ...]) -> tuple[
        int, int, float, tuple[Choice, ...], tuple[int, ...]
    ]:
        if index >= len(segments):
            return 0, 0, 0.0, (), ()
        cursor_map = dict(cursors)
        segment = segments[index]
        slot = str(segment.narration_id or "")
        if not slot or slot not in voiced:
            return solve(index + 1, cursors)
        _audio_path, _text, duration = voiced[slot]
        candidates = grouped.get(slot, [])
        best = solve(index + 1, cursors)
        best = (best[0], best[1], best[2], best[3], (index,) + best[4])
        for candidate_index, candidate in enumerate(candidates):
            if candidate.episode_id != segment.episode_id:
                continue
            for start in _full_start_options(
                segment,
                candidate,
                duration,
                cursor_map.get(segment.episode_id, 0.0),
                source_durations[segment.episode_id],
                scene_cuts,
                dialogue_spans,
            ):
                updated = dict(cursor_map)
                updated[segment.episode_id] = start + duration
                suffix = solve(index + 1, tuple(sorted(updated.items())))
                score = (
                    suffix[0] + 1,
                    suffix[1] + candidate.priority,
                    suffix[2] + abs(start - float(segment.start)),
                    ((index, start, candidate_index),) + suffix[3],
                    suffix[4],
                )
                if (score[0], -score[1], -score[2]) > (best[0], -best[1], -best[2]):
                    best = score
        return best

    _placed, _priority, _movement, choices, unplaced_indices = solve(0, ())
    chosen = {index: (start, candidate_index) for index, start, candidate_index in choices}
    dropped = set(unplaced_indices)
    timeline: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    for index, segment in enumerate(segments):
        slot = str(segment.narration_id or "")
        if index in dropped:
            _audio_path, text, duration = voiced[slot]
            unplaced.append(
                {
                    "slot": slot,
                    "text": text,
                    "duration": duration,
                    "episode_id": segment.episode_id,
                    "gap_s": max(
                        (item.end - item.start for item in grouped.get(slot, [])),
                        default=0.0,
                    ),
                }
            )
            continue
        payload = segment.model_dump()
        if index in chosen:
            start, candidate_index = chosen[index]
            candidate = grouped[slot][candidate_index]
            duration = voiced[slot][2]
            payload.update(
                start=start,
                end=round(start + duration, 3),
                subtitle_text=voiced[slot][1],
            )
            _emit(
                log,
                f"全片布局按实测时长选中 {slot}：{candidate.episode_id} "
                f"{start:.2f}-{start + duration:.2f}s（候选优先级 {candidate.priority}）",
            )
        timeline.append(payload)
    return timeline, unplaced


def _cross_candidate_clear(
    candidate: SceneCandidate, originals: list[TimelineSegment]
) -> bool:
    if not 0 <= candidate.order <= len(originals):
        return False
    if candidate.order < len(originals):
        anchor = originals[candidate.order]
        if (
            candidate.episode_id != anchor.episode_id
            or candidate.end > anchor.start + _SOURCE_FIT_TOL_S
        ):
            return False
        if candidate.order > 0:
            previous = originals[candidate.order - 1]
            if (
                previous.episode_id == candidate.episode_id
                and candidate.start < previous.end - _SOURCE_FIT_TOL_S
            ):
                return False
    elif originals:
        last = originals[-1]
        if (
            candidate.episode_id != last.episode_id
            or candidate.start < last.end - _SOURCE_FIT_TOL_S
        ):
            return False
    return all(
        candidate.episode_id != original.episode_id
        or candidate.end <= original.start + _SOURCE_FIT_TOL_S
        or candidate.start >= original.end - _SOURCE_FIT_TOL_S
        for original in originals
    )


def select_cross(
    plan: PlanData,
    voiced: Voiced,
    source_durations: dict[str, float],
    log: LogFn | None = None,
    scene_cuts: dict[str, list[float]] | None = None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """交叉解说：按实测时长选桥段空隙，保持叙事顺序且同集不重叠。"""

    grouped = _candidates_by_slot(plan)
    originals = [segment for segment in plan.timeline if segment.audio != "narration"]
    bridges = [
        (index, segment)
        for index, segment in enumerate(plan.timeline)
        if segment.audio == "narration" and segment.narration_id
    ]
    for original in originals:
        if source_durations.get(original.episode_id, 0.0) <= 0:
            raise RuntimeError(f"无法为交叉解说选景：集 {original.episode_id} 没有源时长")

    @cache
    def solve(
        bridge_index: int,
        last_order: int,
        ends: tuple[tuple[str, float], ...],
    ) -> tuple[int, int, float, tuple[Choice, ...], tuple[int, ...]]:
        if bridge_index >= len(bridges):
            return 0, 0, 0.0, (), ()
        end_map = dict(ends)
        timeline_index, segment = bridges[bridge_index]
        slot = str(segment.narration_id or "")
        _audio_path, _text, duration = voiced[slot]
        best = solve(bridge_index + 1, last_order, ends)
        best = (best[0], best[1], best[2], best[3], (bridge_index,) + best[4])
        for candidate_index, candidate in enumerate(grouped.get(slot, [])):
            if candidate.order < last_order or not _cross_candidate_clear(candidate, originals):
                continue
            if source_durations.get(candidate.episode_id, 0.0) <= 0:
                raise RuntimeError(
                    f"无法为槽位 {slot} 选景：集 {candidate.episode_id} 没有源时长"
                )
            for start, movement in _cross_start_options(
                candidate,
                duration,
                end_map.get(candidate.episode_id, 0.0),
                source_durations[candidate.episode_id],
                scene_cuts,
                dialogue_spans,
            ):
                updated = dict(end_map)
                updated[candidate.episode_id] = start + duration
                suffix = solve(
                    bridge_index + 1,
                    candidate.order,
                    tuple(sorted(updated.items())),
                )
                score = (
                    suffix[0] + 1,
                    suffix[1] + candidate.priority,
                    suffix[2] + movement,
                    ((bridge_index, start, candidate_index),) + suffix[3],
                    suffix[4],
                )
                if (score[0], -score[1], -score[2]) > (best[0], -best[1], -best[2]):
                    best = score
        return best

    _placed, _priority, _movement, choices, unplaced_indices = solve(0, -1, ())
    chosen = {
        bridges[bridge_index][0]: (start, candidate_index)
        for bridge_index, start, candidate_index in choices
    }
    dropped = set(unplaced_indices)
    entries_by_order: dict[int, list[dict[str, Any]]] = {}
    unplaced: list[dict[str, Any]] = []
    for bridge_index, (timeline_index, segment) in enumerate(bridges):
        slot = str(segment.narration_id or "")
        if bridge_index in dropped:
            _audio_path, text, duration = voiced[slot]
            unplaced.append(
                {
                    "slot": slot,
                    "text": text,
                    "duration": duration,
                    "episode_id": segment.episode_id,
                    "gap_s": max(
                        (item.end - item.start for item in grouped.get(slot, [])),
                        default=0.0,
                    ),
                }
            )
            continue
        start, candidate_index = chosen[timeline_index]
        candidate = grouped[slot][candidate_index]
        duration = voiced[slot][2]
        entry = {
            "episode_id": candidate.episode_id,
            "start": start,
            "end": round(start + duration, 3),
            "audio": "narration",
            "narration_id": slot,
            "subtitle_text": voiced[slot][1],
        }
        entries_by_order.setdefault(candidate.order, []).append(entry)
        _emit(
            log,
            f"交叉布局按实测时长选中 {slot}：{candidate.episode_id} "
            f"{start:.2f}-{start + duration:.2f}s（候选优先级 {candidate.priority}）",
        )
    timeline: list[dict[str, Any]] = []
    for index, original in enumerate(originals):
        timeline.extend(sorted(entries_by_order.pop(index, []), key=lambda item: item["start"]))
        timeline.append(original.model_dump())
    timeline.extend(
        sorted(entries_by_order.pop(len(originals), []), key=lambda item: item["start"])
    )
    return timeline, unplaced


def layout_after_tts(
    plan: PlanData,
    voiced: Voiced,
    source_durations: dict[str, float],
    log: LogFn | None = None,
    scene_cuts: dict[str, list[float]] | None = None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """TTS 后统一布局入口：新选景优先，旧方案保留原兜底。"""
    if plan.mode == "ultra_short_hook" and plan.scene_pool:
        return _layout_ultra_short(plan, voiced, source_durations, log), []
    if has_slot_pool(plan):
        if plan.mode == "full_narration":
            return select_full(
                plan, voiced, source_durations, log, scene_cuts, dialogue_spans
            )
        return select_cross(plan, voiced, source_durations, log, scene_cuts, dialogue_spans)
    if plan.mode == "cross_narration":
        return _layout_cross(plan, voiced, source_durations, log, scene_cuts, dialogue_spans)
    return _patch_timeline(plan, voiced, source_durations, scene_cuts, dialogue_spans)
