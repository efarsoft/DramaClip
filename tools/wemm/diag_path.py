"""逐步走一遍说话人链路，看哪一环没生效。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr import paraformer as P  # noqa: E402

MODELS = ROOT / "data/models"
WAV = ROOT / "service/scratch/wm_src.wav"

engine = P.ParaformerEngine(
    models_dir=MODELS,
    vad_model_dir=MODELS / "asr" / "fsmn-vad",
    spk_model_dir=MODELS / "asr" / "campplus",
    num_speakers=0,
    device="cpu",
)
model = engine._ensure_model()
print("model:", type(model).__name__, "| spk_model:", type(getattr(model, "spk_model", None)).__name__, flush=True)

segments, spans, embeddings = engine._transcribe_one(model, WAV, "zh", "")
print("segments:", len(segments), "| spans:", len(spans), flush=True)
for seg in segments:
    print(f"  {seg.start:5.1f}-{seg.end:5.1f} words={len(seg.words or [])} {seg.text[:20]}", flush=True)

spectral = P._resolve_spectral(model, len(segments))
print("spectral:", spectral, flush=True)

gaps = []
for seg in segments:
    words = seg.words or []
    for a, b in zip(words, words[1:]):
        gaps.append(round(b.start - a.end, 3))
print("字间间隙:", sorted(gaps, reverse=True)[:12], "共", len(gaps), "个", flush=True)

windows = P._diarize_windows(segments)
print("windows:", len(windows), windows[:6], flush=True)

extracted = P._sentence_embeddings(model, WAV, windows)
print("extracted:", None if extracted is None else extracted[0].shape, flush=True)
if extracted is not None and spectral is not None:
    vectors, owners = extracted
    labels = P.global_labels(vectors, spectral)
    print("labels:", labels.tolist(), flush=True)
    import collections
    print("分布:", collections.Counter(labels.tolist()), flush=True)
    for (ws, we, _), label in zip(windows, labels.tolist()):
        chars = []
        for seg in segments:
            for word in (seg.words or []):
                if word.start >= ws - 0.01 and word.end <= we + 0.01:
                    chars.append(word.word)
        print(f"  角色{chr(65 + int(label))}  {ws:5.1f}-{we:5.1f}  {''.join(chars)}", flush=True)