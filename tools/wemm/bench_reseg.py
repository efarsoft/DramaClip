"""阈值体检：56~116 秒样片在「段数 < 8 才重切」这条规则下，够不够。

判据不看段数好看不好看，看两件事：
1. paraformer 原始段落里有多少段裹着不止一个说话人（混人比例＝重切的需求强度）；
2. 重切之后，每段的说话人与 whisper 句级真值是否对得上（改得对不对）。

真值做法与 diag_pairs 一致：whisper 句界 → 逐句 CAM++ → 谱聚类取轮廓最高的一档。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.analysis.asr import paraformer  # noqa: E402
from dramaclip.engines.analysis.asr.paraformer import (  # noqa: E402
    ParaformerEngine,
    _sentence_embeddings,
)

MODELS = ROOT / "data/models"
OUTPUTS = ROOT / "data/outputs/44cdae516e5e4c049323f550d8845547"
SCRATCH = ROOT / "service/scratch"
FFMPEG = (
    ROOT
    / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"
)

CLIPS = [
    "raw_clip_7a2a6d",
    "ultra_short_hook_e9e1d7",
    "dual_host_chat_1dc2f1",
    "long_story_f3e5d7",
    "dialogue_narration_384506",
]


def to_wav(video: Path) -> Path:
    wav = SCRATCH / f"bench_{video.stem.split('_')[-1]}.wav"
    if wav.is_file() and wav.stat().st_size > 1024:
        return wav
    subprocess.run(
        [
            str(FFMPEG), "-y", "-i", str(video), "-vn",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav),
        ],
        check=True,
        capture_output=True,
    )
    return wav


def whisper_bounds(video: Path, model: object) -> list[tuple[float, float, str]]:
    segments, _info = model.transcribe(  # type: ignore[attr-defined]
        str(video), language="zh", vad_filter=False, beam_size=5
    )
    return [(float(s.start), float(s.end), s.text.strip()) for s in segments]


def best_k(vectors: np.ndarray) -> tuple[np.ndarray, int, float]:
    from sklearn.cluster import SpectralClustering
    from sklearn.metrics import silhouette_score

    best_labels: np.ndarray | None = None
    best_score = -1.0
    best_k = 1
    for k in range(2, min(4, len(vectors) - 1) + 1):
        labels = SpectralClustering(
            n_clusters=k, affinity="cosine", assign_labels="kmeans", random_state=0
        ).fit_predict(vectors)
        if len(set(labels.tolist())) < k:
            continue
        score = float(silhouette_score(vectors, labels, metric="cosine"))
        if score > best_score:
            best_labels, best_score, best_k = labels, score, k
    if best_labels is None:
        return np.zeros(len(vectors), dtype="int"), 1, 0.0
    return best_labels, best_k, best_score


def mixed_ratio(
    segments: list, truth: list[tuple[float, float, int]]
) -> tuple[int, list[str]]:
    """有多少段裹着不止一个真值说话人。"""
    mixed = 0
    notes: list[str] = []
    for seg in segments:
        owners = {
            label
            for start, end, label in truth
            if min(seg.end, end) - max(seg.start, start) > 0.1
        }
        if len(owners) > 1:
            mixed += 1
            notes.append(f"{seg.start:.1f}-{seg.end:.1f}s 含 {sorted(owners)}")
    return mixed, notes


def agreement(segments: list, truth: list[tuple[float, float, int]]) -> float:
    if not segments:
        return 0.0
    hit = 0
    for seg in segments:
        totals: dict[int, float] = {}
        for start, end, label in truth:
            overlap = min(seg.end, end) - max(seg.start, start)
            if overlap > 0:
                totals[label] = totals.get(label, 0.0) + overlap
        if not totals:
            continue
        # 段未定人（None）也算没对上：那是退化
        if seg.speaker is None:
            continue
        want = max(totals, key=lambda key: totals[key])
        got = ord(seg.speaker.replace("角色", "")) - ord("A")
        if got == want:
            hit += 1
    return hit / len(segments)


def main() -> int:
    from faster_whisper import WhisperModel

    snapshot = paraformer._whisper_snapshot(MODELS)
    if snapshot is None:
        raise SystemExit("找不到 whisper 权重")
    whisper = WhisperModel(str(snapshot), device="cpu", compute_type="int8", cpu_threads=8)

    engine = ParaformerEngine(
        models_dir=MODELS,
        vad_model_dir=None,
        spk_model_dir=MODELS / "asr" / "campplus",
        num_speakers=0,
        device="cpu",
    )

    for clip in sys.argv[1:] or CLIPS:
        videos = sorted(OUTPUTS.glob(f"*{clip}.mp4"))
        if not videos:
            print(f"跳过 {clip}：找不到文件", flush=True)
            continue
        video = videos[0]
        wav = to_wav(video)
        print(f"\n=== {clip} ===", flush=True)

        bounds = whisper_bounds(video, whisper)
        extracted = _sentence_embeddings(engine._ensure_model(), wav, [(s, e, i) for i, (s, e, _t) in enumerate(bounds)])
        if extracted is None:
            print("  真值提不出声纹，跳过", flush=True)
            continue
        vectors, owners = extracted
        labels, k, score = best_k(vectors)
        truth = [
            (bounds[int(o)][0], bounds[int(o)][1], int(l))
            for o, l in zip(owners.tolist(), labels.tolist())
        ]
        print(f"  whisper {len(bounds)} 句 / 真值 {k} 人（轮廓 {score:.2f}）", flush=True)

        paraformer._RESEGMENT_MIN_SEGMENTS = 0  # 0 段门槛 = 任何段数都「够多」，等于关掉重切
        base = engine.transcribe(wav)
        base_mixed, base_notes = mixed_ratio(base, truth)
        print(
            f"  原段 {len(base)} 段，混人 {base_mixed}/{len(base)}，"
            f"与真值一致率 {agreement(base, truth):.0%}",
            flush=True,
        )

        # 无条件重切一遍（不看阈值），看这条路本身能到哪儿
        finer = paraformer._resegment_by_bounds(base, bounds)
        spectral = paraformer._resolve_spectral(engine._ensure_model(), len(finer))
        forced = (
            paraformer._label_resegmented(finer, engine._ensure_model(), spectral, wav)
            if spectral is not None
            else None
        )
        if forced:
            forced_mixed, _ = mixed_ratio(forced, truth)
            print(
                f"  强切 {len(forced)} 段，混人 {forced_mixed}/{len(forced)}，"
                f"与真值一致率 {agreement(forced, truth):.0%}",
                flush=True,
            )
        else:
            print("  强切未成（谱聚类不可用）", flush=True)
        for note in base_notes[:4]:
            print(f"    原段混人：{note}", flush=True)

    engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())