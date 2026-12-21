"""Phase A 段执行：并发切割、段内进度、硬编回退与签名落盘。"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from dramaclip.engines.exporter.film_assembly import _FALLBACK_CODEC
from dramaclip.engines.exporter.hw_encoders import _codec_thread_args, _video_codec_params
from dramaclip.engines.exporter.segment_job import SegmentJob
from dramaclip.engines.exporter.signatures import _SIG_VERSION, _write_sig_atomic
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

_HW_ENCODERS = frozenset(
    {"h264_nvenc", "h264_amf", "h264_qsv", "h264_videotoolbox"}
)
_NO_FALLBACK_KINDS = frozenset({"io", "invalid"})


class UniformCodecRetry(Exception):
    """本轮出现过段级硬编回退，需要整片按 libx264 统一重跑一次。"""


def run_cut(
    args: list[str],
    cancel: threading.Event | None = None,
    *,
    timeout_s: float = 600,
    total_duration_s: float | None = None,
    on_progress: runner.ProgressCallback | None = None,
) -> None:
    runner.run(
        args,
        timeout_s=timeout_s,
        cancel=cancel,
        total_duration_s=total_duration_s,
        on_progress=on_progress,
    )


def args_with_codec(args: list[str], video_codec: str, *, parallel: int = 1) -> list[str]:
    """把已构建段命令的 `-c:v <codec> <质量参数>` 区间整体换成目标编码器。"""
    start = args.index("-c:v")
    end = args.index("-c:a")
    return [
        *args[: start + 1],
        video_codec,
        *_video_codec_params(video_codec),
        *_codec_thread_args(video_codec, parallel),
        *args[end:],
    ]


def fallback_eligible(exc: runner.FfmpegError, args: list[str]) -> bool:
    if exc.cancelled or exc.kind in _NO_FALLBACK_KINDS:
        return False
    if "-c:v" not in args:
        return False
    return args[args.index("-c:v") + 1] in _HW_ENCODERS


class SegmentExecutor:
    def __init__(
        self,
        jobs: list[SegmentJob],
        *,
        total: int,
        parallel: int,
        cancel: threading.Event | None,
        on_progress: Callable[[float, str], None] | None,
        report_state: dict[str, Any] | None,
        allow_uniform_retry: bool,
        run_cut_fn: Callable[..., None],
    ) -> None:
        self.jobs = jobs
        self.total = total
        self.parallel = parallel
        self.cancel = cancel
        self.on_progress = on_progress
        self.report_state = report_state
        self.allow_uniform_retry = allow_uniform_retry
        self.run_cut_fn = run_cut_fn
        self.reused_count = sum(1 for job in jobs if job.reuse)
        self.progress_lock = threading.Lock()
        self.completed: set[int] = {job.index for job in jobs if job.reuse}
        self.progress_state = {"peak": 0.0}
        self.fallback_seen = False

    def _emit(self, percent: float, label: str) -> None:
        if self.on_progress is None:
            return
        with self.progress_lock:
            percent = max(percent, self.progress_state["peak"])
            self.progress_state["peak"] = percent
        self.on_progress(percent, label)

    def _retry_with_libx264(
        self,
        index: int,
        args: list[str],
        exc: runner.FfmpegError,
        *,
        total_duration_s: float | None = None,
        on_progress: runner.ProgressCallback | None = None,
    ) -> None:
        self.fallback_seen = True
        seg_path = Path(args[-1])
        with contextlib.suppress(OSError):
            seg_path.unlink(missing_ok=True)
        fallback_args = args_with_codec(args, _FALLBACK_CODEC, parallel=self.parallel)
        hw_codec = args[args.index("-c:v") + 1]
        if self.report_state is not None:
            self.report_state["fallback"] = True
            self.report_state["fallback_count"] = int(
                self.report_state.get("fallback_count") or 0
            ) + 1
            if not self.report_state.get("reason"):
                self.report_state["reason"] = (
                    f"第 {index + 1} 段硬编 {hw_codec} 失败（kind={exc.kind}）：{str(exc)[:200]}"
                )
        _LOGGER.warning(
            "第 %d 段硬编 %s 失败（kind=%s）：已清半成品，回退 %s 重跑：%s",
            index + 1,
            hw_codec,
            exc.kind,
            _FALLBACK_CODEC,
            str(exc)[:200],
        )
        self.run_cut_fn(
            fallback_args,
            self.cancel,
            total_duration_s=total_duration_s,
            on_progress=on_progress,
        )

    def _finish(self, job: SegmentJob, actual_codec: str) -> None:
        if job.seg_path.is_file() and job.seg_path.stat().st_size > 0:
            with contextlib.suppress(OSError):
                _write_sig_atomic(
                    job.seg_path,
                    {
                        "version": _SIG_VERSION,
                        "inputs": job.inputs,
                        "recorded": {
                            "actual_codec": actual_codec,
                            "safe_start": job.safe_start,
                            "safe_end": job.safe_end,
                            "duration_s": job.burner_duration,
                            "subtitle_source": job.subtitle_source,
                            "ass_sha256": job.ass_sha256,
                        },
                    },
                )
        with self.progress_lock:
            self.completed.add(job.index)

    def _cut_one(self, job: SegmentJob) -> None:
        index = job.index
        args = job.args
        actual_codec = args[args.index("-c:v") + 1]
        if self.on_progress is None:
            try:
                self.run_cut_fn(args, self.cancel)
            except runner.FfmpegError as exc:
                if not fallback_eligible(exc, args):
                    raise
                self._retry_with_libx264(index, args, exc)
                actual_codec = _FALLBACK_CODEC
            self._finish(job, actual_codec)
            return

        def _intra(fraction: float) -> None:
            with self.progress_lock:
                done = len(self.completed)
            self._emit((done + min(fraction, 1.0)) / self.total * 90, f"切割第 {index + 1} 段")

        try:
            self.run_cut_fn(
                args,
                self.cancel,
                total_duration_s=job.progress_duration,
                on_progress=_intra,
            )
        except runner.FfmpegError as exc:
            if not fallback_eligible(exc, args):
                raise
            self._retry_with_libx264(
                index,
                args,
                exc,
                total_duration_s=job.progress_duration,
                on_progress=_intra,
            )
            actual_codec = _FALLBACK_CODEC
        self._finish(job, actual_codec)

    def run(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        if self.reused_count:
            _LOGGER.info(
                "断点续跑：%d/%d 段输入签名一致，跳过重编",
                self.reused_count,
                self.total,
            )
            self._emit(
                self.reused_count / self.total * 90,
                f"复用 {self.reused_count}/{self.total} 段",
            )
        encode_jobs = [job for job in self.jobs if not job.reuse]
        with ThreadPoolExecutor(max_workers=self.parallel) as pool:
            futures = [pool.submit(self._cut_one, job) for job in encode_jobs]
            done = self.reused_count
            for future in futures:
                future.result()
                done += 1
                self._emit(done / self.total * 90, f"切割 {done}/{self.total}")
                if self.cancel is not None and self.cancel.is_set():
                    raise runner.FfmpegError("已取消", cancelled=True)
        if self.fallback_seen and self.allow_uniform_retry:
            raise UniformCodecRetry()


def execute_segments(
    jobs: list[SegmentJob],
    *,
    total: int,
    parallel: int,
    cancel: threading.Event | None,
    on_progress: Callable[[float, str], None] | None,
    report_state: dict[str, Any] | None,
    allow_uniform_retry: bool,
    run_cut_fn: Callable[..., None] = run_cut,
) -> None:
    """执行所有非复用段；复用段直接计入完成基线。"""
    SegmentExecutor(
        jobs,
        total=total,
        parallel=parallel,
        cancel=cancel,
        on_progress=on_progress,
        report_state=report_state,
        allow_uniform_retry=allow_uniform_retry,
        run_cut_fn=run_cut_fn,
    ).run()
