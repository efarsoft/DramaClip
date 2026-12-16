"""Paraformer 说话人分离的纯计算 helpers（从 paraformer.py 拆出）。

这里只依赖音频/模型对象与既有 diarize 原语，不 import ParaformerEngine，避免环。
paraformer.py 保留转写主编排；本模块承载声纹提取、谱聚类兜底、窗口切分与借句界重切。
"""

from __future__ import annotations

import difflib
import os
import re
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from dramaclip.engines.analysis.asr.common import _LOGGER, simplify
from dramaclip.engines.analysis.diarize import _assign_speakers, global_labels
from dramaclip.engines.analysis.models import AsrSegment

_FALLBACK_SPECTRAL_MAX = 400
_DIARIZE_WINDOW_S = 2.5

# 段落太粗时的补刀：段级投票的天花板由分段本身决定——28 秒切片只切出 4 段，
# 其中 3 段里混着妈妈和爸爸的对白（真机 2026-12-15），一段只能给一个说话人，
# 怎么投票都必错一半。段太粗时借 whisper 的句子边界把段切细：
# **只借时间边界，文本仍取 paraformer 自己的字**。
#
# 判据是「每段平均字数」而不是段数：五个样片实测（2026-12-15，56~116 秒）段数
# 11~26 看着都不少，但每段字数 ≥15 的那几片，强制重切后与真值的一致率是
# 97%/96%/98%，每段 12~13 字的反而 90%/19%（切了也不涨）。长片不切：whisper
# 在 CPU 上按 0.3 倍实时跑，376 秒的合集要多花两分钟，而它的段落本来就够细。
# 前置闸只防「本来就碎」的片白跑一趟 whisper（每段不到 10 字，大约 2 秒
# 一句，已经比一句短了）。原来是 15 字，把 51.5 秒那片（14.3 字/段）挡在门
# 外——那片平均看着够细，实际有三段 29~33 字的长段裹着好几个人的话，平均
# 值掩盖了长尾。真正的增量交给下面的增益闸判。
_RESEGMENT_MIN_CHARS_PER_SEGMENT = 10.0
_RESEGMENT_MAX_SPAN_S = 180.0
# 1.5 而不是 2：51.5 秒那片 15 段会被 whisper 断成 26 句（1.73 倍），断点正好
# 落在换人处（「看着你给那些男人洗头」/「弟弟一句」/「我也不要用你的脏钱」/
# 「我就纳闷」四句三人在说），2 倍门槛把它整个挡在门外，等于白算。
_RESEGMENT_MIN_GAIN = 1.5
_WHISPER_MODELS: dict[str, Any] = {}
_Embedder = Callable[[Any, Path, list[tuple[float, float, Any]]], tuple[Any, Any] | None]


def _read_wav_mono(wav_path: Path) -> tuple[Any, int] | None:
    """读 16k 单声道 wav → (float32 归一化波形, 采样率)，读不了就 None。"""
    try:
        with wave.open(str(wav_path)) as handle:
            rate = int(handle.getframerate() or 0)
            frames = handle.readframes(handle.getnframes())
            width = handle.getsampwidth()
    except (OSError, wave.Error, EOFError):
        return None
    if rate <= 0 or width != 2 or not frames:
        return None
    return np.frombuffer(frames, dtype="int16").astype("float32") / 32767.0, rate


def _sentence_embeddings(
    model: Any, wav_path: Path, spans: list[tuple[float, float, Any]]
) -> tuple[Any, Any] | None:
    """按已存句段逐句提 CAM++ 嵌入，连同「属于哪句」一起返回。

    funasr 的返回值里没有嵌入（`spk_embedding` 只在它内部用），但它把 CAM++
    模型挂在 ``model.spk_model`` 上——自己再送一次即可。真机对比（《莞城》三集，
    2026-12-05）：1.5s 滑窗的簇内一致性 0.28~0.52，整句送 0.34~0.59，句子越长越
    稳；且整句一次前向比一句拆六窗快五倍。太短的段（<0.2s）提不出稳定声纹，
    直接丢——让它参与平均只会把质心拖向「平均人」。
    """
    speaker_model = getattr(model, "spk_model", None)
    if speaker_model is None:
        return None
    inference = getattr(speaker_model, "inference", None)
    if inference is None:
        return None
    loaded = _read_wav_mono(wav_path)
    if loaded is None:
        return None
    audio, rate = loaded
    try:
        device = str(next(speaker_model.parameters()).device)
    except (AttributeError, StopIteration, TypeError):
        return None
    vectors: list[Any] = []
    owners: list[int] = []
    minimum = int(rate * 0.2)
    for index, (start, end, _label) in enumerate(spans):
        lo = max(0, int(start * rate))
        hi = min(audio.size, int(end * rate))
        if hi - lo < minimum:
            continue
        try:
            results, _meta = inference([audio[lo:hi]], fs=rate, device=device)
            tensor = results[0]["spk_embedding"]
            vector = tensor.detach().cpu().numpy().reshape(-1)
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError):
            return None
        vectors.append(vector / max(float(np.linalg.norm(vector)), 1e-8))
        owners.append(index)
    if not vectors:
        return None
    return np.vstack(vectors).astype("float32"), np.array(owners, dtype="int")


def _purity_of(block: Any) -> float:
    """一簇嵌入的平均两两余弦；单句簇没有「内部一致」可言，记 0。"""
    count = int(block.shape[0])
    if count < 2:
        return 0.0
    similarity = block @ block.T
    upper = similarity[np.triu_indices(count, k=1)]
    return float(upper.mean()) if upper.size else 0.0


def _vote_sentences(labels: Any, owners: Any, count: int) -> Any:
    """窗级标签按句投票成句级标签（平票取先出现的那一簇，结果确定）。"""
    votes: list[dict[int, int]] = [{} for _ in range(count)]
    for label, owner in zip(labels.tolist(), owners.tolist(), strict=True):
        bucket = votes[owner]
        bucket[label] = bucket.get(label, 0) + 1
    chosen = []
    for bucket in votes:
        if not bucket:
            chosen.append(0)
            continue
        ranked = sorted(bucket.items(), key=lambda item: (-item[1], item[0]))
        chosen.append(int(ranked[0][0]))
    return np.array(chosen, dtype="int")


def _stack(parts: list[Any]) -> Any | None:
    """各片嵌入按顺序拼成整集矩阵；一片缺就整体放弃（不做半截聚类）。"""
    if not parts:
        return None
    try:
        return np.vstack(parts)
    except ValueError:
        return None


def _spectral_of(model: Any) -> Any | None:
    """取 funasr 聚类后端的谱聚类入口（我们的包装类持有 inner）。"""
    backend = getattr(model, "cb_model", None)
    inner = getattr(backend, "_inner", backend)
    return getattr(inner, "spectral_cluster", None)


def _sklearn_spectral(X: Any, k: int) -> Any:
    """没有 funasr 聚类后端时的兜底：余弦亲和度的谱聚类。"""
    from sklearn.cluster import SpectralClustering

    return SpectralClustering(
        n_clusters=int(k), affinity="cosine", assign_labels="kmeans", random_state=0
    ).fit_predict(X)


def _resolve_spectral(model: Any, count: int) -> Any | None:
    """优先 sklearn 兜底；窗口数过多时退回 funasr 后端，避免 O(n³) 谱分解。"""
    spectral = _spectral_of(model)
    if count <= _FALLBACK_SPECTRAL_MAX:
        return _sklearn_spectral
    return spectral


def _diarize_windows(
    segments: list[AsrSegment], max_seconds: float = _DIARIZE_WINDOW_S
) -> list[tuple[float, float, int]]:
    """把台词段按字时间戳切成 ≤max_seconds 的声纹窗口（只提声纹，不改字幕分段）。"""
    windows: list[tuple[float, float, int]] = []
    for segment in segments:
        words = segment.words or []
        if len(words) < 2:
            windows.append((segment.start, segment.end, len(windows)))
            continue
        start, end = words[0].start, words[0].end
        for word in words[1:]:
            if word.end - start > max_seconds:
                windows.append((start, end, len(windows)))
                start = word.start
            end = word.end
        windows.append((start, end, len(windows)))
    return windows


def _whisper_snapshot(models_dir: Path | None) -> Path | None:
    """本项目自带的 faster-whisper 权重里优先的一档（medium > small > base）。"""
    if models_dir is None:
        return None
    root = models_dir / "asr" / "faster-whisper"
    if not root.is_dir():
        return None
    found: list[tuple[int, Path]] = []
    for model_dir in root.glob("models--*"):
        name = model_dir.name
        rank = 0 if "medium" in name else (1 if "small" in name else 2)
        for snapshot in model_dir.glob("snapshots/*"):
            if (snapshot / "model.bin").is_file():
                found.append((rank, snapshot))
    if not found:
        return None
    found.sort(key=lambda item: item[0])
    return found[0][1]


def _whisper_bounds(
    wav_path: Path, models_dir: Path | None
) -> list[tuple[float, float, str]] | None:
    """whisper 的句子边界（带文本，供按字符对齐切字）。拿不到就 None。"""
    snapshot = _whisper_snapshot(models_dir)
    if snapshot is None:
        return None
    key = str(snapshot)
    model = _WHISPER_MODELS.get(key)
    if model is None:
        try:
            from faster_whisper import WhisperModel

            model = WhisperModel(
                key,
                device="cpu",
                compute_type="int8",
                cpu_threads=min(8, os.cpu_count() or 4),
            )
        except Exception as exc:  # noqa: BLE001 - 可选依赖/权重缺失一律降级
            _LOGGER.warning(
                "借 whisper 句界没成（%s: %s），按原分段继续", type(exc).__name__, exc
            )
            return None
        _WHISPER_MODELS[key] = model
    try:
        segments, _info = model.transcribe(
            str(wav_path), language="zh", vad_filter=False, beam_size=5
        )
        bounds = [
            (float(seg.start), float(seg.end), seg.text.strip())
            for seg in segments
            if seg.end > seg.start
        ]
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning(
            "whisper 句界转写失败（%s: %s），按原分段继续", type(exc).__name__, exc
        )
        return None
    return bounds or None


def _resegment_by_bounds(
    segments: list[AsrSegment], bounds: list[tuple[float, float, str]]
) -> list[AsrSegment]:
    """按 whisper 的句子边界重切段落：切点落在字与字之间，文本一个字不丢。

    按字符对齐而不是按字时间切：paraformer 的字戳是插值的，和真边界差
    0.2~0.3s，按时间归属会把上一句的尾字带进下一句（实测切出「了你自己吃吧一」；
    对齐后是干净的「不等了你自己吃吧」）。
    """
    words = [word for segment in segments for word in segment.words]
    if not words:
        return []
    para = "".join(word.word for word in words)

    def clean(text: str) -> str:
        return re.sub(r"[^\w]", "", text)

    pairs = [(bound, clean(bound[2])) for bound in bounds]
    pairs = [(bound, text) for bound, text in pairs if text]
    if not pairs:
        return []
    kept = [bound for bound, _ in pairs]
    parts = [text for _, text in pairs]
    whisper_full = "".join(parts)

    mapping: dict[int, int] = {}
    matcher = difflib.SequenceMatcher(None, whisper_full, para, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                mapping[i1 + offset] = j1 + offset
        elif i2 > i1 and j2 > j1:
            span = i2 - i1
            for offset in range(span):
                mapping[i1 + offset] = j1 + min(offset * (j2 - j1) // span, j2 - j1 - 1)

    cuts: list[int] = [0]
    cursor = 0
    for part in parts:
        cursor += len(part)
        target = mapping.get(cursor)
        if target is None:
            target = len(words) if cursor >= len(whisper_full) else cuts[-1]
        cuts.append(max(target, cuts[-1]))
    if cuts[-1] < len(words):
        cuts.append(len(words))

    out: list[AsrSegment] = []
    for index, (_start, _end, _text) in enumerate(kept):
        picked = words[cuts[index] : cuts[index + 1]]
        if not picked:
            continue
        out.append(
            AsrSegment(
                start=round(picked[0].start, 2),
                end=round(picked[-1].end, 2),
                text=simplify("".join(word.word for word in picked)),
                words=picked,
            )
        )
    return out


def _label_resegmented(
    segments: list[AsrSegment],
    model: Any,
    spectral: Any,
    wav_path: Path,
    *,
    embedder: _Embedder | None = None,
) -> list[AsrSegment] | None:
    """重切后的段落一句一条声纹——边界干净了，声纹才不是「平均人」。"""
    spans = [(segment.start, segment.end, index) for index, segment in enumerate(segments)]
    extracted = (embedder or _sentence_embeddings)(model, wav_path, spans)
    if extracted is None:
        return None
    vectors, owners = extracted
    if int(vectors.shape[0]) < 2:
        return None
    labels = global_labels(vectors, spectral)
    if labels is None or len(labels) != int(vectors.shape[0]):
        return None
    labeled = {
        int(owner): int(label)
        for owner, label in zip(owners.tolist(), labels.tolist(), strict=True)
    }
    if len(labeled) < len(segments):
        # 提不出声纹的短段（<0.2s，常是「我」「嗯」这种一个字的段）别留空角色：
        # 跟时间上最近的已定段走，否则界面上会出现角色栏空白的孤段。
        known = sorted(labeled)
        for index in range(len(segments)):
            if index in labeled:
                continue
            center = (segments[index].start + segments[index].end) / 2
            nearest = min(
                known,
                key=lambda i: min(
                    abs(segments[i].start - center), abs(segments[i].end - center)
                ),
            )
            labeled[index] = labeled[nearest]
    merged = [
        (segments[index].start, segments[index].end, label)
        for index, label in sorted(labeled.items())
    ]
    return _assign_speakers(segments, merged)
