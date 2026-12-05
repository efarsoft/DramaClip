"""说话人聚类的单一实现：主进程与隔离 worker 共用。

本模块只依赖 numpy/sklearn，不 import dramaclip 业务模块；worker 在包源码不可用时
从同目录兄弟文件加载同一份实现，避免主进程与 worker 手工镜像参数和算法。
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

_LOGGER = logging.getLogger(__name__)

_FUNASR_MIN_EMBEDDINGS = 20
_AUTO_K_MAX = 5
_AUTO_K_MIN_STABILITY = 0.45
_AUTO_K_MIN_SILHOUETTE = 0.15
_AUTO_K_MAX_CENTROID_COS = 0.85
_AUTO_K_MIN_SHARE = 0.08
_AUTO_K_MIN_SIZE = 2
_AUTO_K_ABSORB_SHARE = 0.12
_AUTO_K_SAMPLE = 300
_AUTO_K_TRIALS = 3
_AUTO_K_TIE = 0.03
_AUTO_K_MAX_EMBEDDINGS = 1500


def _relabel_by_size(labels: Any) -> Any:
    """簇号按人数从多到少重排成 0..m-1。"""
    values, counts = np.unique(labels, return_counts=True)
    order = [int(value) for value in values[np.argsort(-counts, kind="stable")]]
    remap = {old: new for new, old in enumerate(order)}
    return np.array([remap[int(label)] for label in labels], dtype="int")


def _stability(X: Any, k: int, spectral: Any, rng: Any) -> tuple[float, Any | None]:
    """全量分簇 vs 80% 子集分簇的 ARI 一致性，并返回全量标签。"""
    from sklearn.metrics import adjusted_rand_score

    n = int(X.shape[0])
    try:
        full = np.asarray(spectral(X, k))
    except Exception:  # noqa: BLE001 - 单档 k 失败不拖累其它档
        return 0.0, None
    if full.shape[0] != n or len(np.unique(full)) < 2:
        return 0.0, None
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_MIN_SHARE)))
    if int(np.unique(full, return_counts=True)[1].min()) < floor:
        return 0.0, None
    scores: list[float] = []
    for _ in range(_AUTO_K_TRIALS):
        idx = rng.choice(n, min(n, max(int(n * 0.8), 2 * k)), replace=False)
        try:
            sub = np.asarray(spectral(X[idx], k))
        except Exception:  # noqa: BLE001
            continue
        if sub.shape[0] != len(idx) or len(np.unique(sub)) < 2:
            continue
        scores.append(float(adjusted_rand_score(full[idx], sub)))
    if not scores:
        return 0.0, None
    return float(np.mean(scores)), full


def _silhouette(X: Any, labels: Any) -> float:
    from sklearn.metrics import silhouette_score

    try:
        return float(silhouette_score(X, labels, metric="cosine"))
    except Exception:  # noqa: BLE001
        return -1.0


def _min_centroid_cos(X: Any, labels: Any) -> float:
    """簇心两两余弦的最小值。"""
    values = np.unique(labels)
    if len(values) < 2:
        return 1.0
    centroids = np.vstack([X[labels == value].mean(axis=0) for value in values])
    norms = np.linalg.norm(centroids, axis=1, keepdims=True)
    centroids = centroids / np.maximum(norms, 1e-8)
    similarity = centroids @ centroids.T
    upper = similarity[np.triu_indices(len(values), k=1)]
    return float(upper.min())


def _absorb_small(X: Any, labels: Any) -> Any | None:
    """把占比过小的簇并回最像的大簇；只剩一簇时返回 None。"""
    n = int(X.shape[0])
    values, counts = np.unique(labels, return_counts=True)
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_ABSORB_SHARE)))
    major = [int(value) for value, count in zip(values, counts, strict=True) if count >= floor]
    if len(major) == len(values):
        return labels
    if len(major) < 2:
        return None
    centroids = {value: X[labels == value].mean(axis=0) for value in major}
    for value, centroid in centroids.items():
        centroids[value] = centroid / max(float(np.linalg.norm(centroid)), 1e-8)
    out = np.array(labels, dtype="int")
    for index in np.nonzero(~np.isin(labels, major))[0]:
        vector = X[index] / max(float(np.linalg.norm(X[index])), 1e-8)
        out[index] = max(major, key=lambda value: float(vector @ centroids[value]))
    return out


def _auto_k_labels(X: Any, spectral: Any) -> Any | None:
    """在 k=2..K 中选跨子样本稳定、簇间可分的档位。"""
    n = int(X.shape[0])
    rng = np.random.default_rng(0)
    k_max = min(_AUTO_K_MAX, n // 3)
    if k_max < 2:
        return None
    sample = X
    if n > _AUTO_K_SAMPLE:
        sample = X[np.sort(rng.choice(n, _AUTO_K_SAMPLE, replace=False))]
    candidates: list[tuple[float, int]] = []
    for k in range(2, k_max + 1):
        score, labels = _stability(sample, k, spectral, rng)
        if labels is None or score < _AUTO_K_MIN_STABILITY:
            continue
        silhouette = _silhouette(sample, labels)
        if silhouette < _AUTO_K_MIN_SILHOUETTE:
            continue
        if _min_centroid_cos(sample, labels) > _AUTO_K_MAX_CENTROID_COS:
            continue
        candidates.append((silhouette, k))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1]))
    best = candidates[0]
    for score, k in candidates[1:]:
        if score > best[0] - _AUTO_K_TIE:
            best = (max(best[0], score), k)
    try:
        labels = np.asarray(spectral(X, best[1]))
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("自动估人数后聚类失败：%s", exc)
        return None
    if labels.shape[0] != n or len(np.unique(labels)) < 2:
        return None
    labels = _absorb_small(X, labels)
    if labels is None:
        return None
    return _relabel_by_size(labels)


class SmallSampleClustering:
    """funasr cb_model 包装：绕开 <20 条全判一人与自动模式合并塌缩。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __call__(self, X: Any, oracle_num: int | None = None) -> Any:
        n = int(X.shape[0])
        if n < 2:
            return np.zeros(n, dtype="int")
        try:
            if oracle_num is not None and oracle_num > 0:
                return self._inner.kmeans_cluster(X, min(int(oracle_num), n))
            if n <= _AUTO_K_MAX_EMBEDDINGS:
                labels = _auto_k_labels(X, self._inner.spectral_cluster)
                if labels is not None:
                    return labels
        except Exception as exc:  # noqa: BLE001 - 聚类失败不能拖死转写
            _LOGGER.warning("说话人聚类失败，回退单一说话人：%s", exc)
            return np.zeros(n, dtype="int")
        return self._inner(X, oracle_num=oracle_num)


def install_small_sample_clustering(model: Any) -> bool:
    """安装共享聚类包装；模型没有可用后端时返回 False。"""
    inner = getattr(model, "cb_model", None)
    if not callable(inner) or not (
        hasattr(inner, "spectral_cluster") and hasattr(inner, "kmeans_cluster")
    ):
        return False
    model.cb_model = SmallSampleClustering(inner)
    return True
