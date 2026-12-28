"""engines.analysis.pipeline：fake 引擎 + 真实音频提取的编排测试。"""

from __future__ import annotations

import logging
import os
import urllib.error
from pathlib import Path

import pytest

from dramaclip.engines.analysis import pipeline
from dramaclip.engines.analysis.asr import cloud_telemetry
from dramaclip.engines.analysis.models import AsrSegment, AudioFeatures, SceneInfo


class FakeTranscriber:
    name = "fake"

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        assert wav_path.is_file(), "管线应先完成真实音频提取"
        return [AsrSegment(start=0.5, end=2.0, text="你好世界")]


@pytest.fixture(autouse=True)
def _stub_heavy_engines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pipeline.scene_detector, "detect_scenes", lambda _video: [SceneInfo(start=0, end=3)]
    )
    monkeypatch.setattr(
        pipeline.audio_analyzer, "analyze_audio", lambda _wav: AudioFeatures(silence_ratio=0.4)
    )


def test_analyze_episode_reuses_cached_scenes_and_audio(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ASR 重跑可注入已落库的场景/音频特征，且不再触发对应检测阶段。"""
    calls = {"scenes": 0, "audio": 0}

    def detect(_video: Path):
        calls["scenes"] += 1
        return [SceneInfo(start=0, end=9)]

    def analyze(_wav: Path):
        calls["audio"] += 1
        return AudioFeatures(silence_ratio=0.9)

    monkeypatch.setattr(pipeline.scene_detector, "detect_scenes", detect)
    monkeypatch.setattr(pipeline.audio_analyzer, "analyze_audio", analyze)
    cached_scenes = [SceneInfo(start=1.0, end=2.0)]
    cached_audio = AudioFeatures(silence_ratio=0.12)
    stages: list[str] = []

    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "cached-work",
        transcriber=FakeTranscriber(),
        language="zh",
        cached_scenes=cached_scenes,
        cached_audio=cached_audio,
        stage_sink=lambda name, _seconds: stages.append(name),
    )

    assert calls == {"scenes": 0, "audio": 0}
    assert result.scenes == cached_scenes
    assert result.audio == cached_audio
    assert "场景检测" not in stages
    assert "音频特征" not in stages


def test_analyze_episode_runs_full_chain(sample_video: Path, tmp_path: Path) -> None:
    reports: list[tuple[float, str]] = []
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        report=lambda percent, message: reports.append((percent, message)),
    )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]
    assert [(s.start, s.end) for s in result.scenes] == [(0, 3)]
    assert result.audio.silence_ratio == 0.4
    percents = [percent for percent, _ in reports]
    assert percents == sorted(percents), "进度应单调递增"
    assert percents[-1] == 1.0


class _ComputeReportStub:
    def __init__(self, component: str) -> None:
        self.component = component


class _MeteredTranscriber(FakeTranscriber):
    def __init__(self, component: str = "asr.cloud") -> None:
        self._component = component

    def compute(self):
        return _ComputeReportStub(self._component)


class _BrokenComputeTranscriber(FakeTranscriber):
    def compute(self):
        raise RuntimeError("compute unavailable")


def test_asr_stats_sink_reports_timing_and_scale(
    sample_video: Path, tmp_path: Path
) -> None:
    stats: list[dict] = []
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_MeteredTranscriber(),
        language="zh",
        stats_sink=stats.append,
    )
    assert len(stats) == 1
    event = stats[0]
    assert event["component"] == "asr.cloud"
    assert event["segments"] == 1
    assert event["chars"] == len("你好世界")
    assert event["vocals_separated"] is False
    assert event["vocals_requested"] is False
    assert event["vocals_outcome"] == "disabled"
    assert event["vocals_wall_s"] == 0.0
    assert event["vocals_error"] == ""
    assert event["audio_s"] >= 0.0
    assert event["wall_s"] >= 0.0
    assert not any(key.startswith("cloud_") for key in event), (
        "本地引擎不应产生 cloud_* 字段"
    )


def test_asr_stats_component_unknown_without_compute(
    sample_video: Path, tmp_path: Path
) -> None:
    stats: list[dict] = []
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        stats_sink=stats.append,
    )
    assert stats[0]["component"] == "unknown"


def test_asr_stats_compute_failure_does_not_break_analysis(
    sample_video: Path, tmp_path: Path
) -> None:
    stats: list[dict] = []
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_BrokenComputeTranscriber(),
        language="zh",
        stats_sink=stats.append,
    )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]
    assert stats[0]["component"] == "unknown"


class _CloudChunkTranscriber(_MeteredTranscriber):
    """模拟云端引擎在转写过程中向当前批次作用域上报切片计数。"""

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        cloud_telemetry.record_chunk(wall_s=0.12, empty=False)
        cloud_telemetry.record_chunk(wall_s=0.34, empty=True)
        cloud_telemetry.record_net_retry()
        return super().transcribe(wav_path, language, hotwords=hotwords)


def test_asr_stats_merges_cloud_call_counters(
    sample_video: Path, tmp_path: Path
) -> None:
    stats: list[dict] = []
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_CloudChunkTranscriber(),
        language="zh",
        stats_sink=stats.append,
    )
    event = stats[0]
    assert event["component"] == "asr.cloud"
    assert event["cloud_chunks"] == 2
    assert event["cloud_empty_chunks"] == 1
    assert event["cloud_net_retries"] == 1
    assert event["cloud_chunk_wall_s"] == pytest.approx(0.46, abs=1e-3)
    assert event["cloud_chunk_max_s"] == pytest.approx(0.34, abs=1e-3)


class _RateLimitedTranscriber(_MeteredTranscriber):
    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        http_err = urllib.error.HTTPError(
            "https://example.invalid/asr", 429, "Too Many Requests", {}, None
        )
        raise RuntimeError("云端转写失败（qwen）") from http_err


def test_asr_failure_sink_classifies_and_reraises(
    sample_video: Path, tmp_path: Path
) -> None:
    stats: list[dict] = []
    failures: list[dict] = []
    with pytest.raises(RuntimeError, match="云端转写失败"):
        pipeline.analyze_episode(
            video_path=sample_video,
            work_dir=tmp_path / "work",
            transcriber=_RateLimitedTranscriber(),
            language="zh",
            stats_sink=stats.append,
            failure_sink=failures.append,
        )

    assert stats == [], "失败时不应发成功批次事件"
    assert len(failures) == 1
    event = failures[0]
    assert event["component"] == "asr.cloud"
    assert event["error_kind"] == "rate_limited"
    assert event["http_status"] == 429
    assert event["wall_s"] >= 0.0


class _CancelledTranscriber(FakeTranscriber):
    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        raise pipeline.runner.FfmpegError("已取消", cancelled=True)


def test_asr_failure_sink_skips_cancellation(
    sample_video: Path, tmp_path: Path
) -> None:
    failures: list[dict] = []
    with pytest.raises(pipeline.runner.FfmpegError):
        pipeline.analyze_episode(
            video_path=sample_video,
            work_dir=tmp_path / "work",
            transcriber=_CancelledTranscriber(),
            language="zh",
            failure_sink=failures.append,
        )
    assert failures == [], "用户取消不是云端失败，不应落失败指标"


def _fake_cleaned(wav: Path, *, reused: bool = False) -> pipeline.sep.SepResult:
    cleaned = wav.with_name(wav.stem + ".cleaned.wav")
    cleaned.write_bytes(wav.read_bytes())
    return pipeline.sep.SepResult(path=cleaned, reused=reused)


@pytest.mark.parametrize(
    ("reused", "outcome"),
    [(False, "separated"), (True, "reused")],
)
def test_asr_stats_records_successful_separation(
    sample_video: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reused: bool,
    outcome: str,
) -> None:
    stats: list[dict] = []
    monkeypatch.setattr(
        pipeline.sep,
        "asr_input",
        lambda wav, **_kwargs: _fake_cleaned(wav, reused=reused),
    )
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        separate_vocals=True,
        stats_sink=stats.append,
    )
    event = stats[0]
    assert event["vocals_requested"] is True
    assert event["vocals_outcome"] == outcome
    assert event["vocals_separated"] is True
    assert event["vocals_wall_s"] >= 0.0
    assert event["vocals_error"] == ""


def test_asr_stats_records_separation_error_kind(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stats: list[dict] = []
    monkeypatch.setattr(
        pipeline.sep,
        "asr_input",
        lambda wav, **_kwargs: pipeline.sep.SepResult(
            path=wav, note="RuntimeError: 分离模型缺失", error_kind="RuntimeError"
        ),
    )
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        separate_vocals=True,
        stats_sink=stats.append,
    )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]
    event = stats[0]
    assert event["vocals_outcome"] == "error"
    assert event["vocals_error"] == "RuntimeError"
    assert event["vocals_separated"] is False


def test_asr_stats_records_shift_rejected_separation(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stats: list[dict] = []
    monkeypatch.setattr(
        pipeline.sep,
        "asr_input",
        lambda wav, **_kwargs: _fake_cleaned(wav),
    )
    # 干声时长对不上：分离本身成功，但为保时间轴弃用，回退原音轨送 ASR。
    monkeypatch.setattr(pipeline, "_duration_shift_ok", lambda _a, _b: False)
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        separate_vocals=True,
        stats_sink=stats.append,
    )
    event = stats[0]
    assert event["vocals_outcome"] == "shift_rejected"
    assert event["vocals_separated"] is False
    assert event["vocals_error"] == ""


def test_stage_sink_reports_media_substages(
    sample_video: Path, tmp_path: Path
) -> None:
    stages: dict[str, float] = {}

    def _record(name: str, seconds: float) -> None:
        stages[name] = seconds

    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        stage_sink=_record,
    )
    assert set(stages) == {
        "抽音频",
        "人声分离",
        "ASR转写",
        "场景检测",
        "音频特征",
    }
    assert all(seconds >= 0.0 for seconds in stages.values())
    # 分离默认关闭：不跑模型，但仍报 0，保证阶段键跨配置稳定可聚合。
    assert stages["人声分离"] == 0.0


def test_stage_sink_failure_does_not_break_analysis(
    sample_video: Path, tmp_path: Path
) -> None:
    def _boom(_name: str, _seconds: float) -> None:
        raise RuntimeError("记账失败")

    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        stage_sink=_boom,
    )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]


class _PickyTranscriber(FakeTranscriber):
    """记下管线实际传下来的热词的桩引擎（默认声明吃不下热词，同 SenseVoice）。"""

    supports_hotwords = False
    received = ""

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        _PickyTranscriber.received = hotwords
        return super().transcribe(wav_path, language)


def test_hotwords_are_withheld_from_an_engine_that_cannot_take_them(
    sample_video: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """SenseVoice 收到热词是明确拒绝：管线不传，热词才不会让每一集都倒下。"""
    with caplog.at_level(logging.WARNING, logger=pipeline.__name__):
        result = pipeline.analyze_episode(
            video_path=sample_video,
            work_dir=tmp_path / "work",
            transcriber=_PickyTranscriber(),
            language="zh",
            hotwords="骆养性 崇祯",
        )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]
    assert _PickyTranscriber.received == ""
    assert "不支持热词" in caplog.text, "不传要留痕，不能悄悄丢"


def test_hotwords_still_reach_an_engine_that_supports_them(
    sample_video: Path, tmp_path: Path
) -> None:
    class _Taker(_PickyTranscriber):
        supports_hotwords = True

    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_Taker(),
        language="zh",
        hotwords="骆养性 崇祯",
    )
    assert _PickyTranscriber.received == "骆养性 崇祯"


def test_source_signature_stable_and_sensitive(tmp_path: Path) -> None:
    """签名纯函数：同输入同输出；size/mtime/path 任一变化必变；缺文件返回 None。"""
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x" * 100)
    os.utime(video, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    base = pipeline.source_signature(video)
    assert base is not None
    assert pipeline.source_signature(video) == base, "同输入必须同输出"

    os.utime(video, ns=(1_700_000_001_000_000_000, 1_700_000_001_000_000_000))
    assert pipeline.source_signature(video) != base, "mtime 变必须换签名"

    video.write_bytes(b"x" * 101)
    os.utime(video, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    assert pipeline.source_signature(video) != base, "size 变必须换签名（mtime 已复原）"

    twin = tmp_path / "b.mp4"
    twin.write_bytes(b"x" * 100)
    os.utime(twin, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    assert pipeline.source_signature(twin) != base, "路径参与签名"

    assert pipeline.source_signature(tmp_path / "missing.mp4") is None
    assert pipeline.source_signature(video) != pipeline.source_signature(
        video, ocr_channel=False
    ), "OCR 通道可用性参与签名：降级产物在依赖就绪后强制重算"


def test_separated_vocals_feed_asr_but_not_scene_or_features(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开关打开且分离成功：ASR 吃干声，场景/特征仍吃原音轨。"""
    seen: dict[str, Path] = {}

    def _fake_asr_input(wav: Path, **_kwargs: object) -> object:
        cleaned = wav.with_name(wav.stem + ".cleaned.wav")
        cleaned.write_bytes(wav.read_bytes())
        return pipeline.sep.SepResult(path=cleaned)

    class _Recorder(FakeTranscriber):
        def transcribe(
            self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
        ) -> list[AsrSegment]:
            seen["asr"] = wav_path
            return super().transcribe(wav_path, language, hotwords=hotwords)

    monkeypatch.setattr(pipeline.sep, "asr_input", _fake_asr_input)
    monkeypatch.setattr(
        pipeline.audio_analyzer,
        "analyze_audio",
        lambda wav: (seen.__setitem__("audio", wav), AudioFeatures(silence_ratio=0.4))[1],
    )
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_Recorder(),
        language="zh",
        separate_vocals=True,
    )
    assert seen["asr"].name.endswith(".cleaned.wav")
    assert seen["audio"].name.endswith(".wav") and not seen["audio"].name.endswith(
        ".cleaned.wav"
    ), "音频特征要的是整条声轨，不是干声"
    assert result.warnings == [], "成功路径不该留回退痕"
    assert not seen["asr"].exists(), "干声用完即删"


def test_separation_fallback_is_reported_not_raised(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分离失败：照常转写原音轨，但 warnings 里必须能看见原因。"""
    monkeypatch.setattr(
        pipeline.sep,
        "asr_input",
        lambda wav, **_kwargs: pipeline.sep.SepResult(path=wav, note="tts-venv 未安装"),
    )
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
        separate_vocals=True,
    )
    assert [seg.text for seg in result.asr_segments] == ["你好世界"]
    assert any("人声分离已回退" in w and "tts-venv" in w for w in result.warnings)


def test_switched_off_by_default_does_not_touch_separation(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_a: object, **_k: object) -> object:
        raise AssertionError("默认关着，不该碰分离")

    monkeypatch.setattr(pipeline.sep, "asr_input", _boom)
    pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=FakeTranscriber(),
        language="zh",
    )


def test_extract_audio_wav_is_16k_mono(sample_video: Path, tmp_path: Path) -> None:
    import wave

    wav = tmp_path / "audio.wav"
    pipeline.extract_audio(sample_video, wav)
    with wave.open(str(wav), "rb") as handle:
        assert handle.getframerate() == 16000
        assert handle.getnchannels() == 1


def test_collapse_warning_flags_squeezed_timeline() -> None:
    """46 段挤 0–11.58s（《颠勺》EP1 实锤形态）→ 坍缩警告；分布正常/段数不足不报。"""
    squeezed = [
        AsrSegment(start=k * 0.25, end=k * 0.25 + 0.2, text="词") for k in range(46)
    ]
    warning = pipeline.collapse_warning(squeezed, 2700.0)
    assert warning is not None
    assert "坍缩" in warning and "46" in warning and "2700" in warning
    spread = [
        AsrSegment(start=float(k) * 55.0, end=float(k) * 55.0 + 3.0, text="台词")
        for k in range(46)
    ]
    assert pipeline.collapse_warning(spread, 2700.0) is None, "全片铺开的段不是坍缩"
    assert pipeline.collapse_warning(squeezed[:10], 2700.0) is None, (
        "少量段挤在窄窗是台词稀疏集的正常场景"
    )
    assert pipeline.collapse_warning(squeezed, 0.0) is not None, (
        "时长拿不到时按跨度本身判（15s 窗）"
    )


class _CollapsingTranscriber:
    """返回坍缩形态转写（46 段挤窄窗、全带 speaker 标签）的桩引擎。

    段跨度必须低于 min(15s, 全片×10%)：3 秒测试视频的判定窗只有 0.3s，
    46 段挤 0.275s 即复现「全部挤进首个转写单元」的坍缩特征。
    """

    name = "fake-collapse"

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        assert wav_path.is_file(), "管线应先完成真实音频提取"
        return [
            AsrSegment(
                start=k * 0.006,
                end=k * 0.006 + 0.005,
                text="词",
                speaker=f"角色{chr(ord('A') + k % 3)}",
            )
            for k in range(46)
        ]


def test_analyze_episode_strips_speakers_on_collapse(
    sample_video: Path, tmp_path: Path
) -> None:
    """塌缩命中 → speaker 全剥（时间轴不可信则时间重叠归属全错）：错误标签不进文案链。"""
    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_CollapsingTranscriber(),
        language="zh",
    )
    assert all(seg.speaker is None for seg in result.asr_segments), (
        "塌缩轴上的说话人归属是假信息，必须剥干净回退纯文本"
    )
    assert any("坍缩" in w and "标签已一并丢弃" in w for w in result.warnings), (
        "警告要如实说明标签被丢弃，不然界面无标签显得像没跑分离"
    )


def test_analyze_episode_keeps_speakers_when_timeline_healthy(
    sample_video: Path, tmp_path: Path
) -> None:
    """时间轴健康的转写不剥标签：塌缩降级只服务坍缩场景，正常归属原样保留。"""
    spread = [
        AsrSegment(start=float(k) * 55.0, end=float(k) * 55.0 + 3.0, text="台词", speaker="角色A")
        for k in range(46)
    ]

    class _SpreadTranscriber:
        name = "fake-spread"

        def transcribe(
            self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
        ) -> list[AsrSegment]:
            return spread

    result = pipeline.analyze_episode(
        video_path=sample_video,
        work_dir=tmp_path / "work",
        transcriber=_SpreadTranscriber(),
        language="zh",
    )
    assert all(seg.speaker == "角色A" for seg in result.asr_segments)
    assert result.warnings == []
