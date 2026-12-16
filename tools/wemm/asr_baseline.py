"""用项目现有的 faster-whisper(medium) 转写同一段音频，作为 ground truth 对照。"""

from __future__ import annotations

import sys
from pathlib import Path

import glob

ROOT = Path(r"D:\PersonProjects\DramaClip")
SNAP = sorted(glob.glob(str(ROOT / "data/models/asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")))
assert SNAP, "找不到 faster-whisper-medium 快照"
print("model dir:", SNAP[-1], flush=True)

audio = str(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "service/scratch/wm_src.mp4")

from faster_whisper import WhisperModel  # noqa: E402

model = WhisperModel(SNAP[-1], device="cpu", compute_type="int8", cpu_threads=8)
segments, info = model.transcribe(audio, language="zh", vad_filter=False, beam_size=5)
print(f"duration={info.duration:.2f}s lang={info.language}", flush=True)
for seg in segments:
    print(f"[{seg.start:6.2f} -> {seg.end:6.2f}] {seg.text.strip()}", flush=True)