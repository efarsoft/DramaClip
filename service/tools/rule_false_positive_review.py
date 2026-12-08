"""R5-7 人工抽检签字门：生成审件、初始化签字账、校验人工结论。

自动回放只证明硬规则没有误伤生产已接受方案；发布前仍须人工逐条审读并签字。
本工具不代替人做判断，只把「谁审的、审了哪条、结论是什么、误伤率多少」变成可校验账。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools import rule_false_positive as rfp  # noqa: E402
from tools.fixture_digest import fixture_digest  # noqa: E402

_DEFAULT_FIXTURE = _ROOT / "review_fixtures" / "rule_false_positive_v1.json"
_DEFAULT_LEDGER = _ROOT / "review_fixtures" / "rule_false_positive_review_v1.json"
_DEFAULT_PACKET = _ROOT / "review_fixtures" / "rule_false_positive_review_packet_v1.md"
_ALLOWED_DECISIONS = frozenset({"accept", "false_positive", "needs_fix"})


def _load(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _samples(path: Path) -> list[dict[str, Any]]:
    doc = _load(path)
    raw = doc.get("samples") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        return []
    return [sample for sample in raw if isinstance(sample, dict)]


def init_ledger(fixture_path: Path, ledger_path: Path) -> dict[str, Any]:
    """生成待签字 ledger；保留 fixture 哈希，签字后换样本会被 check 拒绝。"""
    samples = _samples(fixture_path)
    ledger = {
        "schema_version": "dramaclip.rule-false-positive-review.v1",
        "fixture_sha256": fixture_digest(fixture_path),
        "threshold": rfp._MAX_FALSE_POSITIVE_RATE,  # noqa: SLF001 - 同一阈值真相源
        "reviewer": "",
        "reviewed_at": "",
        "samples": [
            {"id": str(sample.get("id") or ""), "decision": "pending", "notes": ""}
            for sample in samples
        ],
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return ledger


def render_packet(fixture_path: Path, packet_path: Path) -> dict[str, Any]:
    """生成人工审件 Markdown：每条含完整槽位文案与自动 hard 结果。"""
    samples = _samples(fixture_path)
    automatic = rfp.evaluate(fixture_path)
    finding_by_id = {
        str(item.get("id")): item.get("rules") or []
        for item in automatic.get("findings", [])
    }
    lines = [
        "# R5-7 硬规则人工抽检包",
        "",
        f"- 样本数：{len(samples)}",
        f"- 夹具 SHA-256：`{fixture_digest(fixture_path)}`",
        f"- 自动回放：{automatic.get('false_positives', 0)}/{len(samples)} 条 hard 误伤",
        "- 决策填写：`accept` / `false_positive` / `needs_fix`；`pending` 不算签字。",
        "- `false_positive` 才计入误伤率；`needs_fix` 单独计数，不冒充误伤。",
        "",
        "> 自动回放不等同人工听审。请逐条阅读完整文案，再把结论写回同名 JSON ledger。",
        "",
    ]
    for index, sample in enumerate(samples, start=1):
        sample_id = str(sample.get("id") or "")
        rules = finding_by_id.get(sample_id, [])
        lines.extend(
            [
                f"## {index:02d}. `{sample_id}`",
                "",
                f"- 模式：`{sample.get('mode') or ''}`",
                f"- 来源：`{sample.get('source') or ''}`",
                f"- 自动 hard 误伤：{', '.join(str(rule) for rule in rules) if rules else '无'}",
                "- 文案：",
            ]
        )
        for line in sample.get("lines", []):
            if isinstance(line, dict):
                lines.append(f"  - `{line.get('id')}`：{line.get('text')}")
        lines.extend(["", "decision: pending", "notes:", ""])
    packet_path.parent.mkdir(parents=True, exist_ok=True)
    packet_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"packet": str(packet_path), "sample_count": len(samples)}


def check(fixture_path: Path, ledger_path: Path) -> dict[str, Any]:
    """校验人工签字账；缺签字、哈希漂移、决策非法或误伤率超阈值都不能放行。"""
    fixture = _load(fixture_path)
    ledger = _load(ledger_path)
    fixture_samples = _samples(fixture_path)
    if fixture is None or ledger is None or not fixture_samples:
        return {"status": "unknown", "message": "夹具或签字账缺失/损坏"}
    expected_hash = str(ledger.get("fixture_sha256") or "")
    actual_hash = fixture_digest(fixture_path)
    if expected_hash != actual_hash:
        return {
            "status": "fail",
            "message": "签字账与当前夹具哈希不一致，必须重新抽检",
            "expected_fixture_sha256": expected_hash,
            "actual_fixture_sha256": actual_hash,
        }
    reviewer = str(ledger.get("reviewer") or "").strip()
    reviewed_at = str(ledger.get("reviewed_at") or "").strip()
    rows = ledger.get("samples")
    if not isinstance(rows, list):
        return {"status": "unknown", "message": "签字账 samples 必须是数组"}
    expected_ids = [str(sample.get("id") or "") for sample in fixture_samples]
    actual_ids = [str(row.get("id") or "") for row in rows if isinstance(row, dict)]
    if len(expected_ids) != len(actual_ids) or set(expected_ids) != set(actual_ids):
        return {"status": "fail", "message": "签字账样本 ID 与夹具不一致"}
    pending = 0
    invalid = 0
    false_positives = 0
    needs_fix = 0
    for row in rows:
        if not isinstance(row, dict):
            invalid += 1
            continue
        decision = str(row.get("decision") or "").strip()
        if decision == "pending":
            pending += 1
        elif decision not in _ALLOWED_DECISIONS:
            invalid += 1
        elif decision == "false_positive":
            false_positives += 1
        elif decision == "needs_fix":
            needs_fix += 1
    count = len(fixture_samples)
    rate = round(false_positives / count, 4) if count else None
    # 阈值是代码契约，不能由被审方编辑 ledger 放宽；ledger 里的值仅作可读回显。
    threshold = float(rfp._MAX_FALSE_POSITIVE_RATE)  # noqa: SLF001
    if not reviewer or not reviewed_at:
        status = "unknown"
        message = "缺少 reviewer 或 reviewed_at，人工签字未完成"
    elif pending or invalid:
        status = "unknown"
        message = f"仍有 {pending} 条待审、{invalid} 条非法决策"
    elif rate is None or rate > threshold:
        status = "fail"
        message = f"人工误伤率 {rate} 超过阈值 {threshold}"
    else:
        status = "pass"
        message = "人工抽检签字完成，误伤率在阈值内"
    return {
        "status": status,
        "message": message,
        "sample_count": count,
        "pending": pending,
        "invalid": invalid,
        "false_positives": false_positives,
        "false_positive_rate": rate,
        "needs_fix": needs_fix,
        "threshold": threshold,
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "fixture_sha256": actual_hash,
        "human_reviewed": status == "pass",
    }


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    packet = sub.add_parser("packet", help="生成人工审件 Markdown")
    packet.add_argument("--fixtures", type=Path, default=_DEFAULT_FIXTURE)
    packet.add_argument("--out", type=Path, default=_DEFAULT_PACKET)
    init = sub.add_parser("init", help="初始化待签字 ledger")
    init.add_argument("--fixtures", type=Path, default=_DEFAULT_FIXTURE)
    init.add_argument("--out", type=Path, default=_DEFAULT_LEDGER)
    check_cmd = sub.add_parser("check", help="校验人工签字账")
    check_cmd.add_argument("--fixtures", type=Path, default=_DEFAULT_FIXTURE)
    check_cmd.add_argument("--ledger", type=Path, default=_DEFAULT_LEDGER)
    args = parser.parse_args(argv)
    if args.command == "packet":
        report = render_packet(args.fixtures, args.out)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if args.command == "init":
        ledger = init_ledger(args.fixtures, args.out)
        print(json.dumps({"ledger": str(args.out), "samples": len(ledger["samples"])}, ensure_ascii=False))
        return 0
    report = check(args.fixtures, args.ledger)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["status"] != "pass" else 0


if __name__ == "__main__":
    sys.exit(run_cli())
