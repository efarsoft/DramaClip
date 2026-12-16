"""换片子复验：短段空缺是否补上；52 秒那片降阈值后串人是否改善。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr import paraformer  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

MODELS = ROOT / "data/models"
SCRATCH = ROOT / "service/scratch"
FFMPEG = ROOT / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"
GQ = ROOT / "data/outputs/8d732634fed64a26904b4eebc7ba3f36"
GQ2 = ROOT / "data/outputs/99321d511d334828824d8b727cd38e11"


def to_wav(video: Path) -> Path:
    wav = SCRATCH / f"gq_{video.stem.split('_')[-1]}.wav"
    if wav.is_file() and wav.stat().st_size > 1024:
        return wav
    subprocess.run(
        [str(FFMPEG), "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(wav)],
        check=True, capture_output=True,
    )
    return wav


def report(tag: str, segments: list) -> None:
    blank = [s for s in segments if s.speaker is None]
    roles: dict[str, list[float]] = {}
    for seg in segments:
        bucket = roles.setdefault(seg.speaker or "-", [0.0, 0])
        bucket[0] += seg.end - seg.start
        bucket[1] += 1
    print(
        f"  {tag}：{len(segments)} 段 / {len(roles)} 个角色 / 空缺 {len(blank)} 段 → "
        + " / ".join(f"{k} {v[0]:.1f}s({v[1]})" for k, v in sorted(roles.items())),
        flush=True,
    )


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )

    for name in ("莞城那条街_long_story_101825.mp4",):
        wav = to_wav(GQ / name)
        print(f"\n=== {name} ===", flush=True)
        report("默认", engine.transcribe(wav))

    wav = to_wav(GQ2 / "莞城那条街_raw_clip_521f2a.mp4")
    print("\n=== raw_clip_521f2a（164s）===", flush=True)
    report("默认", engine.transcribe(wav))

    wav = to_wav(GQ / "莞城那条街_dual_host_chat_e77c2c.mp4")
    print("\n=== dual_host_chat_e77c2c（52s）===", flush=True)
    report("阈值 15（默认）", engine.transcribe(wav))
    paraformer._RESEGMENT_MIN_CHARS_PER_SEGMENT = 12
    forced = engine.transcribe(wav)
    report("阈值 12", forced)
    print("", flush=True)
    for seg in forced:
        print(f"    {seg.start:6.2f}-{seg.end:6.2f}  {seg.speaker}  {seg.text}", flush=True)
    paraformer._RESEGMENT_MIN_CHARS_PER_SEGMENT = 15
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())