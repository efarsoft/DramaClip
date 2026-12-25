"""export.x264_preset：映射表、默认不回归、段命令与段缓存签名的穿线。"""

from __future__ import annotations

import random

from dramaclip.engines.exporter import segment_cache
from dramaclip.engines.exporter.hw_encoders import _video_codec_params
from dramaclip.engines.exporter.segment_cache import BuildSegmentsInput
from dramaclip.engines.exporter.segment_command import cut_segment_args


def test_params_default_is_medium_crf20() -> None:
    """默认档逐字节等价升级前：存量命令快照与段缓存不许被这次改动翻动。"""
    assert _video_codec_params("libx264") == ["-preset", "medium", "-crf", "20"]
    assert _video_codec_params("libx264", "medium") == ["-preset", "medium", "-crf", "20"]
    assert _video_codec_params("libx264", "拼错") == ["-preset", "medium", "-crf", "20"]


def test_params_fast_and_veryfast_compensate_crf() -> None:
    assert _video_codec_params("libx264", "fast") == ["-preset", "fast", "-crf", "19"]
    assert _video_codec_params("libx264", "veryfast") == ["-preset", "veryfast", "-crf", "18"]
    # 硬编不吃该键：NVENC 参数与档位无关
    assert _video_codec_params("h264_nvenc", "veryfast")[0:2] == ["-preset", "p4"]


def _cut_args(**overrides: object) -> list[str]:
    kwargs: dict[str, object] = {
        "start": 0.0,
        "end": 1.0,
        "audio": "original",
        "tts_audio": None,
        "rng": random.Random(0),
    }
    kwargs.update(overrides)
    return cut_segment_args("src.mp4", "seg-000.mp4", **kwargs)  # type: ignore[arg-type]


def test_cut_segment_args_threads_preset() -> None:
    default = _cut_args()
    fast = _cut_args(x264_preset="fast")
    def_of = lambda args: args[args.index("-preset") + 1]  # noqa: E731
    assert def_of(default) == "medium"
    assert def_of(fast) == "fast"


def test_inputs_record_preset_only_when_non_default(tmp_path) -> None:
    """非默认档进段缓存签名（旧段必须重渲）；默认档不记——升级不清全库段缓存。"""
    from dramaclip.engines.narration.models import PlanData

    def _config(preset: str) -> BuildSegmentsInput:
        return BuildSegmentsInput(
            plan=PlanData(mode="raw_clip", timeline=[], narration_texts=[]),
            episode_paths={"e1": "src.mp4"},
            work_dir=tmp_path,
            out_size=(1080, 1920),
            output_fps=30.0,
            video_codec="libx264",
            jitter_enabled=False,
            tts_audio_by_segment=None,
            dialogue_zones=None,
            subtitle_burner=None,
            original_subtitle_provider=None,
            subtitle_bands=None,
            subtitle_erase_rects=None,
            subtitle_erase_windows=None,
            label_spec=None,
            drama_spec=None,
            x264_preset=preset,
        )

    from dramaclip.engines.narration.models import TimelineSegment

    segment = TimelineSegment(
        episode_id="e1", start=0.0, end=1.0, audio="original", transition="cut"
    )
    default_inputs = segment_cache._declared_inputs(
        _config("medium"), segment, "src.mp4", [], None, "burner",
        (None, None, None, None), None,
    )
    fast_inputs = segment_cache._declared_inputs(
        _config("fast"), segment, "src.mp4", [], None, "burner",
        (None, None, None, None), None,
    )
    assert "x264_preset" not in default_inputs
    assert fast_inputs["x264_preset"] == "fast"
