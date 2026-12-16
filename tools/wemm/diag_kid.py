"""核对：28 秒片里「妈妈我 / 妈妈」这两句到底是谁在说。

剧情是孩子喊妈妈、妈妈应答「干嘛呢」、再对进门的丈夫说「你回来了」——
所以这两句若是孩子，就不该跟妈妈的「我连站都站不起来」同簇。
这里把重切后的 15 段声纹摆开，看两段短句与谁最像，并跑 k=4 看能不能分出第四个声音。
"""

from __future__ import annotations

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
WAV = ROOT / "service/scratch/wm_src.wav"

# 重切后的 15 段（引擎实际输出的时间轴与文本）
SEGMENTS = [
    (0.35, 1.31, "你不等鸡蛋了"),
    (1.31, 2.39, "不等了你自己吃吧"),
    (2.39, 4.43, "一个鸡蛋磨叽二十分钟"),
    (4.43, 4.88, "陈旭"),
    (8.54, 9.80, "妈妈我"),
    (9.80, 10.46, "妈妈"),
    (10.46, 11.54, "干嘛呢"),
    (11.54, 13.01, "你回来了"),
    (16.15, 17.29, "我连站都站不起来"),
    (17.29, 17.95, "你让我煮粥"),
    (17.95, 18.91, "那你点个外卖呗"),
    (18.91, 20.20, "我又不是你保姆"),
    (24.04, 24.76, "你要是觉得"),
    (24.76, 25.90, "他就该在家带孩子"),
    (25.90, 27.85, "就该没收入就该伺候你"),
]


def spectral(vectors: np.ndarray, k: int) -> np.ndarray:
    from sklearn.cluster import SpectralClustering

    return SpectralClustering(
        n_clusters=k, affinity="cosine", assign_labels="kmeans", random_state=0
    ).fit_predict(vectors)


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    extracted = _sentence_embeddings(
        engine._ensure_model(), WAV, [(s, e, i) for i, (s, e, _t) in enumerate(SEGMENTS)]
    )
    if extracted is None:
        raise SystemExit("提不出声纹")
    vectors, owners = extracted
    print(f"声纹 {vectors.shape}", flush=True)

    for k in (3, 4, 5):
        labels = spectral(vectors, k)
        from sklearn.metrics import silhouette_score

        score = float(silhouette_score(vectors, labels, metric="cosine"))
        # 按时间排的簇名，方便看谁跟谁一组
        print(f"\n== k={k}（轮廓 {score:.3f}） ==", flush=True)
        for label, owner in zip(labels.tolist(), owners.tolist()):
            start, end, text = SEGMENTS[owner]
            print(f"  {start:6.2f}-{end:6.2f}  簇{label}  {text}", flush=True)

    print("\n== 「妈妈我」(8.54-9.80) 与各段余弦 ==", flush=True)
    kid = [i for i, o in enumerate(owners.tolist()) if SEGMENTS[o][2] == "妈妈我"]
    kid2 = [i for i, o in enumerate(owners.tolist()) if SEGMENTS[o][2] == "妈妈"]
    mom = [i for i, o in enumerate(owners.tolist()) if SEGMENTS[o][2] == "我连站都站不起来"]
    if kid and mom:
        sims = vectors @ vectors[mom[0]]
        order = np.argsort(-sims)
        for index in order:
            owner = owners[int(index)]
            start, end, text = SEGMENTS[owner]
            mark = " ← 妈妈本人" if int(index) == mom[0] else ""
            print(f"  {sims[int(index)]:.3f}  {start:6.2f}-{end:6.2f}  {text}{mark}", flush=True)
    if kid and kid2 and mom:
        print(
            f"\n「妈妈我」↔「妈妈」={float(vectors[kid[0]] @ vectors[kid2[0]]):.3f}，"
            f"「妈妈我」↔「妈妈本人」={float(vectors[kid[0]] @ vectors[mom[0]]):.3f}",
            flush=True,
        )
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())