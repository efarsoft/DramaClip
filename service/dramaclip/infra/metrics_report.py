"""离线回收 ``metrics.jsonl`` 的性能/失败画像（#233/#235）。

与在线写入侧（:mod:`dramaclip.infra.metrics`）相对，这里只读：把分散在配音、
渲染、转写、画面理解、语义/精炼 LLM 与手动角色解析的标量事件聚合成一份可贴给
同事的报告。纪律与埋点一致——只做计数、分位数与稳定枚举分布，**不**还原任何
台词、人名、路径、异常正文；聚合对缺字段/坏类型容错，单条脏记录不能让整份报告
打不开。

分位数沿用最近秩（``ceil(p·n)``），样本少时 P95 就是最大值，不插值。
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from dramaclip.infra.cloud_errors import FAILURE_BUCKETS

#: 渲染五阶段键（与 encoder._PHASE_KEYS / export_metrics 白名单一致）。
_PHASE_KEYS = ("prepare", "build", "encode", "concat", "finalize")

#: 旧版指标里明确包含 stage_sink 子阶段的父阶段；旧行没有层级字段，离线回收时
#: 用它避免把父阶段与 ASR/场景等子阶段当成并列顶层耗时。
_LEGACY_AGGREGATE_STAGES: frozenset[str] = frozenset({"转写/场景/音频"})

#: 配音回退桶（与 tts_telemetry 落盘的 ``fail_<bucket>`` 后缀一致）。
_TTS_FAIL_FIELDS = tuple(f"fail_{bucket}" for bucket in FAILURE_BUCKETS)


def _number(value: Any) -> float | None:
    """把指标值转 float；布尔/None/不可解析文本一律视为缺失。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _percentile(values: Sequence[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))
    return round(ordered[index], 3)


def _dist(values: list[float]) -> dict[str, float | int] | None:
    """一组秒/毫秒值的计数、总和、均值、P50/P95/最大；空样本返回 None。"""
    if not values:
        return None
    total = sum(values)
    p50 = _percentile(values, 0.5)
    p95 = _percentile(values, 0.95)
    return {
        "n": len(values),
        "sum": round(total, 3),
        "avg": round(total / len(values), 3),
        "p50": p50 if p50 is not None else 0.0,
        "p95": p95 if p95 is not None else 0.0,
        "max": round(max(values), 3),
    }


def _sum_field(rows: Iterable[dict[str, Any]], key: str) -> float:
    total = 0.0
    for row in rows:
        number = _number(row.get(key))
        if number is not None:
            total += number
    return round(total, 3)


def _values(rows: Iterable[dict[str, Any]], key: str) -> list[float]:
    out: list[float] = []
    for row in rows:
        number = _number(row.get(key))
        if number is not None and number >= 0:
            out.append(number)
    return out


def _counter(rows: Iterable[dict[str, Any]], key: str) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for row in rows:
        value = row.get(key)
        if value in (None, ""):
            continue
        counter[str(value)] += 1
    return dict(counter.most_common())


def _numbered_items(
    mapping: Any, *, excluded: frozenset[str] = frozenset()
) -> Iterable[tuple[str, float]]:
    """枚举指标 dict 中可解析的数值项；非 dict、坏值和排除键直接跳过。"""
    if not isinstance(mapping, dict):
        return
    for key, value in mapping.items():
        name = str(key)
        if name in excluded:
            continue
        number = _number(value)
        if number is not None:
            yield name, number


def _rate(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 3)


def _group(rows: list[dict[str, Any]], event: str) -> list[dict[str, Any]]:
    return [row for row in rows if str(row.get("event", "")) == event]


def _time_span(rows: list[dict[str, Any]]) -> dict[str, int | float] | None:
    stamps = [
        int(ts)
        for row in rows
        if (ts := _number(row.get("ts"))) is not None and ts >= 0
    ]
    if not stamps:
        return None
    first, last = min(stamps), max(stamps)
    return {
        "first_ts": first,
        "last_ts": last,
        "span_s": round(max(0, last - first) / 1000.0, 1),
    }


def _legacy_jobs(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """旧版队列/作业/分析/导出汇总，键保持稳定（scripts 早期 JSON 输出）。"""
    started: dict[str, list[float]] = defaultdict(list)
    finished: dict[str, list[float]] = defaultdict(list)
    finished_status: Counter[str] = Counter()
    stages: dict[str, list[float]] = defaultdict(list)
    top_level_stages: dict[str, list[float]] = defaultdict(list)
    reused_stages: Counter[str] = Counter()
    resumed = 0
    episodes = 0
    episode_durations: list[float] = []
    mining_episodes = 0
    mining_hits = 0
    mining_wall_s = 0.0
    mining_extract_s = 0.0
    export_failures: Counter[str] = Counter()
    export_tts: Counter[str] = Counter()

    for row in rows:
        event = str(row.get("event", ""))
        if event == "job_started":
            queue = _number(row.get("queue_ms"))
            if queue is not None:
                started[str(row.get("job_type", "?"))].append(queue)
        elif event == "job_finished":
            job_type = str(row.get("job_type", "?"))
            total = _number(row.get("total_ms"))
            if total is not None:
                finished[job_type].append(total)
            finished_status[f"{job_type}/{row.get('status', '?')}"] += 1
        elif event in ("analysis_episode", "analysis_episode_failed"):
            episodes += 1
            resumed += 1 if row.get("resumed") else 0
            # 整集墙钟只收成功事件：失败事件的 duration 是“到失败为止”的时长，
            # 混入会把单集真实耗时分布拉低。
            if event == "analysis_episode":
                duration = _number(row.get("duration_s"))
                if duration is not None and duration >= 0:
                    episode_durations.append(duration)
            raw_stages = row.get("stages")
            for name, value in _numbered_items(raw_stages):
                stages[name].append(value)

            explicit_top_level = row.get("top_level_stages")
            if isinstance(explicit_top_level, dict):
                top_items = _numbered_items(explicit_top_level)
            else:
                # 旧版本只落扁平 stages：排除已知聚合父阶段，保留其子阶段与
                # 其他本来就不嵌套的顶层阶段。
                top_items = _numbered_items(
                    raw_stages, excluded=_LEGACY_AGGREGATE_STAGES
                )
            for name, value in top_items:
                top_level_stages[name].append(value)
            for name in row.get("reused_stages") or []:
                if isinstance(name, str) and name:
                    reused_stages[name] += 1
        elif event == "analysis_mining":
            mining_episodes += int(_number(row.get("episodes")) or 0)
            mining_hits += int(_number(row.get("cache_hits")) or 0)
            wall = _number(row.get("wall_s"))
            if wall is not None and wall >= 0:
                mining_wall_s += wall
            extract = _number(row.get("extract_wall_s"))
            if extract is not None and extract >= 0:
                mining_extract_s += extract
        elif event == "export_finished":
            export_tts["tts" if row.get("tts_needed") else "no_tts"] += 1
            if row.get("status") == "failed":
                export_failures[str(row.get("error_category", "unknown"))] += 1

    return {
        "jobs": {
            job_type: {
                "count": len(values),
                "queue_p50_ms": _percentile(values, 0.5),
                "queue_p95_ms": _percentile(values, 0.95),
            }
            for job_type, values in started.items()
        },
        "durations": {
            job_type: {
                "count": len(values),
                "p50_ms": _percentile(values, 0.5),
                "p95_ms": _percentile(values, 0.95),
            }
            for job_type, values in finished.items()
        },
        "statuses": dict(finished_status),
        "analysis": {
            "episodes": episodes,
            "resume_rate": _rate(resumed, episodes),
            # 成功单集整集墙钟（含各阶段与阶段间隙），样本少时 P95 即最大值。
            "episode_wall_s": _dist(episode_durations),
            "stage_p50_s": {
                name: _percentile(values, 0.5) for name, values in stages.items()
            },
            "top_level_stage_p50_s": {
                name: _percentile(values, 0.5)
                for name, values in top_level_stages.items()
            },
            "reused_stages": dict(reused_stages.most_common()),
        },
        "mining": {
            "episodes": mining_episodes,
            "cache_hit_rate": _rate(mining_hits, mining_episodes),
            "wall_s_sum": round(mining_wall_s, 3),
            "extract_wall_s_sum": round(mining_extract_s, 3),
            # 跨批次加权的真实 OCR 抽取占比；无计时行（旧版本/关闭 OCR）时为 None。
            "extract_wall_ratio": _rate(mining_extract_s, mining_wall_s),
        },
        "export": {
            "runs": dict(export_tts),
            "failures": dict(export_failures),
        },
    }


def _tts_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    batches = _group(rows, "tts_batch")
    segments = _group(rows, "tts_segment")
    failures = _group(rows, "tts_segment_failed")

    source_counts = _counter(segments, "source")
    segment_total = len(segments)
    new_count = source_counts.get("new", 0)
    reused_count = source_counts.get("workdir", 0) + source_counts.get("cache", 0)

    wall_by_source: dict[str, Any] = {}
    for source in ("new", "cache", "workdir", "unknown"):
        dist = _dist(_values([r for r in segments if r.get("source") == source], "wall_s"))
        if dist is not None:
            wall_by_source[source] = dist

    engine_actual: Counter[str] = Counter()
    engine_fallback = 0
    for batch in batches:
        for report in batch.get("engines") or []:
            if isinstance(report, dict):
                actual = report.get("actual") or report.get("resolved")
                if actual:
                    engine_actual[str(actual)] += 1
                if report.get("fallback"):
                    engine_fallback += 1

    fail_kinds = _counter(failures, "error_kind")
    fail_buckets: dict[str, int] = {}
    for field in _TTS_FAIL_FIELDS:
        total = int(_sum_field(failures, field))
        if total > 0:
            fail_buckets[field] = total

    return {
        "batches": {
            "count": len(batches),
            "wall_s": _dist(_values(batches, "wall_s")),
            "segments": int(_sum_field(batches, "segments")),
            "dropped": int(_sum_field(batches, "dropped")),
            "fit_rounds": int(_sum_field(batches, "fit_rounds")),
            "fit_rewritten": int(_sum_field(batches, "fit_rewritten")),
            "fit_accepted": int(_sum_field(batches, "fit_accepted")),
            "fit_rejected_same": int(_sum_field(batches, "fit_rejected_same")),
            "fit_rejected_long": int(_sum_field(batches, "fit_rejected_long")),
            "fit_resynth_fail": int(_sum_field(batches, "fit_resynth_fail")),
            "engine_actual": dict(engine_actual.most_common()),
            "engine_fallback_reports": engine_fallback,
        },
        "segments": {
            "count": segment_total,
            "source": source_counts,
            "new_rate": _rate(new_count, segment_total),
            "reuse_rate": _rate(max(0, reused_count), segment_total),
            "chars": int(_sum_field(segments, "chars")),
            "inferred": sum(1 for r in segments if r.get("inferred")),
            "normalized": sum(1 for r in segments if r.get("normalized")),
            "wall_s": _dist(_values(segments, "wall_s")),
            "wall_by_source_s": wall_by_source,
            "engine": _counter(segments, "engine"),
        },
        "failures": {
            "count": len(failures),
            "error_kind": fail_kinds,
            "requested": _counter(failures, "requested"),
            "attempts_s": _dist(_values(failures, "attempts")),
            "http_status": _counter(failures, "http_status"),
            "bucket_attempts": fail_buckets,
        },
    }


def _render_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    renders = _group(rows, "render_encode")
    total_segments = _sum_field(renders, "segments")
    reused = _sum_field(renders, "reused")
    fallback = _sum_field(renders, "segment_fallback")
    uniform = _sum_field(renders, "uniform_retry")

    phases: dict[str, Any] = {}
    for key in _PHASE_KEYS:
        field = f"phase_{key}_s"
        dist = _dist(_values(renders, field))
        if dist is not None:
            phases[key] = dist

    return {
        "count": len(renders),
        "segments": int(total_segments),
        "reused": int(reused),
        "reuse_rate": _rate(reused, total_segments),
        "segment_fallback": int(fallback),
        "fallback_run_rate": _rate(
            sum(1 for r in renders if (_number(r.get("segment_fallback")) or 0) > 0),
            len(renders),
        ),
        "uniform_retry": int(uniform),
        "uniform_retry_rate": _rate(
            sum(1 for r in renders if (_number(r.get("uniform_retry")) or 0) > 0),
            len(renders),
        ),
        "passes": int(_sum_field(renders, "passes")),
        "codec": _counter(renders, "codec"),
        "requested": _counter(renders, "requested"),
        "loudness_mode": _counter(renders, "loudness_mode"),
        "loudness_gain_rejected": int(_sum_field(renders, "loudness_gain_rejected")),
        "loudness_tp_retries": int(_sum_field(renders, "loudness_tp_retries")),
        "phases_s": phases,
    }


def _asr_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = _group(rows, "asr_transcribe")
    failed = _group(rows, "asr_transcribe_failed")

    wall_sum = _sum_field(ok, "wall_s")
    audio_sum = _sum_field(ok, "audio_s")
    cloud_runs = [r for r in ok if (_number(r.get("cloud_chunks")) or 0) > 0]

    return {
        "success": {
            "count": len(ok),
            "wall_s": _dist(_values(ok, "wall_s")),
            "audio_s": round(audio_sum, 3),
            "rtf": _rate(wall_sum, audio_sum),
            "segments": int(_sum_field(ok, "segments")),
            "chars": int(_sum_field(ok, "chars")),
            "component": _counter(ok, "component"),
            "vocals_outcome": _counter(ok, "vocals_outcome"),
            "vocals_wall_s": round(_sum_field(ok, "vocals_wall_s"), 3),
            "cloud": {
                "runs": len(cloud_runs),
                "chunks": int(_sum_field(ok, "cloud_chunks")),
                "empty_chunks": int(_sum_field(ok, "cloud_empty_chunks")),
                "net_retries": int(_sum_field(ok, "cloud_net_retries")),
                "rate_retries": int(_sum_field(ok, "cloud_rate_retries")),
                "server_retries": int(_sum_field(ok, "cloud_server_retries")),
                "retry_wait_s": round(_sum_field(ok, "cloud_retry_wait_s"), 3),
                "wall_sum_s": round(_sum_field(ok, "cloud_wall_sum_s"), 3),
                "wall_max_s": _dist(_values(ok, "cloud_wall_max_s")),
            },
        },
        "failures": {
            "count": len(failed),
            "error_kind": _counter(failed, "error_kind"),
            "component": _counter(failed, "component"),
            "http_status": _counter(failed, "http_status"),
            "wall_s": _dist(_values(failed, "wall_s")),
        },
    }


def _vision_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = _group(rows, "vision_batch")
    failed = _group(rows, "vision_batch_failed")
    return {
        "success": {
            "count": len(ok),
            "engine_kind": _counter(ok, "engine_kind"),
            "frames_sampled": int(_sum_field(ok, "frames_sampled")),
            "groups": int(_sum_field(ok, "groups")),
            "descriptions": int(_sum_field(ok, "descriptions")),
            "group_workers": _counter(ok, "group_workers"),
            "sample_wall_s": _dist(_values(ok, "sample_wall_s")),
            "request_wall_s": _dist(_values(ok, "request_wall_s")),
            "group_call_wall_s": _dist(_values(ok, "group_call_wall_s")),
            "group_call_max_s": _dist(_values(ok, "group_call_max_s")),
        },
        "failures": {
            "count": len(failed),
            "error_kind": _counter(failed, "error_kind"),
            "engine_kind": _counter(failed, "engine_kind"),
            "http_status": _counter(failed, "http_status"),
        },
    }


def _llm_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    refine = _group(rows, "llm_refine")
    semantic = _group(rows, "semantic_batch")
    character = _group(rows, "character_resolve_ai")

    refine_errors = Counter(
        str(r.get("error_class"))
        for r in refine
        if r.get("error_class") not in (None, "")
    )
    conflict_errors = Counter(
        str(r.get("conflict_error"))
        for r in semantic
        if r.get("conflict_error") not in (None, "")
    )
    genre_errors = Counter(
        str(r.get("genre_error"))
        for r in semantic
        if r.get("genre_error") not in (None, "")
    )

    return {
        "refine": {
            "count": len(refine),
            "outcome": _counter(refine, "outcome"),
            "wall_s": _dist(_values(refine, "wall_s")),
            "attempts": int(_sum_field(refine, "attempts")),
            "guard_repairs": int(_sum_field(refine, "guard_repairs")),
            "error_class": dict(refine_errors.most_common()),
        },
        "semantic": {
            "count": len(semantic),
            "wall_s": _dist(_values(semantic, "wall_s")),
            "llm_calls": int(_sum_field(semantic, "llm_calls")),
            "prompt_tokens": int(_sum_field(semantic, "prompt_tokens")),
            "completion_tokens": int(_sum_field(semantic, "completion_tokens")),
            "total_tokens": int(_sum_field(semantic, "total_tokens")),
            "usage_estimated": sum(1 for r in semantic if r.get("usage_estimated")),
            "conflicts": int(_sum_field(semantic, "conflicts")),
            "highlights": int(_sum_field(semantic, "highlights")),
            "genre_present": sum(1 for r in semantic if r.get("genre_present")),
            "conflict_error": dict(conflict_errors.most_common()),
            "genre_error": dict(genre_errors.most_common()),
        },
        "character_resolve": {
            "count": len(character),
            "status": _counter(character, "status"),
            "wall_s": _dist(_values(character, "wall_s")),
            "error_kind": _counter(character, "error_kind"),
        },
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把全部指标行聚合成一份报告 dict；不修改入参。"""
    report: dict[str, Any] = {"events": len(rows), "time": _time_span(rows)}
    report.update(_legacy_jobs(rows))
    report["tts"] = _tts_report(rows)
    report["render"] = _render_report(rows)
    report["asr"] = _asr_report(rows)
    report["vision"] = _vision_report(rows)
    report["llm"] = _llm_report(rows)
    return report


def load_rows(paths: Iterable[Path]) -> list[dict[str, Any]]:
    """读取一个或多个 JSONL 文件；坏行跳过，按时间戳稳定排序（无戳排后）。"""
    rows: list[dict[str, Any]] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    rows.sort(key=lambda r: (_number(r.get("ts")) is None, _number(r.get("ts")) or 0))
    return rows


def candidate_files(path: Path) -> list[Path]:
    """把用户给的文件/logs 目录/data 根目录解析成 metrics 文件列表（含轮转）。"""
    if path.is_file():
        return [path]
    if not path.is_dir():
        return []
    direct = sorted(path.glob("metrics*.jsonl"))
    if direct:
        return direct
    logs = path / "logs"
    if logs.is_dir():
        return sorted(logs.glob("metrics*.jsonl"))
    return []


def filter_window(
    rows: Iterable[dict[str, Any]],
    *,
    since_ms: float | None = None,
    until_ms: float | None = None,
) -> list[dict[str, Any]]:
    """按毫秒时间戳闭区间过滤；两个边界都为空时原样返回（不复制）。

    一旦指定了边界，缺 ``ts``/坏时间戳的行无法证明落在窗内，一律剔除——离线趋势
    回收宁可少一条无时间记录，也不把旧版本脏行混进“本轮”基线。
    """
    if since_ms is None and until_ms is None:
        return list(rows)
    out: list[dict[str, Any]] = []
    for row in rows:
        ts = _number(row.get("ts"))
        if ts is None:
            continue
        if since_ms is not None and ts < since_ms:
            continue
        if until_ms is not None and ts > until_ms:
            continue
        out.append(row)
    return out


def parse_time_arg(text: str) -> int:
    """解析 CLI 时间参数为本地时区毫秒时间戳。

    接受 ``YYYY-MM-DD``（当天 00:00）、``YYYY-MM-DD HH:MM[:SS]`` 与 ISO ``T`` 形式；
    无法解析时抛 ValueError，由 CLI 转成用法错误，而不是静默当成“不限时间”。
    """
    value = text.strip()
    formats = (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    )
    for fmt in formats:
        try:
            return int(datetime.strptime(value, fmt).timestamp() * 1000)
        except ValueError:
            continue
    raise ValueError(
        f"无法解析时间 {text!r}，支持 YYYY-MM-DD 或 'YYYY-MM-DD HH:MM[:SS]'"
    )


def _format_scalar(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return ", ".join(f"{k}={_format_scalar(v)}" for k, v in value.items())
    return str(value)


def format_text(report: dict[str, Any], indent: int = 0) -> str:
    """把报告渲染成缩进文本；只展开 dict/list，标量行内拼接。"""
    lines: list[str] = []
    pad = "  " * indent
    for key, value in report.items():
        if isinstance(value, dict):
            if not value:
                lines.append(f"{pad}{key}: -")
            else:
                lines.append(f"{pad}{key}:")
                lines.append(format_text(value, indent + 1))
        elif isinstance(value, list):
            lines.append(f"{pad}{key}: {_format_scalar(value)}")
        else:
            lines.append(f"{pad}{key}: {_format_scalar(value)}")
    return "\n".join(lines)
