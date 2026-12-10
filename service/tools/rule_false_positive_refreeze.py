"""R5-7 误伤夹具重冻：从生产库的已接受方案重建回放语料。

**为什么需要这个工具**：误伤门（`rule_false_positive.py`）的语义是「新规则回放
生产已接受方案，不许大面积判死」。规则演进后（如 2026-12-08 退役字幕金句流
新增两条硬规则），旧夹具里的稿子是旧规则下接受的，回放会大面积「命中」——
2026-12-10 实测 26/50。这不一定是规则误伤，更常见的是语料落后于规则。重冻
就是让语料追上规则：只收**当前规则下零硬伤**的已接受方案。

**诚实边界（不许省的判断）**：
- 只收 ``status='ready'`` 的方案——「已接受」由生产库说了算，本工具不判稿子好坏；
- 零硬伤过滤会把「接受但带硬伤」的稿子排除掉，这不是挑样本美化门禁：那样的稿子
  本来就是新规则的打击对象，混进夹具只会让误伤门永远红、失去回归检测的意义；
- 被排除的稿子去哪了：写进 ``--excluded-out``（JSON），数量与原因可查——
  如果排除率高得反常（比如过半），那说明规则与生产事实脱节，该修规则而不是重冻
  （2026-12-10 正是这么发现 25 字常数错位的：22/63 全是同一条规则）。

用法（在 service/ 下）::

    python tools/rule_false_positive_refreeze.py --dry-run          # 先看盘点
    python tools/rule_false_positive_refreeze.py                    # 写夹具
    python tools/rule_false_positive_review.py init                 # 重新生成签字账

夹具格式与 057a930c 冻结的 v1 一致（``samples: [{id, source, mode,
accepted_status, content_sha256, lines, slots}]``），老账不必迁移。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from pydantic import ValidationError  # noqa: E402

from dramaclip.engines.narration.copy_audit import (  # noqa: E402
    plan_copy_inputs,
    review_copy,
)
from dramaclip.engines.narration.models import PlanData  # noqa: E402

_SCHEMA = "dramaclip.rule-false-positive.v1"


def _connect_ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)


def _content_sha(lines: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for line in lines:
        digest.update(str(line.get("id") or "").encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(line.get("text") or "").encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def collect(db_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """扫库里全部 ready 方案：返回（零硬伤样本, 排除清单）。"""
    con = _connect_ro(db_path)
    rows = con.execute(
        "select id, narration_mode, plan_data, project_id from narration_plans "
        "where status='ready' order by created_at, id"
    ).fetchall()
    con.close()

    kept: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for pid, mode, raw, project_id in rows:
        try:
            plan = PlanData.model_validate(json.loads(raw) if isinstance(raw, str) else raw)
        except (ValidationError, ValueError) as exc:
            excluded.append({"id": str(pid), "mode": str(mode), "reason": f"plan_data 解析失败: {exc}"[:160]})
            continue
        if not plan.narration_texts:
            excluded.append({"id": str(pid), "mode": str(mode), "reason": "无旁白槽（raw_clip 等纯剪辑形态）"})
            continue
        lines, slots = plan_copy_inputs(plan)
        report = review_copy(lines, slots, mode=plan.mode)
        hard = [f for f in report.findings if f.severity == "hard" and not f.passed]
        if hard:
            rules = "、".join(sorted({f.rule_id for f in hard}))
            excluded.append({"id": str(pid), "mode": str(mode), "reason": f"现行规则硬伤：{rules}"})
            continue
        kept.append(
            {
                "id": f"{db_path.stem}:{pid}",
                "source": str(project_id or ""),
                "mode": str(mode or ""),
                "accepted_status": "ready",
                "content_sha256": _content_sha(lines),
                "lines": lines,
                "slots": slots,
            }
        )
    return kept, excluded


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=_ROOT.parent / "data" / "data.db")
    parser.add_argument("--out", type=Path, default=_ROOT / "review_fixtures" / "rule_false_positive_v1.json")
    parser.add_argument("--max-samples", type=int, default=50)
    parser.add_argument("--excluded-out", type=Path, default=None, help="排除清单落盘（可查被剔了哪些、为什么）")
    parser.add_argument("--dry-run", action="store_true", help="只打印盘点，不写夹具")
    args = parser.parse_args(argv)

    kept, excluded = collect(args.db)
    print(f"ready 方案回放：零硬伤 {len(kept)} 条，排除 {len(excluded)} 条")
    by_mode = Counter(sample["mode"] for sample in kept)
    print("入库分布：", dict(by_mode))
    ex_rules = Counter(
        item["reason"].split("：")[-1] for item in excluded if item["reason"].startswith("现行规则")
    )
    if ex_rules:
        print("因现行硬伤被排除：", dict(ex_rules))
    if len(kept) < args.max_samples:
        print(f"零硬伤不足 {args.max_samples} 条——先查排除清单，规则与生产事实脱节时修规则而不是硬冻")

    samples = kept[: args.max_samples]
    if args.dry_run:
        print("dry-run：不写夹具")
        return 0

    doc = {
        "schema_version": _SCHEMA,
        "note": (
            f"{args.max_samples} 条生产已接受（status=ready）方案，现行规则零硬伤；"
            "由 tools/rule_false_positive_refreeze.py 从 data.db 重冻。规则演进后重跑本工具，"
            "并以 --excluded-out 留档被排除稿——排除率反常升高时先怀疑规则，不是语料。"
        ),
        "samples": samples,
    }
    args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"夹具已写：{args.out}（{len(samples)} 条）")
    if args.excluded_out:
        args.excluded_out.write_text(
            json.dumps({"excluded": excluded}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"排除清单已写：{args.excluded_out}")
    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
