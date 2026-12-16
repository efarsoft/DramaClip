"""按句级切分重做说话人：whisper 定句子边界，CAM++ 逐句提声纹，再聚类。

跟项目默认路径的区别：默认先把音频按 VAD 切成大段，每段平均成一条声纹；
几十秒的切片里一段混着两个人的声音，平均就成了「平均人」，于是全归角色A。
这里改成一句话一条声纹、句子边界来自 whisper，聚类在句级做。

在 service venv 里跑。
"""

from __future__ import annotations

import collections
import glob
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import (  # noqa: E402
    ParaformerEngine,
    _sentence_embeddings,
)

MODELS = ROOT / "data/models"
VIDEO = ROOT / "service/scratch/wm_src.mp4"
WAV = ROOT / "service/scratch/wm_src.wav"


def whisper_spans() -> list[tuple[float, float, str]]:
    from faster_whisper import WhisperModel

    snap = sorted(glob.glob(str(MODELS / "asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")))[-1]
    model = WhisperModel(snap, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model.transcribe(str(VIDEO if not WAV.is_file() else VIDEO), language="zh",
                                   vad_filter=False, beam_size=5)
    return [(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segments]


def main() -> int:
    spans = whisper_spans()
    print(f"whisper 句级 {len(spans)} 句", flush=True)

    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    model = engine._ensure_model()
    extracted = _sentence_embeddings(model, WAV, [(s, e, 0) for s, e, _ in spans])
    if extracted is None:
        raise SystemExit("CAM++ 提不出句级声纹")
    vectors, owners = extracted
    print(f"句级声纹 {vectors.shape}（丢了 {len(spans) - vectors.shape[0]} 句过短的）", flush=True)

    similarity = vectors @ vectors.T
    upper = similarity[np.triu_indices(vectors.shape[0], k=1)]
    print(f"句间余弦：均值 {upper.mean():.3f} / 最小 {upper.min():.3f} / 最大 {upper.max():.3f}", flush=True)

    from sklearn.cluster import AgglomerativeClustering

    for k in (2, 3):
        labels = AgglomerativeClustering(
            n_clusters=k, metric="cosine", linkage="average"
        ).fit_predict(vectors)
        counts = collections.Counter(labels.tolist())
        print(f"\n== k={k} → 分布 {dict(sorted(counts.items()))} ==", flush=True)
        print("| 时间 | 说话人 | 台词 |", flush=True)
        print("| --- | --- | --- |", flush=True)
        for label, owner in zip(labels.tolist(), owners.tolist()):
            start, end, text = spans[owner]
            print(f"| {start:.1f}-{end:.1f}s | 角色{chr(65 + label)} | {text} |", flush=True)

        # 每句与各簇均值的相似度，看这次分得开不开
        for label in sorted(counts):
            mask = labels == label
            centroid = vectors[mask].mean(axis=0)
            centroid /= max(np.linalg.norm(centroid), 1e-8)
        print("", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())