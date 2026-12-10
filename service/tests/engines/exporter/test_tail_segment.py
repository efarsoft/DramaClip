"""S5 跨集尾接：一段画面来自两个源，声音只一条。

真机证据（`scratch/_tail_render_probe.py`，2026-12-09）：红源 10s + 蓝源 10s，
窗 8.0→12.0（本集只够 8→10，尾集取 0→2），两条音频分支都渲出 4.02s，
1.0s 处像素 (252,0,0)、3.0s 处 (0,0,253)——集界处画面确实换了源，时长没丢。
"""

from __future__ import annotations

import random

import pytest

from dramaclip.engines.exporter import encoder
from dramaclip.engines.narration.models import TimelineSegment


def _args(**kwargs: object) -> list[str]:
    kwargs.setdefault("tts_audio", None)
    return encoder.cut_segment_args(
        "ep1.mp4",
        "out.mp4",
        start=8.0,
        end=12.0,
        rng=random.Random(0),
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("audio", ["original", "narration", "ducked"])
def test_tail_splits_the_window_across_two_sources(audio: str) -> None:
    """本集取到 end - 尾窗长度为止，尾集从 tail_start 取到 tail_end。"""
    tts = "tts.mp3" if audio != "original" else None
    args = _args(audio=audio, tts_audio=tts, tail=("ep2.mp4", 0.0, 2.0))

    assert args.count("-i") == (2 if tts is None else 3)
    joined = " ".join(args)
    assert "-ss 8.000 -to 10.000 -i ep1.mp4" in joined, "本集这段只取 8→10"
    assert "-ss 0.000 -to 2.000 -i ep2.mp4" in joined, "尾集这段取 0→2"
    assert "concat=n=2:v=1:a=0[v]" in joined, "两段画面拼成一条"
    assert "concat=n=2:v=0:a=1" in joined, "两段原声也拼成一条，不在接缝断"


def test_tail_narration_keeps_tts_as_the_third_input() -> None:
    """有尾接时 TTS 是第 3 个输入：索引写错会把原声当旁白混进去。"""
    args = _args(audio="narration", tts_audio="tts.mp3", tail=("ep2.mp4", 0.0, 2.0))
    graph = args[args.index("-filter_complex") + 1]
    assert "[2:a]" in graph, "TTS 必须按第 3 输入取"
    assert "[1:a]" in graph, "第 2 输入是尾集原声（压底床的一半）"
    assert "[0:a]" in graph


def test_tail_uses_the_tail_episodes_own_erase_windows() -> None:
    """擦字幕按各自集的时间窗开合：尾段的窗从尾起点折，不借本集的窗。"""
    args = _args(
        audio="original",
        tail=("ep2.mp4", 0.0, 2.0),
        erase_rects=[(0.8, 0.9)],
        erase_windows=[(9.0, 9.5)],
        tail_erase_windows=[(0.5, 1.5)],
    )
    graph = args[args.index("-filter_complex") + 1]
    assert "between(t,0.500,1.500)" in graph, "尾段窗按尾集自己的驻留窗折"
    assert graph.count("delogo") == 2, "两段各自擦，不能只擦前一半"


def test_without_tail_the_command_stays_single_source() -> None:
    args = _args(audio="narration", tts_audio="tts.mp3")
    assert args.count("-i") == 2
    assert "-to 12.000 -i ep1.mp4" in " ".join(args)
    assert "concat=" not in " ".join(args)


def test_tail_window_needs_a_known_episode_duration() -> None:
    segment = TimelineSegment(
        episode_id="ep1",
        start=8.0,
        end=12.0,
        tail_episode_id="ep2",
        tail_start=0.0,
    )
    assert segment.tail_window(20.0) is None, "本集够长就不接尾"
    assert segment.tail_window(10.0) == ("ep2", 0.0, 2.0), "超出的 2s 从尾集取"
    assert segment.tail_window(0.0) is None, "集长未知不动手"


def test_tail_window_clamps_to_an_explicit_value() -> None:
    segment = TimelineSegment(
        episode_id="ep1",
        start=8.0,
        end=12.5,
        tail_episode_id="ep2",
        tail_start=0.5,
        tail_end=1.5,
    )
    assert segment.tail_window(10.0) == ("ep2", 0.5, 1.5)
    assert segment.tail_window(12.6) is None, "end 没越过集尾就不算尾接"
