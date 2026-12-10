"""交付格式收口：引擎产出的 WAV 必须按目标扩展名变成真容器。

背景（2026-12-10 真机对账）：IndexTTS 的 `infer` 见 `.mp3` 就自己编 32kbps，
长文本分块路径又把 PCM 直接写进 `.mp3` 命名的文件（实测 352.8kbps 裸 PCM）。
同一部片子里两种音质交替，且下游按扩展名判断格式的地方全读错。收口后：
短句与长文都先产 WAV，再由 `finalize_audio` 按扩展名统一编码（96kbps）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from dramaclip.engines.tts import local_bridge

_FFMPEG = shutil.which("ffmpeg")
_FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (_FFMPEG and _FFPROBE), reason="本机没有 ffmpeg/ffprobe")


def _write_wav(path: Path, *, frames: int = 22050) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes(b"\x10\x00" * frames)
    return path


def _probe(path: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_name,sample_rate,channels,bit_rate",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return json.loads(result.stdout or "{}")["streams"][0]


@needs_ffmpeg
def test_mp3_target_is_really_mp3_at_the_fixed_bitrate(tmp_path: Path) -> None:
    src = _write_wav(tmp_path / ".n0.render.wav")
    out = tmp_path / "n0.mp3"

    local_bridge.finalize_audio(src, out)

    assert not src.exists(), "临时 WAV 收口后必须清掉，不留双份"
    info = _probe(out)
    assert info["codec_name"] == "mp3", f"扩展名 .mp3 但容器是 {info['codec_name']}"
    assert int(info["bit_rate"]) == pytest.approx(
        local_bridge._MP3_BITRATE_KBPS * 1000, rel=0.05
    ), f"码率不是统一的 {local_bridge._MP3_BITRATE_KBPS}k：{info['bit_rate']}"
    assert info["channels"] == 1 and int(info["sample_rate"]) == 22050


def test_wav_target_is_moved_without_reencoding(tmp_path: Path) -> None:
    src = _write_wav(tmp_path / ".n0.render.wav", frames=100)
    out = tmp_path / "n0.wav"
    before = src.read_bytes()

    local_bridge.finalize_audio(src, out)

    assert out.read_bytes() == before, "同容器目标不该再过一次编码"
    assert not src.exists()


def test_missing_source_raises_instead_of_leaving_a_half_file(tmp_path: Path) -> None:
    out = tmp_path / "n0.mp3"
    with pytest.raises(RuntimeError, match="配音落盘编码失败"):
        local_bridge.finalize_audio(tmp_path / "nope.wav", out)
    assert not out.exists(), "失败不许留半个文件让下游当成品"


def test_gain_step_pins_the_same_bitrate_for_mp3_targets(tmp_path: Path) -> None:
    """三处落盘点必须是同一个码率：引擎收口、电平契约、`[pause]` 拼接。

    电平契约是每段配音都要过的最后一关，ffmpeg 对 22.05k 单声道的 libmp3lame
    默认只有 32kbps——不钉住就把上游的 96kbps 又压回去（2026-12-10 真机复现）。
    """
    from dramaclip.engines.tts import level_fix

    args = level_fix.apply_gain_args("in.mp3", str(tmp_path / "out.mp3"), 3.0)
    joined = " ".join(args)
    assert "libmp3lame" in joined
    assert f"-b:a {local_bridge.MP3_BITRATE_KBPS}k" in joined
    assert "-ac 1" in joined

    wav_args = level_fix.apply_gain_args("in.wav", str(tmp_path / "out.wav"), 3.0)
    assert "libmp3lame" not in " ".join(wav_args), "WAV 目标不该被强转 mp3"
