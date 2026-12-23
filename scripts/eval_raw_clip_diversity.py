#!/usr/bin/env python
"""纯原片差异度回归评估（2026-12-23）。

读 data/data.db 里已生成的纯原片剪辑（raw_clip）方案，按批次算：
  - 时间轴重叠率（共用秒数 / 并集秒数，逐对）
  - 场景重合率（取到的窗 Jaccard，逐对）
  - 锚点撞车（两条故事线共用拍点引文）
  - 逐秒同片红灯（时间轴序列完全一致）

用法（仓库根目录）：
  .venv\\Scripts\\python.exe scripts\\eval_raw_clip_diversity.py
  .venv\\Scripts\\python.exe scripts\\eval_raw_clip_diversity.py --project-id <id> --json
  .venv\\Scripts\\python.exe scripts\\eval_raw_clip_diversity.py --batch-id <id> --min-plans 1

退出码：0 全部批次无逐秒同片；1 至少一批出现逐秒同片（回归红灯）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.narration.line_eval import evaluate_batch, format_report  # noqa: E402
from dramaclip.engines.narration.models import PlanData  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="纯原片剪辑差异度回归评估")
    parser.add_argument(
        "--db",
        default=str(ROOT / "data" / "data.db"),
        help="SQLite 数据库路径（默认 data/data.db）",
    )
    parser.add_argument("--project-id", default="", help="只看某个项目")
    parser.add_argument("--batch-id", action="append", default=[], help="只看指定批次（可多次）")
    parser.add_argument("--min-plans", type=int, default=2, help="少于几条方案的批次跳过评估")
    parser.add_argument("--json", action="store_true", help="输出 JSON（看板/CI 消费）")
    return parser.parse_args()


def _load_groups(conn: sqlite3.Connection, args: argparse.Namespace) -> dict[str, list[tuple[str, PlanData]]]:
    where = ["narration_mode = 'raw_clip'"]
    params: list[object] = []
    if args.project_id:
        where.append("project_id = ?")
        params.append(args.project_id)
    if args.batch_id:
        marks = ",".join("?" for _ in args.batch_id)
        where.append(f"batch_id IN ({marks})")
        params.extend(args.batch_id)
    rows = conn.execute(
        "SELECT id, project_id, batch_id, angle, plan_data, status FROM narration_plans"
        f" WHERE {' AND '.join(where)} ORDER BY created_at DESC",
        params,
    ).fetchall()
    groups: dict[str, list[tuple[str, PlanData]]] = defaultdict(list)
    for row in rows:
        _id, project_id, batch_id, angle, raw_data, status = row
        if str(status) == "failed":
            continue
        try:
            payload = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
            plan = PlanData.model_validate(payload)
        except Exception:  # noqa: BLE001 - 坏行不挡评估
            continue
        key = f"{project_id} / {batch_id or 'no-batch'}"
        groups[key].append((str(angle or "未命名"), plan))
    return groups


def main() -> int:
    args = _parse_args()
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库不存在：{db_path}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(str(db_path))
    try:
        groups = _load_groups(conn, args)
    finally:
        conn.close()

    evaluated: dict[str, object] = {}
    failed = False
    for key, plans in groups.items():
        if len(plans) < max(1, args.min_plans):
            continue
        result = evaluate_batch(plans)
        evaluated[key] = result
        if not result.ok:
            failed = True
        if not args.json:
            print(format_report(key, result))
            print()
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "batches": {
                        key: {
                            "ok": result.ok,
                            "distinct_timelines": result.distinct_timelines,
                            "max_timeline_overlap": result.max_timeline_overlap,
                            "max_scene_overlap": result.max_scene_overlap,
                            "plans": [
                                {
                                    "name": item.name,
                                    "promo_task": item.promo_task,
                                    "segments": item.segments,
                                    "duration_s": item.duration_s,
                                    "has_storyline": item.has_storyline,
                                }
                                for item in result.plans
                            ],
                            "pairs": [
                                {
                                    "left": pair.left,
                                    "right": pair.right,
                                    "timeline_overlap": pair.timeline_overlap,
                                    "scene_overlap": pair.scene_overlap,
                                    "shared_anchors": list(pair.shared_anchors),
                                    "same_edit": pair.same_edit,
                                }
                                for pair in result.pairs
                            ],
                        }
                        for key, result in evaluated.items()
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif not evaluated:
        print(f"没有找到方案数 ≥ {args.min_plans} 的纯原片批次可评估。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())