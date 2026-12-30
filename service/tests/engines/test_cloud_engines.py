"""云端引擎（P1）：Key 缺失的构造门 + 桩 HTTP 的合成/解析链。"""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import wave
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis.transcriber import DashscopeCloudAsrEngine
from dramaclip.engines.tts.engines.dashscope import DashscopeCosyVoiceEngine


def _write_wav(path: Path, seconds: float = 0.5, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * seconds))


def test_dashscope_asr_requires_api_key(tmp_path: Path) -> None:
    engine = DashscopeCloudAsrEngine(api_key="  ")
    with pytest.raises(ValueError, match="asr.api_key"):
        engine.transcribe(tmp_path / "ep.wav")


def test_dashscope_tts_requires_api_key() -> None:
    # 构造门缺 Key 即拒（8bf0529 起话术面向用户：导航到引擎中心云端配置，不再含键名）
    with pytest.raises(ValueError, match="需要 API Key"):
        DashscopeCosyVoiceEngine(api_key="")


class _BytesResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __enter__(self) -> _BytesResp:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def read(self) -> bytes:
        return self._data


def _stub_tts_http(
    monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any], audio: bytes
) -> None:
    """桩 HTTP 链：合成端点返回音频 URL → 下载字节；请求载荷收进 captured。"""

    def _fake_urlopen(request: Any, timeout: float) -> _BytesResp:
        url = str(getattr(request, "full_url", request))
        if "SpeechSynthesizer" in url or "multimodal-generation/generation" in url:
            captured["url"] = url
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            captured["auth"] = request.headers.get("Authorization")
            body = {"output": {"audio": {"url": "http://audio-result/x.wav"}}}
            return _BytesResp(json.dumps(body).encode("utf-8"))
        return _BytesResp(audio)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)


def test_dashscope_tts_synthesizes_wav_via_http_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """桩 HTTP：POST 合成端点 → 音频 URL → 下载落盘；载荷形状与鉴权头如实传。"""
    captured: dict[str, Any] = {}
    _stub_tts_http(monkeypatch, captured, b"RIFF fake audio")

    engine = DashscopeCosyVoiceEngine(api_key="sk-test")
    out = engine.synthesize("第一句台词", "longwan_v2", tmp_path / "seg-1.mp3")
    assert out == tmp_path / "seg-1.wav" and out.read_bytes() == b"RIFF fake audio"
    assert captured["auth"] == "Bearer sk-test"
    assert captured["url"] == (
        "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer"
    )
    assert captured["payload"] == {
        "model": "cosyvoice-v2",
        "input": {
            "text": "第一句台词",
            "voice": "longwan_v2",
            "format": "wav",
            "sample_rate": 22050,
        },
    }


def test_dashscope_tts_uses_workspace_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """业务空间地址原样进原生 TTS 端点，而不是被当成 OpenAI 兼容地址。"""
    captured: dict[str, Any] = {}
    _stub_tts_http(monkeypatch, captured, b"RIFF")
    base = "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1"
    DashscopeCosyVoiceEngine(api_key="sk-test", base_url=base).synthesize(
        "台词", "longwan_v2", tmp_path / "t.wav"
    )
    assert captured["url"] == f"{base}/services/audio/tts/SpeechSynthesizer"


def test_dashscope_tts_default_voice_follows_model_gen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """三族音色体系互不相通：空音色按模型代际回落各自官方默认。"""
    cases = {
        "cosyvoice-v2": "longxiaochun_v2",
        "cosyvoice-v3-flash": "longanyang",
        "qwen-audio-3.0-tts-flash": "longanhuan_v3.6",
        "qwen3-tts-flash": "Cherry",
    }
    for model, expected_voice in cases.items():
        captured: dict[str, Any] = {}
        _stub_tts_http(monkeypatch, captured, b"RIFF")
        DashscopeCosyVoiceEngine(api_key="sk-test", model=model).synthesize(
            "台词", "", tmp_path / "t.wav"
        )
        assert captured["payload"]["input"]["voice"] == expected_voice, model


def test_dashscope_qwen3_tts_uses_multimodal_endpoint_and_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}
    _stub_tts_http(monkeypatch, captured, b"RIFF")

    DashscopeCosyVoiceEngine(api_key="sk-test", model="qwen3-tts-flash").synthesize(
        "台词", "", tmp_path / "t.wav"
    )

    assert captured["url"] == (
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/"
        "multimodal-generation/generation"
    )
    assert captured["payload"] == {
        "model": "qwen3-tts-flash",
        "input": {"text": "台词", "voice": "Cherry"},
    }


def test_dashscope_tts_retries_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compose_attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(request: Any, timeout: float) -> _BytesResp:
        nonlocal compose_attempts
        url = str(getattr(request, "full_url", request))
        if "audio-result" in url:
            return _BytesResp(b"RIFF audio")
        compose_attempts += 1
        if compose_attempts == 1:
            headers = Message()
            headers["Retry-After"] = "0"
            raise urllib.error.HTTPError(
                url,
                429,
                "rate limited",
                headers,
                io.BytesIO(b'{"code":"Throttling"}'),
            )
        body = {"output": {"audio": {"url": "http://audio-result/x.wav"}}}
        return _BytesResp(json.dumps(body).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))

    out = DashscopeCosyVoiceEngine(api_key="sk-test").synthesize(
        "台词", "longanyang", tmp_path / "rate.wav"
    )

    assert out.read_bytes() == b"RIFF audio"
    assert compose_attempts == 2
    assert sleeps == [0.0]


def _stub_sync_asr(
    monkeypatch: pytest.MonkeyPatch,
    captured: dict[str, Any],
    per_clip: list[list[dict[str, Any]]],
    *,
    diarized: bool = True,
) -> None:
    """桩切片同步链：固定两片、逐片返回句表；每次 HTTP 请求的参数收进 captured。

    按官方响应形态拼包：开启分离回 ``output.sentences``，关闭回单个
    ``output.sentence``。
    """
    from dramaclip.engines.analysis import pause_split
    from dramaclip.engines.analysis import transcriber as mod

    clips = [pause_split.Clip(0.0, 2.0), pause_split.Clip(2.0, 4.0)]
    monkeypatch.setattr(mod.pause_split, "speech_clips", lambda _p, **_k: clips)
    def _split(_wav: Any, clip_list: list[Any], out_dir: Path) -> list[Any]:
        pairs = []
        for index, clip in enumerate(clip_list):
            path = out_dir / f"clip-{index}.wav"
            path.write_bytes(f"RIFF-CLIP-{index}".encode("ascii"))
            pairs.append((clip, path))
        return pairs

    monkeypatch.setattr(mod.pause_split, "split_wav", _split)

    def _fake_urlopen(request: Any, timeout: float) -> _BytesResp:
        calls = captured.setdefault("calls", [])
        payload = json.loads(request.data.decode("utf-8"))
        calls.append(
            {
                "url": str(request.full_url),
                "payload": payload,
                "headers": {k.lower(): v for k, v in request.headers.items()},
            }
        )
        data_uri = payload["input"]["messages"][0]["content"][0]["input_audio"]["data"]
        audio = base64.b64decode(data_uri.split(",", 1)[1])
        clip_index = next(
            (
                i
                for i in range(len(clips))
                if audio == f"RIFF-CLIP-{i}".encode("ascii")
            ),
            len(calls) - 1,
        )
        index = min(clip_index, len(per_clip) - 1)
        sentences = per_clip[index]
        output: dict[str, Any] = (
            {"sentences": sentences}
            if diarized
            else {"sentence": sentences[0] if sentences else None}
        )
        return _BytesResp(json.dumps({"output": output}).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    return clips


def test_dashscope_asr_chunks_offsets_and_call_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """逐片同步调用：片起点偏移锚定整集时间轴；参数带 format/sample_rate/分离开关。"""
    captured: dict[str, Any] = {}
    clips = _stub_sync_asr(
        monkeypatch,
        captured,
        [
            [
                {
                    "begin_time": 100,
                    "end_time": 1500,
                    "text": "陛下大事不好",
                    "words": [
                        {"begin_time": 100, "end_time": 300, "text": "陛", "speaker_id": 0},
                        {"begin_time": 300, "end_time": 500, "text": " ", "speaker_id": 0},
                        {"begin_time": 500, "end_time": 1500, "text": "下", "speaker_id": 0},
                    ],
                }
            ],
            [
                {
                    "begin_time": 200,
                    "end_time": 1200,
                    "text": "何事惊慌",
                    "words": [
                        {"begin_time": 200, "end_time": 1200, "text": "何事惊慌", "speaker_id": 1}
                    ],
                }
            ],
        ],
    )
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    engine = DashscopeCloudAsrEngine(api_key="sk-test")
    # 本用例验证多片偏移；真实短音频分离路径会整段提交，因此显式构造超长切片。
    monkeypatch.setattr(engine, "_chunks", lambda _wav_path: clips)
    segments = engine.transcribe(wav)
    assert [(s.start, s.end, s.text) for s in segments] == [
        (0.1, 1.5, "陛下大事不好"),
        (2.2, 3.2, "何事惊慌"),
    ]
    # 空白占位词过滤；字级时间戳同样偏移
    assert [w.word for w in segments[0].words] == ["陛", "下"]
    assert segments[0].words[1].start == 0.5 and segments[0].words[1].end == 1.5
    # 调用形状：Base64 Data URI（不走 OSS 上传凭证）；参数在 parameters 下
    assert len(captured["calls"]) == 2
    first = captured["calls"][0]
    assert first["url"] == (
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    )
    assert first["headers"]["authorization"] == "Bearer sk-test"
    assert first["headers"]["x-dashscope-sse"] == "disable"
    payload = first["payload"]
    assert payload["model"] == "qwen-audio-3.1-asr-flash"
    assert payload["parameters"] == {
        "format": "wav",
        "sample_rate": "16000",
        "speaker_diarization_enabled": True,
    }
    data = payload["input"]["messages"][0]["content"][0]["input_audio"]["data"]
    assert data.startswith("data:audio/wav;base64,")


def test_dashscope_asr_chunk_fallback_is_traced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """停顿分析量不出来 → 整条一片兜底，但这次退回要在日志里留痕。

    与本地 paraformer 同一条判据：退回整条是**改变观众所见字幕**的降级，
    静默退回等于「界面说切了、产物没切」。
    """
    from dramaclip.engines.analysis import pause_split

    def unavailable(_wav: Path, **_kw: Any) -> list[Any]:
        raise pause_split.PauseAnalysisUnavailable("音频过短，无法分析")

    monkeypatch.setattr(pause_split, "speech_clips", unavailable)
    wav = tmp_path / "ep.wav"
    _write_wav(wav, seconds=2.0)

    chunks = DashscopeCloudAsrEngine(
        api_key="sk-test", diarization=False
    )._chunks(wav)

    assert [(c.start, c.end) for c in chunks] == [(0.0, 2.0)]
    assert "停顿切分" in caplog.text


def test_dashscope_asr_speaker_labels_from_word_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """说话人取字级 speaker_id 按出场顺序映射角色A/B…（句级聚合字段不采信）。"""
    captured: dict[str, Any] = {}
    _stub_sync_asr(
        monkeypatch,
        captured,
        [
            [
                {
                    # 句级 speaker_id=9 是聚合对象（不可信）；字级 0 才是真值
                    "begin_time": 0,
                    "end_time": 1000,
                    "text": "一句",
                    "speaker_id": 9,
                    "words": [
                        {"begin_time": 0, "end_time": 500, "text": "一", "speaker_id": 0},
                        {"begin_time": 500, "end_time": 1000, "text": "句", "speaker_id": 0},
                    ],
                },
                {
                    "begin_time": 1200,
                    "end_time": 2000,
                    "text": "二句",
                    "speaker_id": 9,
                    "words": [
                        {"begin_time": 1200, "end_time": 2000, "text": "二句", "speaker_id": 3}
                    ],
                },
            ],
            [],  # 第二片无语音 → 空
        ],
    )
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    segments = DashscopeCloudAsrEngine(api_key="sk-test").transcribe(wav)
    assert [s.speaker for s in segments] == ["角色A", "角色B"]


def test_dashscope_asr_diarization_off_and_wordless_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """diarization 关闭不传分离开关；无字级明细的模型整句一个词、说话人为 None。"""
    captured: dict[str, Any] = {}
    _stub_sync_asr(
        monkeypatch,
        captured,
        [[{"begin_time": 0, "end_time": 1000, "text": "整句无字级"}]],
        diarized=False,
    )
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=False)
    segments = engine.transcribe(wav)
    assert "speaker_diarization_enabled" not in captured["calls"][0]["payload"]["parameters"]
    assert segments[0].speaker is None
    assert segments[0].words[0].word == "整句无字级"
    assert segments[0].words[0].start == 0.0 and segments[0].words[0].end == 1.0


def test_dashscope_asr_no_words_response_is_empty_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """静音片/纯 BGM 片：接口回无词不是故障，不能把整集转写连坐失败。"""
    from dramaclip.engines.analysis import pause_split
    from dramaclip.engines.analysis import transcriber as mod

    clip = pause_split.Clip(0.0, 2.0)
    monkeypatch.setattr(mod.pause_split, "speech_clips", lambda _p, **_k: [clip])

    def _split_one(_wav: Any, _clips: Any, out_dir: Path) -> list[Any]:
        path = out_dir / "clip-0.wav"
        path.write_bytes(b"RIFF")
        return [(clip, path)]

    monkeypatch.setattr(mod.pause_split, "split_wav", _split_one)

    def _fake_urlopen(_request: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
            400,
            "Bad Request",
            {},
            io.BytesIO(
                b'{"code":"CLIENT_ERRORASR_RESPONSE_HAVE_NO_WORDS",'
                b'"message":"ASR_RESPONSE_HAVE_NO_WORDS"}'
            ),
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    wav = tmp_path / "ep.wav"
    _write_wav(wav)

    assert DashscopeCloudAsrEngine(api_key="sk-test").transcribe(wav) == []


def test_dashscope_asr_uses_workspace_endpoint_and_key_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """业务空间专属地址直连原生 ASR；Key 逐请求放 Bearer 头，不碰进程全局。"""
    captured: dict[str, Any] = {}
    _stub_sync_asr(
        monkeypatch, captured, [[{"begin_time": 0, "end_time": 1000, "text": "一句"}]]
    )
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    base = "https://ws-123.cn-beijing.maas.aliyuncs.com/api/v1"

    DashscopeCloudAsrEngine(api_key="sk-mine", base_url=base).transcribe(wav)

    call = captured["calls"][0]
    assert call["url"] == f"{base}/services/aigc/multimodal-generation/generation"
    assert call["headers"]["authorization"] == "Bearer sk-mine"


def test_dashscope_asr_http_error_keeps_service_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """鉴权/额度等业务错误原文进异常，且不把本密钥回显出去。"""
    from dramaclip.engines.analysis import pause_split
    from dramaclip.engines.analysis import transcriber as mod

    clip = pause_split.Clip(0.0, 2.0)
    monkeypatch.setattr(mod.pause_split, "speech_clips", lambda _p, **_k: [clip])

    def _split_one(_wav: Any, _clips: Any, out_dir: Path) -> list[Any]:
        path = out_dir / "clip-0.wav"
        path.write_bytes(b"RIFF")
        return [(clip, path)]

    monkeypatch.setattr(mod.pause_split, "split_wav", _split_one)

    def _fake_urlopen(_request: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(
            "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
            401,
            "Unauthorized",
            {},
            io.BytesIO(
                b'{"code":"InvalidApiKey","message":"key sk-secret rejected"}'
            ),
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    with pytest.raises(RuntimeError, match="InvalidApiKey") as info:
        DashscopeCloudAsrEngine(api_key="sk-secret").transcribe(wav)
    assert "sk-secret" not in str(info.value)


# ------------------------------------------------------------------ openai_compat


def _stub_speech_http(
    monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any], audio: bytes = b"RIFF fake audio"
) -> None:
    """桩 /audio/speech：请求载荷与鉴权头收进 captured，直接回音频字节。"""

    def _fake_urlopen(request: Any, timeout: float) -> _BytesResp:
        captured["url"] = str(request.full_url)
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["auth"] = request.headers.get("Authorization")
        return _BytesResp(audio)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)


def test_openai_compat_requires_key_and_base_url() -> None:
    """构造门双要素：缺 Key 与缺地址都给可行动话术（指向引擎中心云端配置）。"""
    from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine

    with pytest.raises(ValueError, match="需要 API Key"):
        OpenaiCompatTtsEngine(api_key="  ", model="FunAudioLLM/CosyVoice2-0.5B", base_url="https://sf/v1")
    with pytest.raises(ValueError, match="需要接口地址"):
        OpenaiCompatTtsEngine(api_key="sk-x", model="FunAudioLLM/CosyVoice2-0.5B", base_url="  ")


def test_openai_compat_synthesizes_via_speech_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """标准 OpenAI speech 合同：base_url/model/voice 拼请求，音频字节落盘。"""
    from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine

    captured: dict[str, Any] = {}
    _stub_speech_http(monkeypatch, captured)

    engine = OpenaiCompatTtsEngine(
        api_key="sk-sf", model="FunAudioLLM/CosyVoice2-0.5B", base_url="https://api.siliconflow.cn/v1/"
    )
    out = engine.synthesize("第一句台词", "FunAudioLLM/CosyVoice2-0.5B:anna", tmp_path / "seg.wav")
    assert out == tmp_path / "seg.wav" and out.read_bytes() == b"RIFF fake audio"
    assert captured["url"] == "https://api.siliconflow.cn/v1/audio/speech", "尾斜杠剥掉再拼端点"
    assert captured["auth"] == "Bearer sk-sf"
    assert captured["payload"] == {
        "model": "FunAudioLLM/CosyVoice2-0.5B",
        "input": "第一句台词",
        "voice": "FunAudioLLM/CosyVoice2-0.5B:anna",
        "response_format": "wav",
        "speed": 1.0,
        "gain": 0.0,
    }


def test_openai_compat_empty_voice_falls_back_to_model_prefixed_demo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """空音色：SiliconFlow 命名法（模型名含 /）回落「模型名:alex」示范音色。"""
    from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine

    captured: dict[str, Any] = {}
    _stub_speech_http(monkeypatch, captured)
    engine = OpenaiCompatTtsEngine(
        api_key="sk-sf", model="FunAudioLLM/CosyVoice2-0.5B", base_url="https://sf/v1"
    )
    engine.synthesize("词", " ", tmp_path / "seg.wav")
    assert captured["payload"]["voice"] == "FunAudioLLM/CosyVoice2-0.5B:alex"

    # 非 SiliconFlow 命名法：没有统一默认音色体系，如实报缺（猜一个=把失败推迟到合成期）
    bare = OpenaiCompatTtsEngine(api_key="sk-x", model="tts-1", base_url="https://api.openai.com/v1")
    with pytest.raises(ValueError, match="需要音色"):
        bare.synthesize("词", "", tmp_path / "seg.wav")


def test_openai_compat_rate_limit_retries_with_retry_after(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """429 走共享治理器；Retry-After=0 时退避后重试成功，不把瞬时限流直接抛给用户。"""
    from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine
    from dramaclip.infra import cloud_governor

    cloud_governor.reset_governors()
    sleeps: list[float] = []
    responses = [
        urllib.error.HTTPError(
            "https://sf/v1/audio/speech",
            429,
            "Too Many Requests",
            {"Retry-After": "0"},
            io.BytesIO(b'{"message":"rate limit exceeded"}'),
        ),
        _BytesResp(b"RIFF retry audio"),
    ]
    calls = 0

    def _fake_urlopen(_request: Any, timeout: float) -> Any:
        nonlocal calls
        calls += 1
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    monkeypatch.setattr("time.sleep", sleeps.append)
    try:
        out = OpenaiCompatTtsEngine(
            api_key="sk-x", model="m/x", base_url="https://sf/v1"
        ).synthesize("词", "m/x:alex", tmp_path / "seg.wav")
    finally:
        cloud_governor.reset_governors()

    assert calls == 2
    assert sleeps == [0.0]
    assert out.read_bytes() == b"RIFF retry audio"


def test_openai_compat_non_retryable_http_error_does_not_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """400 是服务可达的业务/参数错误：立即上抛并保留服务商详情，不做无意义重试。"""
    from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine
    from dramaclip.infra import cloud_governor

    cloud_governor.reset_governors()
    calls = 0

    def _fake_urlopen(_request: Any, timeout: float) -> io.BytesIO:
        nonlocal calls
        calls += 1
        raise urllib.error.HTTPError(
            "https://sf/v1/audio/speech",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"message":"invalid voice"}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda _seconds: pytest.fail("400 不应退避重试"))
    try:
        engine = OpenaiCompatTtsEngine(api_key="sk-x", model="m/x", base_url="https://sf/v1")
        with pytest.raises(RuntimeError, match="invalid voice"):
            engine.synthesize("词", "m/x:alex", tmp_path / "seg.wav")
    finally:
        cloud_governor.reset_governors()

    assert calls == 1


def test_openai_compat_rides_cloud_engine_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """形态判定单源：工厂 create 按名字分派；云端资产路由把它当云端引擎。"""
    from dramaclip.engines.tts import factory

    assert factory.cloud_engine_for_endpoint("") == "cosyvoice_cloud"
    assert factory.cloud_engine_for_endpoint(
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1"
    ) == "cosyvoice_cloud"
    assert factory.cloud_engine_for_endpoint("https://sf/v1") == "openai_compat"
    assert "openai_compat" in factory.supported()

    # spec 行接线：openai-compat-tts 资产自检路由进云端分支（_CLOUD_ENGINES 含其引擎）
    from dramaclip.api import engines as engines_api
    from dramaclip.infra.model_manager import downloader

    spec = downloader.spec_by_id("openai-compat-tts")
    assert spec is not None and spec.kind == "tts"
    assert spec.engine in engines_api._CLOUD_ENGINES
