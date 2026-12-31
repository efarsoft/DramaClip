"""avsync 互相关自检（T1 质批）：采样点选择、相关偏移恢复、阈值判定。"""

from pathlib import Path

import numpy as np
import pytest

from dramaclip.engines.exporter import avsync as avsync_module
from dramaclip.engines.exporter import selfcheck
from dramaclip.engines.exporter.avsync import (
    _AVSYNC_FILM_WIN_S,
    _AVSYNC_SOURCE_WIN_S,
    _AVSYNC_SAMPLE_RATE as _avsync_sample_rate,
)
from dramaclip.engines.exporter.avsync import (
    _correlation_lag_s,
    avsync_sample_points,
    measure_narration_offsets,
    narration_sample_points,
)
from dramaclip.engines.exporter.selfcheck import check_avsync


class _Seg:
    """最小时间轴段形状（避免拉全量模型）。"""

    def __init__(self, episode_id: str, start: float, end: float, audio: str) -> None:
        self.episode_id = episode_id
        self.start = start
        self.end = end
        self.audio = audio


def test_sample_points_pick_original_segments_only() -> None:
    timeline = [
        _Seg("ep1", 30.0, 40.0, "original"),
        _Seg("ep1", 40.0, 48.0, "narration"),  # TTS 段：不可采样
        _Seg("ep2", 10.0, 30.0, "original"),
    ]
    points = avsync_sample_points(timeline, (0.15, 0.5, 0.85))
    # 全轴 68s：0.15→10.2s（原声段）、0.5→34s（落在旁白段→跳过）、0.85→57.8s（ep2）
    assert all(p[1] in {"ep1", "ep2"} for p in points)
    assert not any(40.0 <= p[0] <= 48.0 for p in points), "旁白段不得采样"


def test_measured_spans_use_actual_cut_points_not_declared() -> None:
    """实测刻度（批5）：film_start/source 锚都来自渲染层记录，不读声明窗口。

    声明窗口不含 jitter/保护区/atempo——多段累积漂移会吃掉互相关搜索窗，
    这是 avsync 影子检查系统性失真的根。旁白段照旧跳过。
    """
    timeline = [_Seg("ep1", 30.0, 40.0, "original")]  # 声明窗口只作回退，不参与
    measured = [
        # 两段实测：0-9.6s 原声（实际切点 30.4s，比声明晚 0.4s）；
        # 9.6-20s 旁白（跳过）
        {"seq": 0, "film_start": 0.0, "episode_id": "ep1", "audio": "original",
         "source_start": 30.4, "source_end": 40.0},
        {"seq": 1, "film_start": 9.6, "episode_id": "ep1", "audio": "narration",
         "source_start": 40.0, "source_end": 48.0},
    ]
    points = avsync_sample_points(
        timeline, (0.3, 0.6), measured_spans=measured, film_duration_s=20.0
    )
    # 0.3→6.0s 落原声段：source = 30.4 + (6.0-0.0) = 36.4（不是声明的 30+6=36）
    assert points == [(6.0, "ep1", 36.4)]
    # 0.6→12.0s 落旁白段：不采样


def test_measured_spans_absent_falls_back_to_declared() -> None:
    """旧片重测（无对照边车）：回退声明窗口映射＝历史行为。"""
    timeline = [
        _Seg("ep1", 30.0, 40.0, "original"),
    ]
    fallback = avsync_sample_points(timeline, (0.5,))
    assert fallback == [(5.0, "ep1", 35.0)]


def test_narration_sample_points_target_tts_files_in_narration_segments() -> None:
    """旁白段也能采：参照是 TTS 文件本身，TTS 内时刻从段头起算。"""
    timeline = [
        _Seg("ep1", 0.0, 10.0, "original"),
        _Seg("ep1", 10.0, 20.0, "narration"),
        _Seg("ep1", 20.0, 30.0, "ducked"),
    ]
    audio = {1: "tts1.wav", 2: "tts2.wav"}
    points = narration_sample_points(timeline, (0.25, 0.5, 0.75), narration_audio=audio)
    # 总长 30：7.5s 在原声段→跳过；15s 在段 1（起 10s）→ tts1 内 5s；
    # 22.5s 在段 2（起 20s）→ tts2 内 2.5s
    assert points == [(15.0, "tts1.wav", 5.0), (22.5, "tts2.wav", 2.5)]
    measured = [
        {"seq": 0, "film_start": 0.0, "audio": "original"},
        {"seq": 1, "film_start": 10.5, "audio": "narration"},
        {"seq": 2, "film_start": 20.0, "audio": "ducked"},
    ]
    by_span = narration_sample_points(
        timeline,
        (0.5,),
        measured_spans=measured,
        film_duration_s=30.0,
        narration_audio=audio,
    )
    assert by_span == [(15.0, "tts1.wav", 4.5)]
    assert narration_sample_points(timeline, (0.5,), narration_audio=None) == []


def test_correlation_lag_recovers_known_shift() -> None:
    rng = np.random.default_rng(7)
    source = rng.standard_normal(_avsync_sample_rate * 3) * 1000
    true_lag_s = 1.55  # film 窗对应源 1.55s 起的内容（源抽取起点 0 + 窗半 1.5 + 偏移 0.05）
    start = int(_avsync_sample_rate * true_lag_s)
    length = int(_avsync_sample_rate * 2.0)
    film = source[start : start + length]
    lag = _correlation_lag_s(film, source)
    assert lag is not None and abs(lag - true_lag_s) < 0.005


def test_check_avsync_thresholds() -> None:
    assert check_avsync([10.0, 12.0, 14.0])["pass"] is True
    check = check_avsync([10.0, 90.0])  # 离散度 80ms 超阈
    assert check["pass"] is False
    assert check_avsync([5.0])["pass"] is None  # 单点归灰
    assert check_avsync(None)["pass"] is None


def test_check_avsync_fits_constant_delay_and_drift_separately() -> None:
    """线性拟合把「整片统一晚 30ms」和「每分钟漂 4ms」分开：中位数判不过也照样报两项。"""
    times = [10.0, 30.0, 60.0, 90.0, 110.0]  # 秒
    offsets = [30.0 + 4.0 * (t / 60.0) for t in times]
    result = check_avsync(offsets, times)
    assert result["intercept_ms"] == pytest.approx(30.0, abs=0.05)
    assert result["slope_ms_per_min"] == pytest.approx(4.0, abs=0.01)
    constant = check_avsync([25.0, 25.0, 25.0], [10.0, 40.0, 70.0])
    assert constant["intercept_ms"] == pytest.approx(25.0)
    assert constant["slope_ms_per_min"] == pytest.approx(0.0, abs=1e-6)
    assert "intercept_ms" not in check_avsync([10.0, 12.0]), "没给采样时刻不拟合"
    assert "intercept_ms" not in check_avsync([10.0, 12.0], [0.0, 0.0]), "时刻无方差时拟合不出"


@pytest.fixture
def centered_pcm_windows():
    """同一信号的 3s 参照窗与居中截取的 2s 成片窗；真实同步时原始 lag=0.5s。"""
    rng = np.random.default_rng(11)
    source = rng.standard_normal(_avsync_sample_rate * 3) * 1000
    lead = int((_AVSYNC_SOURCE_WIN_S - _AVSYNC_FILM_WIN_S) / 2 * _avsync_sample_rate)
    film_len = int(_AVSYNC_FILM_WIN_S * _avsync_sample_rate)
    film = source[lead : lead + film_len]

    def extract(_path: Path, _start_s: float, duration_s: float):
        if abs(duration_s - _AVSYNC_SOURCE_WIN_S) < 1e-6:
            return source
        if abs(duration_s - _AVSYNC_FILM_WIN_S) < 1e-6:
            return film
        return None

    return extract


def test_narration_offsets_compensate_search_window_center(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    centered_pcm_windows,
) -> None:
    tts = tmp_path / "narration.mp3"
    tts.write_bytes(b"stub")
    monkeypatch.setattr(avsync_module, "_extract_pcm_window", centered_pcm_windows)

    offsets = measure_narration_offsets(
        Path("film.mp4"),
        [(1.0, str(tts), 1.0), (2.0, str(tts), 2.0)],
    )

    assert offsets is not None
    assert [offset_ms for _t, offset_ms in offsets] == pytest.approx([0.0, 0.0], abs=5.0)


def test_original_offsets_compensate_search_window_center(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    centered_pcm_windows,
) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"stub")
    monkeypatch.setattr(selfcheck, "_extract_pcm_window", centered_pcm_windows)

    offsets = selfcheck.measure_avsync_offsets(
        Path("film.mp4"),
        [(1.0, "ep1", 10.0), (2.0, "ep1", 11.0)],
        {"ep1": str(source)},
    )

    assert offsets is not None
    assert [offset_ms for _t, offset_ms in offsets] == pytest.approx([0.0, 0.0], abs=5.0)


def test_avsync_red_is_advisory_and_does_not_block_overall_state() -> None:
    """画外音形态的 avsync 假红未校准前只展示，不进自动交付/重规划失败标签。"""
    checks = {
        name: {"pass": True}
        for name in ("duration", "narration", "silence", "freeze")
    }
    checks["avsync"] = {
        "pass": False,
        "median_ms": 24.0,
        "dispersion_ms": 88.0,
        "advisory": True,
        "blocking": False,
    }

    assert selfcheck.overall_state(checks) == "passed"
    assert "音画不同步" not in selfcheck.failed_labels(checks)


def test_narration_measured_spans_do_not_cross_original_cutaways() -> None:
    """实测边车里的原声切镜是旁白窗边界；不能把下一条 TTS 起点当成当前段终点。"""
    measured = [
        {"seq": 0, "film_start": 0.0, "audio": "narration"},
        {"seq": 1, "film_start": 10.0, "audio": "original"},
        {"seq": 2, "film_start": 15.0, "audio": "ducked"},
    ]

    points = narration_sample_points(
        [],
        (0.4, 0.8),
        measured_spans=measured,
        film_duration_s=30.0,
        narration_audio={0: "first.mp3", 2: "second.mp3"},
    )

    assert points == [(24.0, "second.mp3", 9.0)]
