"""验证说话人分离是否只在「够长」的素材上才分得开。

用法：python diar_check.py <video> [num_speakers]
"""

from __future__ import annotations

import collections
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

FFMPEG = ROOT / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"
MODELS = ROOT / "data/models"


def main() -> int:
    video = Path(sys.argv[1])
    num_speakers = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    wav = video.with_suffix(".wav")
    if not wav.is_file():
        subprocess.run(
            [str(FFMPEG), "-y", "-v", "error", "-i", str(video),
             "-vn", "-ac", "1", "-ar", "16000", str(wav)],
            check=True,
        )

    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=MODELS / "asr" / "fsmn-vad",
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=num_speakers,
        device="cpu",
    )
    segments = engine.transcribe(wav, "zh")

    stat: dict[str, float] = collections.defaultdict(float)
    for seg in segments:
        stat[seg.speaker or "无"] += seg.end - seg.start

    print(f"\n== {video.name} / {len(segments)} 段 / num_speakers={num_speakers} ==", flush=True)
    for name, seconds in sorted(stat.items(), key=lambda kv: -kv[1]):
        print(f"  {name}: {seconds:.1f}s", flush=True)

    print("  -- 前 25 段 --", flush=True)
    for seg in segments[:25]:
        print(f"  [{seg.start:6.1f}-{seg.end:6.1f}] {seg.speaker}: {seg.text}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())