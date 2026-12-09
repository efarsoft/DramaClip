"""infra.ffmpeg.probe：真实 ffprobe 探测。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.infra.ffmpeg import probe


def test_probe_returns_media_info(sample_video: Path) -> None:
    media = probe.probe(sample_video)
    assert 2.5 < media.duration_s <= 3.5
    assert media.width == 320 and media.height == 240
    assert media.fps == pytest.approx(10.0, abs=0.5)
    assert media.has_audio


def test_probe_rejects_non_media(tmp_path: Path) -> None:
    bogus = tmp_path / "not-a-video.mp4"
    bogus.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        probe.probe(bogus)


def test_probe_reports_per_stream_durations(sample_video: Path) -> None:
    """分轨时长要落出来：音轨比画面短就是「尾巴没声音」，只有两轨各量一次才看得见。"""
    media = probe.probe(sample_video)
    assert media.video_duration_s is not None
    assert media.audio_duration_s is not None
    assert media.audio_vs_video_s is not None
    assert abs(media.audio_vs_video_s) <= 0.2, "样板两轨等长"


def test_stream_duration_falls_back_to_format_duration() -> None:
    """MKV 一类容器只写 format 级时长：流上没 duration 时按容器时长算，不记缺测。"""
    payload = {
        "format": {"duration": "12.5"},
        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
    }
    video = payload["streams"][0]
    audio = payload["streams"][1]
    assert probe._stream_duration(payload, video) == pytest.approx(12.5)
    assert probe._stream_duration(payload, audio) == pytest.approx(12.5)
    assert probe._stream_duration(payload, None) is None


def test_audio_vs_video_is_video_minus_audio() -> None:
    """正值 = 音轨比画面短（片尾没声音）；缺任一轨时长归 None，不猜。"""
    short_audio = probe.MediaInfo(
        duration_s=24.1, width=1080, height=1920, fps=30.0, has_audio=True,
        audio_duration_s=23.362, video_duration_s=24.1,
    )
    assert short_audio.audio_vs_video_s == pytest.approx(0.738)
    unknown = probe.MediaInfo(
        duration_s=24.1, width=1080, height=1920, fps=30.0, has_audio=True
    )
    assert unknown.audio_vs_video_s is None
