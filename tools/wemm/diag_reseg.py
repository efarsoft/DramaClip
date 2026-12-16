"""验证「借 whisper 的句界、保 paraformer 的文本」在 28 秒切片上是否可行。

背景：fsmn-vad（= paraformer 现在的 vad_segment）在 28 秒里只切 4 段，段长
4.4~4.8s，其中 3 段里混着妈妈和爸爸——段级投票天生只能一段一个标签，天花板
就在那儿。这里改成先拿 whisper 的句界，把 paraformer 的字按字中心时间重新
分句，再一句一条声纹做谱聚类。
"""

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
from dramaclip.engines.analysis.models import AsrSegment, WordSpan  # noqa: E402

MODELS = ROOT / "data/models"
VIDEO = ROOT / "service/scratch/wm_src.mp4"
WAV = ROOT / "service/scratch/wm_src.wav"


def spectral(vectors: np.ndarray, k: int) -> np.ndarray:
    from sklearn.cluster import SpectralClustering

    return SpectralClustering(
        n_clusters=k, affinity="cosine", assign_labels="kmeans", random_state=0
    ).fit_predict(vectors)


def whisper_bounds() -> list[tuple[float, float, str]]:
    from faster_whisper import WhisperModel

    snap = sorted(
        glob.glob(
            str(MODELS / "asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")
        )
    )[-1]
    model = WhisperModel(snap, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model.transcribe(str(VIDEO), language="zh", vad_filter=False, beam_size=5)
    return [(float(s.start), float(s.end), s.text.strip()) for s in segments]


def resegment_by_text(
    segments: list[AsrSegment], bounds: list[tuple[float, float, str]]
) -> list[AsrSegment]:
    """按文本对齐切段，而不是按字时间。

    字时间戳是插值的，和 whisper 的句界有 0.2~0.3s 系统偏移，按时间切会把
    上一句的尾字带进下一句（实测「了你自己吃吧一」）。改成把 whisper 的句子
    文本与 paraformer 的字序列做 difflib 对齐，在「第 N 句结束」这个字符位置
    上找 paraformer 的对应字下标，切点就落在字与字之间。
    """
    import difflib
    import re

    def clean(text: str) -> str:
        return re.sub(r"[^\w\u4e00-\u9fff]", "", text)

    words = [w for seg in segments for w in seg.words]
    para = "".join(w.word for w in words)
    pairs = [((s, e), clean(t)) for s, e, t in bounds]
    pairs = [(bound, text) for bound, text in pairs if text]
    kept = [bound for bound, _ in pairs]
    parts = [text for _, text in pairs]
    whisper_full = "".join(parts)

    mapping: dict[int, int] = {}
    matcher = difflib.SequenceMatcher(None, whisper_full, para, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                mapping[i1 + offset] = j1 + offset
        elif i2 > i1 and j2 > j1:  # replace：按比例摊到 paraformer 的字上
            for offset in range(i2 - i1):
                mapping[i1 + offset] = j1 + min(int(offset * (j2 - j1) / (i2 - i1)), j2 - j1 - 1)
        # delete（whisper 多出的字）没有 paraformer 对应，留空即可

    cuts: list[int] = [0]
    cursor = 0
    for part in parts:
        cursor += len(part)
        target = mapping.get(cursor, None)
        if target is None:
            target = cuts[-1] if cursor >= len(whisper_full) else None
        if target is not None:
            cuts.append(max(target, cuts[-1]))
    cuts.append(len(words))

    out: list[AsrSegment] = []
    for index, (start, end) in enumerate(kept):
        lo, hi = cuts[index], cuts[index + 1]
        picked = words[lo:hi]
        if not picked:
            continue
        out.append(
            AsrSegment(
                start=round(picked[0].start, 2),
                end=round(picked[-1].end, 2),
                text="".join(w.word for w in picked),
                words=picked,
            )
        )
    return out


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    model = engine._ensure_model()
    segments = engine.transcribe(WAV)
    print(f"\n== paraformer 原始分段 {len(segments)} 段 ==", flush=True)
    for seg in segments:
        print(f"  {seg.start:6.2f}-{seg.end:6.2f}  {seg.speaker}  {seg.text}", flush=True)

    bounds = whisper_bounds()
    print(f"\nwhisper 句界 {len(bounds)} 句", flush=True)

    new_segments = resegment_by_text(segments, bounds)
    print(f"\n== 重切后 {len(new_segments)} 段 ==", flush=True)
    for seg in new_segments:
        print(f"  {seg.start:6.2f}-{seg.end:6.2f}  {len(seg.words)}字  {seg.text}", flush=True)

    extracted = _sentence_embeddings(
        model, WAV, [(s, e, i) for i, (s, e, _t) in enumerate(bounds)]
    )
    if extracted is None:
        raise SystemExit("句界提不出声纹")
    vectors, owners = extracted
    print(
        f"\n句界声纹 {vectors.shape}（丢了 {len(bounds) - vectors.shape[0]} 句）",
        flush=True,
    )

    # 文本按时间重叠落到句上，方便看「声纹按句界裁」和「文本按字归属」是否对得上
    def text_of(start: float, end: float) -> str:
        best, best_overlap = "", 0.0
        for seg in new_segments:
            overlap = min(end, seg.end) - max(start, seg.start)
            if overlap > best_overlap:
                best, best_overlap = seg.text, overlap
        return best

    for k in (2, 3):
        labels = spectral(vectors, k)
        print(f"\n== 声纹按句界裁（k={k}） ==", flush=True)
        for label, owner in zip(labels.tolist(), owners.tolist()):
            start, end, _t = bounds[owner]
            print(
                f"  {start:6.2f}-{end:6.2f}  角色{chr(65 + label)}  "
                f"{text_of(start, end)}",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())