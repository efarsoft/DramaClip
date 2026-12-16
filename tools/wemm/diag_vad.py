"""诊断：fsmn-vad 单独给出的语音段，能不能替代 whisper 句界做声纹窗口。

判定办法不是「段数够不够多」，而是拿 whisper 句级 k=3 的正确分组当基线
（人工已确认：妈妈 / 爸爸 / 旁白），看 vad 段的聚类与之有多少一致。
"""

from __future__ import annotations

import glob
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import (  # noqa: E402
    ParaformerEngine,
    _sentence_embeddings,
)

MODELS = ROOT / "data/models"
VIDEO = ROOT / "service/scratch/wm_src.mp4"
WAV = ROOT / "service/scratch/wm_src.wav"
VAD_DIR = MODELS / "asr" / "fsmn-vad"


def spectral(vectors: np.ndarray, k: int) -> np.ndarray:
    from sklearn.cluster import SpectralClustering

    return SpectralClustering(
        n_clusters=k, affinity="cosine", assign_labels="kmeans", random_state=0
    ).fit_predict(vectors)


def agreement(base: np.ndarray, other: np.ndarray) -> float:
    """把 other 的标签最优映射到 base 上，返回一致率。"""
    rows_n = int(max(base.max(), other.max())) + 1
    matrix = np.zeros((rows_n, rows_n))
    for a, b in zip(base, other):
        matrix[a, b] += 1
    rows, cols = linear_sum_assignment(-matrix)
    return float(matrix[rows, cols].sum() / len(base))


def whisper_spans() -> list[tuple[float, float, str]]:
    from faster_whisper import WhisperModel

    snap = sorted(
        glob.glob(
            str(MODELS / "asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")
        )
    )[-1]
    model = WhisperModel(snap, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model.transcribe(
        str(VIDEO), language="zh", vad_filter=False, beam_size=5
    )
    return [(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segments]


def vad_spans(min_len: float = 0.3) -> list[tuple[float, float]]:
    from funasr import AutoModel

    vad = AutoModel(model=str(VAD_DIR), device="cpu", disable_update=True, disable_pbar=True)
    res = vad.generate(input=str(WAV), merge_vad=False, batch_size_s=300)
    raw = res[0]["value"]
    print(f"vad 原始返回：{raw}", flush=True)
    scale = 1.0 if max(float(e) for _, e in raw) < 200 else 1000.0
    print(f"时间基：{'秒' if scale == 1.0 else '毫秒'}", flush=True)
    spans = [(float(s) / scale, float(e) / scale) for s, e in raw]
    kept = [(round(s, 2), round(e, 2)) for s, e in spans if e - s >= min_len]
    print(f"vad 原始 {len(spans)} 段，丢掉 <{min_len}s 后 {len(kept)} 段", flush=True)
    return kept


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

    # 基线：whisper 句级声纹 + 谱聚类 k=3
    base_extracted = _sentence_embeddings(model, WAV, [(s, e, 0) for s, e, _ in spans])
    if base_extracted is None:
        raise SystemExit("whisper 句级声纹提取失败")
    base_vectors, base_owners = base_extracted
    base_labels = spectral(base_vectors, 3)
    print(f"\n== 基线（whisper 句，k=3） ==", flush=True)
    for label, owner in zip(base_labels.tolist(), base_owners.tolist()):
        start, end, text = spans[owner]
        print(f"  {start:6.1f}-{end:6.1f}  {chr(65 + label)}  {text}", flush=True)

    # 待测：vad 段的长度分布
    vspans = vad_spans()
    lens = np.array([e - s for s, e in vspans])
    gaps = [round(vspans[i + 1][0] - vspans[i][1], 2) for i in range(len(vspans) - 1)]
    print(
        f"段长：均值 {lens.mean():.2f}s / 中位 {np.median(lens):.2f}s / "
        f"最长 {lens.max():.2f}s / 最短 {lens.min():.2f}s",
        flush=True,
    )
    print(f"段间间隙（实音到实音）：{gaps}", flush=True)

    vad_extracted = _sentence_embeddings(model, WAV, [(s, e, 1) for s, e in vspans])
    if vad_extracted is None:
        raise SystemExit("vad 段声纹提取失败")
    vad_vectors, vad_owners = vad_extracted
    print(f"\nvad 段里有 {vad_vectors.shape[0]}/{len(vspans)} 段提到了声纹", flush=True)

    # 每个 vad 段按重叠时长归属到 whisper 句，取基线标签
    def base_of(start: float, end: float) -> int | None:
        best, best_overlap = None, 0.0
        for i in base_owners.tolist():
            s, e, _ = spans[i]
            overlap = min(end, e) - max(start, s)
            if overlap > best_overlap:
                best, best_overlap = int(base_labels[i]), overlap
        return best

    for k in (2, 3):
        labels = spectral(vad_vectors, k)
        rows = []
        for label, owner in zip(labels.tolist(), vad_owners.tolist()):
            start, end = vspans[owner]
            rows.append((start, end, label, base_of(start, end)))
        usable = [(lab, base) for _, _, lab, base in rows if base is not None]
        if not usable:
            continue
        labs = np.array([u[0] for u in usable])
        bases = np.array([u[1] for u in usable])
        if len(set(labs.tolist())) < k:
            print(f"\n== vad 段 k={k} 塌成 {len(set(labs.tolist()))} 类，跳过 ==", flush=True)
            continue
        print(f"\n== vad 段 k={k}，与基线一致率 {agreement(bases, labs):.1%} ==", flush=True)
        for start, end, label, base in rows:
            mark = "" if base is None else ("" if base == label else "  <-- 不一致")
            print(
                f"  {start:6.1f}-{end:6.1f}  vad={chr(65 + label)}  "
                f"base={'-' if base is None else chr(65 + base)}{mark}",
                flush=True,
            )

    # 参照：拿 whisper 句界当窗口（即 diar_sentence 那条路）的一致率上限
    print(f"\n参照：whisper 句界窗口 k=3 一致率 = 100%（基线自身）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())