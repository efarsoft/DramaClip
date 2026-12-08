"""R5-7 硬规则误伤门：回放冻结的生产已接受方案，统计硬规则误伤率。

样本不是合成正例，而是 `status=ready` 的真实规划方案；任何 hard finding 都视为
误伤。当前自动化回放不等于人工听审，报告保留这一证据边界。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dramaclip.engines.narration.copy_audit import review_copy  # noqa: E402
from tools.fixture_digest import fixture_digest  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_FIXTURE = _ROOT / "review_fixtures" / "rule_false_positive_v1.json"
_MIN_SAMPLES = 50
_MAX_FALSE_POSITIVE_RATE = 0.05


def _load(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def evaluate(path: Path) -> dict[str, Any]:
    """回放样本 → 硬误伤率；缺样本/坏样本判 unknown，不判绿。"""
    doc = _load(path)
    samples = doc.get("samples") if isinstance(doc, dict) else None
    if not isinstance(samples, list):
        return {
            "status": "unknown",
            "sample_count": 0,
            "false_positives": 0,
            "false_positive_rate": None,
            "threshold": _MAX_FALSE_POSITIVE_RATE,
            "note": "误伤样本包缺失或损坏",
        }
    false_positives = 0
    findings: list[dict[str, Any]] = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        lines = sample.get("lines")
        slots = sample.get("slots")
        if not isinstance(lines, list) or not isinstance(slots, list):
            continue
        report = review_copy(lines, slots, str(sample.get("mode") or ""))
        if report.hard_fails:
            false_positives += 1
            findings.append(
                {
                    "id": sample.get("id"),
                    "rules": [finding.rule_id for finding in report.hard_fails],
                }
            )
    count = len(samples)
    rate = round(false_positives / count, 4) if count else None
    if count < _MIN_SAMPLES:
        status = "unknown"
        note = f"样本不足 {_MIN_SAMPLES} 条，不判绿"
    elif rate is None:
        status = "unknown"
        note = "无法计算误伤率"
    else:
        status = "pass" if rate <= _MAX_FALSE_POSITIVE_RATE else "fail"
        note = "硬规则误伤率在阈值内" if status == "pass" else "硬规则误伤率超过 5%"
    return {
        "status": status,
        "sample_count": count,
        "false_positives": false_positives,
        "false_positive_rate": rate,
        "threshold": _MAX_FALSE_POSITIVE_RATE,
        "fixture_sha256": fixture_digest(path),
        "findings": findings,
        "evidence": {
            "kind": "frozen_accepted_plans",
            "human_reviewed": False,
            "note": "真实生产已接受方案自动回放；不等同人工逐条听审。",
        },
        "message": note,
    }


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=_DEFAULT_FIXTURE)
    parser.add_argument("--check", action="store_true", help="误伤率超阈值或未知退 1")
    args = parser.parse_args(argv)
    report = evaluate(args.fixtures)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.check:
        return 1 if report["status"] != "pass" else 0
    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
