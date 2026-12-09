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


def _script_pack(root: Path) -> Path:
    samples = []
    for index in range(50):
        hook = "他竟然做出了这个决定" if index == 0 else "她转身离开。"
        samples.append(
            {
                "id": f"script-{index}",
                "mode": "dialogue_narration",
                "accepted_status": "ready",
                "script": {
                    "hook": hook,
                    "segments": [
                        {"episode": 1, "start": 0.0, "end": 5.0, "text": "她转身离开。"}
                    ],
                    "cta": "",
                },
            }
        )
    path = root / "rule_false_positive_script_v1.json"
    path.write_text(
        json.dumps(
            {"schema_version": "dramaclip.rule-false-positive-script.v1", "samples": samples}
        ),
        encoding="utf-8",
    )
    return path


def test_script_replay_covers_d3_as_soft_not_hard(tmp_path: Path) -> None:
    path = _script_pack(tmp_path)
    report = rfp.evaluate(path)
    assert report["status"] == "pass"
    assert report["script_sample_count"] == 50
    assert report["false_positives"] == 0
    assert report["soft_rule_counts"]["STRUCT_HOOK_FACT"] == 1


def test_mixed_fixtures_report_copy_and_script_coverage(tmp_path: Path) -> None:
    _pack(tmp_path)
    script = _script_pack(tmp_path)
    report = rfp.evaluate_paths(
        [tmp_path / "rule_false_positive_v1.json", script]
    )
    assert report["sample_count"] == 100
    assert report["copy_sample_count"] == 50
    assert report["script_sample_count"] == 50
    assert report["status"] == "pass"


def test_frozen_script_fixture_has_no_hard_false_positive() -> None:
    root = Path(__file__).resolve().parents[2]
    path = root / "review_fixtures" / "rule_false_positive_script_v1.json"
    report = rfp.evaluate(path)
    assert report["script_sample_count"] == 1
    assert report["invalid_sample_count"] == 0
    assert report["false_positives"] == 0
    assert report["soft_rule_counts"].get("STRUCT_EPISODE_JUMP") == 1
