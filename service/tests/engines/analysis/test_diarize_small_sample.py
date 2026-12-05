"""说话人聚类：funasr「<20 条全判一人」门槛 + 自动模式 0.78 合并塌缩的修复。

两条实机形状：（1）重 BGM 的微短剧集 VAD 检出语音不足 ~15 秒 → 嵌入不到 20 条
→ funasr 1.4.16 直接全员判 0 号（角色A），连指定人数都被忽略；（2）嵌入够多时
自动模式走「谱聚类 + 0.78 余弦合并且循环合并」，BGM 让各簇中心互相都过阈值 →
合并成一个，同样全片「角色A」。前者靠指定人数走 KMeans，后者靠多 k 选优。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from dramaclip.engines.analysis import diarize
from dramaclip.engines.analysis.diarize import (
    _SmallSampleClustering,
    install_small_sample_clustering,
)
from dramaclip.engines.tts.workers import funasr_worker


class _Backend:
    """记录调用并按预设返回的聚类后端替身（父类路径：__call__ 即 funasr 原路径）。"""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[int, int | None]] = []
        self._result = result

    def __call__(self, X: Any, oracle_num: int | None = None) -> Any:
        self.calls.append((int(X.shape[0]), oracle_num))
        return self._result if self._result is not None else np.zeros(int(X.shape[0]), "int")

    kmeans_cluster = __call__
    spectral_cluster = __call__


class _SplitBackend(_Backend):
    """真聚类的后端替身：spectral_cluster 用 KMeans 按 k 切，模拟可分的嵌入。"""

    def __call__(self, X: Any, oracle_num: int | None = None) -> Any:
        self.calls.append((int(X.shape[0]), oracle_num))
        return np.zeros(int(X.shape[0]), "int")  # funasr 自动模式的塌缩结果

    def spectral_cluster(self, X: Any, oracle_num: int | None = None) -> Any:
        from sklearn.cluster import KMeans

        k = int(oracle_num or 2)
        return KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(X)

    kmeans_cluster = __call__


def _X(n: int) -> Any:
    return np.zeros((n, 4))


def _blobs(sizes: list[int], *, spread: float = 12.0) -> Any:
    """互不重叠的簇：每个簇一个方向，簇内只加一点噪声。"""
    rng = np.random.default_rng(7)
    rows = []
    for index, size in enumerate(sizes):
        center = np.zeros(8)
        center[index] = spread
        rows.append(center + rng.normal(0, 0.3, size=(size, 8)))
    return np.vstack(rows)


def test_auto_mode_separates_two_clean_speakers() -> None:
    """≥20 条自动模式：多 k 选优真的把人分开，不再委托 funasr 合并。"""
    backend = _SplitBackend()
    out = _SmallSampleClustering(backend)(_blobs([25, 20]), oracle_num=None)

    assert backend.calls == [], "自动模式不再落到 funasr 原路径（它的合并会抹平簇）"
    assert len(set(out.tolist())) == 2


def test_auto_mode_relabels_by_population() -> None:
    """簇号按人数从多到少重排：角色A 永远是说话最多的那个人。"""
    out = _SmallSampleClustering(_SplitBackend())(_blobs([30, 10]), oracle_num=None)

    labels = out.tolist()
    assert labels[:30] == [0] * 30 and labels[30:] == [1] * 10


def test_auto_mode_admits_it_cannot_separate() -> None:
    """一团分不开的嵌入：不硬切出假角色B，回原路径（即单一说话人）。"""
    backend = _SplitBackend()
    out = _SmallSampleClustering(backend)(_blobs([40], spread=0.0), oracle_num=None)

    assert len(set(out.tolist())) == 1
    assert backend.calls == [(40, None)], "分不开时交回原路径"


def test_a_set_number_still_bypasses_the_floor() -> None:
    """指定人数：KMeans 直聚，两条嵌入也能分（不吃 20 条门槛）。"""
    inner = _Backend(result=np.array([0, 1, 0, 1]))
    out = _SmallSampleClustering(inner)(_X(4), oracle_num=2)

    assert inner.calls == [(4, 2)] and list(out) == [0, 1, 0, 1]


def test_more_speakers_than_embeddings_clamps() -> None:
    inner = _Backend()
    _SmallSampleClustering(inner)(_X(3), oracle_num=8)

    assert inner.calls == [(3, 3)], "k 被样本数钳住：sklearn 不接受 k>n"


def test_huge_input_takes_the_funasr_path() -> None:
    """规模过大（全矩阵分解太贵）：交回 funasr 的 UMAP+HDBSCAN 路径。"""
    backend = _SplitBackend()
    n = diarize._AUTO_K_MAX_EMBEDDINGS + 1
    _SmallSampleClustering(backend)(_X(n), oracle_num=None)

    assert backend.calls == [(n, None)]


def test_failing_clustering_falls_back_to_single_speaker_not_a_crash() -> None:
    class _Broken:
        def __call__(self, X: Any, oracle_num: int | None = None) -> Any:
            raise RuntimeError("sklearn 缺席")

        kmeans_cluster = __call__

        def spectral_cluster(self, X: Any, oracle_num: int | None = None) -> Any:
            raise RuntimeError("sklearn 缺席")

    out = _SmallSampleClustering(_Broken())(_X(5), oracle_num=2)

    assert list(out) == [0] * 5, "聚类炸了回全零（与旧行为一致）：转写不受影响"


def test_install_wraps_a_backend_and_skips_models_without_one() -> None:
    class _Model:
        def __init__(self) -> None:
            self.cb_model: Any = None

    plain = _Model()
    assert install_small_sample_clustering(plain) is False
    assert plain.cb_model is None, "没挂 spk 的模型：不装也无害"

    shaped = _Model()
    shaped.cb_model = _Backend()
    assert install_small_sample_clustering(shaped) is True
    assert isinstance(shaped.cb_model, _SmallSampleClustering)


def test_engine_wires_the_patch_into_ensure_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """进程内路径：_ensure_model 建完模型必须装兜底（漏接线这条修复就是死码）。"""
    import dramaclip.engines.analysis.asr.paraformer as paraformer_mod
    from dramaclip.engines.analysis.transcriber import ParaformerEngine

    class _FakeAutoModel:
        instances: list[Any] = []

        def __init__(self, model: str, **kw: Any) -> None:
            self.cb_model = _Backend()
            _FakeAutoModel.instances.append(self)

    monkeypatch.setitem(sys.modules, "funasr", type("m", (), {"AutoModel": _FakeAutoModel}))
    monkeypatch.setattr(paraformer_mod, "_inproc_funasr", lambda: _FakeAutoModel)

    spk = tmp_path / "asr" / "campplus"
    spk.mkdir(parents=True)
    engine = ParaformerEngine(models_dir=tmp_path, spk_model_dir=spk)
    engine._ensure_model()

    assert isinstance(_FakeAutoModel.instances[0].cb_model, _SmallSampleClustering)


def test_worker_mirror_matches_the_canonical_semantics() -> None:
    """worker 是独立脚本（venv 里不 import dramaclip）：镜像实现逐分支对拍。"""
    inner = _Backend(result=np.array([1, 0, 1]))

    class _Model:
        cb_model: Any = inner

    model = _Model()
    funasr_worker._install_small_sample_clustering(model)

    assert model.cb_model is not inner, "装上了"
    assert list(model.cb_model(_X(3), oracle_num=2)) == [1, 0, 1]
    assert inner.calls == [(3, 2)]

    bare = _Model()
    bare.cb_model = None
    funasr_worker._install_small_sample_clustering(bare)
    assert bare.cb_model is None


def test_worker_mirror_splits_two_speakers_in_auto_mode() -> None:
    """镜像的自动模式同样多 k 选优：worker 跑的那份不能落回合并塌缩。"""
    backend = _SplitBackend()

    class _Model:
        cb_model: Any = backend

    model = _Model()
    funasr_worker._install_small_sample_clustering(model)

    out = model.cb_model(_blobs([25, 20]), oracle_num=None)

    assert backend.calls == [] and len(set(out.tolist())) == 2


def test_worker_uses_the_canonical_clustering_module() -> None:
    """worker 与主进程必须共享同一份算法和参数，不能靠人工镜像。"""
    assert funasr_worker._install_small_sample_clustering is diarize.install_small_sample_clustering
    assert funasr_worker._AUTO_K_MAX_EMBEDDINGS == diarize._AUTO_K_MAX_EMBEDDINGS


def test_min_embeddings_matches_the_funasr_floor() -> None:
    assert diarize._FUNASR_MIN_EMBEDDINGS == 20
    assert funasr_floor_is_20()
    assert funasr_worker._SMALL_SAMPLE_MIN_EMBEDDINGS == 20


def test_tiny_cluster_is_absorbed_into_nearest_major() -> None:
    """只占零星几句的簇是被 BGM 带偏的句子，不是角色：并回最近的大簇。"""
    X = _blobs([30, 20])
    X = np.vstack([X, np.zeros((2, 8)) + 0.02])  # 两条噪声落到第三方
    labels = np.array([0] * 30 + [1] * 20 + [2] * 2)

    out = diarize._absorb_small(X, labels)

    assert out is not None and len(set(out.tolist())) == 2, "2/52 的簇必须被并掉"
    assert out[-1] == out[-2], "两条噪声必须并到同一个大簇里"


def test_absorb_returns_none_when_no_major_cluster_left() -> None:
    """全是不足门槛的碎簇＝根本分不开，交给上层回单一说话人。"""
    X = _blobs([1, 1, 1])
    labels = np.array([0, 1, 2])

    assert diarize._absorb_small(X, labels) is None


def funasr_floor_is_20() -> bool:
    """锁死我们对 funasr 行为的假设：版本漂移时这里先红。"""
    try:
        from funasr.models.campplus import cluster_backend
    except ImportError:
        pytest.skip("本进程没有 funasr（CI 主环境）")
    source_ok = hasattr(cluster_backend.ClusterBackend, "forward")
    return source_ok and "20" in _forward_source(cluster_backend.ClusterBackend.forward)


def _forward_source(forward: Any) -> str:
    import inspect

    return inspect.getsource(forward)


def test_speaker_label_tie_break_uses_first_appearance() -> None:
    """时长相同时先出场者为角色A，不随聚类标签编号漂移。"""
    from dramaclip.engines.analysis.diarize import _assign_speakers
    from dramaclip.engines.analysis.models import AsrSegment

    segments = [
        AsrSegment(start=0.0, end=2.0, text="先出场"),
        AsrSegment(start=2.0, end=4.0, text="后出场"),
    ]
    out = _assign_speakers(segments, [(0.0, 2.0, 9), (2.0, 4.0, 3)])

    assert [segment.speaker for segment in out] == ["角色A", "角色B"]


def test_speaker_labels_are_compact_not_gappy() -> None:
    """簇号会跳号（0、2）：压成连续编号，不出现「角色A、角色C」而 B 缺席。"""
    from dramaclip.engines.analysis.diarize import _assign_speakers
    from dramaclip.engines.analysis.models import AsrSegment

    segs = [
        AsrSegment(start=0.0, end=2.0, text="一"),
        AsrSegment(start=2.0, end=4.0, text="二"),
    ]
    out = _assign_speakers(segs, [(0.0, 2.0, 0), (2.0, 4.0, 2)])

    assert [seg.speaker for seg in out] == ["角色A", "角色B"]
