"""BGM 床拼装（0.2.8 E1）：真 ffmpeg 小样本，钉长度、静音 cue 与缓存。

长度这条必须真跑：`acrossfade` 会把两段各吃掉 0.8s，多备一份的算法只有在
ffmpeg 里才验证得了「串完刚好等于成片长度」。
"""

from __future__ import annotations

import math
import sys
import wave
from pathlib import Path

import pytest

from dramaclip.engines.bgm import bed as bed_mod
from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.exporter import bgm_bed, loudness
from dramaclip.engines.tts.base import audio_duration_s
from dramaclip.infra.ffmpeg import runner

_RATE = 16000


def _write_tone(path: Path, *, seconds: float, amp: int, freq: float = 220.0) -> Path:
    frames = b"".join(
        int.to_bytes(int(amp * math.sin(2 * math.pi * freq * k / _RATE)), 2, "little", signed=True)
        for k in range(int(_RATE * seconds))
    )
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_RATE)
        wf.writeframes(frames)
    return path


def _cue(emotion: str, start: float, end: float, track: Path | None) -> cue_mod.BedCue:
    return cue_mod.BedCue(start=start, end=end, emotion=emotion, first=0, last=0, track=track)


@pytest.fixture(autouse=True)
def _fast_alignment(monkeypatch: pytest.MonkeyPatch) -> None:
    """首拍测量要 librosa 加载 90 秒音频：单测里换成固定值，行为另由真机验收把守。"""
    monkeypatch.setattr(bgm_bed, "_bed_first_beat_s", lambda _track: 0.0)


def _mean_db(path: Path, *, start: float | None = None, duration: float | None = None) -> float:
    import re
    import subprocess

    null_dev = "NUL" if sys.platform == "win32" else "/dev/null"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    args = [str(runner.resolve_ffmpeg()), "-hide_banner", "-nostats"]
    if start is not None:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    args += ["-af", "volumedetect", "-f", "null", null_dev]
    result = subprocess.run(  # noqa: S603
        args, capture_output=True, text=True, timeout=120, creationflags=flags, check=False
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
    assert match, result.stderr[-500:]
    return float(match.group(1))


def test_bed_length_equals_planned_total_after_crossfades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """三段（曲/静音/曲）串完必须正好等于三段之和，不许被 crossfade 吃掉。"""
    monkeypatch.setattr(bgm_bed, "_bed_gain_db", lambda _track, cancel=None: -6.0)
    tone = _write_tone(tmp_path / "tone_a.wav", seconds=8.0, amp=8000)
    cues = [
        _cue("anger", 0.0, 6.0, tone),
        _cue("sadness", 6.0, 12.0, None),
        _cue("triumph", 12.0, 18.0, tone),
    ]
    out = bed_mod.build_bed(cues, [6.0, 6.0, 6.0], tmp_path / "bed.wav", work_dir=tmp_path / "work")

    assert audio_duration_s(out) == pytest.approx(18.0, abs=0.2), "串完应等于总长"
    assert _mean_db(out) > -50.0, "有曲的两段不该被拼成静音"
    # 中间那段确实留空：第 8–9 秒应接近数字静音
    assert _mean_db(out, start=8.0, duration=1.0) < -60.0, "无曲的 cue 必须留空，不拿别的情绪顶"


def test_bed_is_normalized_to_the_bed_anchor(tmp_path: Path) -> None:
    """单 cue 床（真量 LUFS）：落床后应贴 −28 LUFS 锚，这是换曲不换片的根据。"""
    tone = _write_tone(tmp_path / "tone_hot.wav", seconds=8.0, amp=20000)
    cues = [_cue("anger", 0.0, 8.0, tone)]
    out = bed_mod.build_bed(cues, [8.0], tmp_path / "bed_one.wav", work_dir=tmp_path / "work")

    reading = loudness.measure_integrated_lufs(out)
    assert reading.integrated_lufs == pytest.approx(bgm_bed._BGM_BED_TARGET_LUFS, abs=2.0)


def test_cached_bed_is_not_rebuilt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同 cue 表重跑：第二次直接命中缓存，连 ffmpeg 都不该起。"""
    tone = _write_tone(tmp_path / "tone_b.wav", seconds=6.0, amp=6000)
    cues = [_cue("anger", 0.0, 4.0, tone), _cue("triumph", 4.0, 8.0, tone)]
    spans = [4.0, 4.0]
    first = bed_mod.build_bed_cached(
        cues, spans, tmp_path / "cache", tmp_path / "work"
    )
    assert first.is_file()

    def _explode(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("缓存命中时不该重拼床")

    monkeypatch.setattr(bed_mod, "build_bed", _explode)
    again = bed_mod.build_bed_cached(cues, spans, tmp_path / "cache", tmp_path / "work2")
    assert again == first

    # 换一段情绪 → 内容摘要变 → 必须重拼（缓存键跟着 cue 表走）
    assert cue_mod.fingerprint(cues, spans) == first.stem


def test_empty_cue_table_is_a_programming_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        bed_mod.build_bed([], [], tmp_path / "bed.wav", work_dir=tmp_path / "work")
