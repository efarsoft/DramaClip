"""同一段音频连跑两次 transcribe，确认段数是否稳定（排查 bench 里 32→11 的跳变）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr import paraformer  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

MODELS = ROOT / "data/models"
WAV = ROOT / "service/scratch/bench_7a2a6d.wav"

engine = ParaformerEngine(
    models_dir=MODELS,
    vad_model_dir=None,
    spk_model_dir=MODELS / "asr" / "campplus",
    num_speakers=0,
    device="cpu",
)
for round_no in range(2):
    segments = engine.transcribe(WAV)
    print(
        f"round {round_no}: {len(segments)} 段 / {sum(len(s.text) for s in segments)} 字"
        f" / min_segments={paraformer._RESEGMENT_MIN_SEGMENTS}",
        flush=True,
    )
engine.close()