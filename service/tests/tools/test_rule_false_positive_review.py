"""R5-7 人工抽检签字门：待审不绿、签字可过、超阈值/漂移必红。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import rule_false_positive_review as review


def _fixture(root: Path) -> Path:
    path = root / "rule_false_positive_v1.json"
    samples = [
        {
            "id": f"s{index}",
            "mode": "full_narration",
            "source": "frozen",
            "lines": [{"id": "n1", "text": f"文案{index}"}],
            "slots": [{"id": "n1", "task": "推进", "start": 0.0, "end": 1.0, "lines": ""}],
        }
        for index in range(50)
    ]
    path.write_text(
        json.dumps({"schema_version": "dramaclip.rule-false-positive.v1", "samples": samples}),
        encoding="utf-8",
    )
    return path


def _sign(ledger: Path, *, false_positives: int = 0) -> None:
    doc = json.loads(ledger.read_text(encoding="utf-8"))
    doc["reviewer"] = "reviewer"
    doc["reviewed_at"] = "2026-12-07"
    for index, row in enumerate(doc["samples"]):
        row["decision"] = "false_positive" if index < false_positives else "accept"
        row["notes"] = "已审"
    ledger.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def test_pending_ledger_is_not_green(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"
    review.init_ledger(fixture, ledger)
    report = review.check(fixture, ledger)
    assert report["status"] == "unknown"
    assert report["pending"] == 50
    assert report["human_reviewed"] is False


def test_signed_ledger_passes(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"
    review.init_ledger(fixture, ledger)
    _sign(ledger)
    report = review.check(fixture, ledger)
    assert report["status"] == "pass"
    assert report["false_positive_rate"] == 0.0
    assert report["human_reviewed"] is True


def test_three_false_positives_fail(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"
    review.init_ledger(fixture, ledger)
    _sign(ledger, false_positives=3)
    report = review.check(fixture, ledger)
    assert report["status"] == "fail"
    assert report["false_positive_rate"] == 0.06


def test_ledger_cannot_loosen_false_positive_threshold(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"
    review.init_ledger(fixture, ledger)
    _sign(ledger, false_positives=3)
    doc = json.loads(ledger.read_text(encoding="utf-8"))
    doc["threshold"] = 1.0
    ledger.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    report = review.check(fixture, ledger)
    assert report["status"] == "fail"
    assert report["threshold"] == 0.05


def test_fixture_hash_drift_is_rejected(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    ledger = tmp_path / "ledger.json"
    review.init_ledger(fixture, ledger)
    _sign(ledger)
    fixture.write_text(fixture.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    report = review.check(fixture, ledger)
    assert report["status"] == "fail"
    assert "哈希不一致" in report["message"]


def test_packet_contains_all_samples_and_text(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    packet = tmp_path / "packet.md"
    review.render_packet(fixture, packet)
    text = packet.read_text(encoding="utf-8")
    assert "s49" in text
    assert "文案49" in text
    assert "decision: pending" in text
