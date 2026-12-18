"""audio.cpp MOSS 转写+说话人分离引擎（GGUF，单文件）；逐字时间戳由对齐模型补出。

MOSS 只给分段的起止时间。下游（字幕融合、转写精炼）靠字的实测时间定句子的起止，
所以转写之后再调 Qwen3 Forced Aligner 把全文逐字对回音频，字戳落进每段的 words。
对齐模型没装或对齐失败时转写结果照常返回，只是不带字戳（时间只到分段）。
"""

from __future__ import annotations

import io
import json
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
import wave
from itertools import pairwise
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.fusion import _marks
from dramaclip.engines.analysis.models import AsrSegment, WordSpan
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra import compute, gpu
from dramaclip.infra.model_manager import audio_assets

FAMILY = "moss_transcribe_diarize"
_MODEL_REL = Path("MOSS-Transcribe-Diarize-GGUF") / "moss-transcribe-diarize-bf16.gguf"
MODEL_SIZE = 1_833_018_080
MODEL_SHA256 = "5bc627289e2586fc2d9269afda15a305e545a4ff3512c902889be71d58e56ad5"
#: 对齐模型与转写模型同在 asr/audiocpp 下，按家族名归档
ALIGNER_FAMILY = "qwen3_forced_aligner"
_ALIGNER_REL = Path("Qwen3-ForcedAligner-0.6B-GGUF") / "qwen3-forced-aligner-0.6b-q8_0.gguf"
ALIGNER_SIZE = 1_142_622_368
_COMPONENT = "asr.audiocpp"
_TRANSCRIBE_TIMEOUT_S = 1800.0
_ALIGN_TIMEOUT_S = 1800.0
#: 对齐模型的音频编码器吃不下整集，整集按分段之间的空隙切开送，每段不超过这么长
_ALIGN_CHUNK_S = 60.0
#: 送对齐的音频段在首尾分段外、以及长空隙两侧各多带一点，免得切掉起音和收尾
_ALIGN_PAD_S = 2.0
#: 对齐接口的语言要写英文全称
_ALIGNER_LANGUAGE = "Chinese"
#: 对上的字占转写字的比例不到一半，说明对齐结果与转写文本对不上，时间不可信
_ALIGN_MIN_MATCHED = 0.5
#: 逐字对不上时在对齐结果里向前找同一个字的最远距离；再远就当这个字没有实测时间
_ALIGN_SYNC_LOOKAHEAD = 8


def model_path(models_dir: Path) -> Path:
    return models_dir / "asr" / "audiocpp" / FAMILY / _MODEL_REL


def aligner_path(models_dir: Path) -> Path:
    return models_dir / "asr" / "audiocpp" / ALIGNER_FAMILY / _ALIGNER_REL


def _sized_file(path: Path, size: int) -> Path | None:
    try:
        return path if path.is_file() and path.stat().st_size == size else None
    except OSError:
        return None


def installed_model(models_dir: Path) -> Path | None:
    return _sized_file(model_path(models_dir), MODEL_SIZE)


def installed_aligner(models_dir: Path) -> Path | None:
    return _sized_file(aligner_path(models_dir), ALIGNER_SIZE)


def available(models_dir: Path) -> bool:
    return audio_assets.installed(models_dir.parent) and installed_model(models_dir) is not None


def _wav_info(wav_path: Path) -> tuple[int, float]:
    """(采样率, 时长秒)；读不出来按 16k、0 秒算。"""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = int(wf.getframerate())
            frames = int(wf.getnframes())
            return (rate if rate > 0 else 16000, frames / rate if rate > 0 else 0.0)
    except (OSError, wave.Error, EOFError):
        return 16000, 0.0


def _time_of(item: dict[str, Any], key: str, rate: int) -> float:
    sample_key = f"{key}_sample"
    if sample_key in item:
        try:
            return float(item[sample_key]) / float(rate)
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(item.get(key, 0.0))
    except (TypeError, ValueError):
        return 0.0


def _speaker_at(start: float, end: float, turns: list[tuple[float, float, str]]) -> str | None:
    best: str | None = None
    best_overlap = 0.0
    for turn_start, turn_end, speaker in turns:
        overlap = min(end, turn_end) - max(start, turn_start)
        if overlap > best_overlap:
            best_overlap = overlap
            best = speaker
    return best


def parse_result(
    result: dict[str, Any], *, sample_rate: int = 16000, diarize: bool = True
) -> list[AsrSegment]:
    turns: list[tuple[float, float, str]] = []
    raw_turns = result.get("speaker_turns")
    if isinstance(raw_turns, list):
        for item in raw_turns:
            if not isinstance(item, dict):
                continue
            turn_speaker = str(item.get("speaker_id") or "").strip()
            if turn_speaker == "":
                continue
            turns.append(
                (
                    _time_of(item, "start", sample_rate),
                    _time_of(item, "end", sample_rate),
                    turn_speaker,
                )
            )
    raw_segments = result.get("segments")
    source_items: list[dict[str, Any]] = (
        [item for item in raw_segments if isinstance(item, dict)]
        if isinstance(raw_segments, list) and raw_segments
        else [item for item in raw_turns if isinstance(item, dict)]
        if isinstance(raw_turns, list)
        else []
    )
    segments: list[AsrSegment] = []
    for item in source_items:
        text = str(item.get("text") or "").strip()
        if text == "":
            continue
        start = _time_of(item, "start", sample_rate)
        end = _time_of(item, "end", sample_rate)
        if end < start:
            end = start
        speaker: str | None = (
            str(item.get("speaker_id") or "").strip() or _speaker_at(start, end, turns)
            if diarize
            else None
        )
        segments.append(
            AsrSegment(
                start=round(start, 3),
                end=round(end, 3),
                text=text,
                speaker=speaker or None,
            )
        )
    return segments


def _letters(text: str) -> list[str]:
    """进对齐文本的字：全半角归一后的字母与数字；标点、空白、符号不进对齐。"""
    return [ch for ch in unicodedata.normalize("NFKC", text) if ch.isalnum()]


def _seconds(item: dict[str, Any], key: str) -> float:
    """对齐返回里的时刻：有秒就用秒，只有采样点时按 16k 折算。"""
    value = item.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    sample = item.get(f"{key}_sample")
    return float(sample) / 16000.0 if isinstance(sample, (int, float)) else 0.0


def timed_chars(result: dict[str, Any]) -> list[tuple[str, float, float]]:
    """对齐返回摊成逐字 (字, 起, 止)；一个计时单位带几个字时在它的时段里均分。"""
    out: list[tuple[str, float, float]] = []
    for item in result.get("words") or []:
        if not isinstance(item, dict):
            continue
        chars = _letters(str(item.get("word") or item.get("text") or ""))
        if not chars:
            continue
        start, end = _seconds(item, "start"), _seconds(item, "end")
        step = (end - start) / len(chars)
        out.extend(
            (char, start + index * step, start + (index + 1) * step)
            for index, char in enumerate(chars)
        )
    return out


def alignment_chunks(
    segments: list[AsrSegment], max_seconds: float = _ALIGN_CHUNK_S
) -> list[tuple[float, float, range]]:
    """把转写分段并成一段段送对齐的音频区间：(起点秒, 终点秒, 段序号范围)。

    切点取相邻两段之间空隙的中点，空隙太长时两边各只带 _ALIGN_PAD_S 秒余量；
    每段音频不超过 max_seconds，单个分段再长也不拆。
    """
    cuts = [(left.end + right.start) / 2 for left, right in pairwise(segments)]
    starts = [max(segments[0].start - _ALIGN_PAD_S, 0.0)]
    starts += [
        max(cut, seg.start - _ALIGN_PAD_S) for cut, seg in zip(cuts, segments[1:], strict=True)
    ]
    ends = [
        min(cut, seg.end + _ALIGN_PAD_S) for cut, seg in zip(cuts, segments[:-1], strict=True)
    ]
    ends.append(segments[-1].end + _ALIGN_PAD_S)
    chunks: list[tuple[float, float, range]] = []
    first = 0
    for last in range(1, len(segments)):
        if ends[last] - starts[first] > max_seconds:
            chunks.append((starts[first], ends[last - 1], range(first, last)))
            first = last
    chunks.append((starts[first], ends[-1], range(first, len(segments))))
    return chunks


def _wav_slice(wav_path: Path, start: float, end: float) -> bytes:
    """从整条音频里切出 [start, end) 秒，封成一条完整的 wav；采样率、位宽、声道照原样。"""
    with wave.open(str(wav_path), "rb") as source:
        rate = source.getframerate()
        first = max(0, int(start * rate))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as piece:
            piece.setparams(source.getparams())
            source.setpos(first)
            piece.writeframes(source.readframes(max(0, int(end * rate) - first)))
        return buffer.getvalue()


def attach_word_spans(
    segments: list[AsrSegment], timed: list[tuple[str, float, float]]
) -> tuple[list[AsrSegment] | None, int]:
    """对齐结果按字序落进各段的 words，返回 (带字戳的新段, 对上的字数)；新段为 None 表示对齐不可信。

    words 与段文本的内容字一一对应——融合按这个数对齐，差一个整集回落。对不上的字
    （符号、对齐漏掉的字）时间钳到前一个实测字的结束；整段都没对上时按字数在分段起止里均分。
    """
    rows: list[list[tuple[str, list[str]]]] = []
    letter_count = 0
    for seg in segments:
        row = [(char, _letters(char)) for char, _post in _marks(seg.text)]
        rows.append(row)
        letter_count += sum(1 for _char, normalized in row if normalized)
    if letter_count == 0:
        return None, 0
    spans: list[list[tuple[float, float] | None]] = [[] for _ in segments]
    cursor = matched = 0
    for index, row in enumerate(rows):
        for _char, normalized in row:
            hit = None
            if normalized:
                key = normalized[0]
                limit = min(cursor + _ALIGN_SYNC_LOOKAHEAD, len(timed))
                hit = next((j for j in range(cursor, limit) if timed[j][0] == key), None)
            if hit is None:
                spans[index].append(None)
                continue
            spans[index].append((timed[hit][1], timed[hit][2]))
            cursor = hit + 1
            matched += 1
    if matched < letter_count * _ALIGN_MIN_MATCHED:
        return None, matched
    armed: list[AsrSegment] = []
    for index, (seg, row) in enumerate(zip(segments, rows, strict=True)):
        items = [(char, span) for (char, _normalized), span in zip(row, spans[index], strict=True)]
        armed.append(seg.model_copy(update={"words": _segment_words(seg, items)}))
    return armed, matched


def _segment_words(
    segment: AsrSegment, items: list[tuple[str, tuple[float, float] | None]]
) -> list[WordSpan]:
    """一段的内容字配上时间：实测优先，没对上的字钳到前一个实测字的结束。"""
    if not items:
        return []
    measured = [span for _char, span in items if span is not None]
    if not measured:
        width = max(segment.end - segment.start, 0.0) / len(items)
        return [
            WordSpan(
                start=round(segment.start + index * width, 3),
                end=round(segment.start + (index + 1) * width, 3),
                word=char,
            )
            for index, (char, _span) in enumerate(items)
        ]
    words: list[WordSpan] = []
    clamp = measured[0][0]
    for char, span in items:
        if span is not None:
            clamp = span[1]
            words.append(WordSpan(start=round(span[0], 3), end=round(span[1], 3), word=char))
        else:
            words.append(WordSpan(start=round(clamp, 3), end=round(clamp, 3), word=char))
    return words


def _multipart(fields: dict[str, str], audio: bytes) -> tuple[bytes, str]:
    """对齐接口收 multipart：文本字段在前，音频文件垫底。"""
    boundary = f"----dramaclip-{uuid.uuid4().hex}"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.append(
        b"--"
        + boundary.encode()
        + b'\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\n"
        + audio
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _request_alignment(
    server: audiocpp_runtime.AudiocppServer, text: str, audio: bytes, *, timeout: float
) -> dict[str, Any]:
    """调 /v1/audio/alignments，把一段音频的转写文本逐字对回这段音频。"""
    body, content_type = _multipart(
        {"model": ALIGNER_FAMILY, "text": text, "language": _ALIGNER_LANGUAGE}, audio
    )
    request = urllib.request.Request(
        f"{server.base_url}/v1/audio/alignments",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"audio.cpp 对齐失败（HTTP {exc.code}）：{detail}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"audio.cpp 对齐请求失败：{exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("audio.cpp 对齐返回格式异常")
    error = data.get("error")
    if isinstance(error, dict):
        raise RuntimeError(f"audio.cpp 对齐失败：{error.get('message') or error}")
    result = data.get("result")
    return result if isinstance(result, dict) else data


def align_letters(
    server: audiocpp_runtime.AudiocppServer,
    wav_path: Path,
    segments: list[AsrSegment],
    *,
    timeout: float,
) -> list[tuple[str, float, float]]:
    """逐段音频调对齐，返回全片统一的逐字时间 (字, 起, 止)，时间相对整条音频。

    某一段对齐失败只影响这一段的字（它们没有实测时间），不拖垮其余各段。
    """
    timed: list[tuple[str, float, float]] = []
    for start, end, members in alignment_chunks(segments):
        text = "".join("".join(_letters(segments[index].text)) for index in members)
        if not text:
            continue
        try:
            result = _request_alignment(
                server, text, _wav_slice(wav_path, start, end), timeout=timeout
            )
        except Exception as exc:  # noqa: BLE001 - 单段失败只丢这一段的字戳
            _LOGGER.warning("字级对齐失败（音频 %.1f–%.1f 秒这一段）：%s", start, end, exc)
            continue
        timed.extend(
            (char, char_start + start, char_end + start)
            for char, char_start, char_end in timed_chars(result)
        )
    return timed


class AudiocppAsrEngine:
    """MOSS-Transcribe-Diarize：转写、说话人分离与分段一次产出，字级时间戳由对齐模型补。"""

    supports_diarization = True
    supports_hotwords = False

    def __init__(
        self,
        models_dir: Path,
        data_dir: Path | None = None,
        *,
        device: str = "auto",
        diarize: bool = True,
    ) -> None:
        self._models_dir = models_dir
        self._data_dir = data_dir or models_dir.parent
        self._device = compute.normalize_requested(device)
        self._diarize = diarize
        self._report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return "audiocpp"

    def compute(self) -> compute.ComputeReport | None:
        return self._report

    def close(self) -> None:
        return

    def _ensure_ready(self) -> tuple[str, str]:
        if not audio_assets.installed(self._data_dir):
            raise RuntimeError("语音运行时未安装：请先到引擎中心下载")
        if installed_model(self._models_dir) is None:
            raise RuntimeError(
                "缺 MOSS 转写模型（MOSS-Transcribe-Diarize GGUF）：先在引擎中心下载"
            )
        return audiocpp_runtime.backend_for(self._data_dir, self._device)

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if hotwords.strip():
            raise ValueError(
                "MOSS 转写不支持热词：请关闭热词后重试"
            )
        backend, note = self._ensure_ready()
        host = audiocpp_runtime.acquire_host(
            self._data_dir, backend, requested=self._device, reason=note
        )
        request: dict[str, Any] = {"audio": str(wav_path.resolve())}
        if language.strip() and language.strip() != "auto":
            request["language"] = language.strip()
        started = time.monotonic()
        try:
            result = host.request_task(FAMILY, request, timeout=_TRANSCRIBE_TIMEOUT_S)
        finally:
            host.release()
        if not isinstance(result, dict):
            raise RuntimeError("MOSS 转写返回格式异常")
        rate, duration = _wav_info(wav_path)
        segments = parse_result(result, sample_rate=rate, diarize=self._diarize)
        _LOGGER.info(
            "audio.cpp MOSS 转写：%d 段，音频 %.1f 秒用了 %.1f 秒",
            len(segments),
            duration,
            time.monotonic() - started,
        )
        segments = self._align(wav_path, segments, backend)
        self._report = compute.ComputeReport(
            component=_COMPONENT,
            requested=self._device,
            resolved=backend,
            actual=backend,
            fallback=False,
            reason=note if backend == "cpu" else "",
            device=backend,
        )
        return segments

    def _align(
        self, wav_path: Path, segments: list[AsrSegment], backend: str
    ) -> list[AsrSegment]:
        """转写后补字级时间。对齐是增强步骤：模型没装或失败都原样返回，时间只到分段。"""
        if not segments:
            return segments
        aligner = installed_aligner(self._models_dir)
        if aligner is None:
            _LOGGER.warning(
                "对齐模型未安装（%s）：转写只有分段时间，没有字级时间戳",
                aligner_path(self._models_dir).name,
            )
            return segments
        server = audiocpp_runtime.AudiocppServer(
            exe=audio_assets.server_exe(self._data_dir),
            data_dir=self._data_dir,
            models=[
                audiocpp_runtime.AudiocppModel(
                    id=ALIGNER_FAMILY,
                    family=ALIGNER_FAMILY,
                    path=aligner,
                    task="align",
                    mode="offline",
                )
            ],
            backend=backend,
            device_name=(
                ""
                if backend == "cpu"
                else gpu.preferred_adapter_name(gpu.snapshot(), backend=backend)
            ),
        )
        started = time.monotonic()
        try:
            server.ensure()
            timed = align_letters(server, wav_path, segments, timeout=_ALIGN_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - 对齐失败只降级，不能让转写结果作废
            _LOGGER.warning("字级对齐失败，转写只有分段时间：%s", exc)
            return segments
        finally:
            server.close()
        aligned, matched = attach_word_spans(segments, timed)
        if aligned is None:
            _LOGGER.warning("字级对齐没对上（只对上 %d 字），转写只有分段时间", matched)
            return segments
        _LOGGER.info(
            "audio.cpp 字级对齐：%d 段对上 %d 字，用了 %.1f 秒",
            len(aligned),
            matched,
            time.monotonic() - started,
        )
        return aligned
