"""配音批次结构化指标（#233）：一轮配音+收短重配结束后落一条 ``tts_batch``。

只聚合可比较的标量（段数、秒数、收短计数、引擎实际后端），**不**记台词、音色
标识、作业/绝对路径——指标文件可能被随手贴给同事，不能变成第二份隐私账。
写入纪律与 ``infra.metrics`` 一致：落盘失败由 metrics 自己吞掉，观测绝不反咬
配音主流程；``data_dir=None``（未装配数据目录/纯函数测试）时静默跳过。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.infra import metrics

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
