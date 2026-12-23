"""取材重叠度量：两条方案共用了多少秒的同一批画面。
"""

from __future__ import annotations

from dramaclip.engines.narration.models import PlanData

# 规格 §4.3：规划层超阈值只警告保留并在卡面标注；自动导出层可另设成本前软闸。
# 不是用户设置项——阈值口径变更属于规格调整。
OVERLAP_LIMIT = 0.60

# episode_id → 已合并的升序区间列表
Spans = dict[str, list[tuple[float, float]]]


def source_spans(plan: PlanData) -> Spans:
    """方案取材 → 每集的**已合并**区间列表（升序、互不重叠）。
    """
    grouped: dict[str, list[tuple[float, float]]] = {}
    for segment in plan.timeline:
        if segment.end <= segment.start:
            continue
        grouped.setdefault(segment.episode_id, []).append((segment.start, segment.end))
    return {episode_id: _merge(spans) for episode_id, spans in grouped.items()}


def overlap(left: PlanData, right: PlanData) -> float:
    """Jaccard：共用秒数 / 两者并集秒数。0=取材全异，1=同一部片。
    """
    a = source_spans(left)
    b = source_spans(right)
    shared = _intersect(a, b)
    union = _total(a) + _total(b) - shared
    if union <= 0:
        return 0.0
    return shared / union


def union_spans(left: Spans, right: Spans) -> Spans:
    """合并两组按集区间，供跨多条历史方案累计避重窗口。"""
    merged: Spans = {episode_id: list(spans) for episode_id, spans in left.items()}
    for episode_id, spans in right.items():
        merged[episode_id] = _merge(merged.get(episode_id, []) + list(spans))
    return merged


def window_overlap_ratio(
    history: Spans, episode_id: str, start: float, end: float
) -> float:
    """单个候选窗与历史取材的交集占本窗时长比例。

    不用整方案 Jaccard：选材阶段要逐窗降权/过滤，分母应是候选窗自身长度。
    """
    duration = end - start
    if duration <= 0:
        return 0.0
    shared = _intersect(
        {episode_id: [(start, end)]},
        {episode_id: history.get(episode_id, [])},
    )
    return min(1.0, shared / duration)


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _total(spans: Spans) -> float:
    return sum(end - start for group in spans.values() for start, end in group)


def _intersect(left: Spans, right: Spans) -> float:
    """两组已合并区间的交集秒数：逐集双指针，两侧各自有序故线性。"""
    shared = 0.0
    for episode_id, a in left.items():
        b = right.get(episode_id)
        if not b:
            continue
        i = 0
        j = 0
        while i < len(a) and j < len(b):
            start = max(a[i][0], b[j][0])
            end = min(a[i][1], b[j][1])
            if end > start:
                shared += end - start
            if a[i][1] < b[j][1]:
                i += 1
            else:
                j += 1
    return shared
