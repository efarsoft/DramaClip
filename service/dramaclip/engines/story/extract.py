"""每集抽取：从一集 episode_analysis 里算出指标、节拍、尾钩与盲区。

纯函数：输入是剧集行 + 分析行，输出是 JSON 可序列化的 dict。
- 对白文本优先 OCR（原作者分句节奏），时间轴优先 ASR（唯一真时间）；
- 场景 / 画面 / 语义层缺列就直接标 unknown，不硬估；
- 每条节拍与尾钩都带「集号 + 真秒数 + 原句/帧」证据。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.story import rules
from dramaclip.engines.story import sources as src

_FRAME_KEYS = ("scene", "shot", "people", "action", "mood")


def _frame_brief(frame: dict[str, Any] | None) -> dict[str, Any] | None:
    if not frame:
        return None
    out: dict[str, Any] = {"t": src.round3(src.num(frame.get("t")))}
    for key in _FRAME_KEYS:
        value = frame.get(key)
        if value not in (None, "", [], {}):
            out[key] = value
    return out


def _event(
    no: int,
    t: float,
    line: dict[str, Any] | None,
    frame: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """统一证据块：集号 + 真秒数 + 原句（没有就空串）+ 来源。"""
    source = str(line.get("source")) if line else ("frame" if frame else "semantic")
    out: dict[str, Any] = {
        "episode": no,
        "t": src.round3(t),
        "text": str(line.get("text") or "") if line else "",
        "source": source,
    }
    brief = _frame_brief(frame)
    if brief is not None:
        out["frame"] = brief
    out.update(extra)
    return out


def _clipped(spans: list[tuple[float, float]], duration: float | None) -> list[tuple[float, float]]:
    if duration is None:
        return spans
    out: list[tuple[float, float]] = []
    for start, end in spans:
        clipped_start = max(0.0, start)
        clipped_end = min(end, duration)
        if clipped_end > clipped_start:
            out.append((clipped_start, clipped_end))
    return out


def _metrics(
    *,
    duration: float | None,
    dialogue: list[dict[str, Any]],
    timing: list[dict[str, Any]],
    scenes: list[dict[str, float]],
    frames: list[dict[str, Any]],
) -> dict[str, Any]:
    speech_seconds: float | None = None
    if timing:
        spans = _clipped([(line["start"], line["end"]) for line in timing], duration)
        speech_seconds = src.union_seconds(spans)
    if speech_seconds is not None and duration and duration > 0:
        speech_ratio: float | None = speech_seconds / duration
    else:
        speech_ratio = None
    chars_per_second: float | None = None
    if dialogue:
        chars = sum(src.char_count(str(line["text"])) for line in dialogue)
        spans = _clipped([(line["start"], line["end"]) for line in dialogue], duration)
        spoken = src.union_seconds(spans)
        if spoken > 0 and chars > 0:
            chars_per_second = chars / spoken
    scene_total = sum(scene["end"] - scene["start"] for scene in scenes)
    long_total = sum(
        scene["end"] - scene["start"]
        for scene in scenes
        if (scene["end"] - scene["start"]) > src.LONG_SHOT_S
    )
    closing_gap: float | None = None
    if duration is not None and timing:
        closing_gap = max(0.0, duration - timing[-1]["end"])
    return {
        "duration_s": src.round3(duration),
        "dialogue_lines": len(dialogue) if dialogue else None,
        "speech_seconds": src.round3(speech_seconds),
        "speech_ratio": src.round3(speech_ratio),
        "chars_per_second": src.round3(chars_per_second),
        "first_voice_at": src.round3(timing[0]["start"]) if timing else None,
        "scene_count": len(scenes) if scenes else None,
        "avg_shot_s": src.round3(scene_total / len(scenes)) if scenes else None,
        "long_shot_ratio": src.round3(long_total / scene_total) if scene_total > 0 else None,
        "frame_count": len(frames) if frames else None,
        "closing_gap_s": src.round3(closing_gap),
    }


def _beats(
    no: int,
    *,
    dialogue: list[dict[str, Any]],
    timing: list[dict[str, Any]],
    frames: list[dict[str, Any]],
    highlights: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
) -> dict[str, Any]:
    lines = timing or dialogue
    opening = None
    if lines:
        first = lines[0]
        opening = _event(
            no,
            first["start"],
            first,
            src.nearest_frame(frames, first["start"]),
            kind="dialogue",
        )
    conflict = None
    if conflicts:
        top = conflicts[0]
        conflict = _event(
            no,
            top["start"],
            src.nearest_line(lines, top["start"]),
            src.nearest_frame(frames, top["start"]),
            end=src.round3(top["end"]),
            score=src.round3(top["score"]),
            reason=top["reason"],
        )
    climax = None
    if highlights:
        top_h = highlights[0]
        t = top_h["start"]
        climax = _event(
            no,
            t,
            src.nearest_line(lines, t),
            src.nearest_frame(frames, t),
            end=src.round3(top_h["end"]),
            score=src.round3(top_h["score"]),
            reason=top_h["reason"],
            from_layer="highlights",
        )
    elif conflicts:
        top_c = conflicts[0]
        t = (top_c["start"] + top_c["end"]) / 2
        climax = _event(
            no,
            t,
            src.nearest_line(lines, t),
            src.nearest_frame(frames, t),
            end=src.round3(top_c["end"]),
            score=src.round3(top_c["score"]),
            reason=top_c["reason"],
            from_layer="conflict_scores",
        )
    ending = None
    if lines:
        last = lines[-1]
        ending = _event(
            no,
            last["end"],
            last,
            src.nearest_frame(frames, last["end"]),
            kind="dialogue",
        )
    return {"opening": opening, "conflict": conflict, "climax": climax, "ending": ending}


def _ending_hook(
    no: int,
    *,
    dialogue: list[dict[str, Any]],
    timing: list[dict[str, Any]],
    frames: list[dict[str, Any]],
    duration: float | None,
    closing_gap: float | None,
) -> dict[str, Any]:
    lines = timing or dialogue
    last = lines[-1] if lines else None
    if last is not None:
        kind, confidence, rule = rules.classify_ending(str(last["text"]))
        evidence = _event(no, last["end"], last)
    elif frames or duration is not None:
        kind, confidence, rule = "停帧留白", 0.3, "no_dialogue_line"
        frame = frames[-1] if frames else None
        evidence = _event(no, float(frame["t"]) if frame else (duration or 0.0), None, frame)
    else:
        return {
            "kind": "unknown",
            "label": "未测",
            "confidence": 0.0,
            "rule": "no_dialogue_or_frame",
            "candidate": True,
            "gap_s": None,
            "evidence": None,
        }
    return {
        "kind": kind,
        "label": kind,
        "confidence": confidence,
        "rule": rule,
        "candidate": True,
        "gap_s": src.round3(closing_gap),
        "evidence": evidence,
    }


def _unknowns(
    *,
    dialogue: list[dict[str, Any]],
    timing: list[dict[str, Any]],
    scenes: list[dict[str, float]],
    frames: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    highlights: list[dict[str, Any]],
    genre: str | None,
    duration: float | None,
    metrics: dict[str, Any],
) -> list[str]:
    missing: list[str] = []
    if not dialogue:
        missing.append("dialogue")
    if not timing:
        missing.append("timeline")
    if duration is None:
        missing.append("duration")
    if not scenes:
        missing.append("scenes")
    if not frames:
        missing.append("visual_frames")
    if not genre:
        missing.append("genre")
    if not conflicts:
        missing.append("conflict")
    if not highlights and not conflicts:
        missing.append("climax")
    metric_keys = (
        "speech_ratio",
        "chars_per_second",
        "closing_gap_s",
        "avg_shot_s",
        "long_shot_ratio",
    )
    for key in metric_keys:
        if metrics.get(key) is None:
            missing.append(key)
    return missing


def extract_episode(
    episode: dict[str, Any], record: dict[str, Any] | None
) -> dict[str, Any]:
    """一集 → StoryUnderstanding 的单集条目（含证据与 unknown）。"""
    no = int(episode.get("episode_number") or 0)
    duration = src.num(episode.get("duration"))
    if duration is not None and duration <= 0:
        duration = None
    dialogue, dialogue_source = src.dialogue_of(record)
    timing, timing_source = src.timing_lines_of(record)
    scenes = src.scenes_of(record)
    frames = src.frames_of(record)
    highlights = src.highlights_of(record)
    conflicts = src.conflicts_of(record)
    genre = src.genre_of(record)
    metrics = _metrics(
        duration=duration,
        dialogue=dialogue,
        timing=timing,
        scenes=scenes,
        frames=frames,
    )
    beats = _beats(
        no,
        dialogue=dialogue,
        timing=timing,
        frames=frames,
        highlights=highlights,
        conflicts=conflicts,
    )
    hook = _ending_hook(
        no,
        dialogue=dialogue,
        timing=timing,
        frames=frames,
        duration=duration,
        closing_gap=metrics["closing_gap_s"],
    )
    return {
        "no": no,
        "name": str(episode.get("name") or ""),
        "genre": genre,
        "dialogue_source": dialogue_source,
        "timeline_source": timing_source,
        "sources": {
            "dialogue": bool(dialogue),
            "timeline": bool(timing),
            "scenes": bool(scenes),
            "frames": bool(frames),
            "highlights": bool(highlights),
            "conflicts": bool(conflicts),
            "genre": bool(genre),
        },
        "metrics": metrics,
        "beats": beats,
        "ending_hook": hook,
        "unknown": _unknowns(
            dialogue=dialogue,
            timing=timing,
            scenes=scenes,
            frames=frames,
            conflicts=conflicts,
            highlights=highlights,
            genre=genre,
            duration=duration,
            metrics=metrics,
        ),
    }
