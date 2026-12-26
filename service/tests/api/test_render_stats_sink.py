"""render_stats_sink：白名单落 render_encode，丢弃路径/ffmpeg 文本等非指标字段。"""

from __future__ import annotations

import json

from dramaclip.api import export_metrics


def test_sink_writes_only_whitelisted_scalars(tmp_path) -> None:
    sink = export_metrics.render_stats_sink(tmp_path)
    sink(
        {
            "passes": 2,
            "segments": 5,
            "reused": 4,
            "segment_fallback": 2,
            "uniform_retry": True,
            "codec": "libx264",
            "requested": "auto",
            "loudness_mode": "loudnorm",
            "loudness_gain_rejected": True,
            "loudness_tp_retries": 1,
            "phase_prepare_s": 0.4,
            "phase_build_s": 1.2,
            "phase_encode_s": 42.0,
            "phase_concat_s": 0.8,
            "phase_finalize_s": 9.5,
            # 以下自由文本/路径不得进指标文件：
            "reason": "段级硬编失败（含 ffmpeg 输出与本机路径 D:/secret）",
            "out_path": "D:/secret/out.mp4",
        }
    )

    lines = (
        (tmp_path / "logs" / "metrics.jsonl")
        .read_text(encoding="utf-8")
        .strip()
        .splitlines()
    )
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "render_encode"
    assert record["passes"] == 2
    assert record["segments"] == 5
    assert record["reused"] == 4
    assert record["segment_fallback"] == 2
    assert record["uniform_retry"] is True
    assert record["codec"] == "libx264"
    assert record["requested"] == "auto"
    assert record["loudness_mode"] == "loudnorm"
    assert record["loudness_gain_rejected"] is True
    assert record["loudness_tp_retries"] == 1
    assert record["phase_prepare_s"] == 0.4
    assert record["phase_build_s"] == 1.2
    assert record["phase_encode_s"] == 42.0
    assert record["phase_concat_s"] == 0.8
    assert record["phase_finalize_s"] == 9.5
    assert "reason" not in record
    assert "out_path" not in record


def test_sink_tolerates_missing_optional_keys(tmp_path) -> None:
    sink = export_metrics.render_stats_sink(tmp_path)
    sink({"segments": 1})  # 其余键缺省不应抛
    record = json.loads(
        (tmp_path / "logs" / "metrics.jsonl").read_text(encoding="utf-8").strip()
    )
    assert record["event"] == "render_encode"
    assert record["segments"] == 1
