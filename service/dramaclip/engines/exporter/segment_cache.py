"""Phase A 段任务构建：声明输入签名、缓存复用判定与命令参数装配。"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.models import SpeechZone
from dramaclip.engines.dedup import jitter
from dramaclip.engines.exporter.bed_level import (
    _DUCKED_BED_VOLUME,
    _NARRATION_BED_VOLUME,
    bed_volume,
)
from dramaclip.engines.exporter.segment_command import (
    _usable_erase_rects,
    cut_segment_args,
    seam_fades,
)
from dramaclip.engines.exporter.segment_job import EpisodeSourceMissing, SegmentJob
from dramaclip.engines.exporter.signatures import (
    _file_identity,
    _prune_stale_segments,
    _read_sig,
    _reusable_subtitles,
    _sha256_file,
    _zones_fingerprint,
)
from dramaclip.engines.narration.models import PlanData, TimelineSegment


@dataclass(frozen=True)
class BuildSegmentsInput:
    plan: PlanData
    episode_paths: dict[str, str]
    work_dir: Path
    out_size: tuple[int, int]
    output_fps: float
    video_codec: str
    jitter_enabled: bool
    tts_audio_by_segment: dict[int, str] | None
    dialogue_zones: dict[str, list[SpeechZone]] | None
    subtitle_burner: Callable[[int, str, float], str] | None
    original_subtitle_provider: Callable[[int, float, float], str | None] | None
    subtitle_bands: dict[str, tuple[float, float]] | None
    subtitle_erase_rects: dict[str, list[tuple[float, float]]] | None
    subtitle_erase_windows: dict[str, list[tuple[float, float]]] | None
    label_spec: Any
    drama_spec: Any


def _subtitle_source(
    segment: TimelineSegment, config: BuildSegmentsInput
) -> str:
    if config.subtitle_burner is not None and segment.subtitle_text:
        return "burner"
    if (
        config.original_subtitle_provider is not None
        and segment.audio == "original"
        and not segment.subtitle_text
    ):
        return "provider"
    return "none"


def _declared_inputs(
    config: BuildSegmentsInput,
    segment: TimelineSegment,
    source: str,
    zones: list[SpeechZone],
    tts_audio: str | None,
    subtitle_source: str,
    fades: tuple[float, float, float, float],
    bed: str,
) -> dict[str, object]:
    vin, vout, ain, aout = fades
    inputs: dict[str, object] = {
        "dedup_jitter": config.jitter_enabled,
        "source": _file_identity(source),
        "episode_id": segment.episode_id,
        "start": segment.start,
        "end": segment.end,
        "audio": segment.audio,
        "transition": segment.transition,
        "fades": [vin, vout, ain, aout],
        "out_size": [config.out_size[0], config.out_size[1]],
        "subtitle_text_sha256": hashlib.sha256(
            (segment.subtitle_text or "").encode("utf-8")
        ).hexdigest(),
        "subtitle_source": subtitle_source,
        "tts_audio": (
            None
            if tts_audio is None
            else {"path": str(tts_audio), "sha256": _sha256_file(tts_audio)}
        ),
        "zones_sha256": _zones_fingerprint(zones),
    }
    if config.label_spec is not None:
        inputs["ai_label"] = config.label_spec.fingerprint
    if config.drama_spec is not None:
        inputs["drama_name"] = config.drama_spec.fingerprint
    # 只有「抬了原声」才进签名：抬音量改的是成片听感，旧段必须重建，否则会把上一版 8%
    # 的音频当成分档后的 25% 复用出去。等于旧口径的段不记这个键——否则一次升级会让
    # 全库段缓存全部失效、整片重渲，而它们的音频本来是对的。
    legacy_bed = (
        _NARRATION_BED_VOLUME if segment.audio == "narration" else _DUCKED_BED_VOLUME
    )
    if bed != legacy_bed:
        inputs["bed_volume"] = bed
    return inputs


def _reuse_job(
    config: BuildSegmentsInput,
    index: int,
    segment: TimelineSegment,
    seg_path: Path,
    inputs: dict[str, object],
    subtitle_source: str,
) -> SegmentJob | None:
    existing = _read_sig(seg_path)
    if (
        existing is None
        or existing["inputs"] != inputs
        or existing["recorded"].get("actual_codec") != config.video_codec
        or not _reusable_subtitles(
            index,
            segment,
            existing["recorded"],
            subtitle_source,
            config.subtitle_burner,
            config.original_subtitle_provider,
        )
    ):
        return None
    recorded = existing["recorded"]
    return SegmentJob(
        index=index,
        args=[],
        seg_path=seg_path,
        inputs=inputs,
        safe_start=float(recorded.get("safe_start") or segment.start),
        safe_end=float(recorded.get("safe_end") or segment.end),
        progress_duration=0.05,
        burner_duration=0.0,
        subtitle_source=subtitle_source,
        ass_sha256=None,
        reuse=True,
    )


def _fresh_job(
    config: BuildSegmentsInput,
    index: int,
    segment: TimelineSegment,
    source: str,
    zones: list[SpeechZone],
    seg_path: Path,
    tts_audio: str | None,
    subtitle_source: str,
    inputs: dict[str, object],
    fades: tuple[float, float, float, float],
    rng: random.Random,
    bed: str,
) -> SegmentJob:
    vin, vout, ain, aout = fades
    safe_start, safe_end = jitter.safe_times(segment.start, segment.end, zones, rng=rng)
    if segment.audio in ("narration", "ducked") and not tts_audio:
        raise ValueError(f"第 {index + 1} 段旁白音频缺失，不能用原声顶替")
    burner_duration = max(safe_end - safe_start, 0.1)
    ass_path: str | None = None
    if subtitle_source == "burner" and config.subtitle_burner is not None:
        ass_path = str(
            config.subtitle_burner(index, str(segment.subtitle_text), burner_duration)
        )
    elif subtitle_source == "provider" and config.original_subtitle_provider is not None:
        ass_path = config.original_subtitle_provider(index, safe_start, safe_end)
    ass_sha256 = None if ass_path is None else _sha256_file(ass_path)
    args = cut_segment_args(
        source,
        str(seg_path),
        start=safe_start,
        end=safe_end,
        audio=segment.audio,
        tts_audio=tts_audio,
        rng=rng,
        jitter_enabled=config.jitter_enabled,
        transition=segment.transition,
        ass_path=ass_path,
        bed_volume=bed,
        out_size=config.out_size,
        video_codec=config.video_codec,
        fps=config.output_fps,
        fade_in_s=vin,
        fade_out_s=vout,
        afade_in_s=ain,
        afade_out_s=aout,
        erase_rects=(
            _usable_erase_rects((config.subtitle_erase_rects or {}).get(segment.episode_id))
            or (
                [band]
                if (band := (config.subtitle_bands or {}).get(segment.episode_id))
                else None
            )
            if ass_path is not None
            else None
        ),
        erase_windows=(config.subtitle_erase_windows or {}).get(segment.episode_id),
        ai_label_vf=None if config.label_spec is None else config.label_spec.vf,
        drama_name_vf=None if config.drama_spec is None else config.drama_spec.vf,
    )
    return SegmentJob(
        index=index,
        args=args,
        seg_path=seg_path,
        inputs=inputs,
        safe_start=safe_start,
        safe_end=safe_end,
        progress_duration=max(safe_end - safe_start, 0.05),
        burner_duration=burner_duration,
        subtitle_source=subtitle_source,
        ass_sha256=ass_sha256,
        reuse=False,
    )


def build_segment_jobs(config: BuildSegmentsInput) -> tuple[list[SegmentJob], int]:
    """构建本段清单；命中复用的段不建令、不动 rng、不重新生成字幕。"""
    segments = config.plan.timeline
    if not segments:
        raise ValueError("编排时间轴为空")
    config.work_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random()
    total = len(segments)
    # 整条片有没有原声窗：没有就是「全片解说」形（剧只能从压底里听见），有就说明剧在那些
    # 窗里已按原音量放过、旁白窗不该再抬（见 bed_level.bed_volume 的 lift）。
    lift_bed = not any(seg.audio == "original" for seg in segments)
    _prune_stale_segments(config.work_dir, total)
    jobs: list[SegmentJob] = []
    zones_cache: dict[str, list[SpeechZone]] = {}
    reused_count = 0
    for index, segment in enumerate(segments):
        source = config.episode_paths.get(segment.episode_id)
        if source is None or not Path(source).is_file():
            raise EpisodeSourceMissing(f"第 {segment.episode_id} 集源文件缺失")
        if segment.episode_id not in zones_cache:
            srt = jitter.srt_for_source(Path(source))
            zones_cache[segment.episode_id] = (
                jitter.parse_srt(srt)
                if srt is not None
                else list((config.dialogue_zones or {}).get(segment.episode_id) or [])
            )
        zones = zones_cache[segment.episode_id]
        seg_path = config.work_dir / f"seg_{index:03d}.mp4"
        tts_audio = (config.tts_audio_by_segment or {}).get(index)
        nxt = segments[index + 1] if index + 1 < total else None
        prev = segments[index - 1] if index else None
        fades = seam_fades(
            segment.transition,
            is_first=index == 0,
            is_last=nxt is None,
            next_transition=None if nxt is None else nxt.transition,
            audio_change_in=prev is not None and prev.audio != segment.audio,
            audio_change_out=nxt is not None and nxt.audio != segment.audio,
        )
        subtitle_source = _subtitle_source(segment, config)
        # 压底档位在 jitter 之前、按编剧给的原窗口判：判据只回答「这段有没有人在说话」，
        # 边缘挪几百毫秒不该改答案；放在 jitter 之后还会让复用段无法复算同一个值。
        bed = bed_volume(
            segment.audio,
            zones=zones,
            start=segment.start,
            end=segment.end,
            lift=lift_bed,
        )
        inputs = _declared_inputs(
            config, segment, source, zones, tts_audio, subtitle_source, fades, bed
        )
        reused = _reuse_job(config, index, segment, seg_path, inputs, subtitle_source)
        if reused is not None:
            reused_count += 1
            jobs.append(reused)
            continue
        jobs.append(
            _fresh_job(
                config,
                index,
                segment,
                source,
                zones,
                seg_path,
                tts_audio,
                subtitle_source,
                inputs,
                fades,
                rng,
                bed,
            )
        )
    return jobs, reused_count
