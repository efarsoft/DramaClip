"""导出编码器：两阶段编排 facade。

具体职责已拆到 segment_command（命令拼装）、segment_cache（签名与复用）、
segment_executor（并发执行与回退）、film_assembly（拼接）和 finalize（收口）。
本文件保留稳定公开入口与旧符号 re-export，外部调用方和测试桩无需改路径。
"""

from __future__ import annotations

import logging
import subprocess  # noqa: F401, S404 - 测试经 encoder.subprocess 打桩 run
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.models import SpeechZone
from dramaclip.engines.bgm.bed import build_bed_cached as _build_bed_cached
from dramaclip.engines.bgm.cues import BedCue
from dramaclip.engines.dedup import jitter  # noqa: F401 - 测试桩经 encoder.jitter 打桩
from dramaclip.engines.exporter import ai_label, aigc_metadata, drama_name_layer, loudness

# 压底音量三常量定义在 bed_level；segment_command 只是转手导进来的，严格类型检查不把
# 「导进来的名字」当作对外导出——门面要从定义处转（与下面其它私有名同一写法）。
from dramaclip.engines.exporter.bed_level import _DIALOGUE_BED_VOLUME as _DIALOGUE_BED_VOLUME
from dramaclip.engines.exporter.bed_level import _DUCKED_BED_VOLUME as _DUCKED_BED_VOLUME
from dramaclip.engines.exporter.bed_level import (
    _KEY_DIALOGUE_BED_VOLUME as _KEY_DIALOGUE_BED_VOLUME,
)
from dramaclip.engines.exporter.bed_level import _NARRATION_BED_VOLUME as _NARRATION_BED_VOLUME
from dramaclip.engines.exporter.bgm_bed import _mix_bgm_bed as _mix_bgm_bed
from dramaclip.engines.exporter.film_assembly import (  # noqa: F401
    _COLOR_ARGS,
    _SEGMENT_SAMPLE_RATE,
    FilmIntegrityError,
    _audio_signature,
    _audit_film_duration,
    _concat,
    _concat_list_line,
    _concat_manifest,
    _run_ffmpeg_with_heartbeat,
    _segment_offsets,
    _SegmentArtifact,
    _staged_path,
    _video_signature,
)
from dramaclip.engines.exporter.film_assembly import _FALLBACK_CODEC as _FALLBACK_CODEC
from dramaclip.engines.exporter.film_assembly import (
    AUDIT_DURATION_ABS_TOLERANCE_S as AUDIT_DURATION_ABS_TOLERANCE_S,
)
from dramaclip.engines.exporter.film_assembly import (
    AUDIT_DURATION_REL_TOLERANCE as AUDIT_DURATION_REL_TOLERANCE,
)
from dramaclip.engines.exporter.finalize import finalize_export
from dramaclip.engines.exporter.hw_encoders import _video_codec_params as _video_codec_params
from dramaclip.engines.exporter.hw_encoders import nvenc_available as nvenc_available
from dramaclip.engines.exporter.hw_encoders import pick_hw_encoder as pick_hw_encoder
from dramaclip.engines.exporter.segment_cache import BuildSegmentsInput, build_segment_jobs
from dramaclip.engines.exporter.segment_command import (  # noqa: E402, F401
    _DEFAULT_OUT_SIZE,
    _ERASE_RECT_H_MAX,
    _ERASE_RECT_H_MIN,
    _ERASE_SPAN_MERGE_S,
    _ERASE_SPAN_MIN_S,
    _FALLBACK_FPS,
    _SEGMENT_CHANNEL_LAYOUT,
    _SEGMENT_PEAK_CEILING_DBFS,
    _SIDECHAIN_COMPRESS,
    _audio_fade_s,
    _audio_format_filter,
    _clamp_fades,
    _erase_enable_suffix,
    _escape_filter_path,
    _peak_ceiling_filter,
    _usable_erase_rect,
    _usable_erase_rects,
    _video_fade_s,
    _xfade_filters,
    cut_segment_args,
    seam_fades,
)
from dramaclip.engines.exporter.segment_executor import (
    _HW_ENCODERS,
    execute_segments,
)
from dramaclip.engines.exporter.segment_executor import (
    UniformCodecRetry as _UniformCodecRetry,
)
from dramaclip.engines.exporter.segment_executor import (
    args_with_codec as _args_with_codec,
)
from dramaclip.engines.exporter.segment_executor import (
    fallback_eligible as _fallback_eligible,
)
from dramaclip.engines.exporter.segment_executor import (
    run_cut as _run_cut,
)
from dramaclip.engines.exporter.segment_job import EpisodeSourceMissing
from dramaclip.engines.exporter.segment_job import SegmentJob as _SegmentJob
from dramaclip.engines.exporter.signatures import (  # noqa: F401
    _SIG_VERSION as _SIG_VERSION,
)
from dramaclip.engines.exporter.signatures import (
    _file_identity as _file_identity,
)
from dramaclip.engines.exporter.signatures import (
    _prune_stale_segments as _prune_stale_segments,
)
from dramaclip.engines.exporter.signatures import (
    _read_sig as _read_sig,
)
from dramaclip.engines.exporter.signatures import (
    _reusable_subtitles as _reusable_subtitles,
)
from dramaclip.engines.exporter.signatures import (
    _sha256_file as _sha256_file,
)
from dramaclip.engines.exporter.signatures import (
    _sig_path_for as _sig_path_for,
)
from dramaclip.engines.exporter.signatures import (
    _write_sig_atomic as _write_sig_atomic,
)
from dramaclip.engines.exporter.signatures import (
    _zones_fingerprint as _zones_fingerprint,
)
from dramaclip.engines.narration.models import PlanData
from dramaclip.infra import compute
from dramaclip.infra.ffmpeg import probe as ffprobe_mod  # noqa: F401 - 测试桩经 encoder 打桩
from dramaclip.infra.ffmpeg import runner  # noqa: F401 - 旧调用面兼容
from dramaclip.infra.ffmpeg.probe import probe

__all__ = [
    "EpisodeSourceMissing",
    "_HW_ENCODERS",
    "_SegmentJob",
    "_args_with_codec",
    "_fallback_eligible",
    "_run_cut",
    "export_plan",
]

_LOGGER = logging.getLogger(__name__)

# 常见帧率白名单：probe 报出奇异值时回退 30，避免把怪值钉进全批段签名。
_KNOWN_FPS = (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 60.0)


def resolve_canvas(episode_paths: dict[str, str], cap: tuple[int, int]) -> tuple[int, int]:
    """成片画布跟随首个源集；等比缩放、不足补黑，探测失败回退 cap。"""
    try:
        first = probe(Path(next(iter(episode_paths.values()))))
        src_w, src_h = first.width, first.height
    except Exception:  # noqa: BLE001 - 探测失败回默认画布，不让导出开天窗
        return cap
    if src_w <= 0 or src_h <= 0:
        return cap
    long_side = min(max(cap[0], cap[1]), 1920)
    factor = long_side / max(src_w, src_h)
    width = max(2, round(src_w * factor / 2) * 2)
    height = max(2, round(src_h * factor / 2) * 2)
    return (width, height)


def resolve_output_fps(episode_paths: dict[str, str]) -> float:
    """成片帧率跟随首个源集；混帧率批次以首集为准，异常值回退 30。"""
    try:
        first = probe(Path(next(iter(episode_paths.values()))))
        fps = first.fps
    except Exception:  # noqa: BLE001 - 探测失败回默认帧率，不让导出开天窗
        return _FALLBACK_FPS
    if fps <= 0:
        return _FALLBACK_FPS
    return min(_KNOWN_FPS, key=lambda known: abs(known - fps))


def _compute_requested(value: str) -> str:
    """导出设置 / 实际 codec → 算力请求词汇（auto / cpu / cuda）。"""
    normalized = (value or "").strip().lower()
    if normalized in ("", "auto"):
        return "auto"
    if normalized in ("cpu", _FALLBACK_CODEC):
        return "cpu"
    return "cuda"


#: 单次导出内部的墙钟阶段（跨编码轮累计）；只用于定位耗时落在准备/段编码/拼接/收口。
_PHASE_KEYS = ("prepare", "build", "encode", "concat", "finalize")


def _mark_phase(
    state: dict[str, Any] | None, key: str, started: float
) -> float:
    """把从 ``started`` 到现在的秒数累加进 ``state["phase_s"][key]``，返回新游标。

    ``state`` 为 None（测试直调且不关心统计）时只返回当前时间，调用点无需判空。
    仅计时，不参与任何编码/回退/混音决策；异常中断的阶段不计入（失败轮不发成功事件）。
    """
    now = time.perf_counter()
    if state is not None:
        bucket = state.setdefault("phase_s", {})
        bucket[key] = round(float(bucket.get(key, 0.0)) + (now - started), 3)
    return now


def _emit_render_stats(
    stats_sink: Callable[[dict[str, Any]], None] | None,
    state: dict[str, Any],
    *,
    actual_codec: str,
    requested_codec: str,
) -> None:
    """把本次导出的编码段统计作为可聚合标量发出；纯观测，不参与回退决策。

    ``segments``/``reused`` 取最后一个编码轮（整片统一重跑会覆盖首轮计数）；
    ``segment_fallback`` 是跨轮累计的段级软编回退次数；``uniform_retry`` 标记
    是否触发过整片统一 libx264 重跑。不带 ffmpeg 输出、路径或失败正文。
    """
    if stats_sink is None:
        return
    raw_phases = state.get("phase_s")
    phases: dict[str, Any] = raw_phases if isinstance(raw_phases, dict) else {}
    payload: dict[str, Any] = {
        "passes": 2 if state.get("fallback") else 1,
        "segments": int(state.get("last_segments") or 0),
        "reused": int(state.get("last_reused") or 0),
        "segment_fallback": int(state.get("fallback_count") or 0),
        "uniform_retry": bool(state.get("fallback")),
        "codec": str(actual_codec or ""),
        "requested": str(requested_codec or ""),
        "loudness_mode": str(state.get("loudness_mode") or ""),
        "loudness_gain_rejected": bool(state.get("loudness_gain_rejected")),
        "loudness_tp_retries": int(state.get("loudness_tp_retries") or 0),
    }
    for key in _PHASE_KEYS:
        payload[f"phase_{key}_s"] = round(float(phases.get(key, 0.0)), 3)
    stats_sink(payload)


def _reporting_normalize_fn(
    report_state: dict[str, Any] | None,
) -> Callable[..., Any]:
    """包一层响度归一：把实际路径/退回/真峰重试决策并入编码统计 state。

    响度算法、参数与返回的测量值完全不变；``decision_sink`` 只是旁路回调。
    """

    def _normalize(file_path: Path, **kwargs: Any) -> Any:
        decision_sink = None
        if report_state is not None:

            def decision_sink(decision: dict[str, object]) -> None:
                for key, value in decision.items():
                    report_state[f"loudness_{key}"] = value

        return loudness.normalize_in_place(
            file_path, decision_sink=decision_sink, **kwargs
        )

    return _normalize


def export_plan(
    plan: PlanData,
    episode_paths: dict[str, str],
    out_path: Path,
    work_dir: Path,
    *,
    tts_audio_by_segment: dict[int, str] | None = None,
    cancel: threading.Event | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    subtitle_burner: Callable[[int, str, float], str] | None = None,
    original_subtitle_provider: Callable[[int, float, float], str | None] | None = None,
    parallel: int = 2,
    dialogue_zones: dict[str, list[SpeechZone]] | None = None,
    out_size: tuple[int, int] = _DEFAULT_OUT_SIZE,
    loudness_target: loudness.LoudnessTarget | None = None,
    video_codec: str = "libx264",
    subtitle_bands: dict[str, tuple[float, float]] | None = None,
    subtitle_erase_rects: dict[str, list[tuple[float, float]]] | None = None,
    subtitle_erase_windows: dict[str, list[tuple[float, float]]] | None = None,
    burn_ai_label: bool = False,
    compute_sink: Callable[[compute.ComputeReport], None] | None = None,
    stats_sink: Callable[[dict[str, Any]], None] | None = None,
    encoder_requested: str = "",
    segment_offsets_sink: Callable[[Sequence[dict[str, float | int | str]]], None] | None = None,
    bgm_track: Path | None = None,
    bgm_cues: Sequence[BedCue] | None = None,
    bgm_cache_dir: Path | None = None,
    aigc_stamp: tuple[str, str] | None = None,
    burn_drama_name: str | None = None,
    jitter_enabled: bool = False,
    voice_chain: bool = True,
    sfx_enabled: bool = False,
    x264_preset: str = "medium",
) -> Path:
    """执行两阶段导出；硬编段级回退时整片统一 libx264 重跑一次。"""
    state: dict[str, Any] = {"fallback": False, "reason": "", "fallback_count": 0}
    # 两轮（首轮 + 统一回退重跑）只差三个参数，其余原样透传：写成一份公共 kwargs，
    # 免得每加一个管线开关都要在两处同步改（漏一处就是「重跑那轮少了个开关」）。
    common: dict[str, Any] = {
        "tts_audio_by_segment": tts_audio_by_segment,
        "cancel": cancel,
        "on_progress": on_progress,
        "subtitle_burner": subtitle_burner,
        "original_subtitle_provider": original_subtitle_provider,
        "parallel": parallel,
        "x264_preset": x264_preset,
        "jitter_enabled": jitter_enabled,
        "dialogue_zones": dialogue_zones,
        "out_size": out_size,
        "loudness_target": loudness_target,
        "subtitle_bands": subtitle_bands,
        "subtitle_erase_rects": subtitle_erase_rects,
        "subtitle_erase_windows": subtitle_erase_windows,
        "burn_ai_label": burn_ai_label,
        "segment_offsets_sink": segment_offsets_sink,
        "bgm_track": bgm_track,
        "bgm_cues": bgm_cues,
        "bgm_cache_dir": bgm_cache_dir,
        "aigc_stamp": aigc_stamp,
        "burn_drama_name": burn_drama_name,
        "voice_chain": voice_chain,
        "sfx_enabled": sfx_enabled,
    }
    try:
        path = _export_plan_once(
            plan,
            episode_paths,
            out_path,
            work_dir,
            video_codec=video_codec,
            _allow_uniform_retry=True,
            _report_state=state,
            **common,
        )
        actual = video_codec
    except _UniformCodecRetry:
        count = int(state.get("fallback_count") or 0)
        base_reason = str(state.get("reason") or "段级硬编失败")
        state["fallback"] = True
        state["reason"] = f"{base_reason}（共 {count} 段回退，整片统一 libx264 重跑）"
        _LOGGER.warning(
            "本轮出现段级硬编回退：整片按 %s 统一重跑一次，"
            "消除段间编码器混排的画质跳变（已回退段将凭签名复用）",
            _FALLBACK_CODEC,
        )
        path = _export_plan_once(
            plan,
            episode_paths,
            out_path,
            work_dir,
            video_codec=_FALLBACK_CODEC,
            _allow_uniform_retry=False,
            _report_state=state,
            **common,
        )
        actual = _FALLBACK_CODEC
    if compute_sink is not None:
        compute_sink(
            compute.ComputeReport(
                component="video.encode",
                requested=_compute_requested(encoder_requested or video_codec),
                resolved=video_codec,
                actual=actual,
                fallback=bool(state["fallback"]),
                reason=str(state["reason"]),
            )
        )
    _emit_render_stats(
        stats_sink,
        state,
        actual_codec=actual,
        requested_codec=_compute_requested(encoder_requested or video_codec),
    )
    return path


def _export_plan_once(
    plan: PlanData,
    episode_paths: dict[str, str],
    out_path: Path,
    work_dir: Path,
    *,
    tts_audio_by_segment: dict[int, str] | None = None,
    cancel: threading.Event | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    subtitle_burner: Callable[[int, str, float], str] | None = None,
    original_subtitle_provider: Callable[[int, float, float], str | None] | None = None,
    parallel: int = 2,
    dialogue_zones: dict[str, list[SpeechZone]] | None = None,
    out_size: tuple[int, int] = _DEFAULT_OUT_SIZE,
    loudness_target: loudness.LoudnessTarget | None = None,
    video_codec: str = "libx264",
    subtitle_bands: dict[str, tuple[float, float]] | None = None,
    subtitle_erase_rects: dict[str, list[tuple[float, float]]] | None = None,
    subtitle_erase_windows: dict[str, list[tuple[float, float]]] | None = None,
    burn_ai_label: bool = False,
    segment_offsets_sink: Callable[[Sequence[dict[str, float | int | str]]], None] | None = None,
    bgm_track: Path | None = None,
    bgm_cues: Sequence[BedCue] | None = None,
    bgm_cache_dir: Path | None = None,
    aigc_stamp: tuple[str, str] | None = None,
    burn_drama_name: str | None = None,
    jitter_enabled: bool = False,
    voice_chain: bool = True,
    sfx_enabled: bool = False,
    x264_preset: str = "medium",
    _allow_uniform_retry: bool = True,
    _report_state: dict[str, Any] | None = None,
) -> Path:
    """单次导出尝试：构建段任务 → 并发执行 → 拼接 → 收口。"""
    segments = plan.timeline
    if not segments:
        raise ValueError("编排时间轴为空")
    _phase_t = time.perf_counter()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_size = resolve_canvas(episode_paths, out_size)
    output_fps = resolve_output_fps(episode_paths)
    label_spec = ai_label.prepare(work_dir, out_size) if burn_ai_label else None
    drama_spec = (
        drama_name_layer.prepare(work_dir, out_size, burn_drama_name)
        if burn_drama_name
        else None
    )
    _phase_t = _mark_phase(_report_state, "prepare", _phase_t)

    jobs, _reused_count = build_segment_jobs(
        BuildSegmentsInput(
            plan=plan,
            episode_paths=episode_paths,
            work_dir=work_dir,
            out_size=out_size,
            output_fps=output_fps,
            video_codec=video_codec,
            jitter_enabled=jitter_enabled,
            tts_audio_by_segment=tts_audio_by_segment,
            dialogue_zones=dialogue_zones,
            subtitle_burner=subtitle_burner,
            original_subtitle_provider=original_subtitle_provider,
            subtitle_bands=subtitle_bands,
            subtitle_erase_rects=subtitle_erase_rects,
            subtitle_erase_windows=subtitle_erase_windows,
            label_spec=label_spec,
            drama_spec=drama_spec,
            voice_chain=voice_chain,
            parallel=parallel,
            x264_preset=x264_preset,
        )
    )
    if _report_state is not None:
        _report_state["last_segments"] = len(jobs)
        _report_state["last_reused"] = _reused_count
    _phase_t = _mark_phase(_report_state, "build", _phase_t)
    execute_segments(
        jobs,
        total=len(segments),
        parallel=parallel,
        cancel=cancel,
        on_progress=on_progress,
        report_state=_report_state,
        allow_uniform_retry=_allow_uniform_retry,
        run_cut_fn=_run_cut,
    )
    _phase_t = _mark_phase(_report_state, "encode", _phase_t)

    manifest = _concat_manifest(jobs)
    _concat([item.path for item in manifest], out_path, cancel=cancel)
    _phase_t = _mark_phase(_report_state, "concat", _phase_t)
    finalize_export(
        manifest,
        out_path,
        work_dir,
        cancel=cancel,
        bgm_track=bgm_track,
        bgm_cues=bgm_cues,
        bgm_cache_dir=bgm_cache_dir,
        sfx_enabled=sfx_enabled,
        loudness_target=loudness_target,
        aigc_stamp=aigc_stamp,
        segment_offsets_sink=segment_offsets_sink,
        on_progress=on_progress,
        mix_bgm_fn=_mix_bgm_bed,
        bed_build_fn=_build_bed_cached,
        normalize_fn=_reporting_normalize_fn(_report_state),
        stamp_fn=aigc_metadata.stamp,
        segment_offsets_fn=_segment_offsets,
    )
    _mark_phase(_report_state, "finalize", _phase_t)
    return out_path
