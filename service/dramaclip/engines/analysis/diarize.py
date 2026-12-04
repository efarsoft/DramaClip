"""说话人聚类：funasr sentence_info → 句级段说话人归属。

自 transcriber.py 拆出（拆分专项）：聚类是 ASR 后处理的独立环节——输入是
funasr 原始输出（sentence_info），输出是句级段的 speaker 标签（角色A/B…）。
被 ParaformerEngine 调用；测试经 `transcriber._assign_speakers` /
`transcriber._spk_spans` 直呼（transcriber.py 用 `as` re-export 保持兼容）。
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from dramaclip.engines.analysis.models import AsrSegment

_LOGGER = logging.getLogger(__name__)

# funasr 1.4.16 的聚类后端有一条硬门槛：嵌入不足 20 条时全员判 0 号说话人，
# 连 preset_spk_num 都被忽略（funasr/models/campplus/cluster_backend.py 的
# `if X.shape[0] < 20: return np.zeros(...)`）。嵌入按 0.75s 步进提取——VAD
# 检出的语音不足约 15 秒就触发：重 BGM 的微短剧集 VAD 检出语音骤减，正是
# 这个形状（0.2.5 装测实锤「多人全识别为角色A、指定人数也无效」）。
_FUNASR_MIN_EMBEDDINGS = 20

# 自动估人数的搜索上界：微短剧一集里说话人很少超过 5 个，再往上多是噪声碎簇。
_AUTO_K_MAX = 5

# 自动估人数的判据一：把一个 k 的分簇结果与「只用 80% 嵌入重聚一次」的结果
# 对齐，用调整兰德指数（ARI）量一致性。真有两个声音时两次都落到同一刀（ARI≈1）；
# 单团嵌入被硬切两半时切面随样本漂移（ARI 0.1~0.3）。
#
# 阈值定在 0.45 而不是 0.75：合成干净团训时 ARI 稳在 1.0，但实机（重 BGM 的
# 微短剧、句级嵌入）两说话人的 ARI 只有 0.3~0.6——0.75 那一档在真实素材上
# 一档都不放过，结果是退回单说话人（实机 10 集里 7 集全「角色A」）。判据二
# 的轮廓系数门槛负责挡住「只是把一团切碎」的假分簇。
_AUTO_K_MIN_STABILITY = 0.45
# 判据二：余弦轮廓系数下限。切碎的一团轮廓系数很低（0.1 上下），真两人在
# 0.2~0.5。两条都过才算「分出来了」。
_AUTO_K_MIN_SILHOUETTE = 0.15
# 判据三：两个簇心余弦的上限。同一个人被切成两半时簇心几乎重合（≥0.9），
# 「两半都是同一人」不该算成两个角色。
_AUTO_K_MAX_CENTROID_COS = 0.85
# 稳定性在固定规模样本上估计即可（结构不随抽样改变），成本因此不随集长膨胀。
_AUTO_K_SAMPLE = 300
_AUTO_K_TRIALS = 3
# 同分容差：三团数据在 k=2 与 k=3 上同样稳定，取更大的 k（3 团不该合成 2）。
_AUTO_K_TIE = 0.03

# 多 k 选优要跑 O(K) 次特征分解，规模大到这个量级就交回 funasr 原路径
# （它走 UMAP+HDBSCAN，不做 N×N 全矩阵分解）。
_AUTO_K_MAX_EMBEDDINGS = 1500

# 最小簇占比：句级嵌入里偶发的一两句被 BGM 带偏就会自成一小簇，切成「一个人
# 只说了一句话」的假角色（实机第 4 集：5 个角色里三个各 1 条）。小簇不认它稳。
_AUTO_K_MIN_SHARE = 0.08
_AUTO_K_MIN_SIZE = 2
# 小于这个占比的簇不是「说话少的人」，是被 BGM 带偏的零星几句：并回最近的大簇。
_AUTO_K_ABSORB_SHARE = 0.12


def _relabel_by_size(labels: Any) -> Any:
    """簇号按人数从多到少重排成 0..m-1：角色A 永远是说话最多的那个人。"""
    values, counts = np.unique(labels, return_counts=True)
    order = [int(value) for value in values[np.argsort(-counts, kind="stable")]]
    remap = {old: new for new, old in enumerate(order)}
    return np.array([remap[int(label)] for label in labels], dtype="int")


def _stability(X: Any, k: int, spectral: Any, rng: Any) -> tuple[float, Any | None]:
    """全量分簇 vs 80% 子集分簇的一致性（ARI 均值），顺带把全量标签带出去。

    子集分出来的标签只跟全量标签在子集那几行上对齐比较——两者用的是同一批
    嵌入的嵌套样本，能比；谱聚类没有 predict，这是它能做的唯一一致性检验。
    """
    from sklearn.metrics import adjusted_rand_score

    n = int(X.shape[0])
    try:
        full = np.asarray(spectral(X, k))
    except Exception:  # noqa: BLE001 - 单档 k 失败不拖累其它档
        return 0.0, None
    if full.shape[0] != n or len(np.unique(full)) < 2:
        return 0.0, None
    # 有人只占一两条：句级嵌入被 BGM 带偏的一两句会自成小簇，不能当角色。
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_MIN_SHARE)))
    if int(np.unique(full, return_counts=True)[1].min()) < floor:
        return 0.0, None
    scores: list[float] = []
    for _ in range(_AUTO_K_TRIALS):
        # 子样本要装得下两个「每人」，否则一致性没有信息量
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
    """余弦距离轮廓系数：簇内紧凑、簇间分开的分值高（切过头会掉下来）。"""
    from sklearn.metrics import silhouette_score

    try:
        return float(silhouette_score(X, labels, metric="cosine"))
    except Exception:  # noqa: BLE001 - 样本太少/单一标签都会抛，按不可用处理
        return -1.0


def _min_centroid_cos(X: Any, labels: Any) -> float:
    """簇心两两余弦的最小值：越小越是两个不同的人。

    同一个人被切成两半时两簇心几乎重合（实机同一声音 ≥0.9），真两个角色通常
    在 0.2~0.6。这里只当闸门用（不像 funasr 那样据此强行合并，合并正是原来
    塌缩成单角色的元凶）。
    """
    values = np.unique(labels)
    if len(values) < 2:
        return 1.0
    centroids = np.vstack([X[labels == value].mean(axis=0) for value in values])
    norms = np.linalg.norm(centroids, axis=1, keepdims=True)
    centroids = centroids / np.maximum(norms, 1e-8)
    similarity = centroids @ centroids.T
    upper = similarity[np.triu_indices(len(values), k=1)]
    return float(upper.min())


def _auto_k_labels(X: Any, spectral: Any) -> Any | None:
    """自动估人数：k=2..K 各聚一次，选跨子样本最稳的一档，再对全量聚一次。

    funasr 自带的自动模式是「谱聚类 + 0.78 余弦合并且循环合并」——重 BGM 的
    微短剧里各簇中心都含同一段音乐，相似度全在 0.78 之上，合并到最后只剩一簇
    （实机：10 集全片「角色A」）。这里换掉的是**合并**这一步：候选 k 各出一份
    标签，让数据自己选；没有哪一档稳得住，就承认分不开。
    """
    n = int(X.shape[0])
    rng = np.random.default_rng(0)
    # 每个人至少要三条嵌入才谈得上「稳」：n=6 就只试 k=2，否则子样本里每个簇
    # 只剩一条，一致性检验退化成必然通过（假角色就是这么来的）。
    k_max = min(_AUTO_K_MAX, n // 3)
    if k_max < 2:
        return None
    # 稳定性只在固定规模样本上估：结构不随抽样变，成本不随集长膨胀。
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
    # 在「稳得住」的几档里按轮廓系数挑一个：稳定性只回答「这刀切得对不对」，
    # 不回答「该切几刀」——多补一刀总能同样稳，只看它就会越切越碎（实机第 2
    # 集被切出 4 个角色、其中两个各只有 1~3 句）。轮廓系数按余弦距离算，人少
    # 料碎的簇分值自然更低。差距在容差内时取更大的 k：三团数据在 k=2 上也很稳。
    candidates.sort(key=lambda item: (-item[0], -item[1]))
    best = candidates[0]
    for score, k in candidates[1:]:
        if score > best[0] - _AUTO_K_TIE:
            best = (max(best[0], score), k)
    best_k = best[1]
    try:
        labels = np.asarray(spectral(X, best_k))
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("自动估人数后聚类失败：%s", exc)
        return None
    if labels.shape[0] != n or len(np.unique(labels)) < 2:
        return None
    labels = _absorb_small(X, labels)
    if labels is None:
        return None
    return _relabel_by_size(labels)


def _absorb_small(X: Any, labels: Any) -> Any | None:
    """把占比过小的簇并回最像的大簇；只剩一簇时返回 None（承认只有一个说话人）。

    BGM 带偏的个别句子会自立门户，切出「只说过一句话的角色」（实机第 9 集 8 段
    5 个角色、全是 1~3 句）。真角色一集里总要说上几句，小簇按余弦并回最近的簇，
    既不丢句子也不造人。
    """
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
        best = max(major, key=lambda value: float(vector @ centroids[value]))
        out[index] = best
    return out


class _SmallSampleClustering:
    """cb_model 包装：两条路都不吃 funasr 的「<20 条全判一人」与自动合并。

    指定人数（`asr.num_speakers`）时用 funasr 自带的 KMeans 直聚 k 簇——
    数学上两条嵌入也能聚，门槛对它毫无必要。自动估人数时走 `_auto_k_labels`
    多 k 选优、**不做** 0.78 余弦合并：BGM 把嵌入推得彼此相似时，那一步合并
    会把仅有的几簇抹成一个，正是要修的塌缩。分不开就回单一说话人（与原行为
    一致：转写不受影响，只是没有分声）。
    """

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
        except Exception as exc:  # noqa: BLE001 - 聚类炸了不能拖死整段转写
            _LOGGER.warning("说话人聚类失败，回退单一说话人：%s", exc)
            return np.zeros(n, dtype="int")
        # 分不开，或样本大到不适合全矩阵分解：交回原路径。
        return self._inner(X, oracle_num=oracle_num)


def install_small_sample_clustering(model: Any) -> bool:
    """给 funasr AutoModel 换上小样本可用的聚类后端；返回是否装上。

    模型没有聚类后端（未挂 spk）或形状不对时不装。funasr 内部只把 cb_model
    当 callable 用（说话人聚类是唯一调用点），换包装安全；测试桩没有它也不受影响。
    """
    inner = getattr(model, "cb_model", None)
    if not callable(inner) or not (
        hasattr(inner, "spectral_cluster") and hasattr(inner, "kmeans_cluster")
    ):
        return False
    model.cb_model = _SmallSampleClustering(inner)
    return True


def _spk_spans(raw: list[Any]) -> list[tuple[float, float, int]]:
    """从 funasr 输出收集说话人区间 [(start_s, end_s, 簇id)]（sentence_info，ms 单位）。

    没启用分离时 raw 里没有 sentence_info，返回空表——调用方据此跳过归属。
    """
    spans: list[tuple[float, float, int]] = []
    for item in raw:
        for sentence in item.get("sentence_info") or []:
            try:
                start = float(sentence["start"]) / 1000
                end = float(sentence["end"]) / 1000
                label = int(sentence["spk"])
            except (KeyError, TypeError, ValueError):
                continue  # 缺字段的条目跳过，不编造归属
            if end > start:
                spans.append((start, end, label))
    return spans


def global_labels(embeddings: Any, spectral: Any) -> Any:
    """全片嵌入 → 全局说话人标签（自动估人数；分不开就全员一个说话人）。

    停顿切分把一集切成十几个片段，每片各聚一次（2~7 条嵌入）时角色号互不可比；
    片段只负责文本与时间轴，说话人身份必须在全片嵌入上一次定完。
    """
    labels = _auto_k_labels(embeddings, spectral)
    if labels is None:
        return np.zeros(int(embeddings.shape[0]), dtype="int")
    return labels


def _assign_speakers(
    segments: list[AsrSegment], spans: list[tuple[float, float, int]]
) -> list[AsrSegment]:
    """句级段按重叠时长多数归属说话人：一段话里的字属谁，看谁的声音盖的时间长。

    与任何区间都不重叠的段（纯静音误检等）speaker 保持 None——量不到的不编。
    簇号先按总时长压成连续编号（说话最多的那个是角色A）：聚类产出的 id 会跳号
    （0、2），直接映射会出现「角色A、角色C」而 B 缺席，看着像漏识别了一个人。
    """
    weights: dict[int, float] = {}
    first_seen: dict[int, float] = {}
    for start, end, label in spans:
        weights[label] = weights.get(label, 0.0) + (end - start)
        first_seen[label] = min(first_seen.get(label, start), start)
    # 说话最多的排前面；时长打平时先出场的那个是角色A（标签顺序要可预期，
    # 否则同一集两次分析会给同一个人不同的字母）。时长四舍五入到毫秒再比：
    # 0.3×3 的浮点累加会差 1e-16，足以让「打平」变成假的高低。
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
    """簇 id → 界面可读标签：角色A/角色B…（id 是聚类产物，不代表真实姓名）。"""
    if 0 <= label < 26:
        return f"角色{chr(ord('A') + label)}"
    return f"角色{label + 1}"
