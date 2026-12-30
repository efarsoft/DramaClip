"""百炼云端 ASR：HTTP 直连原生端点，音频按 Base64 Data URI 提交。

官方 qwen-audio-3.1-asr-flash 同步接口只接受公网 URL 或 Base64 Data URI；
此前走 SDK 的 ``file://`` 会自动请求 ``/uploads?action=getPolicy`` 申请 OSS
上传凭证，失败时报的 ``InvalidApiKey`` 来自上传凭证接口而非语音模型本身。
现在按文档直接 POST
``{base}/services/aigc/multimodal-generation/generation``，本地切片编码成
Data URI 随请求发送，不再依赖 dashscope SDK 或 OSS 上传。

整集 wav 按接口时长上限切片（官方单次上限 5 分钟，代码留余量取 4 分钟），
逐片转写后按片起点偏移合并。开启说话人分离时不能按短句停顿切碎：每个短请求
都会独立编号，不同说话人可能都被编成 0，再按数字跨片合并会塌缩角色；因此短集
整段提交，超长音频只在时长上限附近硬等分。未开启分离时保留能量停顿切分，以
改善 BGM 素材的句界和字级时间戳。qwen-audio-3.1 系开启
``speaker_diarization_enabled`` 时响应带 ``output.sentences``；未开启时是单个
``output.sentence``，两条形态都要读。超长硬切片各自分离，跨片编号不保证对齐。
"""

from __future__ import annotations

import base64
import json
import tempfile
import time
import urllib.error
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr import cloud_telemetry
from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.diarize import _speaker_label
from dramaclip.engines.analysis.models import AsrSegment, WordSpan
from dramaclip.infra import cloud_governor, compute
from dramaclip.infra.dashscope_endpoint import resolve_dashscope_endpoint
from dramaclip.infra.openai_http import (
    auth_headers,
    json_body,
    mask_key,
    read_error_body,
)

_NO_WORDS_CODE = "ASR_RESPONSE_HAVE_NO_WORDS"  # 静音片/纯 BGM 片：无词不是失败
_ASR_PATH = "/services/aigc/multimodal-generation/generation"
_HTTP_TIMEOUT_S = 180
#: 多片并发识别上限：片内耗时主要是大块音频上传与远端转写等待，长集多片可重叠。
#: 保守取 2——单片是数 MB~十余 MB Base64，弱网上行与云端 QPS 都不适合更高并发；
#: 短剧单集通常只有一片，此时根本不开线程池。
_CHUNK_WORKERS = 2
#: 同一 ASR 模型跨分析作业/切片池的在途请求上限。单作业仍只有 2 个切片线程；
#: 多作业叠加时由进程级治理器兜底，具体 QPS 需以百炼配额和真实 429 校准。
_GOVERNOR_POLICY = cloud_governor.CloudPolicy(
    max_concurrency=4,
    max_attempts=3,
    network_backoff=(5.0, 15.0),
    rate_backoff=(10.0, 30.0),
    server_backoff=(5.0, 15.0),
    jitter_ratio=0.1,
)
#: 即时热词语义权重：普通热词 1~5，越大越倾向输出该词（5 最强普通档；50 为超级热词，本轮不用）。
_HOTWORD_WEIGHT = 5
#: 官方即时热词合并上限 2000 条；超出按输入顺序截断。
_MAX_VOCABULARY = 2000


def _vocabulary_of(hotwords: str) -> dict[str, int]:
    """空格分隔的热词串 → 接口要求的即时热词对象；空串/全空白返回空表。"""
    vocabulary: dict[str, int] = {}
    for term in hotwords.split():
        if term in vocabulary:
            continue
        vocabulary[term] = _HOTWORD_WEIGHT
        if len(vocabulary) >= _MAX_VOCABULARY:
            break
    return vocabulary


def _language_hints_of(language: str) -> list[str]:
    """语种提示：空/auto 走云端自动检测，其余单语种作为 language_hints 透传。"""
    value = language.strip()
    if value == "" or value.lower() == "auto":
        return []
    return [value]


def duration_chunks(duration_s: float, max_chunk_s: float) -> list[pause_split.Clip]:
    """按时长上限等分；短音频保持一整段，给云端分离完整上下文。"""
    if duration_s <= max_chunk_s:
        return [pause_split.Clip(0.0, duration_s)]
    parts = int(duration_s / max_chunk_s) + 1
    step = duration_s / parts
    return [
        pause_split.Clip(k * step, duration_s if k == parts - 1 else (k + 1) * step)
        for k in range(parts)
    ]


def _error_fields(detail: str) -> tuple[str, str]:
    """百炼错误体 → (code, message)；非 JSON 时把原文当 message。"""
    try:
        parsed = json.loads(detail)
    except json.JSONDecodeError:
        return "", detail
    if not isinstance(parsed, dict):
        return "", detail
    code = str(parsed.get("code") or "")
    message = str(parsed.get("message") or parsed.get("msg") or detail)
    return code, message


class DashscopeCloudAsrEngine:
    """百炼语音识别（云端，同步切片）：无本地模型，按量计费。"""

    # 单片上限：官方 5 分钟/次，切 4 分钟留合并与边界余量
    _CHUNK_S = 240.0

    # 只有这一族实测回传字级 speaker_id；fun-asr 系没有分离字段，要了也不会给
    _DIARIZED_MODEL_PREFIX = "qwen-audio-3.1"

    def __init__(
        self,
        api_key: str,
        model: str = "qwen-audio-3.1-asr-flash",
        diarization: bool = True,
        base_url: str = "",
    ) -> None:
        # Key 缺失不在构造期拦：所有已接线引擎必须能空载构造（wired 不变量），
        # 真正的调用在 transcribe 期按分档报错。
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._diarization = diarization
        self._base_url = base_url.strip()
        self._endpoint = resolve_dashscope_endpoint(self._base_url, _ASR_PATH)
        self._governor = cloud_governor.governor_for(
            "asr", "bailian", self._model, self._base_url, _GOVERNOR_POLICY
        )

    @property
    def name(self) -> str:
        return f"dashscope_cloud:{self._model}"

    def close(self) -> None:
        """云端引擎无长驻资源；保留方法以符合统一退役契约。"""
        return None

    @classmethod
    def supports_model(cls, model: str) -> bool:
        """按模型族判定分离能力——`asr.cloud_model` 能在工厂里换，声明就得跟着换。"""
        return model.startswith(cls._DIARIZED_MODEL_PREFIX)

    def compute(self) -> compute.ComputeReport | None:
        return compute.cloud("asr.cloud")

    @property
    def supports_diarization(self) -> bool:
        return self.supports_model(self._model)

    supports_hotwords = True  # 即时热词走 parameters.vocabulary 透传

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if self._api_key == "":
            raise ValueError(
                "百炼语音识别（云端）需要 API Key：请在引擎中心填写 asr.api_key"
            )
        with wave.open(str(wav_path), "rb") as wf:
            sample_rate = wf.getframerate()
        chunks = self._chunks(wav_path)
        vocabulary = _vocabulary_of(hotwords)
        language_hints = _language_hints_of(language)
        with tempfile.TemporaryDirectory(prefix="asr-cloud-") as tmp:
            work = Path(tmp)
            clips = pause_split.split_wav(wav_path, chunks, work)
            recognized = self._recognize_clips(
                clips,
                sample_rate=sample_rate,
                vocabulary=vocabulary,
                language_hints=language_hints,
            )
        # 必须按片起点归并后再顺序分配时间戳与 speaker：并发请求的完成顺序不固定，
        # 而 speaker 标签按出场顺序累计，乱序分配会让同一集的角色编号随调度抖动。
        segments: list[AsrSegment] = []
        labels: dict[int, str] = {}  # 云端 speaker_id → 角色X，按片时间序累计
        for clip, sentences in recognized:
            for sentence in sentences:
                segments.append(self._segment(clip.start, sentence, labels))
        segments.sort(key=lambda s: s.start)
        return segments

    def _recognize_clips(
        self,
        clips: list[tuple[pause_split.Clip, Path]],
        *,
        sample_rate: int,
        vocabulary: dict[str, int] | None = None,
        language_hints: list[str] | None = None,
    ) -> list[tuple[pause_split.Clip, list[dict[str, Any]]]]:
        """识别各切片，返回按片起点升序的 ``(clip, sentences)``。

        并发只覆盖无共享状态的 HTTP 调用（endpoint/key/模型只读，``_call`` 不写
        实例状态）；speaker 分配留在调用方归并后的主线程。单片直接顺序调用，
        省掉线程池；任一片失败按 future 原样上抛，与串行首错语义一致。
        """

        def _one(
            item: tuple[pause_split.Clip, Path],
        ) -> tuple[pause_split.Clip, list[dict[str, Any]]]:
            clip, clip_path = item
            started = time.perf_counter()
            sentences = self._call(
                clip_path,
                sample_rate=sample_rate,
                clip_seconds=clip.end - clip.start,
                vocabulary=vocabulary,
                language_hints=language_hints,
            )
            # 计数写入当前批次作用域；并发线程靠提交前复制的 ContextVar 命中同一收集器。
            cloud_telemetry.record_chunk(
                wall_s=time.perf_counter() - started, empty=not sentences
            )
            return clip, sentences

        if len(clips) <= 1 or _CHUNK_WORKERS <= 1:
            return [_one(item) for item in clips]

        results: list[tuple[pause_split.Clip, list[dict[str, Any]]]] = []
        with ThreadPoolExecutor(
            max_workers=min(_CHUNK_WORKERS, len(clips)),
            thread_name_prefix="asr-cloud-chunk",
        ) as pool:
            # 每个任务独立复制提交线程上下文：同一个 Context 不能被并发 run 重入。
            futures = [
                pool.submit(copy_context().run, _one, item) for item in clips
            ]
            for future in as_completed(futures):
                results.append(future.result())
        results.sort(key=lambda item: item[0].start)
        return results

    def _chunks(self, wav_path: Path) -> list[pause_split.Clip]:
        """返回提交片；分离模式保上下文，非分离模式按能量停顿改善句界。"""
        if self._diarization:
            with wave.open(str(wav_path), "rb") as wf:
                duration = wf.getnframes() / wf.getframerate()
            hard_chunks = duration_chunks(duration, self._CHUNK_S)
            if len(hard_chunks) > 1:
                _LOGGER.warning(
                    "音频超过 %.0fs，已硬等分为 %d 片；各云端切片独立做说话人分离，"
                    "跨片角色编号不保证一致",
                    self._CHUNK_S,
                    len(hard_chunks),
                )
            return hard_chunks

        try:
            clips = pause_split.speech_clips(wav_path, max_clip_s=self._CHUNK_S)
        except (OSError, pause_split.PauseAnalysisUnavailable) as exc:
            with wave.open(str(wav_path), "rb") as wf:
                duration = wf.getnframes() / wf.getframerate()
            _LOGGER.warning(
                "停顿切分退回整条后按 %ss 硬等分（%s: %s）：切点不再落在真实停顿上",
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

    def _call(
        self,
        clip_path: Path,
        *,
        sample_rate: int,
        clip_seconds: float,
        vocabulary: dict[str, int] | None = None,
        language_hints: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """单片同步转写，返回句子列表（字级 words 可能带 speaker_id）。

        音频按文档用 Base64 Data URI 提交，不触发 OSS 上传凭证流程。
        网络类异常短退避重试；业务响应（HTTP 4xx/5xx 或错误体）不重试如实上抛。
        """
        audio_b64 = base64.b64encode(clip_path.read_bytes()).decode("ascii")
        parameters: dict[str, Any] = {
            "format": "wav",
            "sample_rate": str(sample_rate),
        }
        if self._diarization:
            parameters["speaker_diarization_enabled"] = True
        if vocabulary:
            parameters["vocabulary"] = vocabulary
        if language_hints and not self._diarization:
            # 官方：开启说话人分离时 language_hints 会被忽略，干脆不发，保持调用形状最小。
            parameters["language_hints"] = language_hints
        payload = {
            "model": self._model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_audio",
                                "input_audio": {
                                    "data": f"data:audio/wav;base64,{audio_b64}"
                                },
                            }
                        ],
                    }
                ]
            },
            "parameters": parameters,
        }
        request = urllib.request.Request(
            self._endpoint,
            data=json_body(payload),
            headers=auth_headers(
                self._api_key,
                content_type="application/json",
                accept="application/json",
            ),
        )
        request.add_header("X-DashScope-SSE", "disable")
        body = self._send(request)
        return self._sentences(body, clip_seconds=clip_seconds)

    def _send(self, request: urllib.request.Request) -> dict[str, Any]:
        """发请求并解析 JSON；无词静音片返回空字典，其余失败按治理策略重试/上抛。"""

        def _request_once() -> dict[str, Any]:
            try:
                with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT_S) as resp:
                    raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise RuntimeError("云端转写返回了非对象 JSON")
                return parsed
            except urllib.error.HTTPError as exc:
                detail = mask_key(read_error_body(exc, limit=400), self._api_key)
                code, message = _error_fields(detail)
                if _NO_WORDS_CODE in f"{code} {message} {detail}".upper():
                    # 静音片/纯 BGM 片：整集里有一片没人说话是正常素材，不是接口故障。
                    _LOGGER.info("云端转写片无语音（%s）：按空片跳过", code)
                    return {}
                raise RuntimeError(
                    f"云端转写失败（{self._model}）: {code} {message}".strip()
                ) from exc
            except json.JSONDecodeError as exc:
                raise RuntimeError("云端转写返回了无法解析的 JSON") from exc

        def _on_retry(decision: cloud_governor.RetryDecision, exc: BaseException) -> None:
            cloud_telemetry.record_retry(decision.reason, decision.delay_s)
            _LOGGER.warning(
                "云端转写可重试失败（%s），%.1fs 后重试: %s",
                decision.reason,
                decision.delay_s,
                exc,
            )

        try:
            return self._governor.execute(
                _request_once, sleep=time.sleep, on_retry=_on_retry
            )
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001 - 保留旧版最终错误包装与 cause 链
            retries = max(0, _GOVERNOR_POLICY.max_attempts - 1)
            raise RuntimeError(
                f"云端转写失败（{self._model}，已重试 {retries} 次）: {exc}"
            ) from exc

    def _sentences(
        self, body: dict[str, Any], *, clip_seconds: float
    ) -> list[dict[str, Any]]:
        """按官方响应形态取句子：分离走 sentences，未分离走 sentence，最后兜底 text。"""
        if not body:
            return []
        out = body.get("output")
        if not isinstance(out, dict):
            code = str(body.get("code") or "")
            message = str(body.get("message") or "")
            if _NO_WORDS_CODE in f"{code} {message}".upper():
                _LOGGER.info("云端转写片无语音（%s）：按空片跳过", code)
                return []
            raise RuntimeError(
                f"云端转写失败（{self._model}）: {code} {message}".strip()
            )
        sentences = out.get("sentences")
        if isinstance(sentences, list) and sentences:
            return [item for item in sentences if isinstance(item, dict)]
        sentence = out.get("sentence")
        if isinstance(sentence, dict) and sentence:
            return [sentence]
        text = str(out.get("text") or "").strip()
        if text:
            return [
                {
                    "begin_time": 0,
                    "end_time": int(max(clip_seconds, 0.0) * 1000),
                    "text": text,
                }
            ]
        return []

    def _segment(
        self, offset_s: float, sentence: dict[str, Any], labels: dict[int, str]
    ) -> AsrSegment:
        """单句 → AsrSegment：片内毫秒时间戳 + 片起点偏移锚定到整集时间轴。"""
        start = int(sentence.get("begin_time", 0)) / 1000.0 + offset_s
        end = int(sentence.get("end_time", 0)) / 1000.0 + offset_s
        words: list[WordSpan] = []
        speaker_raw: int | None = None
        for w in sentence.get("words", []):
            text = str(w.get("text", "")).strip()
            if text == "":
                continue  # 词间空隙占位（" "）不带语义
            raw = w.get("speaker_id")
            if speaker_raw is None and raw is not None:
                speaker_raw = int(raw)
            words.append(
                WordSpan(
                    start=round(int(w.get("begin_time", 0)) / 1000.0 + offset_s, 3),
                    end=round(int(w.get("end_time", 0)) / 1000.0 + offset_s, 3),
                    word=text,
                )
            )
        text = str(sentence.get("text", "")).strip()
        if not words and text:
            # 无字级明细的模型（fun-asr 系）：整句一个词，时间不丢
            words = [WordSpan(start=round(start, 3), end=round(end, 3), word=text)]
        speaker: str | None = None
        if speaker_raw is not None:
            if speaker_raw not in labels:
                labels[speaker_raw] = _speaker_label(len(labels))
            speaker = labels[speaker_raw]
        return AsrSegment(
            start=round(start, 3),
            end=round(end, 3),
            text=text,
            speaker=speaker,
            words=words,
        )
