"""infra.metrics：JSONL 追加、阶段合并、轮转保留。"""

from __future__ import annotations

import json
from pathlib import Path

from dramaclip.infra import metrics


def test_record_writes_one_json_line_per_event(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "metrics.jsonl"
    metrics.record_path(path, "analysis_episode", duration_s=12.5, stages={"转写": 10.0})
    metrics.record_path(path, "export_finished", status="failed", error_category="render")

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in rows] == ["analysis_episode", "export_finished"]
    assert rows[0]["stages"] == {"转写": 10.0}
    assert rows[1]["error_category"] == "render"
    assert all("ts" in row for row in rows)


def test_record_path_none_is_noop(tmp_path: Path) -> None:
    metrics.record_path(None, "anything")
    assert not (tmp_path / "logs").exists()


def test_span_totals_merges_same_stage() -> None:
    totals = metrics.span_totals([("转写", 1.2345), ("语义", 2.0), ("转写", 0.5)])
    assert totals["语义"] == 2.0
    assert abs(totals["转写"] - 1.7345) < 0.001


def test_rotate_only_when_threshold_reached(tmp_path: Path) -> None:
    path = metrics.metrics_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("x" * 64, encoding="utf-8")
    assert metrics.rotate(tmp_path, max_bytes=1024) == 0
    path.write_text("y" * 2048, encoding="utf-8")
    assert metrics.rotate(tmp_path, max_bytes=1024, keep=1) == 1
    assert not path.exists()
    assert len(list(path.parent.glob("metrics.*.jsonl"))) == 1
