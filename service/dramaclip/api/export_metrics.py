"""导出侧结构化指标：把异常归到稳定粗类，并按阶段账落一条完成事件。

从 ``api/export.py`` 抽出来的唯一理由是行帽：``_run_export`` 已在 800 行边缘，
指标记录不该再占编排函数的位置。行为边界不变——指标异常一律不反咬导出。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from dramaclip.api.context import AppContext
from dramaclip.infra import metrics
from dramaclip.infra.stage_clock import StageClock


def failure_category(exc: Exception) -> str:
    """把异常归到稳定的粗类，供指标聚合；**不**把异常文本写进指标。

    分类只认类型名与少量关键词：具体文案会随端点/引擎漂，做成趋势项只会每周换桶。
    归不到就 ``unknown``，宁可粗也不猜。
    """
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timeout" in name or "timed out" in text:
        return "timeout"
    if "llm" in name or "llm" in text or "api key" in text:
        return "llm"
    if "tts" in name or "tts" in text or "voice" in name:
        return "tts"
    if "ffmpeg" in text or "render" in name or "loudness" in name:
        return "render"
    if isinstance(exc, OSError):
        return "file"
    return "unknown"


def record_result(
    context: AppContext,
    clock: StageClock,
    *,
    status: str,
    tts_needed: bool,
    exc: Exception | None = None,
) -> None:
    """落一条 ``export_finished``；失败时只带类名与粗类，不带错误正文。"""
    fields: dict[str, object] = {
        "job_type": "export",
        "status": status,
        "tts_needed": tts_needed,
        "stages": metrics.span_totals(clock.spans),
    }
    if exc is not None:
        fields["error_class"] = type(exc).__name__
        fields["error_category"] = failure_category(exc)
    metrics.record(context.data_dir, "export_finished", **fields)


# render_encode 只收这几个可聚合标量；encoder 侧已固定类型，这里再按白名单取一次，
# 避免上游以后误塞 ffmpeg 文本、路径或失败正文进指标文件。
_RENDER_STAT_FIELDS = (
    "passes",
    "segments",
    "reused",
    "segment_fallback",
    "uniform_retry",
    "codec",
    "requested",
    "loudness_mode",
    "loudness_gain_rejected",
    "loudness_tp_retries",
    "phase_prepare_s",
    "phase_build_s",
    "phase_encode_s",
    "phase_concat_s",
    "phase_finalize_s",
)


def render_stats_sink(data_dir: Path) -> Callable[[dict[str, object]], None]:
    """构造 encoder 渲染统计回调：落一条 ``render_encode`` 事件。

    指标写盘失败由 :func:`dramaclip.infra.metrics.record` 自行吞掉并告警，
    不反咬导出主流程。
    """

    def _sink(stats: dict[str, object]) -> None:
        fields = {key: stats[key] for key in _RENDER_STAT_FIELDS if key in stats}
        metrics.record(data_dir, "render_encode", **fields)

    return _sink
