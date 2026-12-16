"""对照：小簇「不吸收」这条改动，在 56.6 秒那片上是帮了还是害了。

同一份音频跑两遍聚类策略：
  A. 现状（小簇与主簇余弦 < 0.30 就保留为独立角色）
  B. 旧行为（小簇一律并回最近的大簇）
看角色数、时长分布和逐句标签差在哪。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis import clustering  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer import ParaformerEngine  # noqa: E402

MODELS = ROOT / "data/models"
WAV = ROOT / "service/scratch/bench_7a2a6d.wav"


def run(engine: ParaformerEngine, tag: str) -> None:
    segments = engine.transcribe(WAV)
    print(f"\n=== {tag}：{len(segments)} 段", flush=True)
    durations: dict[str, float] = {}
    counts: dict[str, int] = {}
    for seg in segments:
        key = seg.speaker or "None"
        durations[key] = durations.get(key, 0.0) + (seg.end - seg.start)
        counts[key] = counts.get(key, 0) + 1
    for key in sorted(durations):
        print(f"  {key}: {durations[key]:.1f}s / {counts[key]} 段", flush=True)


def main() -> int:
    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )
    run(engine, "A 现状：小簇余弦 < 0.30 保留")
    clustering._AUTO_K_KEEP_SMALL_COS = 0.0
    run(engine, "B 旧行为：小簇一律并回")
    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())