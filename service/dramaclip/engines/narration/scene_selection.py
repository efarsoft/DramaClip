"""TTS 实测时长驱动选景：在槽位绑定的候选窗里找可行时间轴。

编排期只存候选，不按估算秒数砍故事；TTS 实测后这里才决定每段旁白压哪段画面。
旧方案没有完整槽位候选池时由调用方退回原布局兜底。
"""

from __future__ import annotations

from functools import cache
from typing import Any

from dramaclip.engines.narration.casting import free_windows as casting_free_windows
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
    # 2026-12-08 业主裁决「按实际音频时长挑选画面」：候选窗内任意位置都可用。
    # 旧实现把起点锁在「本槽原绑定画面」前后一个 duration 内，等于候选池再大也
    # 只能贴着锚点取——文案一长就必然放不下、只能收短重写，绕回了字数限制。
    # 漂移仍由排序管住：score 的第三键是 |start - segment.start|，贴得近的先选，
    # 远处候选只在近处装不下时才会被用到。
    lower = window_lower
    latest = window_upper - duration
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
            (scene_cuts or {}).get(candidate.episode_id, []),
        )
        start = _fit_start_to_dialogue(
            start,
            duration,
            window_lower,
            window_upper,
            (dialogue_spans or {}).get(candidate.episode_id, []),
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
    positions = _episode_positions(segments)
    allow_cross = {"on": False}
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
            same_episode = candidate.episode_id == segment.episode_id
            # 短剧二创本来就从多集素材里挑画面（给 10 集就是为了跨集取材），所以
            # 跨集不是异常、是常规一档：首轮仍只在本集找（排序更准也更贴剧情），
            # 本集确实放不下才开闸去别集，且按集序距离加权重罚，能借邻集就不借远集。
            if not same_episode and not allow_cross["on"]:
                continue
            limit = source_durations.get(candidate.episode_id, 0.0)
            if limit <= 0:
                continue
            for start in _full_start_options(
                segment,
                candidate,
                duration,
                cursor_map.get(candidate.episode_id, 0.0),
                limit,
                scene_cuts,
                dialogue_spans,
            ):
                updated = dict(cursor_map)
                updated[candidate.episode_id] = start + duration
                suffix = solve(index + 1, tuple(sorted(updated.items())))
                movement = _full_movement(
                    segment, candidate, start, limit, same_episode, positions, source_durations
                )
                score = (
                    suffix[0] + 1,
                    suffix[1] + candidate.priority,
                    suffix[2] + movement,
                    ((index, start, candidate_index),) + suffix[3],
                    suffix[4],
                )
                if (score[0], -score[1], -score[2]) > (best[0], -best[1], -best[2]):
                    best = score
        return best

    _placed, _priority, _movement, choices, unplaced_indices = solve(0, ())
    # 本集一段都放不下时才开跨集：常态下解空间不变，不会为了「多一个选项」
    # 把整集候选乘进搜索里。
    if unplaced_indices and _borrow_for_unplaced(
        unplaced_indices, segments, grouped, positions, source_durations
    ):
        allow_cross["on"] = True
        solve.cache_clear()
        _placed, _priority, _movement, choices, unplaced_indices = solve(0, ())
    return _assemble_full_timeline(
        segments, voiced, grouped, choices, unplaced_indices, log
    )


def _full_movement(
    segment: TimelineSegment,
    candidate: SceneCandidate,
    start: float,
    limit: float,
    same_episode: bool,
    positions: list[str],
    source_durations: dict[str, float],
) -> float:
    """画面与旁白的「剧情进度差」，折算成秒。

    画面该配哪一段，看的是「这段旁白讲到故事的哪儿」，不是「画面属于哪一集」
    （2026-12-08 业主：跨集出文案、旁白、剧情、故事才是合理的）。各集时长不同，
    直接比秒数没意义，所以统一换成集内进度比例再比：第 3 集 40% 处的画面对
    「第 2 集 40% 处的旁白」就是近的。集号本身不参与打分。
    """
    own_limit = source_durations.get(segment.episode_id, 0.0) or 1.0
    movement = abs(start / limit - float(segment.start) / own_limit) * _PROGRESS_SCALE_S
    if not same_episode:
        # 进度对齐是主判据，集序只做微调：同样贴进度的画面里，邻集的剧情连续性
        # 更好，仅此而已——不是给跨集加罚。
        movement += _EPISODE_TIEBREAK_S * _episode_distance(
            candidate.episode_id, segment.episode_id, positions
        )
    return movement


def _borrow_for_unplaced(
    unplaced_indices: list[int] | tuple[int, ...],
    segments: list[TimelineSegment],
    grouped: dict[str, list[SceneCandidate]],
    positions: list[str],
    source_durations: dict[str, float],
) -> bool:
    """给放不下的槽位补「整集借画面」候选，返回是否真借到了。"""
    borrowed = 0
    for index in unplaced_indices:
        segment = segments[index]
        slot = str(segment.narration_id or "")
        extras = _borrow_whole_episodes(
            slot, index, segment.episode_id, positions, source_durations
        )
        if extras:
            grouped.setdefault(slot, []).extend(extras)
            borrowed += len(extras)
    return borrowed > 0


def _assemble_full_timeline(
    segments: list[TimelineSegment],
    voiced: Voiced,
    grouped: dict[str, list[SceneCandidate]],
    choices: tuple[Choice, ...],
    unplaced_indices: tuple[int, ...],
    log: LogFn | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把搜索结论铺成时间轴：选中的写实坐标，放不下的如实上报。"""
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
            # 集号必须跟着候选走：跨集取景时画面来自 candidate.episode_id，坐标也是
            # 按那一集的秒数算的。沿用编排期集号会让下游按错的集裁剪（画面错人、
            # 越界误判），也会在时间轴上看起来像两段旁白抢同一段画面。
            payload.update(
                episode_id=candidate.episode_id,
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
    """候选能不能用：本集候选要守住「贴着锚点、不压原声」，跨集候选只守「不压原声」。

    2026-12-08 业主裁决「再也不弃段」：本集连续画面不够时允许借别集空镜。借来的
    画面在**自己那一集**里找位置，拿它跟锚点集的秒数比没有意义，所以位置检查只在
    同集时生效；「不与任何原声窗重叠」这一条对两者都成立，仍然照查。
    """
    if not 0 <= candidate.order <= len(originals):
        return False
    if candidate.order < len(originals):
        anchor = originals[candidate.order]
        if candidate.episode_id == anchor.episode_id:
            if candidate.end > anchor.start + _SOURCE_FIT_TOL_S:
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
            candidate.episode_id == last.episode_id
            and candidate.start < last.end - _SOURCE_FIT_TOL_S
        ):
            return False
    return all(
        candidate.episode_id != original.episode_id
        or candidate.end <= original.start + _SOURCE_FIT_TOL_S
        or candidate.start >= original.end - _SOURCE_FIT_TOL_S
        for original in originals
    )


def _episode_positions(originals: list[TimelineSegment]) -> list[str]:
    order: list[str] = []
    for segment in originals:
        if segment.episode_id not in order:
            order.append(segment.episode_id)
    return order


_PROGRESS_SCALE_S = 60.0  # 进度差折算成秒的量纲：差 100% 相当于 60 秒的偏离
_EPISODE_TIEBREAK_S = 6.0  # 同进度下邻集优先的微调量（远小于一个典型偏好差）


def _episode_distance(episode_id: str, anchor_id: str, positions: list[str]) -> int:
    if episode_id not in positions or anchor_id not in positions:
        return len(positions)
    return abs(positions.index(episode_id) - positions.index(anchor_id))


def _borrow_whole_episodes(
    slot: str,
    order: int,
    anchor_episode: str,
    positions: list[str],
    source_durations: dict[str, float],
) -> list[SceneCandidate]:
    """本集放不下时，把别集整集当候选交出去（短剧二创本来就从多集素材挑画面）。

    只给**首轮确实放不下**的槽生成，所以常态下一个候选都不多；集数有限
    （几十集），不会把选景搜索撑成指数。排序用集序距离，邻集优先。
    """
    found: list[SceneCandidate] = []
    for episode_id, limit in source_durations.items():
        if episode_id == anchor_episode or limit <= 0:
            continue
        found.append(
            SceneCandidate(
                episode_id=episode_id,
                start=0.0,
                end=round(limit, 3),
                slot_id=slot,
                order=order,
                priority=20,  # 与「本集四档」区分；用哪一集由剧情进度决定，不按集号排序
            )
        )
    return found


def _borrow_candidates(
    slot: str,
    order: int,
    anchor_episode: str,
    originals: list[TimelineSegment],
    source_durations: dict[str, float],
    duration: float,
) -> list[SceneCandidate]:
    """给确实放不下的槽，从**别的集**借一段空镜（业主裁决「再也不弃段」）。

    交叉解说的原声正常音量播放，旁白压不上去（两路人声打架），能用的连续画面
    只有「原声窗之间的余量」。本集被原声切得只剩零碎几段、而一段旁白要 25 秒
    时，唯一不丢旁白的办法就是借别集画面——代价是旁白讲第 2 集、画面上是第 3
    集的人。业主已知并接受，但只作为最后一档：每集只给最长的两段可用空镜，
    且长度必须够放下这段旁白，避免候选膨胀把选景搜索拖成指数。
    """
    occupied: dict[str, list[tuple[float, float]]] = {}
    for segment in originals:
        occupied.setdefault(segment.episode_id, []).append(
            (float(segment.start), float(segment.end))
        )
    positions = _episode_positions(originals)
    anchor_position = positions.index(anchor_episode) if anchor_episode in positions else 0
    found: list[SceneCandidate] = []
    for episode_id, limit in source_durations.items():
        if episode_id == anchor_episode or limit <= 0:
            continue
        windows = [
            (start, end)
            for start, end in casting_free_windows(occupied.get(episode_id, []), limit)
            if end - start + _SOURCE_FIT_TOL_S >= duration
        ]
        if not windows:
            continue
        windows.sort(key=lambda item: item[1] - item[0], reverse=True)
        position = positions.index(episode_id) if episode_id in positions else len(positions)
        for start, end in windows[:2]:
            found.append(
                SceneCandidate(
                    episode_id=episode_id,
                    start=round(start, 3),
                    end=round(end, 3),
                    slot_id=slot,
                    order=order,
                    priority=20 + abs(position - anchor_position),
                )
            )
    return found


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
    # 首轮放不下的槽才去别集借空镜：常态下候选池不变，搜索规模不受影响。
    if unplaced_indices and _borrow_for_unplaced_cross(
        unplaced_indices, bridges, plan, originals, voiced, grouped, source_durations, log
    ):
        solve.cache_clear()
        _placed, _priority, _movement, choices, unplaced_indices = solve(0, -1, ())
    return _assemble_cross_timeline(
        bridges, originals, voiced, grouped, choices, unplaced_indices, log
    )


def _borrow_for_unplaced_cross(
    unplaced_indices: tuple[int, ...],
    bridges: list[tuple[int, TimelineSegment]],
    plan: PlanData,
    originals: list[TimelineSegment],
    voiced: Voiced,
    grouped: dict[str, list[SceneCandidate]],
    source_durations: dict[str, float],
    log: LogFn | None,
) -> bool:
    """交叉解说的跨集借景：给放不下的桥位补候选，返回是否真借到了。"""
    original_ordinal: dict[int, int] = {}
    running = 0
    for index, segment in enumerate(plan.timeline):
        if segment.audio != "narration":
            original_ordinal[index] = running
            running += 1
    borrowed = 0
    for bridge_index in unplaced_indices:
        timeline_index, segment = bridges[bridge_index]
        slot = str(segment.narration_id or "")
        duration = voiced[slot][2]
        anchor_order = next(
            (
                original_ordinal[position]
                for position in range(timeline_index + 1, len(plan.timeline))
                if position in original_ordinal
            ),
            len(originals),
        )
        if anchor_order < len(originals):
            anchor_episode = originals[anchor_order].episode_id
        elif originals:
            anchor_episode = originals[-1].episode_id
        else:
            continue
        extra = _borrow_candidates(
            slot,
            anchor_order,
            anchor_episode,
            originals,
            source_durations,
            duration,
        )
        if extra:
            grouped.setdefault(slot, []).extend(extra)
            borrowed += len(extra)
            _emit(
                log,
                f"交叉布局：{slot} 本集凑不出 {duration:.2f}s 的连续画面，"
                f"从其他集取景（{len(extra)} 个候选，按集序距离优先）",
            )
    return borrowed > 0


def _assemble_cross_timeline(
    bridges: list[tuple[int, TimelineSegment]],
    originals: list[TimelineSegment],
    voiced: Voiced,
    grouped: dict[str, list[SceneCandidate]],
    choices: tuple[Choice, ...],
    unplaced_indices: tuple[int, ...],
    log: LogFn | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把桥位的搜索结论插回原片顺序：同序位按起点排，原片一段不动。"""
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
        # 超短与其他布局同契约：返回 (timeline, unplaced)；放不下的核心槽带
        # required，由 pipeline 收短重配循环与终态错误处理，不再就地裸抛。
        return _layout_ultra_short(plan, voiced, source_durations, log)
    if has_slot_pool(plan):
        if plan.mode == "full_narration":
            return select_full(
                plan, voiced, source_durations, log, scene_cuts, dialogue_spans
            )
        return select_cross(plan, voiced, source_durations, log, scene_cuts, dialogue_spans)
    if plan.mode == "cross_narration":
        return _layout_cross(plan, voiced, source_durations, log, scene_cuts, dialogue_spans)
    return _patch_timeline(plan, voiced, source_durations, scene_cuts, dialogue_spans)
