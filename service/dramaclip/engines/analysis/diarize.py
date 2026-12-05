"""说话人聚类：funasr sentence_info → 句级段说话人归属。

聚类算法与参数集中在 analysis/clustering.py，主进程和隔离 worker 共用同一份实现；
本模块只保留 funasr 结果解析、全局标签入口和句级归属逻辑。
"""

from __future__ import annotations

from typing import Any

import numpy as np

from dramaclip.engines.analysis.clustering import (
    _AUTO_K_MAX_EMBEDDINGS as _AUTO_K_MAX_EMBEDDINGS,
)
from dramaclip.engines.analysis.clustering import (
    _FUNASR_MIN_EMBEDDINGS as _FUNASR_MIN_EMBEDDINGS,
)
from dramaclip.engines.analysis.clustering import (
    SmallSampleClustering as _SmallSampleClustering,
)
from dramaclip.engines.analysis.clustering import (
    _absorb_small as _absorb_small,
)
from dramaclip.engines.analysis.clustering import (
    _auto_k_labels as _auto_k_labels,
)
from dramaclip.engines.analysis.clustering import (
    _min_centroid_cos as _min_centroid_cos,
)
from dramaclip.engines.analysis.clustering import (
    _relabel_by_size as _relabel_by_size,
)
from dramaclip.engines.analysis.clustering import (
    _silhouette as _silhouette,
)
from dramaclip.engines.analysis.clustering import (
    _stability as _stability,
)
from dramaclip.engines.analysis.clustering import (
    install_small_sample_clustering as install_small_sample_clustering,
)
from dramaclip.engines.analysis.models import AsrSegment

__all__ = [
    "_AUTO_K_MAX_EMBEDDINGS",
    "_FUNASR_MIN_EMBEDDINGS",
    "_SmallSampleClustering",
    "_absorb_small",
    "_auto_k_labels",
    "_min_centroid_cos",
    "_relabel_by_size",
    "_silhouette",
    "_stability",
    "global_labels",
    "install_small_sample_clustering",
]


def _spk_spans(raw: list[Any]) -> list[tuple[float, float, int]]:
    """从 funasr 输出收集说话人区间 [(start_s, end_s, cluster_id)]。"""
    spans: list[tuple[float, float, int]] = []
    for item in raw:
        for sentence in item.get("sentence_info") or []:
            try:
                start = float(sentence["start"]) / 1000
                end = float(sentence["end"]) / 1000
                label = int(sentence["spk"])
            except (KeyError, TypeError, ValueError):
                continue
            if end > start:
                spans.append((start, end, label))
    return spans


def global_labels(embeddings: Any, spectral: Any) -> Any:
    """全片嵌入 → 全局说话人标签；分不开时全员一个说话人。"""
    labels = _auto_k_labels(embeddings, spectral)
    if labels is None:
        return np.zeros(int(embeddings.shape[0]), dtype="int")
    return labels


def _assign_speakers(
    segments: list[AsrSegment], spans: list[tuple[float, float, int]]
) -> list[AsrSegment]:
    """句级段按重叠时长多数归属说话人，并按时长/首次出现稳定编号。"""
    weights: dict[int, float] = {}
    first_seen: dict[int, float] = {}
    for start, end, label in spans:
        weights[label] = weights.get(label, 0.0) + (end - start)
        first_seen[label] = min(first_seen.get(label, start), start)
    compact = {
        label: index
        for index, label in enumerate(
            sorted(weights, key=lambda key: (-round(weights[key], 3), first_seen[key]))
        )
    }
    out: list[AsrSegment] = []
    for seg in segments:
        totals: dict[int, float] = {}
        for start, end, label in spans:
            overlap = min(seg.end, end) - max(seg.start, start)
            if overlap > 0:
                totals[label] = totals.get(label, 0.0) + overlap
        if not totals:
            out.append(seg)
            continue
        winner = max(totals, key=lambda label: totals[label])
        out.append(
            AsrSegment(
                start=seg.start,
                end=seg.end,
                text=seg.text,
                speaker=_speaker_label(compact.get(winner, winner)),
                emotion=seg.emotion,
                words=seg.words,
                source=seg.source,
            )
        )
    return out


def _speaker_label(label: int) -> str:
    """簇 id → 界面可读标签：角色A/角色B…"""
    if 0 <= label < 26:
        return f"角色{chr(ord('A') + label)}"
    return f"角色{label + 1}"
