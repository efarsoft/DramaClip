"""声纹质心：按标签聚合、纯度计算（用 stub 顶掉 funasr，不加载模型）。"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine, _purity_of


def _wav(path: Path, seconds: float = 3.0, rate: int = 16_000) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = (np.sin(np.linspace(0, 40, int(rate * seconds))) * 8000).astype("int16")
        handle.writeframes(samples.tobytes())
    return path


class _Tensor:
    def __init__(self, values: list[float]) -> None:
        self._values = np.asarray(values, dtype="float32")

    def detach(self) -> _Tensor:
        return self

    def cpu(self) -> _Tensor:
        return self

    def numpy(self) -> np.ndarray:
        return self._values.reshape(1, -1)


class _SpeakerModel:
    """按调用顺序吐固定向量：同一标签的句子故意给相近但不相同的向量。"""

    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors
        self.calls = 0

    def parameters(self):  # noqa: ANN201 - 只给 device 探测用
        return iter([np.zeros(1)])

    def inference(self, data, fs=None, device=None):  # noqa: ANN001, ANN201
        vector = self.vectors[min(self.calls, len(self.vectors) - 1)]
        self.calls += 1
        return [{"spk_embedding": _Tensor(vector)}], {}


class _StubModel:
    def __init__(self, speaker_model: _SpeakerModel) -> None:
        self.spk_model = speaker_model


def test_purity_is_mean_pairwise_cosine() -> None:
    block = np.asarray([[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype="float32")
    # 两两：1, 0, 0 → 平均 1/3
    assert abs(_purity_of(block) - 1.0 / 3.0) < 1e-6
    assert _purity_of(block[:1]) == 0.0


def test_centroids_group_by_label_and_carry_purity(tmp_path: Path) -> None:
    engine = ParaformerEngine(model_dir=tmp_path)
    speaker_model = _SpeakerModel(
        [
            [1.0, 0.0, 0.0],
            [1.0, 0.02, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
        ]
    )
    engine._model = _StubModel(speaker_model)
    wav = _wav(tmp_path / "ep.wav")
    spans = [(0.0, 1.0, "角色A"), (1.0, 2.0, "角色A"), (2.0, 3.0, "角色B")]

    found = engine.speaker_centroids(wav, spans)

    assert found is not None
    by_label = {item["label"]: item for item in found}
    assert set(by_label) == {"角色A", "角色B"}
    assert by_label["角色A"]["seg_count"] == 2
    assert by_label["角色A"]["purity"] > 0.99, "两句几乎同一方向，纯度应接近 1"
    assert by_label["角色B"]["purity"] == 0.0, "单句簇没有簇内一致性"
    assert abs(sum(item["seconds"] for item in found) - 3.0) < 1e-6


def test_engine_without_speaker_model_returns_none(tmp_path: Path) -> None:
    engine = ParaformerEngine(model_dir=tmp_path)
    engine._model = _StubModel(None)  # type: ignore[arg-type]
    wav = _wav(tmp_path / "ep.wav")
    assert engine.speaker_centroids(wav, [(0.0, 1.0, "角色A")]) is None
