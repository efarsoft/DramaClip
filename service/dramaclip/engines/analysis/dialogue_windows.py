"""ASR/OCR 文本时间轴的统一区间几何。

满混音短剧里的能量阈值不能可靠回答“人物何时在说话”，而 ASR 句段与 OCR 字幕条
是主流程已经产出的两类文本时间证据。规划停顿、导出压底和字幕保护都需要同一套
清洗/合并口径，因此放在分析引擎层，避免 narration 与 exporter 各写一份。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from dramaclip.engines.analysis.models import SpeechZone


def coerce_spans(items: Any) -> list[tuple[float, float]]:
    """把对象/dict/二元组区间整理为有效、升序且合并重叠后的 ``(start, end)``。

    坏对象、缺字段、负时长与无法转浮点的条目逐条跳过；调用方传入已解析模型时仍
    保持宽容，因为旧数据或测试替身可能缺字段。
    """
    spans: list[tuple[float, float]] = []
    for item in items or []:
        try:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                start, end = float(item[0]), float(item[1])
            elif isinstance(item, Mapping):
                start, end = float(item["start"]), float(item["end"])
            else:
                start, end = float(item.start), float(item.end)
            start = max(0.0, start)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if end > start:
            spans.append((start, end))

    spans.sort()
    merged: list[list[float]] = []
    for start, end in spans:
        if not merged or start > merged[-1][1] + 1e-6:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def merge_span_groups(*groups: Any) -> list[tuple[float, float]]:
    """合并多组时间区间；每组可以是模型、dict 或二元组。"""
    spans: list[tuple[float, float]] = []
    for group in groups:
        spans.extend(coerce_spans(group))
    return coerce_spans(spans)


def timed_spans_from_json(raw: Any) -> list[tuple[float, float]]:
    """解析落库 JSON 字符串或已解析列表；坏 JSON/非列表/坏条目均降级为空。"""
    if not raw:
        return []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return []
    return coerce_spans(items if isinstance(items, list) else [])


def gap_spans(spans: Iterable[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    """首段之前与相邻区间之间的空隙；不补最后一个区间之后的尾部空隙。"""
    ordered = coerce_spans(spans)
    if not ordered:
        return ()

    gaps: list[tuple[float, float]] = []
    if ordered[0][0] > 1e-6:
        gaps.append((0.0, ordered[0][0]))
    for (_, previous_end), (next_start, _) in zip(
        ordered, ordered[1:], strict=False
    ):
        if next_start - previous_end > 1e-6:
            gaps.append((previous_end, next_start))
    return tuple(gaps)


def as_speech_zones(spans: Iterable[tuple[float, float]]) -> list[SpeechZone]:
    """转换为导出层使用的最小 ``SpeechZone`` 形状。"""
    return [SpeechZone(start=start, end=end) for start, end in coerce_spans(spans)]
