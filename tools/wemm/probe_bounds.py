"""51.5 秒那片到底卡在哪：whisper 能断多细，paraformer 段有多粗。

两栏并排打出来对比，看「切不动」是 whisper 断不出来，还是我们的门槛把它挡了。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer_diarize import _whisper_bounds  # noqa: E402

MODELS = ROOT / "data/models"
WAV = ROOT / "service/scratch/gq_e77c2c.wav"


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    segments = engine.transcribe(WAV)
    print(f"\nparaformer（未重切）：{len(segments)} 段", flush=True)
    for seg in segments:
        print(f"  {seg.start:6.2f}-{seg.end:6.2f} {len(seg.text):2d}字 {seg.text}", flush=True)

    bounds = _whisper_bounds(WAV, MODELS) or []
    print(f"\nwhisper 句界：{len(bounds)} 句", flush=True)
    for start, end, text in bounds:
        print(f"  {start:6.2f}-{end:6.2f} {len(text):2d}字 {text}", flush=True)
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())