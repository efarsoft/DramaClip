"""render_encode 统计：段缓存复用、段级软编回退、整片统一重跑聚合成一条。

只验证观测数据的采集与口径，不触碰任何 ffmpeg 编码/回退决策（_export_plan_once
被替身替换；计数写入用 build/execute 替身验证）。
"""

from __future__ import annotations

import pytest

from dramaclip.engines.exporter import encoder


def _plan():
    return type("Plan", (), {"timeline": [object()], "mode": "intro"})()


def test_single_pass_reports_segment_counts(monkeypatch, tmp_path) -> None:
    stats: list[dict] = []

    def fake_once(_plan, _paths, out, _work, *, _report_state=None, **_kw):
        if _report_state is not None:
            _report_state["last_segments"] = 4
            _report_state["last_reused"] = 3
        out.write_bytes(b"film")
        return out

    monkeypatch.setattr(encoder, "_export_plan_once", fake_once)
    encoder.export_plan(
        _plan(),
        {},
        tmp_path / "out.mp4",
        tmp_path,
        video_codec="h264_nvenc",
        encoder_requested="auto",
        stats_sink=stats.append,
    )

    assert stats == [
        {
            "passes": 1,
            "segments": 4,
            "reused": 3,
            "segment_fallback": 0,
            "uniform_retry": False,
            "codec": "h264_nvenc",
            "requested": "auto",
        }
    ]


def test_uniform_retry_reports_two_passes_and_cumulative_fallback(
    monkeypatch, tmp_path
) -> None:
    stats: list[dict] = []

    def fake_once(
        _plan,
        _paths,
        out,
        _work,
        *,
        _allow_uniform_retry=True,
        _report_state=None,
        **_kw,
    ):
        if _allow_uniform_retry:
            if _report_state is not None:
                _report_state["fallback_count"] = 2
                _report_state["last_segments"] = 5
                _report_state["last_reused"] = 0
            raise encoder._UniformCodecRetry()
        if _report_state is not None:
            # 第二轮：首轮成功段凭签名复用，覆盖 last_*；fallback_count 跨轮累计。
            _report_state["last_segments"] = 5
            _report_state["last_reused"] = 4
        out.write_bytes(b"film")
        return out

    monkeypatch.setattr(encoder, "_export_plan_once", fake_once)
    encoder.export_plan(
        _plan(),
        {},
        tmp_path / "out.mp4",
        tmp_path,
        video_codec="h264_nvenc",
        encoder_requested="auto",
        stats_sink=stats.append,
    )

    assert len(stats) == 1
    assert stats[0] == {
        "passes": 2,
        # segments/reused 取最后一轮（统一重跑大量复用首轮产物）
        "segments": 5,
        "reused": 4,
        "segment_fallback": 2,
        "uniform_retry": True,
        "codec": encoder._FALLBACK_CODEC,
        "requested": "auto",
    }


def test_no_sink_is_still_safe(monkeypatch, tmp_path) -> None:
    def fake_once(_plan, _paths, out, _work, **_kw):
        out.write_bytes(b"film")
        return out

    monkeypatch.setattr(encoder, "_export_plan_once", fake_once)
    path = encoder.export_plan(
        _plan(), {}, tmp_path / "out.mp4", tmp_path, video_codec="libx264"
    )
    assert path.is_file()


def test_once_records_build_counts_before_execute(monkeypatch, tmp_path) -> None:
    state: dict = {}

    monkeypatch.setattr(encoder, "resolve_canvas", lambda *a, **k: (1080, 1920))
    monkeypatch.setattr(encoder, "resolve_output_fps", lambda *a, **k: 30.0)
    monkeypatch.setattr(encoder, "build_segment_jobs", lambda *a, **k: ([], 2))

    def stop_after_build(*_a, **_k):
        raise RuntimeError("stop-before-concat")

    monkeypatch.setattr(encoder, "execute_segments", stop_after_build)

    with pytest.raises(RuntimeError, match="stop-before-concat"):
        encoder._export_plan_once(
            _plan(),
            {},
            tmp_path / "out.mp4",
            tmp_path,
            _report_state=state,
        )

    assert state["last_segments"] == 0
    assert state["last_reused"] == 2
