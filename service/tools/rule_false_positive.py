"""R5-7 硬规则误伤门：回放冻结的生产已接受方案，统计硬规则误伤率。

默认同时回放 50 条 copy 样本与 1 条从已接受 dialogue_narration 方案还原的
script 样本；任何 hard finding 都视为误伤。自动回放不等于人工听审。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dramaclip.engines.narration.audit import review_script  # noqa: E402
from dramaclip.engines.narration.copy_audit import review_copy  # noqa: E402
from dramaclip.engines.narration.findings import ReviewReport  # noqa: E402
from tools.fixture_digest import fixture_digest  # noqa: E402

_DEFAULT_FIXTURE = _ROOT / "review_fixtures" / "rule_false_positive_v1.json"
_DEFAULT_SCRIPT_FIXTURE = _ROOT / "review_fixtures" / "rule_false_positive_script_v1.json"
_MIN_SAMPLES = 50
_MAX_FALSE_POSITIVE_RATE = 0.05


def _load(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _review_sample(sample: dict[str, Any]) -> list[tuple[str, ReviewReport]]:
    """一个样本可同时带 copy 与 script 两种形态；两种审查都执行。"""
    reports: list[tuple[str, ReviewReport]] = []
    script = sample.get("script")
    if isinstance(script, dict):
        reports.append(("script", review_script(script)))
    lines = sample.get("lines")
    slots = sample.get("slots")
    if isinstance(lines, list) and isinstance(slots, list):
        reports.append(("copy", review_copy(lines, slots, str(sample.get("mode") or ""))))
    return reports


def _combined_digest(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(fixture_digest(path).encode("ascii"))
        digest.update(b"\0")
    return digest.hexdigest()


def evaluate(path: Path) -> dict[str, Any]:
    """回放单份夹具；缺样本/坏样本判 unknown，不判绿。"""
    return evaluate_paths([path])


def evaluate_paths(paths: list[Path]) -> dict[str, Any]:
    """回放多份夹具，并分别报告 copy/script 覆盖数。"""
    if not paths:
        return {"status": "unknown", "message": "误伤夹具缺失", "sample_count": 0}
    samples: list[dict[str, Any]] = []
    for path in paths:
        doc = _load(path)
        raw = doc.get("samples") if isinstance(doc, dict) else None
        if not isinstance(raw, list):
            return {
                "status": "unknown",
                "sample_count": 0,
                "false_positives": 0,
                "false_positive_rate": None,
                "threshold": _MAX_FALSE_POSITIVE_RATE,
                "note": f"误伤样本包缺失或损坏：{path}",
            }
        samples.extend(sample for sample in raw if isinstance(sample, dict))

    false_positives = 0
    invalid = 0
    copy_samples = 0
    script_samples = 0
    findings: list[dict[str, Any]] = []
    soft_rule_counts: Counter[str] = Counter()
    for sample in samples:
        reports = _review_sample(sample)
        if not reports:
            invalid += 1
            continue
        targets = [target for target, _report in reports]
        copy_samples += "copy" in targets
        script_samples += "script" in targets
        sample_hard: list[dict[str, Any]] = []
        for target, report in reports:
            soft_rule_counts.update(
                finding.rule_id for finding in report.soft_flags
            )
            sample_hard.extend(
                {"target": target, "rule": finding.rule_id, "message": finding.message}
                for finding in report.hard_fails
            )
        if sample_hard:
            false_positives += 1
            findings.append({"id": sample.get("id"), "rules": sample_hard})

    count = len(samples)
    rate = round(false_positives / count, 4) if count else None
    if count < _MIN_SAMPLES:
        status = "unknown"
        note = f"样本不足 {_MIN_SAMPLES} 条，不判绿"
    elif invalid:
        status = "unknown"
        note = f"{invalid} 条样本缺少可回放的 copy/script 数据"
    elif rate is None:
        status = "unknown"
        note = "无法计算误伤率"
    else:
        status = "pass" if rate <= _MAX_FALSE_POSITIVE_RATE else "fail"
        note = "硬规则误伤率在阈值内" if status == "pass" else "硬规则误伤率超过 5%"
    return {
        "status": status,
        "sample_count": count,
        "copy_sample_count": copy_samples,
        "script_sample_count": script_samples,
        "invalid_sample_count": invalid,
        "false_positives": false_positives,
        "false_positive_rate": rate,
        "threshold": _MAX_FALSE_POSITIVE_RATE,
        "fixture_sha256": _combined_digest(paths),
        "fixtures": [str(path) for path in paths],
        "findings": findings,
        "soft_rule_counts": dict(sorted(soft_rule_counts.items())),
        "evidence": {
            "kind": "frozen_accepted_plans",
            "human_reviewed": False,
            "note": "真实生产已接受方案自动回放；script 样本由已接受 plan_data 还原，不等同人工逐条听审。",
        },
        "message": note,
    }


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        action="append",
        type=Path,
        help="误伤夹具，可重复；缺省同时加载 copy 与 script 夹具",
    )
    parser.add_argument("--check", action="store_true", help="误伤率超阈值或未知退 1")
    args = parser.parse_args(argv)
    paths = args.fixtures or [_DEFAULT_FIXTURE, _DEFAULT_SCRIPT_FIXTURE]
    report = evaluate_paths(paths)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.check:
        return 1 if report["status"] != "pass" else 0
    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
