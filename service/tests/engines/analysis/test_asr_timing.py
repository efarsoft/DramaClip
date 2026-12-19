"""ASR 时间口径：样本级切片、采样网格分块、块内回填与夹界。"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr import audiocpp as audiocpp_asr
from dramaclip.engines.analysis.asr import timing
from dramaclip.engines.analysis.models import AsrSegment


def _pulse_wav(path: Path, *, rate: int, pulse_at: int, seconds: float = 2.0) -> Path:
    """rate 采样率、seconds 秒；pulse_at 这一采样是 12345，其余为 0（单声道 16bit）。"""
    frames = b"\0\0" * int(rate * seconds)
    buf = bytearray(frames)
    buf[pulse_at * 2 : pulse_at * 2 + 2] = (12345).to_bytes(2, "little", signed=True)
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(buf))
    path.write_bytes(out.getvalue())
    return path


def test_wav_slice_returns_sample_exact_offset(tmp_path: Path) -> None:
    """切点按 round(秒×采样率) 取整样本，返回的 offset_s 是实际起点，误差 ≤1 样本。"""
    rate = 1000
    wav = _pulse_wav(tmp_path / "pulse.wav", rate=rate, pulse_at=1234)
    piece = timing.wav_slice(wav, 1.2344, 1.5)
    assert piece.offset_s == pytest.approx(1.234)
    assert piece.duration_s == pytest.approx(1.5 - 1.234)
    with wave.open(io.BytesIO(piece.audio), "rb") as wf:
        first = int.from_bytes(wf.readframes(1), "little", signed=True)
    assert first == 12345, "实际切片起点与返回的 offset_s 对齐到同一采样"


def test_wav_slice_beyond_end_is_clamped(tmp_path: Path) -> None:
    wav = _pulse_wav(tmp_path / "pulse.wav", rate=1000, pulse_at=10, seconds=1.0)
    piece = timing.wav_slice(wav, 0.9999, 2.0)
    assert piece.offset_s == pytest.approx(1.0)
    assert piece.duration_s == 0.0


def test_speech_chunks_land_on_sample_grid_and_are_contiguous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rate = 16000
    wav = _pulse_wav(tmp_path / "voice.wav", rate=rate, pulse_at=0, seconds=2.0)
    clips = [
        pause_split.Clip(0.11, 0.53),
        pause_split.Clip(0.87, 1.21),
        pause_split.Clip(1.49, 1.83),
    ]
    monkeypatch.setattr(pause_split, "speech_clips", lambda *_a, **_k: clips)
    chunks = timing.speech_chunks(wav, 2.0, max_seconds=1.0)
    assert chunks[0][0] == 0.0
    assert chunks[-1][1] == 2.0
    for start, end in chunks:
        assert start * rate == pytest.approx(round(start * rate), abs=1e-6)
        assert end * rate == pytest.approx(round(end * rate), abs=1e-6)
    for (_a, b), (c, _d) in zip(chunks, chunks[1:], strict=False):
        assert c == b, "相邻块共享边界：无缝无重叠"
    assert all(end - start <= 1.0 + 1e-9 for start, end in chunks)


def test_chunked_transcribe_offsets_words_by_actual_sample_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """请求块边界不在采样网格上（1.0006s @1kHz）时，回填偏移用实际切到的样本起点。"""
    data_dir = tmp_path / "data"
    models_dir = tmp_path / "models"
    (models_dir / "asr" / "audiocpp" / "qwen3_asr_0.6b").mkdir(parents=True)
    (models_dir / "asr" / "audiocpp" / "qwen3_asr_0.6b" / "w.gguf").write_bytes(b"GGUF")
    aligner_dir = (
        models_dir
        / "asr"
        / "audiocpp"
        / "qwen3_forced_aligner"
        / "Qwen3-ForcedAligner-0.6B-GGUF"
    )
    aligner_dir.mkdir(parents=True)
    (aligner_dir / "qwen3-forced-aligner-0.6b-q8_0.gguf").write_bytes(b"GGUF")
    monkeypatch.setattr(audiocpp_asr, "ALIGNER_SIZE", 4)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    from dramaclip.engines.tts import audiocpp_runtime
    from dramaclip.infra.model_manager import audio_assets

    class _Server:
        created: list[dict[str, Any]] = []
        closed = 0
        base_url = "http://127.0.0.1:1"

        def __init__(self, **kwargs: Any) -> None:
            _Server.created.append(kwargs)

        def ensure(self) -> None:
            return

        def close(self) -> None:
            _Server.closed += 1

    class _Host:
        def __init__(self) -> None:
            self.n = 0

        def request_task(self, model_id: str, request: dict[str, Any], **_k: Any) -> dict[str, Any]:
            if model_id == "nemotron_3_diar":
                return {"speaker_turns": []}
            assert model_id == "qwen3_asr_0.6b"
            self.n += 1
            return {"text": "甲。" if self.n == 1 else "乙。"}

        def release(self) -> None:
            return

    class _Response:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def read(self) -> bytes:
            import json

            return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")

    def fake_urlopen(request: Any, timeout: float = 0.0) -> _Response:
        body = bytes(request.data)
        text = body.split(b'name="text"\r\n\r\n')[1].split(b"\r\n")[0].decode("utf-8")
        return _Response(
            {"words": [{"word": ch, "start": 0.1, "end": 0.2} for ch in text]}
        )

    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _Server)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: _Host())
    monkeypatch.setattr(audiocpp_asr.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(audiocpp_asr, "_speech_chunks", lambda *_a: [(0.0, 1.0006), (1.0006, 2.0)])
    monkeypatch.setattr(audio_assets, "installed", lambda *_a, **_k: True)
    monkeypatch.setattr(audio_assets, "vad_installed", lambda *_a, **_k: True)
    wav = _pulse_wav(tmp_path / "voice.wav", rate=1000, pulse_at=0, seconds=2.0)
    engine = audiocpp_asr.AudiocppAsrEngine(
        models_dir, data_dir=data_dir, device="cpu", model_id="audiocpp-qwen3-asr-0.6b"
    )
    monkeypatch.setattr(engine, "_ensure_ready", lambda: ("cpu", ""))
    engine._server_id = "qwen3_asr_0.6b"

    segments = engine.transcribe(wav, "zh")

    assert [item.text for item in segments] == ["甲。", "乙。"]
    assert segments[0].start == pytest.approx(0.1)
    assert segments[1].start == pytest.approx(1.001 + 0.1), "用 round(1.0006×1000)=1001 采样点回填"
    assert segments[1].end == pytest.approx(1.001 + 0.2)


def test_chunk_edge_gap_measures_first_and_last_word_margins() -> None:
    from dramaclip.engines.analysis.models import WordSpan

    armed = [
        AsrSegment(
            start=0.3,
            end=0.4,
            text="甲",
            words=[WordSpan(start=0.3, end=0.4, word="甲")],
        )
    ]
    assert audiocpp_asr._chunk_edge_gap(armed, 0.0, 1.0) == pytest.approx(0.6)
    assert audiocpp_asr._chunk_edge_gap([], 0.0, 1.0) == 0.0


def test_linear_drift_fits_intercept_and_slope() -> None:
    points = [(t * 60.0, 0.1 + 0.02 * t) for t in range(5)]  # t 按分钟递增：每分 +0.02 秒
    fit = timing.linear_drift(points)
    assert fit is not None
    assert fit[0] == pytest.approx(0.1)
    assert fit[1] == pytest.approx(0.02)
    assert timing.linear_drift([(1.0, 0.1)]) is None
    assert timing.linear_drift([(1.0, 0.1), (1.0, 0.2)]) is None, "时间无方差拟合不出"
