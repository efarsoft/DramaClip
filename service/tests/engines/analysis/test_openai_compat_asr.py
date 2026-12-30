"""标准 OpenAI 音频转写兼容端点：multipart 请求、时间戳解析与降级。

不真连外网：HTTP 链用桩响应验证「发出去的形状」与「收回来的三种结果」；
真实服务商验收需要业主的 Key/额度，不在这层假装。
"""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis.asr import openai_compat as mod
from dramaclip.engines.analysis.asr.endpoint import (
    cloud_engine_for_endpoint,
    resolve_transcription_endpoint,
)
from dramaclip.engines.analysis.asr.openai_compat import OpenaiCompatAsrEngine


def test_endpoint_resolver_accepts_the_three_practical_shapes() -> None:
    assert resolve_transcription_endpoint("https://api.siliconflow.cn/v1") == (
        "https://api.siliconflow.cn/v1/audio/transcriptions"
    )
    assert resolve_transcription_endpoint("https://api.groq.com/openai/v1") == (
        "https://api.groq.com/openai/v1/audio/transcriptions"
    )
    assert resolve_transcription_endpoint("https://api.openai.com") == (
        "https://api.openai.com/v1/audio/transcriptions"
    )
    full = "https://example.com/v1/audio/transcriptions"
    assert resolve_transcription_endpoint(full) == full
    assert resolve_transcription_endpoint("") == ""


def test_endpoint_shape_is_the_only_engine_switch() -> None:
    assert cloud_engine_for_endpoint("") == "dashscope_cloud"
    assert cloud_engine_for_endpoint(
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1"
    ) == "dashscope_cloud"
    assert cloud_engine_for_endpoint(
        "https://dashscope.aliyuncs.com/api/v1"
    ) == "dashscope_cloud"
    assert cloud_engine_for_endpoint("  https://api.siliconflow.cn/v1  ") == (
        "openai_compat_asr"
    )


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/private/audio.wav",
        "ftp://example.com/v1",
        "https://user:password@example.com/v1",
        "not-a-url",
    ],
)
def test_endpoint_resolver_rejects_non_http_or_embedded_credentials(url: str) -> None:
    with pytest.raises(ValueError):
        resolve_transcription_endpoint(url)


def test_requires_key_and_address_at_call_time() -> None:
    engine = OpenaiCompatAsrEngine(api_key="", model="whisper-1", base_url="https://x/v1")
    with pytest.raises(ValueError, match="API Key"):
        engine.transcribe(Path("missing.wav"))
    engine = OpenaiCompatAsrEngine(api_key="sk-x", model="whisper-1", base_url="")
    with pytest.raises(ValueError, match="接口地址"):
        engine.transcribe(Path("missing.wav"))
    assert engine.supports_diarization is False


class _Resp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def _stub_wave(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """固定一片 0-3 秒；split_wav 直接复用原文件，不依赖真实 ffmpeg。"""
    wav = tmp_path / "ep.wav"
    wav.write_bytes(b"RIFF fake wav")
    from dramaclip.engines.analysis import pause_split

    monkeypatch.setattr(
        mod.pause_split,
        "speech_clips",
        lambda _wav, **_kw: [pause_split.Clip(0.0, 3.0)],
    )
    monkeypatch.setattr(
        mod.pause_split,
        "split_wav",
        lambda _wav, clips, _out: [(clips[0], _wav)],
    )
    return wav


def _stub_urlopen(monkeypatch: pytest.MonkeyPatch, responses: list[Any]) -> dict[str, Any]:
    captured: dict[str, Any] = {"calls": []}

    def _fake(request: Any, timeout: float) -> Any:
        captured["calls"].append(request)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)

    monkeypatch.setattr("urllib.request.urlopen", _fake)
    return captured


def test_verbose_json_segments_and_words_are_offset_to_the_episode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _stub_wave(monkeypatch, tmp_path)
    captured = _stub_urlopen(
        monkeypatch,
        [
            {
                "text": "第一句。第二句。",
                "segments": [
                    {
                        "start": 0.2,
                        "end": 1.2,
                        "text": "第一句。",
                        "words": [
                            {"word": "第", "start": 0.2, "end": 0.4},
                            {"word": "一", "start": 0.4, "end": 0.6},
                        ],
                    },
                    {"start": 1.3, "end": 2.2, "text": "第二句。"},
                ],
            }
        ],
    )
    segments = OpenaiCompatAsrEngine(
        api_key="sk-test", model="whisper-1", base_url="https://api.example.com/v1"
    ).transcribe(wav)
    assert [(s.start, s.end, s.text) for s in segments] == [
        (0.2, 1.2, "第一句。"),
        (1.3, 2.2, "第二句。"),
    ]
    assert [w.word for w in segments[0].words] == ["第", "一"]
    assert [w.word for w in segments[1].words] == ["第二句。"]
    request = captured["calls"][0]
    assert request.full_url == "https://api.example.com/v1/audio/transcriptions"
    assert request.headers["Authorization"] == "Bearer sk-test"
    body = request.data
    assert b'name="file"' in body and b'name="model"' in body
    assert b'name="response_format"\r\n\r\nverbose_json' in body
    assert b'name="timestamp_granularities[]"' in body
    assert b'name="language"\r\n\r\nzh' in body


def test_text_only_provider_falls_back_to_clip_level_timestamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _stub_wave(monkeypatch, tmp_path)
    _stub_urlopen(monkeypatch, [{"text": "只有文本"}])
    segments = OpenaiCompatAsrEngine(
        api_key="sk-test", model="FunAudioLLM/SenseVoiceSmall",
        base_url="https://api.siliconflow.cn/v1",
    ).transcribe(wav)
    assert [(s.start, s.end, s.text) for s in segments] == [(0.0, 3.0, "只有文本")]
    assert segments[0].words[0].start == 0.0


def test_verbose_json_rejection_falls_back_to_json_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _stub_wave(monkeypatch, tmp_path)
    too_bad = urllib.error.HTTPError(
        "https://api.example.com/v1/audio/transcriptions",
        400,
        "Bad Request",
        {},
        io.BytesIO(b'{"error":"verbose_json is not supported"}'),
    )
    captured = _stub_urlopen(monkeypatch, [too_bad, {"text": "回退成功"}])
    segments = OpenaiCompatAsrEngine(
        api_key="sk-test", model="text-only", base_url="https://api.example.com/v1"
    ).transcribe(wav)
    assert [s.text for s in segments] == ["回退成功"]
    assert len(captured["calls"]) == 2
    assert b'name="response_format"\r\n\r\njson' in captured["calls"][1].data
    assert b'timestamp_granularities' not in captured["calls"][1].data


def test_rate_limit_is_retried_by_shared_governor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _stub_wave(monkeypatch, tmp_path)
    rate_limited = urllib.error.HTTPError(
        "https://api.example.com/v1/audio/transcriptions",
        429,
        "Too Many Requests",
        {"Retry-After": "0"},
        io.BytesIO(b'{"error":"rate limited"}'),
    )
    success_payload = {
        "text": "重试成功",
        "segments": [{"start": 0, "end": 1, "text": "重试成功"}],
    }
    captured = _stub_urlopen(monkeypatch, [rate_limited, success_payload])
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)

    from dramaclip.infra import cloud_governor

    cloud_governor.reset_governors()
    try:
        segments = OpenaiCompatAsrEngine(
            api_key="sk-test", model="whisper-1", base_url="https://api.example.com/v1"
        ).transcribe(wav)
    finally:
        cloud_governor.reset_governors()

    assert [s.text for s in segments] == ["重试成功"]
    assert len(captured["calls"]) == 2
    assert sleeps == [0.0]


def test_upload_contains_only_audio_and_transcription_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """数据边界：只上传切片音频与转写参数，不带源路径、项目名或视频元数据。"""
    wav = _stub_wave(monkeypatch, tmp_path)
    captured = _stub_urlopen(monkeypatch, [{"text": "结果"}])
    OpenaiCompatAsrEngine(
        api_key="sk-test", model="whisper-1", base_url="https://api.example.com/v1"
    ).transcribe(wav, hotwords="小明 姐姐")

    request = captured["calls"][0]
    body = request.data
    assert b'name="file"' in body
    assert b'name="prompt"\r\n\r\n' in body
    assert str(wav).encode("utf-8") not in body
    for forbidden in (b"source_path", b"episode_id", b"project_name", b"video_path"):
        assert forbidden not in body


def test_http_error_detail_redacts_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _stub_wave(monkeypatch, tmp_path)
    error = urllib.error.HTTPError(
        "https://api.example.com/v1/audio/transcriptions",
        401,
        "Unauthorized",
        {},
        io.BytesIO(b'{"error":"bad token sk-test"}'),
    )
    _stub_urlopen(monkeypatch, [error])
    with pytest.raises(RuntimeError) as caught:
        OpenaiCompatAsrEngine(
            api_key="sk-test", model="whisper-1", base_url="https://api.example.com/v1"
        ).transcribe(wav)
    assert "sk-test" not in str(caught.value)
    assert "[REDACTED]" in str(caught.value)
