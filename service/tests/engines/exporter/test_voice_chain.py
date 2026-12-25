"""旁白人声统一链（0.2.8 E3）：段内做一次高通过滤 + 中低减 + 轻压缩。

为什么在段级而不是 TTS 缓存：链是"混音层"的听感治理，换一次参数不该逼 TTS 重合成；
但它确实改变段音频，所以必须进段签名（关掉/打开要让已渲的段重渲一次）。

真机那两条用单频正弦说话，不靠字符串自证：
- 250 Hz 附近减 2 dB —— 用 bandpass 只量那一小段，低频高通的溢出必须落进容差；
- 压缩真的压 —— 同一个音抬到 -4 dBFS 左右，链后整体电平必须明显掉下来。
"""

from __future__ import annotations

import math
import random
import re
import subprocess  # noqa: S404 - 参数为受控列表
import sys
import wave
from pathlib import Path

import pytest

from dramaclip.engines.exporter import encoder, segment_cache, voice_chain
from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg

_RATE = 48000


def _args(audio: str, tts: str | None, *, voice_chain_on: bool = True) -> list[str]:
    return encoder.cut_segment_args(
        "src.mp4", "out.mp4", start=0.0, end=3.0, audio=audio,
        tts_audio=tts, rng=random.Random(0), voice_chain=voice_chain_on,
    )


def _graph(audio: str, tts: str | None, *, voice_chain_on: bool = True) -> str:
    args = _args(audio, tts, voice_chain_on=voice_chain_on)
    return args[args.index("-filter_complex") + 1]


# ---------------------------------------------------------------------------
# 参数与图序（字符串层）
# ---------------------------------------------------------------------------


def test_chain_parameters_are_the_agreed_ones() -> None:
    """三个滤波器的关键参数各只此一处：改它们等于改听感，得单独过一遍 ears。"""
    chain = voice_chain.chain_filter()
    assert "highpass=f=70" in chain
    assert "equalizer=f=250" in chain and "g=-2" in chain
    assert "acompressor=" in chain
    assert "threshold=" in chain and "ratio=2.5" in chain
    assert "attack=10" in chain and "release=150" in chain
    # acompressor 只收 0~1 的线性阈值：-18 dBFS → 0.12589（保留 5 位）
    assert "threshold=0.12589" in chain


def test_chain_sits_after_tempo_and_before_split() -> None:
    """链必须在 atempo 之后（否则压缩器按变速前的包络判音量）、asplit 之前（两路同听感）。"""
    graph = _graph("narration", "tts.mp3")
    tts_line = next(part for part in graph.split(";") if "[tts]" in part)
    assert tts_line.index("atempo=") < tts_line.index("highpass=")
    assert tts_line.index("acompressor=") < tts_line.index("asplit=2")
    assert "asplit=2[tts][sc0]" in tts_line


def test_ducked_branch_gets_the_same_chain() -> None:
    """对谈/独白窗口与纯旁白用的是同一条链——两条分支各写一份字符串就是两份契约。"""
    narration = _graph("narration", "tts.mp3")
    ducked = _graph("ducked", "tts.mp3")
    for graph in (narration, ducked):
        assert voice_chain.chain_filter() in graph


def test_switching_off_restores_the_previous_graph_byte_for_byte() -> None:
    """关链 = 0.2.7 的图：不许靠"少一个逗号"这种差别骗过对比。"""
    off = _graph("narration", "tts.mp3", voice_chain_on=False)
    assert "highpass" not in off and "acompressor" not in off
    fmt = encoder._audio_format_filter()
    assert f"[1:a]{fmt},atempo=1.0,asplit=2[tts][sc0];" in off


def test_original_segments_never_take_the_chain() -> None:
    """原声段没有旁白，链只挂在人声路上；两档开关的命令必须逐字节相同。"""
    assert _args("original", None) == _args("original", None, voice_chain_on=False)


def test_segment_signature_records_both_states(tmp_path: Path) -> None:
    """进退两向都进签名：只记"开"会让回退后复用带链的旧段。"""
    from types import SimpleNamespace

    from dramaclip.engines.narration.models import TimelineSegment

    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    segment = TimelineSegment(episode_id="ep1", start=0.0, end=2.0, audio="narration",
                              narration_id="a")

    def declared(on: bool) -> dict[str, object]:
        config = SimpleNamespace(
            jitter_enabled=False, out_size=(1080, 1920), label_spec=None, drama_spec=None,
            voice_chain=on, x264_preset="medium",
        )
        return segment_cache._declared_inputs(
            config, segment, str(source), [], "tts.mp3", "none", (0.0, 0.0, 0.0, 0.0), "0.1"
        )

    assert declared(True)["voice_chain"] is True
    assert declared(False)["voice_chain"] is False


def test_default_is_on_and_switch_reads_settings() -> None:
    from dramaclip.infra import config as config_mod

    assert config_mod.DEFAULTS["audio.voice_chain"] == "1"
    assert voice_chain.enabled({}) is True
    assert voice_chain.enabled({"audio.voice_chain": "0"}) is False


def test_describe_says_which_way_it_is() -> None:
    assert "开" in voice_chain.describe({})
    assert "关" in voice_chain.describe({"audio.voice_chain": "0"})


# ---------------------------------------------------------------------------
# 真机：链的听感效果（不是字符串自证）
# ---------------------------------------------------------------------------


def _write_tone(path: Path, *, freq: float, amp: int, seconds: float = 2.0) -> Path:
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


def _mean_db(path: Path, af: str) -> float:
    """ffmpeg 的 `volumedetect` 均值：`af` 决定量全段还是量某个频段。"""
    null_dev = "NUL" if sys.platform == "win32" else "/dev/null"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(  # noqa: S603
        [resolve_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
         "-af", f"{af},volumedetect", "-f", "null", null_dev],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, creationflags=flags, check=False,
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", result.stderr)
    assert match, result.stderr[-600:]
    return float(match.group(1))


def _band_mean_db(path: Path, *, freq: int, q: float = 1.0) -> float:
    """只量目标频段：整段电平会被压缩器搅浑，量不出 EQ 那 2 dB。"""
    return _mean_db(path, f"bandpass=f={freq}:width_type=q:w={q}")


def _render(src: Path, dst: Path, af: str) -> Path:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(  # noqa: S603
        [resolve_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-af", af, "-c:a", "pcm_s16le", str(dst)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, creationflags=flags, check=False,
    )
    assert result.returncode == 0, result.stderr[-800:]
    return dst


# 对照组必须是「同一串 aformat、只是不带链」：`aformat=...:channel_layouts=stereo` 把
# 单声道上混成双声道时每声道 −3 dB（真机实测 −23.8 → −26.8 dB），这是 0.2.7 就有的行为，
# 拿裸 wav 当基准会把这条老账记到链头上（第一版测试就是这么红掉的）。
def _ab(src: Path, tmp: Path, tag: str) -> tuple[Path, Path]:
    fmt = encoder._audio_format_filter()
    control = _render(src, tmp / f"{tag}_control.wav", fmt)
    chained = _render(src, tmp / f"{tag}_chained.wav", f"{fmt},{voice_chain.chain_filter()}")
    return control, chained


def test_chain_takes_about_two_db_out_of_the_mud_band(tmp_path: Path) -> None:
    """250 Hz 的等量单音：链后该频段相对对照组掉约 2 dB，高通在 250 Hz 上几乎不动它。"""
    src = _write_tone(tmp_path / "mud.wav", freq=250.0, amp=3000)
    control, chained = _ab(src, tmp_path, "mud")

    before = _band_mean_db(control, freq=250)
    after = _band_mean_db(chained, freq=250)
    assert after == pytest.approx(before - 2.0, abs=1.0), (
        f"250 Hz 频段应减约 2 dB（{before:.1f} → {after:.1f}）"
    )
    with wave.open(str(chained), "rb") as wf:
        assert wf.getnframes() == _RATE * 2, "链不该改时长"


def test_chain_tames_hot_narration(tmp_path: Path) -> None:
    """热旁白（约 -4 dBFS）：压缩器必须真的把整体电平压下来，而不是只挂个名字。"""
    src = _write_tone(tmp_path / "hot.wav", freq=250.0, amp=11000)
    control, chained = _ab(src, tmp_path, "hot")

    before, after = _mean_db(control, "anull"), _mean_db(chained, "anull")
    assert after < before - 3.0, f"热旁白应被压下 3 dB 以上（{before:.1f} → {after:.1f}）"
