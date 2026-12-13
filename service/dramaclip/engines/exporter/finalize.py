"""Phase B 之后的成片收口：BGM（单曲 / cue 床）、响度、AIGC 标识与段偏移回执。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.sfx import mix as sfx_mix
from dramaclip.engines.sfx import plan as sfx_plan
from dramaclip.infra.ffmpeg import probe as ffprobe_mod
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)


def _mix_or_retry(
    mix_bgm_fn: Callable[..., Path],
    film: Path,
    track: Path,
    work_dir: Path,
    *,
    cancel: threading.Event | None,
    bed_ready: bool = False,
) -> Path | None:
    """混床失败重试一次，再失败返回 None（增强项不挡已拼好的成片）。"""
    for attempt in (1, 2):
        try:
            return mix_bgm_fn(
                film,
                track,
                work_dir,
                lossless_intermediate=True,
                bed_ready=bed_ready,
                cancel=cancel,
            )
        except Exception as exc:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
            if attempt == 1:
                _LOGGER.warning("BGM 床混音失败（%s），重试一次", str(exc)[:200])
            else:
                _LOGGER.warning("BGM 床混音重试仍失败（%s）：本条成片不带 BGM 出片", str(exc)[:200])
    return None


def _cue_bed_path(
    out_path: Path,
    bed_cues: Sequence[cue_mod.BedCue],
    offsets: Sequence[dict[str, float | int | str]] | None,
    work_dir: Path,
    cache_dir: Path | None,
    bed_build_fn: Callable[..., Path],
    cancel: threading.Event | None,
) -> Path | None:
    """把 cue 表拼成一条床（带缓存）；拼不出来返回 None＝本条不铺 BGM。

    cue 的成片坐标只能由段实测偏移换算：偏移测不出（`_segment_offsets` 返回
    None）就不拼床——拿声明值凑一份会在片尾静音或错位，比没有 BGM 更差。
    """
    if offsets is None:
        _LOGGER.warning("段偏移不可测：本条成片不铺分情绪 BGM 床")
        return None
    spans = cue_mod.film_spans(bed_cues, offsets, ffprobe_mod.probe(out_path).duration_s)
    try:
        return bed_build_fn(
            bed_cues,
            spans,
            cache_dir if cache_dir is not None else work_dir / "bed-cache",
            work_dir / "bed-build",
            cancel=cancel,
        )
    except Exception as exc:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
        _LOGGER.warning("BGM 床拼装失败（%s）：本条成片不带 BGM 出片", str(exc)[:200])
        return None


def _mix_once(
    mix_bgm_fn: Callable[..., Path],
    film: Path,
    track: Path,
    work_dir: Path,
    *,
    cancel: threading.Event | None,
    bed_ready: bool,
) -> Path | None:
    """无响度目标时的单次混床：失败只留痕（增强项不挡已拼好的成片）。"""
    try:
        return mix_bgm_fn(
            film, track, work_dir, bed_ready=bed_ready, cancel=cancel
        )
    except Exception as exc:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
        _LOGGER.warning("BGM 床混音失败（%s）：本条成片不带 BGM 出片", str(exc)[:200])
        return None


def _sfx_events(
    offsets: Sequence[dict[str, float | int | str]] | None,
    bed_cues: Sequence[cue_mod.BedCue] | None,
    film_duration: float,
) -> list[sfx_plan.SfxEvent]:
    """成片坐标下的事件表：开场、CTA（末段起点）、各 cue 切换点。

    cue 的切换点只能用段实测偏移换算（与拼床同一来源）；偏移不可测就整条
    不配音效并留痕——按声明值铺会在错位处「呼」一声，比没有音效更像故障。
    """
    if offsets is None:
        _LOGGER.warning("段偏移不可测：本条成片不加转场音效")
        return []
    starts = [float(offset.get("film_start") or 0.0) for offset in offsets]
    cue_starts: list[float] = []
    for cue in (bed_cues or ())[1:]:
        if 0 <= cue.first < len(starts):
            cue_starts.append(starts[cue.first])
        else:
            _LOGGER.warning("cue 首段下标越界（%s）：这一个切换点不配音效", cue.first)
    return sfx_plan.plan_events(starts, cue_starts, film_duration)


def finalize_export(
    manifest: Sequence[Any],
    out_path: Path,
    work_dir: Path,
    *,
    cancel: threading.Event | None,
    bgm_track: Path | None,
    loudness_target: Any,
    aigc_stamp: tuple[str, str] | None,
    segment_offsets_sink: Callable[[Sequence[dict[str, float | int | str]]], None] | None,
    on_progress: Callable[[float, str], None] | None,
    mix_bgm_fn: Callable[..., Path],
    normalize_fn: Callable[..., Any],
    stamp_fn: Callable[..., None],
    segment_offsets_fn: Callable[[Any], list[dict[str, float | int | str]] | None],
    bgm_cues: Sequence[cue_mod.BedCue] | None = None,
    bgm_cache_dir: Path | None = None,
    bed_build_fn: Callable[..., Path] | None = None,
    sfx_enabled: bool = False,
    overlay_fn: Callable[..., Path] | None = None,
) -> None:
    """拼接完成后执行增强项与最终交付；响度失败仍为硬失败。"""
    # 段偏移只有这一个来源：cue 床要用它换算成片坐标，音效与回执也用它，算一次三边共用。
    offsets = (
        segment_offsets_fn(manifest)
        if bgm_cues is not None or sfx_enabled or segment_offsets_sink is not None
        else None
    )
    bed_path: Path | None = bgm_track
    bed_ready = False
    if bgm_cues is not None and bed_build_fn is not None:
        bed_path = _cue_bed_path(
            out_path, bgm_cues, offsets, work_dir, bgm_cache_dir, bed_build_fn, cancel
        )
        bed_ready = bed_path is not None
    staged: Path | None = None
    if bed_path is not None and loudness_target is not None:
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        staged = _mix_or_retry(
            mix_bgm_fn, out_path, bed_path, work_dir / "bgm", cancel=cancel, bed_ready=bed_ready
        )
    elif bed_path is not None:
        staged = _mix_once(
            mix_bgm_fn, out_path, bed_path, work_dir / "bgm", cancel=cancel, bed_ready=bed_ready
        )
    # 音效排在混床之后：躲床的 sidechain 触发信号已经取完，那声「叮」压不到床
    # （E2 验收项）。响度归一排在最后，音效与正片一起落目标。
    if sfx_enabled:
        events = _sfx_events(
            offsets, bgm_cues, ffprobe_mod.probe(out_path).duration_s
        )
        if events:
            if cancel is not None and cancel.is_set():
                raise runner.FfmpegError("已取消", cancelled=True)
            try:
                staged = (overlay_fn or sfx_mix.overlay)(
                    staged or out_path,
                    events,
                    work_dir / "sfx",
                    lossless_intermediate=loudness_target is not None,
                    cancel=cancel,
                )
            except Exception as exc:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
                _LOGGER.warning(
                    "转场音效混音失败（%s）：本条成片不带音效", str(exc)[:200]
                )
    final_src = staged or out_path
    if loudness_target is not None:
        normalize_fn(
            final_src,
            target=loudness_target,
            work_dir=work_dir / "loudnorm",
            cancel=cancel,
        )
    if staged is not None:
        staged.replace(out_path)
    if aigc_stamp is not None:
        stamp_fn(
            out_path,
            producer=aigc_stamp[0],
            content_id=aigc_stamp[1],
            cancel=cancel,
        )
    if segment_offsets_sink is not None and offsets is not None:
        segment_offsets_sink(offsets)
    if on_progress is not None:
        on_progress(100.0, "导出完成")
