"""诊断：句级声纹到底分不分得开，分不开是声纹的问题还是聚类的问题。"""

from __future__ import annotations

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


def main() -> int:
    from faster_whisper import WhisperModel

    snap = sorted(glob.glob(str(MODELS / "asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")))[-1]
    model_asr = WhisperModel(snap, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model_asr.transcribe(str(VIDEO), language="zh", vad_filter=False, beam_size=5)
    spans = [(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segments]

    engine = ParaformerEngine(models_dir=MODELS, spk_model_dir=MODELS / "asr" / "campplus",
                              num_speakers=0, device="cpu")
    model = engine._ensure_model()
    vectors, owners = _sentence_embeddings(model, WAV, [(s, e, 0) for s, e, _ in spans])
    similarity = vectors @ vectors.T

    print("相似度矩阵（每行一句，编号见下表）", flush=True)
    header = "    " + " ".join(f"{i:>5}" for i in range(vectors.shape[0]))
    print(header, flush=True)
    for i in range(vectors.shape[0]):
        row = " ".join(f"{similarity[i][j]:5.2f}" for j in range(vectors.shape[0]))
        print(f"{i:>3} {row}", flush=True)

    print("\n编号对照", flush=True)
    for owner, (start, end, text) in enumerate(spans):
        print(f"  {owner:>2}  {start:5.1f}-{end:5.1f}s  {text}", flush=True)

    from sklearn.cluster import AgglomerativeClustering, SpectralClustering

    for name, labels in [
        ("AHC-single k=3", AgglomerativeClustering(n_clusters=3, metric="cosine", linkage="single").fit_predict(vectors)),
        ("AHC-average k=4", AgglomerativeClustering(n_clusters=4, metric="cosine", linkage="average").fit_predict(vectors)),
        ("Spectral k=3", SpectralClustering(n_clusters=3, affinity="cosine", assign_labels="kmeans", random_state=0).fit_predict(vectors)),
    ]:
        print(f"\n{name}:", flush=True)
        for owner, label in enumerate(labels):
            start, end, text = spans[owner]
            print(f"  角色{chr(65 + int(label))}  {start:5.1f}-{end:5.1f}s  {text}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())