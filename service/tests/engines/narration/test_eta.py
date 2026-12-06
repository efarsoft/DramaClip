"""配音 ETA 估算：首段冷启与缓存命中的瞬时返回都不许进样本窗。

口径来自 2026-12-06 的裁决——ETA 只用本作业实测，不查机型表；所以这里既守
「算得对」，也守「对样本说不」：首段含模型加载（实测 34 s vs 纯推理 12–15 s）、
缓存命中只有几十毫秒，两类样本都会把 ETA 推成离谱值。
"""

from __future__ import annotations

import pytest

from dramaclip.engines.narration.eta import EtaTracker, format_eta


def _tracker(total_chars: int, *, window: int = 5) -> EtaTracker:
    tracker = EtaTracker(window=window)
    tracker.start(total_chars)
    return tracker


def test_first_sample_is_discarded_as_cold_start() -> None:
    tracker = _tracker(400)
    tracker.record(chars=100, wall_s=34.0)  # 首段：模型加载占大头
    assert tracker.eta_s() is None, "首段含冷启，拿它出 ETA 会把剩余时长吹大一倍"
    tracker.record(chars=100, wall_s=4.0)
    assert tracker.eta_s() == pytest.approx(200 * 0.04)


def test_cache_hit_never_enters_window() -> None:
    tracker = _tracker(500)
    tracker.record(chars=100, wall_s=4.0)  # 冷启样本：丢
    tracker.record(chars=100, wall_s=0.02)  # 缓存命中：读盘时间
    assert tracker.eta_s() is None, "瞬时返回会把 ETA 压成「马上好」"
    tracker.record(chars=100, wall_s=6.0)
    assert tracker.eta_s() == pytest.approx(200 * 0.06)


def test_median_resists_one_outlier_segment() -> None:
    tracker = _tracker(600)
    tracker.record(chars=100, wall_s=1.0)  # 冷启：丢
    tracker.record(chars=100, wall_s=2.0)
    tracker.record(chars=100, wall_s=30.0)  # 卡顿长尾
    tracker.record(chars=100, wall_s=2.0)
    assert tracker.eta_s() == pytest.approx(200 * 0.02)


def test_window_keeps_only_recent_samples() -> None:
    tracker = _tracker(500, window=2)
    tracker.record(chars=100, wall_s=9.0)  # 冷启：丢
    tracker.record(chars=100, wall_s=1.0)  # 0.01 s/字
    tracker.record(chars=100, wall_s=1.0)  # 0.01 s/字
    tracker.record(chars=100, wall_s=5.0)  # 0.05 s/字，把旧样本挤出窗
    assert tracker.eta_s() == pytest.approx(100 * 0.03)


def test_absurd_estimation_is_withheld() -> None:
    tracker = _tracker(10_000_000)
    tracker.record(chars=100, wall_s=1.0)  # 冷启：丢
    tracker.record(chars=100, wall_s=100.0)  # 1 s/字
    assert tracker.eta_s() is None, "超过 4 小时的估算宁可不说"


def test_no_sample_yields_none_and_zero_remaining_yields_zero() -> None:
    assert _tracker(100).eta_s() is None
    tracker = _tracker(200)
    tracker.record(chars=100, wall_s=3.0)  # 冷启：丢
    tracker.record(chars=100, wall_s=3.0)
    assert tracker.eta_s() == pytest.approx(0.0), "最后一段完成后剩余就是 0"


def test_format_eta_rounds_honestly() -> None:
    assert format_eta(None) == ""
    assert format_eta(0.0) == ""
    assert format_eta(-5.0) == ""
    assert format_eta(43.0) == "约剩 40 秒"
    assert format_eta(46.0) == "约剩 50 秒"
    assert format_eta(89.0) == "约剩 90 秒"
    assert format_eta(600.0) == "约剩 10 分钟"
    assert format_eta(3600.0) == "约剩 1.0 小时"
