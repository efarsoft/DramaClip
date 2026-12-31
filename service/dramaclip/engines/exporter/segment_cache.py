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
    _DEFAULT_SIDECHAIN_RATIO,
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
from dramaclip.engines.narration import mode_vocab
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
    # 人声统一链（E3，默认开）：它改的是段内音频本身，所以进退两向都要进签名
    voice_chain: bool = True
    # 段级并发数：软编 -threads 按它均分核数（只影响编码线程，不进签名）
    parallel: int = 2
    # libx264 编码档（export.x264_preset）：改的是每一段的画面编码，非默认必须进签名
    x264_preset: str = "medium"


def _sidechain_ratio(config: BuildSegmentsInput) -> int:
    """该方案段级侧链压缩比，读 ModePolicy 的 sidechain_ratio（全片 4、其它 6）。"""
    plan = getattr(config, "plan", None)
    mode = str(getattr(plan, "mode", "") or "") if plan is not None else ""
    if mode:
        try:
            return mode_vocab.policy_of(mode).sidechain_ratio
        except KeyError:
            pass
    return _DEFAULT_SIDECHAIN_RATIO


def _key_dialogue(config: BuildSegmentsInput, segment: TimelineSegment) -> bool:
    """该段是否覆盖全片解说的关键台词窗：槽位一致 + 同集 + 区间有重叠。

    旧库行无 `key_dialogue_windows` → 全部 False（普通档 30%）。
    """
    plan = getattr(config, "plan", None)
    mode = str(getattr(plan, "mode", "") or "") if plan is not None else ""
    if not mode:
        return False
    try:
        if not mode_vocab.policy_of(mode).key_dialogue:
            return False
    except KeyError:
        return False
    slot = str(segment.narration_id or "")
    if not slot:
        return False
    windows = getattr(plan, "key_dialogue_windows", None) or []
    for window in windows:
        if (
            window.slot_id == slot
            and window.episode_id == segment.episode_id
            and segment.start < window.end
            and segment.end > window.start
        ):
            return True
    return False


def _subtitle_source(
    segment: TimelineSegment, config: BuildSegmentsInput
) -> str:
    if config.subtitle_burner is not None and segment.subtitle_text:
        return "burner"
    if (
        config.original_subtitle_provider is not None
        and segment.audio == "original"
        and (not segment.subtitle_text or config.subtitle_burner is None)
    ):
        return "provider"
    return "none"


def _effective_erase_rects(
    config: BuildSegmentsInput, segment: TimelineSegment, *, ass_expected: bool
) -> list[tuple[float, float]] | None:
    """本段实际会送进 ffmpeg 的擦除矩形：显式逐行框优先，形状闸剔空后回退整带。

    必须与 `_fresh_job` 传给 `cut_segment_args` 的 ``erase_rects`` 同一口径，段签名
    与真实滤镜才不会各算各的。``ass_expected`` 对应 `_fresh_job` 里
    ``ass_path is not None`` 的历史门控：本段不烧录/提供字幕 ass 时不挂擦除矩形。
    """
    if not ass_expected:
        return None
    episode_id = segment.episode_id
    explicit = _usable_erase_rects(
        (config.subtitle_erase_rects or {}).get(episode_id)
    )
    if explicit is not None:
        return explicit
    band = (config.subtitle_bands or {}).get(episode_id)
    return [band] if band else None


def _erase_windows_fingerprint(
    windows: list[tuple[float, float]] | None,
) -> list[list[float]]:
    """驻留窗规范化为可 JSON 往返的有序列表。

    与 `_erase_enable_suffix` 同一有效性底线（非正时长窗被丢弃），并排序消除 OCR
    条拼接顺序抖动。这里保留**整集**窗口而不按段裁剪：切点安全化（jitter/保护区
    顺延）发生在签名计算之后，按声明区间裁剪会在段边缘窗口上漏失效；整集命名空间
    宁可让同集带擦除矩形的段多失效，也不漏掉一次时间窗修改。
    """
    return [
        [float(start), float(end)]
        for start, end in sorted(
            window
            for window in (windows or [])
            if float(window[1]) - float(window[0]) > 0.0
        )
    ]


def _erase_signature(
    config: BuildSegmentsInput,
    segment: TimelineSegment,
    subtitle_source: str,
) -> dict[str, Any] | None:
    """delogo 几何/时间窗的段签名；本段不挂擦除矩形时为 None。

    这些参数原本只进 ffmpeg 命令、不进段签名，微调擦除框或驻留窗后旧段会被
    `_reuse_job` 错误复用（改了不生效）。矩形与窗口都按集隔离；跨集尾接段还要把
    尾集窗口纳入（尾画面从尾集取、用尾集驻留窗开合）。矩形为空时窗口不参与滤镜
    （`_erase_enable_suffix` 的结果没有矩形可挂），故不制造窗口失效。
    """
    rects = _effective_erase_rects(
        config, segment, ass_expected=subtitle_source != "none"
    )
    if not rects:
        return None
    signature: dict[str, Any] = {
        # 必须落 list 而非 tuple：签名经 JSON 往返后是 list，tuple 会让新旧 inputs
        # 永远不等、缓存全量失效。
        "rects": [[float(top), float(bottom)] for top, bottom in rects],
        "windows": _erase_windows_fingerprint(
            (config.subtitle_erase_windows or {}).get(segment.episode_id)
        ),
    }
    if segment.tail_episode_id and segment.tail_end is not None:
        signature["tail_windows"] = _erase_windows_fingerprint(
            (config.subtitle_erase_windows or {}).get(segment.tail_episode_id)
        )
    return signature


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
        # delogo 行框/字幕带几何与驻留时间窗：改了必须重渲本段，否则会复用旧涂抹。
        # 无擦除矩形的段为 None（窗口不影响其滤镜），详见 _erase_signature。
        "erase": _erase_signature(config, segment, subtitle_source),
        # 人声链开关进签名：它改的是段内音频，不记就会把旧链渲的段当新链复用。
        # 与 `bed_volume` 的「只有非默认才记」不同——那边默认档的旧段音频本来就是对的，
        # 这边新增的默认链会改变每一段的声音，旧段必须重渲一次。
        "voice_chain": config.voice_chain,
    }
    # x264 档位只有非默认才进签名：medium 是档位上线前的唯一档，存量段的画面本来
    # 就是 medium 产物，记默认键会让一次升级把全库段缓存清空、整片重渲。
    preset = config.x264_preset.strip().lower()
    if preset and preset != "medium":
        inputs["x264_preset"] = preset
    if config.label_spec is not None:
        inputs["ai_label"] = config.label_spec.fingerprint
    if config.drama_spec is not None:
        inputs["drama_name"] = config.drama_spec.fingerprint
    # 只有「抬了原声」才进签名：抬音量改的是成片听感，旧段必须重建，否则会把上一版 8%
    # 的音频当成分档后的 30% 复用出去。等于旧口径的段不记这个键——否则一次升级会让
    # 全库段缓存全部失效、整片重渲，而它们的音频本来是对的。
    legacy_bed = (
        _NARRATION_BED_VOLUME if segment.audio == "narration" else _DUCKED_BED_VOLUME
    )
    if bed != legacy_bed:
        inputs["bed_volume"] = bed
    # 混音段把接缝淡入淡出移到原声床后，听感与旧段不同：只给这类段记键，强制重渲一次。
    if segment.audio in ("narration", "ducked") and tts_audio:
        inputs["audio_fade_target"] = "bed"
    ratio = _sidechain_ratio(config)
    if ratio != _DEFAULT_SIDECHAIN_RATIO:
        # 全片解说侧链比降到 4：旧段是 ratio 6 的产物，必须重渲一次
        inputs["sidechain_ratio"] = ratio
    # 尾接的源与窗口进签名：换了尾集或挪了尾窗，旧段必须重渲（画面从那一段取）。
    if segment.tail_episode_id and segment.tail_end is not None:
        tail_source = config.episode_paths.get(segment.tail_episode_id)
        inputs["tail"] = {
            "episode_id": segment.tail_episode_id,
            "source": _file_identity(tail_source) if tail_source else None,
            "start": segment.tail_start,
            "end": segment.tail_end,
        }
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
    # 跨集尾接（S5）：本段画面在本集只够到这个点，剩下从尾集取。尾集路径同样要先验
    # 存在，缺文件就在建令阶段报出来，别等 ffmpeg 跑到一半才发现接不上。
    tail_window: tuple[str, float, float] | None = None
    if segment.tail_episode_id and segment.tail_end is not None:
        tail_source = config.episode_paths.get(segment.tail_episode_id)
        if tail_source is None or not Path(tail_source).is_file():
            raise EpisodeSourceMissing(
                f"第 {segment.tail_episode_id} 集源文件缺失（跨集尾接）"
            )
        tail_window = (tail_source, segment.tail_start, segment.tail_end)
    # 裁点安全化分两件事，不能捆在一起判（2026-12-10 真机对账）：
    #   入点：`safe_start` 会把入点**前移**（静音间隙里随机抖 0.08–0.30s，或命中保护区
    #     时整段退到保护区起点、最多 1.0s）。它只为「同一素材别在同一帧入画」服务，
    #     所以严格受 `export.dedup_jitter` 管——开关关着却照抖，S0 十九段逐段多 0.25s、
    #     成片比时间轴长 4.68s（2.9%），每段头还重复上一段结尾的画面。
    #   出点：`safe_end` 只在**原声段**保留（出点落进台词保护区就顺延到字尾之后；
    #     不吞字尾是听感问题，与查重无关）。旁白/压混段的窗长由 TTS 音频长度定，
    #     出点一动，旁白与画面就错位、尾巴还要补静音，一律按计划出点切。
    #   尾接段两个都不动：尾接要把「本集取到哪儿」从 end 里减出来——被扰动过的 end
    #     会让集界落在台词中间，画面接缝处缺半句。
    safe_start, safe_end = segment.start, segment.end
    if tail_window is None:
        if config.jitter_enabled:
            safe_start = jitter.safe_start(segment.start, zones, rng=rng)
        if segment.audio == "original":
            safe_end = jitter.safe_end(segment.end, zones, rng=rng)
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
        voice_chain=config.voice_chain,
        out_size=config.out_size,
        video_codec=config.video_codec,
        fps=config.output_fps,
        fade_in_s=vin,
        fade_out_s=vout,
        afade_in_s=ain,
        afade_out_s=aout,
        erase_rects=_effective_erase_rects(
            config, segment, ass_expected=ass_path is not None
        ),
        erase_windows=(config.subtitle_erase_windows or {}).get(segment.episode_id),
        ai_label_vf=None if config.label_spec is None else config.label_spec.vf,
        drama_name_vf=None if config.drama_spec is None else config.drama_spec.vf,
        tail=tail_window,
        parallel=config.parallel,
        x264_preset=config.x264_preset,
        sidechain_ratio=_sidechain_ratio(config),
        tail_erase_windows=(
            None
            if tail_window is None
            else (config.subtitle_erase_windows or {}).get(tail_window[0])
        ),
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
            key_dialogue=_key_dialogue(config, segment),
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
