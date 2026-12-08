"""标准 OpenAI 音频转写兼容端点（/v1/audio/transcriptions）。

这是“广度适配器”，不是百炼 SDK 质量线的替代：能接 Whisper 系（句级/字级
时间戳）与只回文本的兼容服务（如 SenseVoice）。标准协议没有统一的说话人
字段，所以 ``supports_diarization`` 恒为 False；显式要求分离由上层
``_resolve_diarization`` 负责报错，不在这里伪造角色。

超时/限流退避与百炼云端同节奏；``verbose_json`` 被服务商拒绝时回退
``json``，此时时间轴降级为「按停顿切片」而非静默丢段。
"""

from __future__ import annotations

import json
import re
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.asr.endpoint import resolve_transcription_endpoint
from dramaclip.engines.analysis.models import AsrSegment, WordSpan
from dramaclip.infra import compute

_CJK = re.compile(r"[\u3400-\u9fff]")
_SENTENCE_END = ("。", "！", "？", ".", "!", "?")


class _HttpStatus(Exception):
    """HTTP 非 2xx：保留状态码与响应原文，供回退/重试判据使用。"""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class OpenaiCompatAsrEngine:
    """标准音频转写兼容端点：multipart 上传，按服务商能力解析时间戳。"""

    # 单片上限：标准端点多数 25MB；60s 16k 单声道 wav 约 1.9MB，且文本-only
    # 服务商的“整片一句”不会粗到 4 分钟。停顿切分仍优先落在真实停顿上。
    _CHUNK_S = 60.0
    _NET_BACKOFF = (5.0, 15.0)
    _VERBOSE_FALLBACK_STATUS = frozenset({400, 422})
    _RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})

    def __init__(
        self,
        api_key: str,
        model: str = "",
        base_url: str = "",
        diarization: bool = False,
    ) -> None:
        # 与其它已接线引擎一致：构造期不拦 Key/地址，调用期按分档报错
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._base_url = base_url.strip().rstrip("/")
        self._diarization = diarization
        self._endpoint = resolve_transcription_endpoint(self._base_url)
        self._last_report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return f"openai_compat_asr:{self._model or 'unset'}"

    @property
    def supports_diarization(self) -> bool:
        return False

    supports_hotwords = True  # 随请求透传；服务商认不认是它的事，这边不拦

    def compute(self) -> compute.ComputeReport | None:
        return self._last_report

    def close(self) -> None:
        """兼容端点无长驻资源；清空最近回执并保持幂等。"""
        self._last_report = None

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if self._api_key == "":
            raise ValueError(
                "OpenAI 兼容 ASR 需要 API Key：引擎中心 → 语音识别 ASR → 云端配置，"
                "启用并保存密钥"
            )
        if self._endpoint == "":
            raise ValueError(
                "OpenAI 兼容 ASR 需要接口地址：引擎中心 → 语音识别 ASR → 云端配置，"
                "填服务商的 base_url（如 https://api.siliconflow.cn/v1）"
            )
        if self._model == "":
            raise ValueError("OpenAI 兼容 ASR 需要模型名：请在云端配置里填写服务商模型")

        chunks = self._chunks(wav_path)
        segments: list[AsrSegment] = []
        with tempfile.TemporaryDirectory(prefix="asr-compat-") as tmp:
            work = Path(tmp)
            for clip, clip_path in pause_split.split_wav(wav_path, chunks, work):
                payload = self._call(clip_path, language, hotwords)
                segments.extend(self._segments(clip, payload))
        segments.sort(key=lambda segment: segment.start)
        self._last_report = compute.cloud("asr.openai_compat")
        return segments

    def _chunks(self, wav_path: Path) -> list[pause_split.Clip]:
        """能量停顿切 ≤_CHUNK_S；分析失败退整条，超限片硬等分兜底。"""
        import wave

        try:
            clips = pause_split.speech_clips(wav_path, max_clip_s=self._CHUNK_S)
        except (OSError, pause_split.PauseAnalysisUnavailable) as exc:
            with wave.open(str(wav_path), "rb") as wf:
                duration = wf.getnframes() / wf.getframerate()
            _LOGGER.warning(
                "兼容端点停顿切分退回整条后按 %ss 硬等分（%s: %s）：切点不再落在真实停顿上",
                self._CHUNK_S,
                type(exc).__name__,
                exc,
            )
            clips = [pause_split.Clip(0.0, duration)]
        chunks: list[pause_split.Clip] = []
        for clip in clips:
            span = clip.end - clip.start
            if span <= self._CHUNK_S:
                chunks.append(clip)
                continue
            parts = int(span / self._CHUNK_S) + (1 if span % self._CHUNK_S else 0)
            step = span / parts
            for k in range(parts):
                chunks.append(
                    pause_split.Clip(clip.start + k * step, clip.start + (k + 1) * step)
                )
        return chunks

    def _safe_detail(self, detail: str) -> str:
        """服务商错误体可能回显 Authorization，离开引擎前替换本密钥。"""
        if not detail:
            return ""
        return detail.replace(self._api_key, "[REDACTED]") if self._api_key else detail

    def _call(self, clip_path: Path, language: str, hotwords: str) -> dict[str, Any]:
        """单片请求；verbose_json 被拒时回退 json，网络/限流短退避。"""
        last_error: str | None = None
        for attempt in range(len(self._NET_BACKOFF) + 1):
            try:
                try:
                    return self._post(clip_path, language, hotwords, verbose=True)
                except _HttpStatus as exc:
                    if exc.status in self._VERBOSE_FALLBACK_STATUS:
                        _LOGGER.info(
                            "兼容端点拒绝 verbose_json（HTTP %s），回退 json：%s",
                            exc.status,
                            self._safe_detail(exc.detail)[:120],
                        )
                        return self._post(clip_path, language, hotwords, verbose=False)
                    raise
            except _HttpStatus as exc:
                last_error = str(exc)
                if exc.status in self._RETRY_STATUS and attempt < len(self._NET_BACKOFF):
                    pause = self._NET_BACKOFF[attempt]
                    _LOGGER.warning(
                        "兼容端点转写失败（HTTP %s），%.0fs 后重试 (%d/%d)",
                        exc.status,
                        pause,
                        attempt + 1,
                        len(self._NET_BACKOFF),
                    )
                    time.sleep(pause)
                    continue
                raise RuntimeError(
                    f"兼容端点转写失败：HTTP {exc.status}: {self._safe_detail(exc.detail)[:300]}"
                ) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < len(self._NET_BACKOFF):
                    pause = self._NET_BACKOFF[attempt]
                    _LOGGER.warning(
                        "兼容端点转写网络失败（%s），%.0fs 后重试 (%d/%d)",
                        exc,
                        pause,
                        attempt + 1,
                        len(self._NET_BACKOFF),
                    )
                    time.sleep(pause)
                    continue
                raise RuntimeError(
                    f"兼容端点转写失败（{self._model}，已重试 {len(self._NET_BACKOFF)} 次）："
                    f"{last_error}"
                ) from exc
        raise RuntimeError(f"兼容端点转写失败：{last_error or '未知错误'}")

    def _post(
        self, clip_path: Path, language: str, hotwords: str, *, verbose: bool
    ) -> dict[str, Any]:
        fields: list[tuple[str, str]] = [
            ("model", self._model),
            ("temperature", "0"),
            ("response_format", "verbose_json" if verbose else "json"),
        ]
        if verbose:
            # 标准 OpenAI Whisper 系与 Groq 都接受这一组；只回 text 的服务商会
            # 在 _call 里回退 json，不在这里猜。
            fields.append(("timestamp_granularities[]", "word"))
            fields.append(("timestamp_granularities[]", "segment"))
        if language.strip() not in ("", "auto"):
            fields.append(("language", language.strip()))
        if hotwords.strip() != "":
            # 兼容合同只有 prompt（Whisper 224 token 上限），不承诺各家热词表
            fields.append(("prompt", hotwords.strip()))
        body, content_type = _multipart_body(fields, clip_path)
        request = urllib.request.Request(
            self._endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": content_type,
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise _HttpStatus(exc.code, detail) from exc
        if not raw:
            raise RuntimeError("兼容端点响应为空——服务商没有返回转写结果")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"兼容端点响应不是 JSON（可能是不支持该端点的网关）：{raw[:120]!r}"
            ) from exc
        if not isinstance(payload, dict):
            raise RuntimeError("兼容端点响应不是 JSON 对象")
        return payload

    def _segments(self, clip: pause_split.Clip, payload: dict[str, Any]) -> list[AsrSegment]:
        raw_segments = payload.get("segments")
        if isinstance(raw_segments, list) and raw_segments:
            parsed: list[AsrSegment] = []
            for item in raw_segments:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text") or "").strip()
                start = _seconds(item.get("start"), clip.start)
                end = _seconds(item.get("end"), clip.end)
                words = _words(
                    item.get("words"),
                    clip.start,
                    start - clip.start,
                    end - clip.start,
                )
                if not words and text:
                    words = [WordSpan(start=start, end=end, word=text)]
                if text == "" and words:
                    text = _join_words(words)
                if text == "":
                    continue
                parsed.append(
                    AsrSegment(
                        start=round(start, 3),
                        end=round(max(start, end), 3),
                        text=text,
                        words=words,
                    )
                )
            if parsed:
                return parsed
        words = _words(
            payload.get("words"),
            clip.start,
            0.0,
            clip.end - clip.start,
        )
        if words:
            return _group_words(words)
        text = str(payload.get("text") or "").strip()
        if text == "":
            return []
        # 只回文本的服务商：用切片的真实起止做句级时间轴，至少不把整集丢成一句
        return [
            AsrSegment(
                start=round(clip.start, 3),
                end=round(clip.end, 3),
                text=text,
                words=[WordSpan(start=clip.start, end=clip.end, word=text)],
            )
        ]


def _multipart_body(fields: list[tuple[str, str]], file_path: Path) -> tuple[bytes, str]:
    boundary = f"----DramaClipASR{time.time_ns():x}"
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode()
        )
    filename = file_path.name.replace('"', "")
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\nContent-Type: audio/wav\r\n\r\n'
        ).encode()
    )
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _seconds(value: object, fallback: float) -> float:
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return max(0.0, out)


def _words(
    raw: object, clip_start: float, fallback_start: float, fallback_end: float
) -> list[WordSpan]:
    if not isinstance(raw, list):
        return []
    out: list[WordSpan] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("word") or item.get("text") or "").strip()
        if text == "":
            continue
        start = _seconds(item.get("start"), fallback_start) + clip_start
        end = _seconds(item.get("end"), fallback_end) + clip_start
        out.append(
            WordSpan(
                start=round(start, 3),
                end=round(max(start, end), 3),
                word=text,
            )
        )
    return out


def _group_words(words: list[WordSpan]) -> list[AsrSegment]:
    """无 segments 只有 words：按停顿/句末标点聚成句，避免一字一条字幕。"""
    groups: list[list[WordSpan]] = []
    current: list[WordSpan] = []
    for word in words:
        if current and (
            word.start - current[-1].end > 0.8
            or current[-1].word.endswith(_SENTENCE_END)
        ):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    out: list[AsrSegment] = []
    for group in groups:
        text = _join_words(group)
        if text == "":
            continue
        out.append(
            AsrSegment(
                start=round(group[0].start, 3),
                end=round(max(group[-1].end, group[0].start), 3),
                text=text,
                words=group,
            )
        )
    return out


def _join_words(words: list[WordSpan]) -> str:
    if any(_CJK.search(word.word) for word in words):
        return "".join(word.word for word in words).strip()
    return " ".join(word.word for word in words).strip()
