"""Phase B 之后的成片收口：BGM、响度、AIGC 标识与段偏移回执。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)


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
) -> None:
    """拼接完成后执行增强项与最终交付；响度失败仍为硬失败。"""
    if bgm_track is not None and loudness_target is not None:
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        try:
            staged_bed = mix_bgm_fn(
                out_path,
                bgm_track,
                work_dir / "bgm",
                lossless_intermediate=True,
                cancel=cancel,
            )
        except Exception as exc:  # noqa: BLE001 - 增强项重试一次再降级
            _LOGGER.warning("BGM 床混音失败（%s），重试一次", str(exc)[:200])
            try:
                staged_bed = mix_bgm_fn(
                    out_path,
                    bgm_track,
                    work_dir / "bgm",
                    lossless_intermediate=True,
                    cancel=cancel,
                )
            except Exception as exc2:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
                _LOGGER.warning(
                    "BGM 床混音重试仍失败（%s）：本条成片不带 BGM 出片",
                    str(exc2)[:200],
                )
                staged_bed = None
        normalize_fn(
            staged_bed or out_path,
            target=loudness_target,
            work_dir=work_dir / "loudnorm",
            cancel=cancel,
        )
        if staged_bed is not None:
            staged_bed.replace(out_path)
    else:
        if bgm_track is not None:
            try:
                mixed = mix_bgm_fn(out_path, bgm_track, work_dir / "bgm", cancel=cancel)
            except Exception as exc:  # noqa: BLE001 - 增强项失败不挡已拼好的成片
                _LOGGER.warning("BGM 床混音失败（%s）：本条成片不带 BGM 出片", str(exc)[:200])
            else:
                mixed.replace(out_path)
        if loudness_target is not None:
            normalize_fn(
                out_path,
                target=loudness_target,
                work_dir=work_dir / "loudnorm",
                cancel=cancel,
            )
    if aigc_stamp is not None:
        stamp_fn(
            out_path,
            producer=aigc_stamp[0],
            content_id=aigc_stamp[1],
            cancel=cancel,
        )
    if segment_offsets_sink is not None:
        offsets = segment_offsets_fn(manifest)
        if offsets is not None:
            segment_offsets_sink(offsets)
    if on_progress is not None:
        on_progress(100.0, "导出完成")
