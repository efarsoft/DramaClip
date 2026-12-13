"""转场音效混音（0.2.8 E2）：真 ffmpeg 小样本，钉图序、时长与「床不被音效压」。

真正只有真跑才验证得了的两件事：`adelay` 的入点确实把声音放到那一秒、`amix`
的 `normalize=0` 没把成片整体陪下去一半。另外用一条真机用例把「音效不进
sidechain 触发路」钉在图序上——那一层没有可听的数值，只能看谁接在谁后面。
"""

from __future__ import annotations

import math
import re
import subprocess  # noqa: S404 - 受控参数列表
import sys
import wave
from pathlib import Path

import pytest

from dramaclip.engines.sfx import mix as mix_mod
from dramaclip.engines.sfx import plan as plan_mod
from dramaclip.infra.ffmpeg import runner

_RATE = 16000


def _write_tone(path: Path, seconds: float, amp: int, freq: float = 440.0) -> Path:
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


def _as_film(wav: Path, out: Path, *, seconds: float) -> Path:
    """wav → 成片形状（视频流 + 音轨的 mp4）：`-map 0:v` 依赖视频流存在。"""
    runner.run(
        [
            "-y", "-f", "lavfi", "-i", f"color=c=black:s=320x240:d={seconds:.3f}",
            "-i", str(wav), "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac", str(out),
        ],
        timeout_s=120,
    )
    return out


def _mean_db(path: Path, *, start: float, duration: float) -> float:
    null_dev = "NUL" if sys.platform == "win32" else "/dev/null"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(  # noqa: S603
        [
            str(runner.resolve_ffmpeg()), "-hide_banner", "-nostats",
            "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(path),
            "-af", "volumedetect", "-f", "null", null_dev,
        ],
        capture_output=True, text=True, timeout=120, creationflags=flags, check=False,
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
    assert match, result.stderr[-400:]
    return float(match.group(1))


def test_overlay_args_put_every_event_on_its_own_input_in_order() -> None:
    film = Path("film.mp4")
    events = [
        (plan_mod.SfxEvent("open", 0.15), Path("whoosh.wav")),
        (plan_mod.SfxEvent("cta", 3.0), Path("ding.wav")),
    ]
    args = mix_mod._overlay_args(
        film, events, Path("out.mov"), 10.0, lossless_intermediate=True
    )
    graph = args[args.index("-filter_complex") + 1]
    assert "adelay=150|150[sfx1]" in graph
    assert "adelay=3000|3000[sfx2]" in graph
    assert graph.endswith("amix=inputs=3:duration=first:normalize=0[a]")
    assert args.count("-i") == 3, "成片 + 两条音效各一路输入"
    assert "pcm_s16le" in args and "copy" in args, "画轨不重编"


def test_overlay_places_sound_at_the_event_and_keeps_duration(tmp_path: Path) -> None:
    film = _as_film(
        _write_tone(tmp_path / "film.wav", 4.0, 300), tmp_path / "film.mp4", seconds=4.0
    )
    out = mix_mod.overlay(
        film,
        [plan_mod.SfxEvent("cta", 2.0)],
        tmp_path / "work",
        lossless_intermediate=True,
    )
    assert out.is_file()
    quiet = _mean_db(out, start=0.2, duration=0.8)
    loud = _mean_db(out, start=2.0, duration=0.8)
    assert loud - quiet > 6.0, f"入点那一秒必须明显更响（{quiet:.1f} → {loud:.1f} dB）"
    # 时长不变：-t 用的是成片实测时长，音效尾巴不许把片子撑长
    assert abs(_duration(out) - 4.0) < 0.15


def test_missing_assets_raise_instead_of_mixing_silence(tmp_path: Path) -> None:
    film = _as_film(
        _write_tone(tmp_path / "film.wav", 2.0, 300), tmp_path / "film.mp4", seconds=2.0
    )
    empty = tmp_path / "no-assets"
    empty.mkdir()
    with pytest.raises(RuntimeError, match="无可用转场音效素材"):
        mix_mod.overlay(
            film, [plan_mod.SfxEvent("open", 0.15)], tmp_path / "work", assets_base=empty
        )


def test_bed_is_not_ducked_by_the_sfx() -> None:
    """音效不进 sidechain 触发路：躲床的触发信号只来自正片音轨（图序钉死）。"""
    args = mix_mod._overlay_args(
        Path("film.mp4"),
        [(plan_mod.SfxEvent("open", 0.15), Path("whoosh.wav"))],
        Path("out.mov"),
        10.0,
        lossless_intermediate=False,
    )
    graph = args[args.index("-filter_complex") + 1]
    assert "sidechain" not in graph, "音效层不再有第二级躲床——音效压床是 E2 的验收反面"
    assert graph.startswith("[0:a]anull[main]"), "主音轨原样进 amix，不先被音效压"


def _duration(path: Path) -> float:
    result = subprocess.run(  # noqa: S603
        [str(runner.resolve_ffmpeg()), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", result.stderr)
    assert match, result.stderr[-400:]
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
