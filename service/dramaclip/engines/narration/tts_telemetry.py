"""配音批次结构化指标（#233）：一轮配音+收短重配结束后落一条 ``tts_batch``。

只聚合可比较的标量（段数、秒数、收短计数、引擎实际后端），**不**记台词、音色
标识、作业/绝对路径——指标文件可能被随手贴给同事，不能变成第二份隐私账。
写入纪律与 ``infra.metrics`` 一致：落盘失败由 metrics 自己吞掉，观测绝不反咬
配音主流程；``data_dir=None``（未装配数据目录/纯函数测试）时静默跳过。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from dramaclip.infra import metrics
from dramaclip.infra.cloud_errors import (
    FAILURE_BUCKETS,
    bucket_for_kind,
    classify_cloud_error,
)

#: fit_stats 里允许进指标的计数键（顺序即落盘字段顺序）。
_FIT_KEYS = ("rounds", "rewritten", "accepted", "rejected_same", "rejected_long", "resynth_fail")

#: 算力回执只取稳定枚举字段；reason 可能夹带异常文本，device 与 actual 基本重复，
#: 都不进可聚合指标桶。
_REPORT_KEYS = ("component", "requested", "resolved", "actual", "fallback")


def _engine_fields(reports: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for report in (reports or {}).values():
        rows.append({key: getattr(report, key, "") for key in _REPORT_KEYS})
    return rows


def record_tts_batch(
    data_dir: Path | None,
    *,
    segments: int,
    wall_s: float,
    fit_stats: dict[str, int],
    dropped: int,
    reports: Any,
) -> None:
    """落一条配音批次完成事件；未给数据目录时什么都不做。"""
    if data_dir is None:
        return
    fields: dict[str, Any] = {
        "segments": int(segments),
        "wall_s": round(float(wall_s), 3),
        "dropped": int(dropped),
    }
    for key in _FIT_KEYS:
        fields[f"fit_{key}"] = int(fit_stats.get(key, 0))
    fields["engines"] = _engine_fields(reports)
    metrics.record(Path(data_dir), "tts_batch", **fields)


#: 单段音频来源：工作目录已有落位 / 内容缓存拷贝 / 本次真合成（可能含补词界）。
SEGMENT_SOURCES = ("workdir", "cache", "new")


def record_segment(
    data_dir: Path | None,
    *,
    engine: str,
    chars: int,
    wall_s: float,
    source: str,
    inferred: bool,
    normalized: bool,
) -> None:
    """落一条逐句配音事件，用于缓存命中率与单段墙钟分布（#233）。

    ``inferred`` 沿用 ``_synthesize_into`` 的口径：本次是否真的调用过引擎（缓存命中后
    补词界也算）；``source`` 只回答音频文件从哪条路来。不含文案、音色与作业路径。
    """
    if data_dir is None:
        return
    metrics.record(
        Path(data_dir),
        "tts_segment",
        engine=str(engine),
        chars=int(chars),
        wall_s=round(float(wall_s), 3),
        source=source if source in SEGMENT_SOURCES else "unknown",
        inferred=bool(inferred),
        normalized=bool(normalized),
    )


def new_failure_counts() -> dict[str, int]:
    """一条文案在引擎回退链上各失败桶的尝试次数（初始全 0，字段顺序稳定）。"""
    return {bucket: 0 for bucket in FAILURE_BUCKETS}


def note_failure(counts: dict[str, int], exc: BaseException) -> tuple[str, int | None]:
    """累计一次引擎尝试失败，返回终态可用的细分类与可选 HTTP 状态码。

    只做分类与计数，不读异常正文；调用方仍按原有语义决定换引擎还是上抛。
    """
    kind, http_status = classify_cloud_error(exc)
    bucket = bucket_for_kind(kind)
    counts[bucket] = int(counts.get(bucket, 0)) + 1
    return kind, http_status


def record_segment_failed(
    data_dir: Path | None,
    *,
    requested: str,
    engine: str,
    chars: int,
    wall_s: float,
    error_kind: str,
    attempts: int,
    counts: dict[str, int],
    http_status: int | None = None,
) -> None:
    """落一条逐句配音最终失败事件（显式引擎上抛或 auto 链全员失败）。

    与成功的 ``tts_segment`` 分开，避免失败句在 source/inferred 分布里被静默吞掉；
    回退链上的逐次原因只以稳定桶计数呈现，不记异常文本、音色或文案。
    """
    if data_dir is None:
        return
    fields: dict[str, Any] = {
        "requested": str(requested),
        "engine": str(engine),
        "chars": int(chars),
        "wall_s": round(float(wall_s), 3),
        "error_kind": str(error_kind),
        "attempts": max(1, int(attempts)),
    }
    if http_status is not None:
        fields["http_status"] = int(http_status)
    for bucket in FAILURE_BUCKETS:
        fields[f"fail_{bucket}"] = int(counts.get(bucket, 0))
    metrics.record(Path(data_dir), "tts_segment_failed", **fields)


class SegmentFailureTracer:
    """一条文案在引擎回退链上的失败计数与终态上报。

    绑定单句的 requested/chars/起始时间，调用方在每个引擎构造或合成失败处
    :meth:`note`，在最终上抛前 :meth:`emit`；``data_dir=None`` 时整体静默。
    不改变引擎选择、回退与 raise 语义，只做观测旁路。
    """

    def __init__(
        self,
        data_dir: Path | None,
        *,
        requested: str,
        chars: int,
        started: float,
    ) -> None:
        self._data_dir = data_dir
        self._requested = requested
        self._chars = chars
        self._started = started
        self._counts = new_failure_counts()
        self.attempts = 0
        self.last_kind = ""
        self.last_http_status: int | None = None

    def note(self, exc: BaseException) -> tuple[str, int | None]:
        """记录一次引擎尝试失败，返回细分类与可选状态码。"""
        self.attempts += 1
        self.last_kind, self.last_http_status = note_failure(self._counts, exc)
        return self.last_kind, self.last_http_status

    def emit(
        self,
        *,
        engine: str,
        error_kind: str | None = None,
        attempts: int | None = None,
    ) -> None:
        """落最终失败事件；默认采用最后一次失败的分类、状态码与尝试次数。"""
        record_segment_failed(
            self._data_dir,
            requested=self._requested,
            engine=engine,
            chars=self._chars,
            wall_s=time.perf_counter() - self._started,
            error_kind=error_kind or self.last_kind or "failed",
            http_status=self.last_http_status,
            attempts=self.attempts if attempts is None else attempts,
            counts=self._counts,
        )
