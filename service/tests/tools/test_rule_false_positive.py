"""R5-7 硬规则误伤门：50 条真实已接受方案回放，误伤率必须 ≤5%。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import rule_false_positive as rfp


def _pack(root: Path, bad: int = 0, count: int = 50) -> None:
    samples = []
    for index in range(count):
        text = "她在镜头里转身。" if index < bad else "她转身离开。"
        samples.append(
            {
                "id": f"s{index}",
                "mode": "full_narration",
                "accepted_status": "ready",
                "lines": [{"id": "n1", "text": text}],
                "slots": [
                    {
                        "id": "n1",
                        "task": "推进剧情",
                        "start": 0.0,
                        "end": 2.0,
                        "lines": "",
                    }
                ],
            }
        )
    (root / "rule_false_positive_v1.json").write_text(
        json.dumps({"schema_version": "dramaclip.rule-false-positive.v1", "samples": samples}),
        encoding="utf-8",
    )


def test_fifty_accepted_samples_pass(tmp_path: Path) -> None:
    _pack(tmp_path)
    report = rfp.evaluate(tmp_path / "rule_false_positive_v1.json")
    assert report["sample_count"] == 50
    assert report["false_positives"] == 0
    assert report["false_positive_rate"] == 0.0
    assert report["status"] == "pass"


def test_two_false_positives_still_pass(tmp_path: Path) -> None:
    _pack(tmp_path, bad=2)
    report = rfp.evaluate(tmp_path / "rule_false_positive_v1.json")
    assert report["false_positives"] == 2
    assert report["false_positive_rate"] == 0.04
    assert report["status"] == "pass"


def test_three_false_positives_fail(tmp_path: Path) -> None:
    _pack(tmp_path, bad=3)
    report = rfp.evaluate(tmp_path / "rule_false_positive_v1.json")
    assert report["false_positives"] == 3
    assert report["false_positive_rate"] == 0.06
    assert report["status"] == "fail"


def test_missing_or_short_sample_is_unknown_not_green(tmp_path: Path) -> None:
    assert rfp.evaluate(tmp_path / "missing.json")["status"] == "unknown"
    _pack(tmp_path, count=49)
    assert rfp.evaluate(tmp_path / "rule_false_positive_v1.json")["status"] == "unknown"
