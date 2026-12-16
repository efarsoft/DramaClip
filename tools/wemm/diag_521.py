"""为什么 164 秒那片切出 105 段却塌成 1 个说话人。

105 条远超 20 条的小样本线，走的是带稳定性检验的 `_auto_k_labels`；
这里把每一档的门槛逐个打出来，看是稳定性、轮廓还是簇心余弦把它挡掉的。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis import clustering  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer import (  # noqa: E402
    ParaformerEngine,
    _resolve_spectral,
    _sentence_embeddings,
)

MODELS = ROOT / "data/models"
WAV = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "service/scratch/gq_521f2a.wav"


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    segments = engine.transcribe(WAV)
    print(f"引擎输出 {len(segments)} 段，{len({s.speaker for s in segments})} 个角色", flush=True)
    spans = [(s.start, s.end, i) for i, s in enumerate(segments)]
    extracted = _sentence_embeddings(engine._ensure_model(), WAV, spans)
    if extracted is None:
        raise SystemExit("提不出声纹")
    vectors, owners = extracted
    print(f"声纹 {vectors.shape}", flush=True)

    spectral = _resolve_spectral(engine._ensure_model(), len(segments))
    print(f"spectral 来源：{type(spectral).__module__}.{getattr(spectral, '__name__', spectral)}", flush=True)

    rng = np.random.default_rng(0)
    n = len(vectors)
    floor = max(clustering._AUTO_K_MIN_SIZE, int(round(n * clustering._AUTO_K_ABSORB_SHARE)))
    for k in range(2, min(6, len(vectors) // 3) + 1):
        labels = np.asarray(spectral(vectors, k))
        counts = np.bincount(labels)
        silhouette = clustering._silhouette(vectors, labels)
        centroid = clustering._min_centroid_cos(vectors, labels)
        stability, stable_labels = clustering._stability(vectors, k, spectral, rng)
        absorbed = clustering._absorb_small(vectors, labels)
        after = "None" if absorbed is None else np.bincount(absorbed).tolist()
        small_cos = []
        for value, count in enumerate(counts):
            if count == 0 or count >= floor:
                continue
            small = vectors[labels == value].mean(axis=0)
            small = small / max(float(np.linalg.norm(small)), 1e-8)
            big = [v for v, c in enumerate(counts) if c >= floor]
            cos = [float(small @ (vectors[labels == v].mean(axis=0) / max(float(np.linalg.norm(vectors[labels == v].mean(axis=0))), 1e-8))) for v in big]
            small_cos.append(f"簇{value}({count}条) 对主簇最大余弦 {max(cos) if cos else 1.0:.3f}")
        print(
            f"  k={k}: 分布 {counts.tolist()} / 轮廓 {silhouette:.3f} / "
            f"簇心余弦 {centroid:.3f} / 稳定性 {stability:.3f} / 吸收后 {after}",
            flush=True,
        )
        for line in small_cos:
            print(f"      {line}", flush=True)

    labels = clustering._auto_k_labels(vectors, spectral)
    print(f"\n_auto_k_labels → {'None（全员一人）' if labels is None else np.bincount(labels).tolist()}", flush=True)
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())