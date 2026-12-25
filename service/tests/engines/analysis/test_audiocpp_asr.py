"""audio.cpp MOSS 转写适配：结果解析、请求映射与错误前置检查。"""

from __future__ import annotations

import io
import json
import urllib.error
import wave
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis import fusion
from dramaclip.engines.analysis.asr import audiocpp as audiocpp_asr
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra.model_manager import audio_assets


def _make_wav(path: Path, *, rate: int = 16000, seconds: float = 1.0) -> Path:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\0\0" * int(rate * seconds))
    path.write_bytes(buf.getvalue())
    return path


def _install_runtime(data_dir: Path, variant: str = "cpu") -> None:
    root = audio_assets.tool_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    audio_assets.server_exe(data_dir).write_bytes(b"MZ")
    audio_assets.cli_exe(data_dir).write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": variant, "files": []}),
        encoding="utf-8",
    )


def _write_model(models_dir: Path) -> None:
    path = audiocpp_asr.model_path(models_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF")


class _FakeHost:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append((model_id, request))
        return self.result

    def release(self) -> None:
        self.releases += 1


_RESULT = {
    "text": "[0.39][S01]你好，这是共享宿主测试。[2.85]",
    "segments": [
        {
            "start_sample": 9360,
            "end_sample": 68400,
            "confidence": 0,
            "text": "你好，这是共享宿主测试。",
        }
    ],
    "speaker_turns": [
        {
            "start_sample": 9360,
            "end_sample": 68400,
            "speaker_id": "S01",
            "confidence": 0,
            "text": "你好，这是共享宿主测试。",
        }
    ],
}


def test_parse_result_converts_samples_with_input_rate() -> None:
    segments = audiocpp_asr.parse_result(_RESULT, sample_rate=24000, diarize=True)
    assert len(segments) == 1
    assert segments[0].start == pytest.approx(0.39)
    assert segments[0].end == pytest.approx(2.85)
    assert segments[0].text == "你好，这是共享宿主测试。"
    assert segments[0].speaker == "S01"


def test_parse_result_can_disable_diarization_and_falls_back_to_turns() -> None:
    plain = audiocpp_asr.parse_result(_RESULT, sample_rate=24000, diarize=False)
    assert plain[0].speaker is None

    turns_only = {"speaker_turns": _RESULT["speaker_turns"]}
    fallback = audiocpp_asr.parse_result(turns_only, sample_rate=24000, diarize=True)
    assert len(fallback) == 1
    assert fallback[0].speaker == "S01"


def test_transcribe_uses_shared_host_and_records_compute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    _write_model(models_dir)
    _write_aligner(models_dir, monkeypatch)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    host = _FakeHost(_RESULT)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)

    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="cpu")
    segments = engine.transcribe(wav, "zh")

    assert [s.text for s in segments] == ["你好，这是共享宿主测试。"]
    assert host.releases == 1
    assert host.calls[0][0] == "moss_transcribe_diarize"
    assert host.calls[0][1] == {"audio": str(wav.resolve()), "language": "zh"}
    report = engine.compute()
    assert report is not None
    assert report.component == "asr.audiocpp"
    assert report.actual == "cpu"


def _patch_moss_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data_dir: Path, variant: str
) -> tuple[Path, Path]:
    models_dir = data_dir / "models"
    _install_runtime(data_dir, variant)
    _write_model(models_dir)
    _write_aligner(models_dir, monkeypatch)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)
    return models_dir, wav


def test_moss_transcribe_falls_back_to_cpu_once_after_gpu_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir, wav = _patch_moss_models(tmp_path, monkeypatch, data_dir, "vulkan")

    class _SwitchableHost:
        def __init__(self, backend: str) -> None:
            self.backend = backend
            self.releases = 0

        def request_task(
            self, model_id: str, request: dict[str, Any], **_kw: Any
        ) -> dict[str, Any]:
            if self.backend != "cpu":
                raise RuntimeError("vulkan device lost while running MOSS task")
            return _RESULT

        def release(self) -> None:
            self.releases += 1

    acquired: list[str] = []
    hosts: list[_SwitchableHost] = []

    def fake_acquire(active_data_dir: Path, backend: str, **_kwargs: Any) -> _SwitchableHost:
        assert active_data_dir == data_dir
        acquired.append(backend)
        host = _SwitchableHost(backend)
        hosts.append(host)
        return host

    monkeypatch.setattr(audiocpp_runtime, "acquire_host", fake_acquire)

    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="auto")
    # 对齐阶段有独立测试覆盖；这里只验证转写降级与 backend 透传。
    monkeypatch.setattr(engine, "_align", lambda wav_path, segments, backend: segments)

    segments = engine.transcribe(wav, "zh")

    assert [s.text for s in segments] == ["你好，这是共享宿主测试。"]
    assert acquired == ["vulkan", "cpu"]
    assert [host.releases for host in hosts] == [1, 1]
    report = engine.compute()
    assert report is not None
    assert report.fallback is True
    assert report.resolved == "vulkan" and report.actual == "cpu"
    assert audiocpp_runtime.gpu_disabled_reason(data_dir, "vulkan")


def test_moss_transcribe_does_not_retry_or_fuse_for_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir, wav = _patch_moss_models(tmp_path, monkeypatch, data_dir, "vulkan")

    class _ConfigErrorHost:
        def __init__(self) -> None:
            self.releases = 0

        def request_task(
            self, model_id: str, request: dict[str, Any], **_kw: Any
        ) -> dict[str, Any]:
            raise RuntimeError(
                "server config requires a non-empty models array unless ui_management is enabled"
            )

        def release(self) -> None:
            self.releases += 1

    acquired: list[str] = []
    host = _ConfigErrorHost()

    def fake_acquire(_data_dir: Path, backend: str, **_kwargs: Any) -> _ConfigErrorHost:
        acquired.append(backend)
        return host

    monkeypatch.setattr(audiocpp_runtime, "acquire_host", fake_acquire)
    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="auto")
    monkeypatch.setattr(engine, "_align", lambda *a, **k: pytest.fail("配置错误不应进入对齐"))

    with pytest.raises(RuntimeError, match="non-empty models array"):
        engine.transcribe(wav, "zh")

    assert acquired == ["vulkan"]
    assert host.releases == 1
    # 配置错误是确定性启动问题，不得写成 GPU 熔断把后续 auto 永久压到 CPU。
    assert audiocpp_runtime.gpu_disabled_reason(data_dir, "vulkan") == ""


def test_transcribe_rejects_hotwords_without_touching_runtime(tmp_path: Path) -> None:
    engine = audiocpp_asr.AudiocppAsrEngine(tmp_path / "models", data_dir=tmp_path)
    with pytest.raises(ValueError, match="不支持热词"):
        engine.transcribe(tmp_path / "voice.wav", "zh", hotwords="角色名")


def test_missing_runtime_or_model_has_actionable_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir)
    with pytest.raises(RuntimeError, match="语音运行时未安装"):
        engine.transcribe(tmp_path / "voice.wav", "zh")

    _install_runtime(data_dir)
    with pytest.raises(RuntimeError, match="还没装齐"):
        engine.transcribe(tmp_path / "voice.wav", "zh")


class _FakeServer:
    """顶替对齐服务：记下构造参数，不真起进程。"""

    created: list[dict[str, Any]] = []
    closed = 0
    base_url = "http://127.0.0.1:1"

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        _FakeServer.created.append(kwargs)

    def ensure(self) -> None:
        return

    def close(self) -> None:
        _FakeServer.closed += 1


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def read(self) -> bytes:
        return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")


class _Sent:
    """收到的一次对齐请求：地址、方法、请求体拆开的文本与音频。"""

    def __init__(self, request: Any, timeout: float) -> None:
        self.url = str(request.full_url)
        self.method = str(request.get_method())
        self.body = bytes(request.data)
        self.content_type = str(request.get_header("Content-type") or "")
        self.timeout = timeout

    def _fields(self) -> list[bytes]:
        boundary = b"--" + self.content_type.split("boundary=", 1)[1].encode()
        parts = self.body.split(boundary)[1:-1]
        return [part.split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n") for part in parts]

    @property
    def text(self) -> str:
        return self._fields()[1].decode("utf-8")

    @property
    def audio(self) -> bytes:
        return self._fields()[3]


def _words_for(text: str, start: float = 0.3, step: float = 0.25) -> dict[str, Any]:
    """给一段文本造一份逐字对齐返回：每个字一个计时单位，从 start 秒起每隔 step 秒。"""
    return {
        "text": text,
        "language": "Chinese",
        "words": [
            {"word": char, "start": start + index * step, "end": start + index * step + 0.2}
            for index, char in enumerate(text)
        ],
    }


def _write_aligner(models_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = audiocpp_asr.aligner_path(models_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF")
    monkeypatch.setattr(audiocpp_asr, "ALIGNER_SIZE", 4)
    return path


def _patch_alignment(
    monkeypatch: pytest.MonkeyPatch,
    respond: Any,
    result: dict[str, Any] | None = None,
) -> list[_Sent]:
    """顶替对齐服务与网络调用：respond 收 (文本, 音频字节) 回一份对齐返回或抛错。

    返回收到的请求清单；result 顶替 MOSS 的转写返回。
    """
    _FakeServer.created, _FakeServer.closed = [], 0
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(
        audiocpp_runtime, "acquire_host", lambda *_a, **_k: _FakeHost(result or _RESULT)
    )
    sent: list[_Sent] = []

    def fake_urlopen(request: Any, timeout: float = 0.0) -> _FakeResponse:
        asked = _Sent(request, timeout)
        sent.append(asked)
        return _FakeResponse(respond(asked.text, asked.audio))

    monkeypatch.setattr(audiocpp_asr.urllib.request, "urlopen", fake_urlopen)
    return sent


_CONTENT = "你好这是共享宿主测试"


def _engine_with_aligner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[audiocpp_asr.AudiocppAsrEngine, Path]:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    _write_model(models_dir)
    aligner = _write_aligner(models_dir, monkeypatch)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="cpu")
    return engine, aligner


def _engine_without_aligner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> audiocpp_asr.AudiocppAsrEngine:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    _write_model(models_dir)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    return audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="cpu")


def test_transcribe_attaches_char_stamps_from_aligner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MOSS 只给分段时间：转写之后调对齐模型，逐字时间落进 words，段文本与段起止不变。"""
    engine, aligner = _engine_with_aligner(tmp_path, monkeypatch)
    sent = _patch_alignment(monkeypatch, lambda text, _audio: _words_for(text))
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)

    segments = engine.transcribe(wav, "zh")

    assert len(segments) == 1
    assert (segments[0].text, segments[0].start, segments[0].end) == (
        "你好，这是共享宿主测试。",
        0.39,
        2.85,
    )
    expected = _words_for(_CONTENT)["words"]
    assert [(word.word, word.start, word.end) for word in segments[0].words] == [
        (item["word"], item["start"], item["end"]) for item in expected
    ]
    assert fusion._char_units(segments) is not None, "字戳要够融合逐字对上"
    (asked,) = sent
    assert asked.url == "http://127.0.0.1:1/v1/audio/alignments" and asked.method == "POST"
    assert asked.timeout == audiocpp_asr._ALIGN_TIMEOUT_S
    assert asked.text == _CONTENT, "只送字母数字，标点不进对齐"
    fields = asked._fields()
    assert fields[0] == b"qwen3_forced_aligner" and fields[2] == b"Chinese"
    assert b'name="file"; filename="audio.wav"\r\nContent-Type: audio/wav' in asked.body
    with wave.open(io.BytesIO(asked.audio), "rb") as piece:
        assert (piece.getframerate(), piece.getnframes()) == (24000, 24000), "音频照原采样率整段送"
    server = _FakeServer.created[0]
    assert server["backend"] == "cpu" and server["data_dir"] == engine._data_dir
    assert [(model.id, model.task, model.path) for model in server["models"]] == [
        ("qwen3_forced_aligner", "align", aligner)
    ]
    assert _FakeServer.closed == 1


def test_transcribe_aligns_long_episodes_in_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """对齐模型吃不下整集：按分段之间的空隙切开逐段送，时间按各段起点折回整条音频。"""
    engine, _aligner = _engine_with_aligner(tmp_path, monkeypatch)
    result = {
        "segments": [
            {"start": 1.0, "end": 3.0, "text": "甲乙"},
            {"start": 3.5, "end": 6.0, "text": "丙丁"},
            {"start": 100.0, "end": 103.0, "text": "戊己"},
        ]
    }
    # 每段音频里的字都从这段音频的第 1 秒起排
    sent = _patch_alignment(
        monkeypatch, lambda text, _audio: _words_for(text, start=1.0, step=1.0), result
    )
    monkeypatch.setattr(audiocpp_asr, "_ALIGN_CHUNK_S", 30.0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(1000)
        wf.writeframes(b"\0\0" * 1000 * 105)
    wav = tmp_path / "voice.wav"
    wav.write_bytes(buf.getvalue())

    segments = engine.transcribe(wav, "zh")

    assert [seg.text for seg in segments] == ["甲乙", "丙丁", "戊己"]
    # 长空隙两侧各只带 2 秒余量：后一段音频从 98 秒起，字的时间要加回这个起点
    assert [(word.word, word.start, word.end) for word in segments[2].words] == [
        ("戊", 99.0, 99.2),
        ("己", 100.0, 100.2),
    ]
    assert [(word.word, word.start) for word in segments[0].words] == [("甲", 1.0), ("乙", 2.0)]
    assert [asked.text for asked in sent] == ["甲乙丙丁", "戊己"]
    with wave.open(io.BytesIO(sent[1].audio), "rb") as piece:
        assert piece.getnframes() == (103.0 + 2.0 - 98.0) * 1000
    assert _FakeServer.closed == 1, "几段音频共用一次起停"


def test_missing_aligner_fails_loud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """组合不完整（缺对齐伴随模型）时不冒充可用候选，直接要求补齐。"""
    engine = _engine_without_aligner(tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="还没装齐"):
        engine.transcribe(_make_wav(tmp_path / "voice.wav"), "zh")


def _raise(error: Exception) -> Any:
    def respond(_text: str, _audio: bytes) -> dict[str, Any]:
        raise error

    return respond


@pytest.mark.parametrize(
    ("respond", "expected"),
    [
        (lambda text, _audio: {"words": [{"word": "乙", "start": 1.0, "end": 1.1}]}, "没对上"),
        (
            _raise(
                urllib.error.HTTPError(  # type: ignore[arg-type]
                    "http://127.0.0.1:1/v1/audio/alignments",
                    500,
                    "boom",
                    None,
                    io.BytesIO(b"busy"),
                )
            ),
            "HTTP 500",
        ),
        (
            lambda text, _audio: {"error": {"message": "对齐模型加载失败"}},
            "对齐模型加载失败",
        ),
    ],
)
def test_alignment_failure_degrades_to_segments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    respond: Any,
    expected: str,
) -> None:
    """对齐没对上、服务报错、返回带 error：转写结果原样保留（时间只到分段），服务照样收掉。"""
    engine, _aligner = _engine_with_aligner(tmp_path, monkeypatch)
    _patch_alignment(monkeypatch, respond)
    caplog.set_level("WARNING", logger="dramaclip.engines.analysis.asr.common")

    segments = engine.transcribe(_make_wav(tmp_path / "voice.wav"), "zh")

    assert [seg.text for seg in segments] == ["你好，这是共享宿主测试。"]
    assert segments[0].words == []
    assert len(_FakeServer.created) == 1 and _FakeServer.closed == 1
    assert any(expected in record.message for record in caplog.records)


def test_one_failed_chunk_keeps_the_other_chunks_stamped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """整集分几段送对齐，其中一段失败：其余各段的字戳照常落，失败那段的字按分段起止估。"""
    engine, _aligner = _engine_with_aligner(tmp_path, monkeypatch)
    result = {
        "segments": [
            {"start": 1.0, "end": 3.0, "text": "甲乙"},
            {"start": 100.0, "end": 103.0, "text": "丙丁"},
            {"start": 200.0, "end": 203.0, "text": "戊己"},
        ]
    }

    def respond(text: str, _audio: bytes) -> dict[str, Any]:
        if text == "丙丁":
            raise urllib.error.HTTPError("http://x", 500, "boom", None, io.BytesIO(b"long"))
        return _words_for(text)

    _patch_alignment(monkeypatch, respond, result)
    monkeypatch.setattr(audiocpp_asr, "_ALIGN_CHUNK_S", 30.0)
    caplog.set_level("WARNING", logger="dramaclip.engines.analysis.asr.common")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(1000)
        wf.writeframes(b"\0\0" * 1000 * 205)
    wav = tmp_path / "voice.wav"
    wav.write_bytes(buf.getvalue())

    segments = engine.transcribe(wav, "zh")

    assert [seg.text for seg in segments] == ["甲乙", "丙丁", "戊己"]
    assert [(word.word, word.start) for word in segments[0].words] == [("甲", 0.3), ("乙", 0.55)]
    assert [(word.word, word.start, word.end) for word in segments[1].words] == [
        ("丙", 100.0, 101.5),
        ("丁", 101.5, 103.0),
    ]
    assert [(word.word, word.start) for word in segments[2].words] == [
        ("戊", 198.3),
        ("己", 198.55),
    ]
    assert fusion._char_units(segments) is not None, "失败那一段也补上估计时间，融合不整集回落"
    assert any("音频 98.0–105.0 秒" in record.message for record in caplog.records)


def test_alignment_chunks_cut_at_gap_midpoints_and_cap_length() -> None:
    """切点在空隙中点、每段不超长；空隙太长时两边只带 2 秒余量，不把整段静音送进对齐。"""
    segments = [AsrSegment(start=s, end=s + 9, text="甲") for s in (0, 10, 20, 70)]
    assert audiocpp_asr.alignment_chunks(segments, max_seconds=25) == [
        (0.0, 19.5, range(0, 2)),
        (19.5, 31.0, range(2, 3)),
        (68.0, 81.0, range(3, 4)),
    ]
    alone = [AsrSegment(start=5.0, end=8.0, text="甲")]
    assert audiocpp_asr.alignment_chunks(alone, max_seconds=25) == [(3.0, 10.0, range(0, 1))]


def test_timed_chars_splits_multi_char_units_and_falls_back_to_samples() -> None:
    result = {
        "words": [
            {"word": "你好", "start": 1.0, "end": 1.4},
            {"word": "吗", "start_sample": 24000, "end_sample": 32000},
            {"word": "，", "start": 2.0, "end": 2.1},
        ]
    }
    assert audiocpp_asr.timed_chars(result) == [
        ("你", pytest.approx(1.0), pytest.approx(1.2)),
        ("好", pytest.approx(1.2), pytest.approx(1.4)),
        ("吗", pytest.approx(1.5), pytest.approx(2.0)),
    ]


def test_attach_word_spans_matches_in_order_and_skips_stray_aligner_chars() -> None:
    segments = [
        AsrSegment(start=0.0, end=1.0, text="你好，世界"),
        AsrSegment(start=1.5, end=2.5, text="再见"),
    ]
    timed = [
        ("你", 0.1, 0.2),
        ("好", 0.2, 0.3),
        ("嘞", 0.3, 0.35),
        ("世", 0.5, 0.7),
        ("界", 0.7, 0.9),
        ("再", 1.6, 1.8),
        ("见", 1.8, 2.0),
    ]
    armed, matched = audiocpp_asr.attach_word_spans(segments, timed)
    assert matched == 6
    assert armed is not None
    assert [(word.word, word.start, word.end) for word in armed[0].words] == [
        ("你", 0.1, 0.2),
        ("好", 0.2, 0.3),
        ("世", 0.5, 0.7),
        ("界", 0.7, 0.9),
    ]
    assert [(word.word, word.start, word.end) for word in armed[1].words] == [
        ("再", 1.6, 1.8),
        ("见", 1.8, 2.0),
    ]
    assert fusion._char_units(armed) is not None, "每段字戳数要与内容字数相等"


def test_attach_word_spans_clamps_symbols_and_spreads_unmatched_segments() -> None:
    """符号不进对齐：时间钳到前一个实测字；整段没对上：按字数在分段起止里均分。"""
    segments = [
        AsrSegment(start=0.0, end=1.0, text="好的～吗"),
        AsrSegment(start=4.0, end=5.0, text="再见"),
    ]
    armed, matched = audiocpp_asr.attach_word_spans(
        segments, [("好", 0.1, 0.2), ("的", 0.2, 0.3), ("吗", 0.6, 0.8)]
    )
    assert matched == 3
    assert armed is not None
    assert [(word.word, word.start, word.end) for word in armed[0].words] == [
        ("好", 0.1, 0.2),
        ("的", 0.2, 0.3),
        ("～", 0.3, 0.3),
        ("吗", 0.6, 0.8),
    ]
    assert [(word.word, word.start, word.end) for word in armed[1].words] == [
        ("再", 4.0, 4.5),
        ("见", 4.5, 5.0),
    ]


def test_attach_word_spans_rejects_when_most_letters_stay_unmatched() -> None:
    segments = [AsrSegment(start=0.0, end=1.0, text="你好世界")]
    assert audiocpp_asr.attach_word_spans(segments, [("好", 0.1, 0.2)]) == (None, 1)
    punct_only = [AsrSegment(start=0.0, end=1.0, text="，。")]
    assert audiocpp_asr.attach_word_spans(punct_only, [("好", 0.1, 0.2)]) == (None, 0)


class _RotedHost:
    """按模型 id 回各自结果的假宿主：记下请求顺序与释放次数。"""

    def __init__(self, results: dict[str, dict[str, Any]]) -> None:
        self.results = results
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append((model_id, request))
        return self.results[model_id]

    def release(self) -> None:
        self.releases += 1


def _write_candidate_assets(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, *, spec_dir: str
) -> Path:
    """造齐一套候选组合的落盘文件：运行时、候选目录、分离伴随模型、对齐伴随模型。"""
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    for folder in ("asr/audiocpp/" + spec_dir, "asr/audiocpp/nemotron_3_diar"):
        weights = models_dir / folder / "weights.gguf"
        weights.parent.mkdir(parents=True, exist_ok=True)
        weights.write_bytes(b"GGUF")
    _write_aligner(models_dir, monkeypatch)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    return models_dir


def test_qwen3_candidate_aligns_then_attaches_speaker_and_sentence_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只回全文的候选：按标点成句 → 对齐补字戳并回填句子起止 → 再用分离轮次认领说话人。"""
    data_dir = tmp_path / "data"
    models_dir = _write_candidate_assets(data_dir, monkeypatch, spec_dir="qwen3_asr_0.6b")
    host = _RotedHost({
        "qwen3_asr_0.6b": {"text": "你好，世界。再见！"},
        "nemotron_3_diar": {
            "speaker_turns": [
                {"start": 0.0, "end": 1.05, "speaker_id": "speaker_0"},
                {"start": 1.05, "end": 2.0, "speaker_id": "speaker_1"},
            ]
        },
    })
    _FakeServer.created, _FakeServer.closed = [], 0
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    sent: list[_Sent] = []

    def fake_urlopen(request: Any, timeout: float = 0.0) -> _FakeResponse:
        asked = _Sent(request, timeout)
        sent.append(asked)
        return _FakeResponse(_words_for(asked.text))

    monkeypatch.setattr(audiocpp_asr.urllib.request, "urlopen", fake_urlopen)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000, seconds=2.0)
    engine = audiocpp_asr.AudiocppAsrEngine(
        models_dir, data_dir=data_dir, device="cpu", model_id="audiocpp-qwen3-asr-0.6b"
    )

    segments = engine.transcribe(wav, "zh")

    assert [item.text for item in segments] == ["你好，世界。", "再见！"]
    assert [item.speaker for item in segments] == ["S01", "S02"]
    assert [(item.start, item.end) for item in segments] == [(0.3, 1.25), (1.3, 1.75)]
    assert [(name, req.get("language")) for name, req in host.calls] == [
        ("qwen3_asr_0.6b", "zh"),
        ("nemotron_3_diar", None),
    ]
    assert len(sent) == 1 and sent[0].text == "你好世界再见"
    assert fusion._char_units(segments) is not None
    assert host.releases == 1


def test_native_word_candidate_keeps_native_stamps_and_diarizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """原生逐字时间的候选（SenseVoice）：不调对齐；按标点成句后由分离轮次认领说话人。"""
    data_dir = tmp_path / "data"
    models_dir = _write_candidate_assets(data_dir, monkeypatch, spec_dir="sense_asr")
    host = _RotedHost({
        "sense_asr": {
            "text": "怎么了？没事。",
            "sample_rate": 16000,
            "words": [
                {"word": "怎", "start_sample": 16000, "end_sample": 17600},
                {"word": "么", "start_sample": 17600, "end_sample": 19200},
                {"word": "了？", "start_sample": 19200, "end_sample": 20800},
                {"word": "没", "start_sample": 22400, "end_sample": 24000},
                {"word": "事。", "start_sample": 24000, "end_sample": 25600},
            ],
        },
        "nemotron_3_diar": {
            "speaker_turns": [
                {"start": 0.0, "end": 1.35, "speaker_id": "speaker_0"},
                {"start": 1.35, "end": 2.0, "speaker_id": "speaker_1"},
            ]
        },
    })
    _FakeServer.created, _FakeServer.closed = [], 0
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)
    engine = audiocpp_asr.AudiocppAsrEngine(
        models_dir, data_dir=data_dir, device="cpu", model_id="audiocpp-sensevoice-asr"
    )

    segments = engine.transcribe(wav, "zh")

    assert [item.text for item in segments] == ["怎么了？", "没事。"]
    assert [item.speaker for item in segments] == ["S01", "S02"]
    assert [(item.start, item.end) for item in segments] == [(1.0, 1.3), (1.4, 1.6)]
    request = host.calls[0][1]
    assert host.calls[0][0] == "sense_asr"
    assert request.get("return_timestamps") is True and request.get("keep_tags") is True
    assert _FakeServer.created == [], "原生逐字时间的候选不调对齐模型"
    assert fusion._char_units(segments) is not None
    assert host.releases == 1


def test_whisper_native_words_keep_stamps_and_diarize_without_aligner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whisper large-v3-turbo：原生逐字时间 + 标点成句 + 分离认领说话人，不调对齐模型。"""
    data_dir = tmp_path / "data"
    models_dir = _write_candidate_assets(
        data_dir, monkeypatch, spec_dir="whisper_large_v3_turbo"
    )
    host = _RotedHost({
        "whisper_large_v3_turbo": {
            "text": "你来了。快走！",
            "words": [
                {"word": "你", "start": 0.2, "end": 0.4},
                {"word": "来", "start": 0.4, "end": 0.6},
                {"word": "了。", "start": 0.6, "end": 0.9},
                {"word": "快", "start": 1.1, "end": 1.3},
                {"word": "走！", "start": 1.3, "end": 1.6},
            ],
        },
        "nemotron_3_diar": {
            "speaker_turns": [
                {"start": 0.0, "end": 1.0, "speaker_id": "speaker_0"},
                {"start": 1.0, "end": 2.0, "speaker_id": "speaker_1"},
            ]
        },
    })
    _FakeServer.created, _FakeServer.closed = [], 0
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)
    engine = audiocpp_asr.AudiocppAsrEngine(
        models_dir,
        data_dir=data_dir,
        device="cpu",
        model_id="audiocpp-whisper-large-v3-turbo",
    )

    segments = engine.transcribe(wav, "zh")

    assert [item.text for item in segments] == ["你来了。", "快走！"]
    assert [item.speaker for item in segments] == ["S01", "S02"]
    assert [(item.start, item.end) for item in segments] == [(0.2, 0.9), (1.1, 1.6)]
    assert [name for name, _req in host.calls] == [
        "whisper_large_v3_turbo",
        "nemotron_3_diar",
    ]
    request = host.calls[0][1]
    assert request.get("return_timestamps") is True
    assert request.get("transcription_mode") == "intended"
    assert _FakeServer.created == [], "Whisper 原生逐字时间不调对齐模型"
    assert fusion._char_units(segments) is not None
    assert host.releases == 1


def test_candidate_without_hotword_channel_rejects_hotwords(tmp_path: Path) -> None:
    engine = audiocpp_asr.AudiocppAsrEngine(
        tmp_path / "models", data_dir=tmp_path, model_id="audiocpp-cohere-asr"
    )
    with pytest.raises(ValueError, match="不支持热词"):
        engine.transcribe(tmp_path / "voice.wav", "zh", hotwords="角色名")


def test_host_discovery_maps_candidate_dirs_to_families(tmp_path: Path) -> None:
    root = tmp_path / "models" / "asr" / "audiocpp"
    for dname in (
        "qwen3_asr_1.7b",
        "qwen3_asr_0.6b",
        "vibevoice_asr",
        "cohere_asr2",
        "sense_asr",
        "nemotron_3_diar",
        "whisper_large_v3_turbo",
    ):
        weights = root / dname / "weights.gguf"
        weights.parent.mkdir(parents=True, exist_ok=True)
        weights.write_bytes(b"GGUF")
    found = {
        item.id: (item.family, item.task)
        for item in audiocpp_runtime.discover_host_models(tmp_path)
    }
    assert found["qwen3_asr_1.7b"] == ("qwen3_asr", "asr")
    assert found["qwen3_asr_0.6b"] == ("qwen3_asr", "asr")
    assert found["vibevoice_asr"] == ("vibevoice_asr", "asr")
    assert found["cohere_asr2"] == ("cohere_asr2", "asr")
    assert found["sense_asr"] == ("sense_asr", "asr")
    assert found["nemotron_3_diar"] == ("nemotron_3_diar", "diar")
    assert found["whisper_large_v3_turbo"] == ("crisperwhisper", "asr")


def test_selftest_builds_the_selected_candidate(tmp_path: Path) -> None:
    from dramaclip.engines import selftest
    from dramaclip.infra.model_manager import builtin_specs

    spec = next(
        item
        for item in builtin_specs.builtin_specs()
        if item.model_id == "audiocpp-sensevoice-asr"
    )
    engine = selftest._build_asr(tmp_path / "models", spec, "cpu", data_dir=tmp_path)
    assert engine._model_id == "audiocpp-sensevoice-asr"


class _SeqHost:
    """按调用顺序回转写结果的假宿主（分离调用回空轮次）。"""

    def __init__(self, transcribes: list[dict[str, Any]]) -> None:
        self.transcribes = list(transcribes)
        self.calls: list[str] = []
        self.releases = 0

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append(model_id)
        if model_id == "nemotron_3_diar":
            return {"speaker_turns": []}
        return self.transcribes.pop(0)

    def release(self) -> None:
        self.releases += 1


def test_textonly_candidate_chunks_audio_and_offsets_by_chunk_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只回全文的候选：音频切成几块就逐块转写+对齐，字戳按各块起点折回整条音频。"""
    data_dir = tmp_path / "data"
    models_dir = _write_candidate_assets(data_dir, monkeypatch, spec_dir="qwen3_asr_0.6b")
    host = _SeqHost([{"text": "甲。"}, {"text": "乙。"}])
    _FakeServer.created, _FakeServer.closed = [], 0
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    sent: list[_Sent] = []

    def fake_urlopen(request: Any, timeout: float = 0.0) -> _FakeResponse:
        asked = _Sent(request, timeout)
        sent.append(asked)
        return _FakeResponse(_words_for(asked.text))

    monkeypatch.setattr(audiocpp_asr.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(
        audiocpp_asr, "_speech_chunks", lambda *_a: [(0.0, 1.0), (1.0, 2.0)]
    )
    wav = _make_wav(tmp_path / "voice.wav", rate=1000, seconds=2.0)
    engine = audiocpp_asr.AudiocppAsrEngine(
        models_dir, data_dir=data_dir, device="cpu", model_id="audiocpp-qwen3-asr-0.6b"
    )

    segments = engine.transcribe(wav, "zh")

    assert [item.text for item in segments] == ["甲。", "乙。"]
    assert [(item.start, item.end) for item in segments] == [(0.3, 0.5), (1.3, 1.5)]
    assert [asked.text for asked in sent] == ["甲", "乙"]
    assert host.calls == ["qwen3_asr_0.6b", "qwen3_asr_0.6b", "nemotron_3_diar"]
    assert len(_FakeServer.created) == 1 and _FakeServer.closed == 1
    assert fusion._char_units(segments) is not None


def test_speech_chunks_start_at_zero_and_respect_the_cap(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "voice.wav", rate=16000)
    chunks = audiocpp_asr._speech_chunks(wav, 1.0, 0.6)
    assert chunks[0][0] == 0.0
    assert chunks[-1][1] == 1.0
    assert all(end - start <= 0.6 + 1e-6 for start, end in chunks)
