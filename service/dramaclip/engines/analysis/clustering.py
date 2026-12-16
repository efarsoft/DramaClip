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
# 一个人占了九成以上时稳定性指标失效（旁人剩两三句，抽样怎么摆都不稳），
# 这一档改看轮廓，门槛比常规的 0.15 高，免得把一团噪声也认成两个人。
_AUTO_K_DOMINANT_SHARE = 0.90
_AUTO_K_DOMINANT_SILHOUETTE = 0.30
# 小簇与所有大簇的最大余弦低于这条线＝声纹上就是另一个人，不按占比并掉。
# 跨人余弦实测 0.01~0.26，同人 0.39~0.67，取 0.30 分界。
_AUTO_K_KEEP_SMALL_COS = 0.30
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
    # 只要求「每条至少 2 条」，不按 8% 占比先砍小簇——一个人说九成、旁人两三
    # 句的片子里，那小簇正是要发现的对象，按占比砍掉等于提前决定「全员一人」
    # （164 秒片实测：3 条的小簇被 round(101*0.08)=8 挡在门外，各档稳定性全
    # 直接返回 None，上层看到的 0.000 其实是「没算」而不是「算出来不稳」）。
    floor = _AUTO_K_MIN_SIZE
    if int(np.unique(full, return_counts=True)[1].min()) < floor:
        return 0.0, None
    scores: list[float] = []
    for _ in range(_AUTO_K_TRIALS):
        # 分层抽样：按全量标签每簇各抽 80%、每簇至少留 1 条。均匀抽会把
        # 只有 3 条的旁白簇整簇抽掉，子集少一类人 → 与全量比 ARI 恒为 0，
        # 于是「一个人说了九成、另几句是旁人」的片子被判成全员一人
        # （164 秒那片刻度实测：k=2 分布 [98,3]，稳定性三档全是 0.000）。
        picked: list[Any] = []
        for cluster in np.unique(full):
            members = np.flatnonzero(full == cluster)
            keep = min(len(members), max(1, int(round(len(members) * 0.8))))
            picked.append(rng.choice(members, keep, replace=False))
        idx = np.sort(np.concatenate(picked))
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
    """把占比过小的簇并回最像的大簇；只剩一簇时返回 None。

    例外：声纹上明显独立的小簇不并。164 秒那片实测——一个人说九成、旁人只有
    三句，那三句与主簇的余弦远低于同人区间（同人 0.39+，跨人 0.01~0.26），
    按占比并掉就变成「全员一人」，旁白/对手全丢。
    """
    n = int(X.shape[0])
    values, counts = np.unique(labels, return_counts=True)
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_ABSORB_SHARE)))
    major = [int(value) for value, count in zip(values, counts, strict=True) if count >= floor]
    centroids = {
        value: X[labels == value].mean(axis=0) for value in major
    }
    for value, centroid in centroids.items():
        centroids[value] = centroid / max(float(np.linalg.norm(centroid)), 1e-8)
    keep = list(major)
    for value, _count in zip(values, counts, strict=True):
        value = int(value)
        if value in centroids:
            continue
        small = X[labels == value].mean(axis=0)
        small = small / max(float(np.linalg.norm(small)), 1e-8)
        closest = max((float(small @ centroids[m]) for m in major), default=1.0)
        if closest < _AUTO_K_KEEP_SMALL_COS:
            keep.append(value)
            centroids[value] = small
    if len(keep) < 2:
        return None
    out = np.array(labels, dtype="int")
    for index in np.nonzero(~np.isin(labels, keep))[0]:
        vector = X[index] / max(float(np.linalg.norm(X[index])), 1e-8)
        out[index] = max(keep, key=lambda value: float(vector @ centroids[value]))
    return out


_AUTO_K_SMALL_N = _FUNASR_MIN_EMBEDDINGS  # 小样本区间与 funasr 的 20 条门槛同线


def _small_sample_labels(X: Any, spectral: Any) -> Any | None:
    """小样本（<20 条）不跑稳定性检验，直接按 k=2..4 取轮廓最高的一档。

    为什么：稳定性是「全量 vs 80% 子集」的 ARI，16 条里抽 12 条，抖动本来就大，
    0.45 的门槛几乎必挂——一挂就退回「全片一个说话人」，而声纹明明分得开
    （28 秒切片实测：同人余弦 0.39~0.67，跨人 0.01~0.26）。簇心余弦和最小簇
    占比仍然把关：真分不开的一团照样返回 None，不吃这个放宽。

    k 上限给到 4 而不是 3：短切片里常有一个只喊一两声的孩子，判成 3 人会把
    童声并进妈妈（28 秒片实测：k=3 轮廓 0.200，k=4 轮廓 0.253，孩子那两句
    与妈妈本人的余弦只有 0.130——本该分得开，是 k 给少了才并进去）。
    """
    n = int(X.shape[0])
    candidates: list[tuple[float, int, Any]] = []
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_MIN_SHARE)))
    for k in range(2, min(_AUTO_K_MAX, n // 2 + 1)):
        try:
            labels = np.asarray(spectral(X, k))
        except Exception:  # noqa: BLE001 - 单档失败不拖累其它档
            continue
        if labels.shape[0] != n or len(np.unique(labels)) < 2:
            continue
        if int(np.unique(labels, return_counts=True)[1].min()) < floor:
            continue
        if _min_centroid_cos(X, labels) > _AUTO_K_MAX_CENTROID_COS:
            continue
        score = _silhouette(X, labels)
        if score < 0.0:  # 比随机分还差：不认这档
            continue
        candidates.append((score, k, labels))
    if not candidates:
        return None
    best = max(score for score, _k, _labels in candidates)
    # 轮廓接近时取人数多的那档：宁可多分一个角色，也不要塌回「全片一个人」
    near = [item for item in candidates if item[0] >= best - _AUTO_K_TIE]
    return max(near, key=lambda item: item[1])[2]


def _auto_k_labels(X: Any, spectral: Any) -> Any | None:
    """在 k=2..K 中选跨子样本稳定、簇间可分的档位。"""
    n = int(X.shape[0])
    if n < _AUTO_K_SMALL_N:
        labels = _small_sample_labels(X, spectral)
        if labels is None:
            return None
        labels = _absorb_small(X, labels)
        if labels is None:
            return None
        return _relabel_by_size(labels)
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
        if labels is None:
            continue
        counts = np.unique(labels, return_counts=True)[1]
        share = float(counts.max()) / float(counts.sum())
        silhouette = _silhouette(sample, labels)
        if score < _AUTO_K_MIN_STABILITY:
            # 一个人说了九成：旁人只剩两三句，子样本里怎么摆都不稳，ARI 天然
            # 低——这个指标在这一档失效。改看轮廓，门槛提到 0.30 防误判。
            if share < _AUTO_K_DOMINANT_SHARE or silhouette < _AUTO_K_DOMINANT_SILHOUETTE:
                continue
        elif silhouette < _AUTO_K_MIN_SILHOUETTE:
            continue
        if _min_centroid_cos(sample, labels) > _AUTO_K_MAX_CENTROID_COS:
            continue
        candidates.append((silhouette, k))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1]))
    best = candidates[0]
    for score, k in candidates[1:]:
        # 排序已保证后面的分数不高于 best，这里只处理「轮廓接近」的并列：
        # 取人数多的那档。原来是 max(best[0], score) 配后面的 k，等于把人数
        # 换成更小的那个，与注释说的反过来（116 秒片实测：k=3 轮廓 0.184、
        # k=2 轮廓 0.176，本该选 3 人，结果选成 2 人）。
        if score > best[0] - _AUTO_K_TIE and k > best[1]:
            best = (best[0], k)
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
