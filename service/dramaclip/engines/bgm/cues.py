"""按段情绪切 BGM cue 表（0.2.8 E1）：纯函数，零 IO 零 DB。

为什么不再「一片一床」：三分钟的片从头到尾同一首曲子，情绪反转时床不跟；但逐段
换曲最容易「碎」——所以这里给三条硬约束，而不是让用户拖配乐：

1. 连续同情绪合并成 cue，**单 cue 最短 8 秒**（再短就是翻歌）；
2. 整片最多 3 种情绪，超出的按总时长占比合并到「bpm 最接近」的保留档
   （配乐换得太快和换得太远一样难听，bpm 是唯一可算的「接近」）；
3. cue 首尾相接、总长等于时间轴长——床要铺满整片，不许有空隙。

选曲在 `attach_tracks`、缓存键在 `fingerprint`：cue 只有情绪，曲子是接线层的事。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from dramaclip.engines.bgm import selector
from dramaclip.engines.bgm.library import BgmTrack
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.engines.subtitle.emotion_matcher import match_emotion

#: 单 cue 最短时长：低于它就是「翻歌」，听感上比不换曲更差。
MIN_CUE_S = 8.0
#: 整片最多几种情绪：三种以上会变成电台串烧。
MAX_EMOTIONS = 3
#: cue 之间交叉淡入淡出（秒）：0.8 足够盖住换曲的调性差，又不至于两首同时响太久。
CUE_XFADE_S = 0.8


@dataclass(frozen=True)
class BedCue:
    """一段情绪床：`start/end` 是**源时间轴**秒（成片坐标在 `film_spans` 里换算）。

    `first/last` 是这一段覆盖的 timeline 段索引（闭区间），成片坐标只能靠段偏移
    换算——jitter 的变速让「源秒 → 成片秒」不是简单比例。
    """

    start: float
    end: float
    emotion: str
    first: int
    last: int
    track: Path | None = None


def _label(segment: TimelineSegment) -> str:
    """段情绪：缺标签时用字幕文本兜底（与 selector.dominant_emotion 同一口径）。"""
    return match_emotion(segment.subtitle_text or "", segment.emotion_label)


def _index(value: object) -> int:
    """span 的下标位（span 是异构列表 [情绪, 首段, 末段]）：收窄成 int，值不动。

    下标都是本模块 `enumerate` 写进去的整数；这里只为让类型收窄成立，真收到
    非整数说明 span 被写坏，直接报出来（不悄悄截断成另一个下标）。
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise TypeError(f"cue 段下标必须是整数，收到 {type(value).__name__}")


def _duration(span: list[object], timeline: Sequence[TimelineSegment]) -> float:
    first, last = _index(span[1]), _index(span[2])
    return max(timeline[last].end - timeline[first].start, 0.0)


def _limit_emotions(
    labels: list[str], timeline: Sequence[TimelineSegment], max_emotions: int
) -> list[str]:
    """情绪超过上限时，按总时长保留前 N，其余并到 bpm 最接近的保留档。"""
    weights: dict[str, float] = {}
    for label, segment in zip(labels, timeline, strict=True):
        weights[label] = weights.get(label, 0.0) + max(segment.end - segment.start, 0.0)
    if len(weights) <= max_emotions:
        return labels
    ranked = sorted(
        weights.items(),
        key=lambda item: (-item[1], selector._SEVERITY_ORDER.index(item[0])),  # noqa: SLF001
    )
    kept = [emotion for emotion, _weight in ranked[:max_emotions]]
    return [
        label
        if label in kept
        else min(
            kept,
            key=lambda k: (
                abs(selector.target_bpm(k) - selector.target_bpm(label)),
                selector._SEVERITY_ORDER.index(k),  # noqa: SLF001
            ),
        )
        for label in labels
    ]


def build_cues(
    plan: PlanData, *, min_s: float = MIN_CUE_S, max_emotions: int = MAX_EMOTIONS
) -> list[BedCue]:
    """时间轴 → cue 表：同情绪合并、短 cue 并入邻段、情绪数收敛到上限。

    空时间轴返回 `[]`（调用方走「不铺床」）；cue 首尾相接、总长等于
    `timeline[-1].end - timeline[0].start`。
    """
    timeline = plan.timeline
    if not timeline:
        return []
    labels = _limit_emotions([_label(segment) for segment in timeline], timeline, max_emotions)

    # 先合并相邻同情绪：[情绪, 首段, 末段]
    spans: list[list[object]] = []
    for index, label in enumerate(labels):
        if spans and spans[-1][0] == label:
            spans[-1][2] = index
        else:
            spans.append([label, index, index])

    # 再收短 cue：优先并进前一段（片头过短则并进后一段）。合并后若与前段同情绪，
    # 顺手再合——否则会留下两个同情绪的相邻 cue，等于白换一次曲。
    merged: list[list[object]] = []
    for span in spans:
        too_short = _duration(span, timeline) < min_s
        if merged and (too_short or _duration(merged[-1], timeline) < min_s):
            before = _duration(merged[-1], timeline)
            if _duration(span, timeline) > before:
                merged[-1][0] = span[0]  # 并入的那截更长，情绪改随它
            merged[-1][2] = span[2]
        else:
            merged.append(span)

    cues: list[BedCue] = []
    for span in merged:
        first, last = _index(span[1]), _index(span[2])
        start = timeline[first].start
        end = timeline[last].end
        if cues and cues[-1].emotion == span[0]:
            cues[-1] = replace(cues[-1], end=end, last=last)
            continue
        cues.append(BedCue(start=start, end=end, emotion=str(span[0]), first=first, last=last))
    return cues


def attach_tracks(cues: Sequence[BedCue], tracks: Sequence[BgmTrack]) -> list[BedCue]:
    """给每个 cue 选曲：该情绪无曲回退 default，default 也没有就**留空（静音）**。

    留空是显式选择：拿别的情绪顶会让「悲伤段配热血曲」，比安静更糟。
    """
    chosen: list[BedCue] = []
    for cue in cues:
        picked = selector.pick_track(tracks, cue.emotion)
        chosen.append(replace(cue, track=picked.file if picked is not None else None))
    return chosen


def film_spans(
    cues: Sequence[BedCue], offsets: Sequence[dict[str, float | int | str]], film_duration: float
) -> list[float]:
    """每个 cue 在**成片**坐标里的时长：按段实测偏移差算，不用比例缩放。

    jitter 的逐段变速让源秒与成片秒差到百分之几，比例缩放会把换曲点挪进别的
    场景；段偏移是拼接后的实测刻度，边界与画面严格对齐。
    """
    starts = [float(offset["film_start"]) for offset in offsets]
    spans: list[float] = []
    for cue in cues:
        lo = starts[cue.first] if cue.first < len(starts) else 0.0
        hi = starts[cue.last + 1] if cue.last + 1 < len(starts) else film_duration
        spans.append(max(hi - lo, 0.05))
    return spans


def _file_key(track: Path | None) -> list[object] | None:
    if track is None:
        return None
    try:
        stat = track.stat()
    except OSError:
        return [track.name]
    return [track.name, stat.st_size, stat.st_mtime_ns]


def fingerprint(cues: Sequence[BedCue], spans: Sequence[float]) -> str:
    """床的内容摘要（缓存键）：cue 表（含曲子身份）+ 各 cue 成片时长。

    含时长是必须的：同一份 cue 表在重剪后长度会变，床必须重拼，不能拿旧长度
    的 wav 顶上（那会在片尾提前静音或截断）。
    """
    payload = [
        [round(cue.start, 3), round(cue.end, 3), cue.emotion, round(span, 3), _file_key(cue.track)]
        for cue, span in zip(cues, spans, strict=True)
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]
