"""TTS 原生停顿标签：分段合成 + 精确静音 + 词界同步。"""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

from dramaclip.engines.tts import factory
from dramaclip.engines.tts.base import EngineCaps, audio_duration_s
from dramaclip.engines.tts.pause import PauseTagEngine, parse_pause_text

_SAMPLE_RATE = 24000


def _write_wav(path: Path, duration_s: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(_SAMPLE_RATE)
        wav.writeframes(b"\x00\x00" * int(duration_s * _SAMPLE_RATE))


def _cues_path(path: Path) -> Path:
    return path.with_name(path.stem + ".cues.json")


class _WavEngine:
    def __init__(self, *, with_cues: bool = True) -> None:
        self.calls: list[str] = []
        self.with_cues = with_cues

    @property
    def name(self) -> str:
        return "fake-wav"

    def capabilities(self) -> EngineCaps:
        return EngineCaps(sample_rate=_SAMPLE_RATE, available=True)

    def is_available(self) -> tuple[bool, str]:
        return True, "ready"

    def compute(self) -> None:
        return None

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        self.calls.append(text)
        _write_wav(out_path, 0.1)
        if self.with_cues:
            chars = [char for char in text if char.isalnum()]
            step = 0.1 / max(len(chars), 1)
            cues = [
                {
                    "text": char,
                    "start": round(index * step, 3),
                    "end": round((index + 1) * step, 3),
                }
                for index, char in enumerate(chars)
            ]
            _cues_path(out_path).write_text(json.dumps(cues, ensure_ascii=False), encoding="utf-8")
        return out_path


def test_parse_pause_text_supports_seconds_and_milliseconds() -> None:
    assert parse_pause_text("甲[pause: 0.2s]乙") == [
        ("text", "甲"), ("pause", 0.2), ("text", "乙")
    ]
    assert parse_pause_text("甲[pause: 250ms]乙") == [
        ("text", "甲"), ("pause", 0.25), ("text", "乙")
    ]


def test_pause_engine_inserts_silence_and_shifts_real_cues(tmp_path: Path) -> None:
    inner = _WavEngine()
    out = tmp_path / "paused.wav"
    PauseTagEngine(inner).synthesize("甲[pause: 0.2s]乙", "voice", out)
    assert inner.calls == ["甲", "乙"]
    assert audio_duration_s(out) == pytest.approx(0.4, abs=0.02)
    cues = json.loads(_cues_path(out).read_text(encoding="utf-8"))
    assert [cue["text"] for cue in cues] == ["甲", "乙"]
    assert cues[0]["start"] == pytest.approx(0.0, abs=0.01)
    assert cues[1]["start"] == pytest.approx(0.3, abs=0.01)
    assert not list(tmp_path.glob(".*pauses*")), "停顿临时目录必须清理"


def test_pause_engine_estimates_cues_without_counting_silence(tmp_path: Path) -> None:
    inner = _WavEngine(with_cues=False)
    out = tmp_path / "paused.wav"
    PauseTagEngine(inner).synthesize("甲[pause: 0.2s]乙", "voice", out)
    cues = json.loads(_cues_path(out).read_text(encoding="utf-8"))
    assert [cue["text"] for cue in cues] == ["甲", "乙"]
    assert cues[1]["start"] == pytest.approx(0.3, abs=0.01)


def test_no_pause_tag_delegates_without_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = _WavEngine()
    out = tmp_path / "plain.wav"
    PauseTagEngine(inner).synthesize("普通文案", "voice", out)
    assert inner.calls == ["普通文案"]
    assert out.is_file()
    assert not list(tmp_path.glob(".*pauses*"))


def test_invalid_pause_tag_fails_before_synthesis(tmp_path: Path) -> None:
    inner = _WavEngine()
    with pytest.raises(ValueError, match="停顿标签"):
        PauseTagEngine(inner).synthesize("甲[pause: nope]乙", "voice", tmp_path / "bad.wav")
    assert inner.calls == []


def test_factory_returns_transparent_pause_wrapper() -> None:
    assert isinstance(factory.create("edge"), PauseTagEngine)


class _EmoEngine(_WavEngine):
    """声明支持情绪的内层引擎：收 emo / duration_factor 并记下来。"""

    def __init__(self) -> None:
        super().__init__()
        self.extra: list[dict[str, object]] = []

    def synthesize(
        self,
        text: str,
        voice: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> Path:
        self.extra.append({"emo": emo, "duration_factor": duration_factor})
        return super().synthesize(text, voice, out_path)


def test_emotion_and_duration_are_forwarded_to_the_inner_engine(tmp_path: Path) -> None:
    """代理站在工厂出口：它吞掉 emo，上层声明的「带情绪念」就永远不生效。"""
    inner = _EmoEngine()
    out = tmp_path / "emo.wav"
    PauseTagEngine(inner).synthesize(
        "她推开门", "voice", out, emo="angry", duration_factor=0.9
    )
    assert inner.extra == [{"emo": "angry", "duration_factor": 0.9}]


def test_unknown_extra_is_dropped_not_raised(tmp_path: Path) -> None:
    """内层不收这些参数时按原三参调用——给它塞未知关键字就是一场 TypeError。"""
    inner = _WavEngine()
    out = tmp_path / "plain.wav"
    PauseTagEngine(inner).synthesize("普通文案", "voice", out, emo="angry")
    assert out.is_file()
    assert inner.calls == ["普通文案"]


def test_extra_survives_pause_splitting(tmp_path: Path) -> None:
    """带停顿标签时情绪要跟着每个分块走：情绪边界是句子，不是停顿。"""
    inner = _EmoEngine()
    out = tmp_path / "paused-emo.wav"
    PauseTagEngine(inner).synthesize("甲[pause: 0.2s]乙", "voice", out, emo="sad")
    assert [row["emo"] for row in inner.extra] == ["sad", "sad"]
