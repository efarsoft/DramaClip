"""换片子体检：莞城那条街的四个不同形态切片，看说话人分得对不对。

不只看人数，还要逐角色读几句台词——人数对而把对话串到一个人身上的情况，
统计指标看不出来。
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr.paraformer import (  # noqa: E402
    ParaformerEngine,
    _sentence_embeddings,
)

MODELS = ROOT / "data/models"
SCRATCH = ROOT / "service/scratch"
FFMPEG = ROOT / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"

CLIPS = [
    (ROOT / "data/outputs/8d732634fed64a26904b4eebc7ba3f36/莞城那条街_dual_host_chat_e77c2c.mp4", 51.5),
    (ROOT / "data/outputs/8d732634fed64a26904b4eebc7ba3f36/莞城那条街_inner_monologue_3ad819.mp4", 30.6),
    (ROOT / "data/outputs/8d732634fed64a26904b4eebc7ba3f36/莞城那条街_long_story_101825.mp4", 94.1),
    (ROOT / "data/outputs/99321d511d334828824d8b727cd38e11/莞城那条街_raw_clip_521f2a.mp4", 163.6),
]


class Catch(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if "段落过粗" in record.getMessage():
            self.messages.append(record.getMessage())


def to_wav(video: Path) -> Path:
    wav = SCRATCH / f"gq_{video.stem.split('_')[-1]}.wav"
    if wav.is_file() and wav.stat().st_size > 1024:
        return wav
    subprocess.run(
        [str(FFMPEG), "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(wav)],
        check=True,
        capture_output=True,
    )
    return wav


def best_k(vectors: np.ndarray) -> tuple[np.ndarray, int]:
    from sklearn.cluster import SpectralClustering
    from sklearn.metrics import silhouette_score

    best_labels, best_score, best = None, -1.0, 1
    for k in range(2, min(5, len(vectors) - 1) + 1):
        labels = SpectralClustering(
            n_clusters=k, affinity="cosine", assign_labels="kmeans", random_state=0
        ).fit_predict(vectors)
        if len(set(labels.tolist())) < k:
            continue
        score = float(silhouette_score(vectors, labels, metric="cosine"))
        if score > best_score:
            best_labels, best_score, best = labels, score, k
    if best_labels is None or best_score < 0.1:
        return np.zeros(len(vectors), dtype="int"), 1
    return best_labels, best


def main() -> int:
    handler = Catch()
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )

    for video, duration in CLIPS:
        if not video.is_file():
            print(f"缺文件：{video.name}", flush=True)
            continue
        wav = to_wav(video)
        handler.messages.clear()
        segments = engine.transcribe(wav)
        chars = sum(len(s.text) for s in segments)
        reseg = handler.messages[-1] if handler.messages else f"未重切（{len(segments)} 段 / 每段 {chars / max(len(segments), 1):.0f} 字）"

        per_speaker: dict[str, list[float]] = {}
        for seg in segments:
            bucket = per_speaker.setdefault(seg.speaker or "-", [0.0, 0])
            bucket[0] += seg.end - seg.start
            bucket[1] += 1

        print(f"\n=== {video.stem.split('_')[-1]} / {duration:.0f}s ===", flush=True)
        print(f"  {reseg}", flush=True)
        print(
            "  角色 %d 人：%s"
            % (
                len(per_speaker),
                " / ".join(
                    f"{key} {value[0]:.1f}s（{value[1]}段）"
                    for key, value in sorted(per_speaker.items())
                ),
            ),
            flush=True,
        )
        for speaker in sorted(per_speaker):
            lines = [s.text for s in segments if (s.speaker or "-") == speaker][:3]
            print(f"    {speaker}：{'｜'.join(lines)}", flush=True)

    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())