"""回归：改过 paraformer 的分段/说话人路径后，直接跑引擎看结果。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

MODELS = ROOT / "data/models"


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "service/scratch/wm_src.wav"
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    segments = engine.transcribe(target)
    print(f"\n== {target.name} → {len(segments)} 段 ==", flush=True)
    by_speaker: dict[str, float] = {}
    for seg in segments:
        by_speaker[seg.speaker or "-"] = by_speaker.get(seg.speaker or "-", 0.0) + (
            seg.end - seg.start
        )
    for speaker, seconds in sorted(by_speaker.items()):
        print(f"  {speaker}: {seconds:.1f}s", flush=True)
    print("", flush=True)
    for seg in segments:
        print(f"  {seg.start:6.2f}-{seg.end:6.2f}  {seg.speaker}  {seg.text}", flush=True)
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())