"""四列镜头表：paraformer + CAM++ 出「谁在说」，并上 qwen3-vl 的画面描述。

在 service venv 里跑。产物：service/scratch/four_col.json
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

VIDEO = ROOT / "service/scratch/wm_src.mp4"
WAV = ROOT / "service/scratch/wm_src.wav"
FFMPEG = ROOT / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"
MODELS = ROOT / "data/models"
SHOT = ROOT / "service/scratch/shot_table.json"


def main() -> int:
    num_speakers = int(sys.argv[1]) if len(sys.argv) > 1 else 0

    if not WAV.is_file():
        subprocess.run(
            [str(FFMPEG), "-y", "-v", "error", "-i", str(VIDEO),
             "-vn", "-ac", "1", "-ar", "16000", str(WAV)],
            check=True,
        )
    print("wav:", WAV.name, flush=True)

    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=MODELS / "asr" / "fsmn-vad",
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=num_speakers,
        device="cpu",
    )
    segments = engine.transcribe(WAV, "zh")
    print(f"{len(segments)} 段，说话人档位 num_speakers={num_speakers}", flush=True)

    frames = []
    if SHOT.is_file():
        frames = json.loads(SHOT.read_text(encoding="utf-8")).get("frames", [])

    rows = []
    for seg in segments:
        mid = (seg.start + seg.end) / 2
        near = min(frames, key=lambda f: abs(f["t"] - mid)) if frames else {}
        rows.append({
            "start": round(seg.start, 2), "end": round(seg.end, 2),
            "speaker": seg.speaker or "", "text": seg.text,
            "people": near.get("people", ""), "action": near.get("action", ""),
            "mood": near.get("mood", ""),
        })

    (ROOT / "service/scratch/four_col.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n| 时间 | 说话人 | 台词 | 画面 |")
    print("| --- | --- | --- | --- |")
    for row in rows:
        pic = "；".join(x for x in (row["people"], row["action"]) if x)
        print(f"| {row['start']:.1f}-{row['end']:.1f}s | {row['speaker']} | {row['text']} | {pic} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())