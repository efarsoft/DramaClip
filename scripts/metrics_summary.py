"""汇总 data/logs/metrics.jsonl（P5-2）：队列等待、任务耗时、阶段分布、缓存与失败分类。

用法：
  service/.venv/Scripts/python.exe scripts/metrics_summary.py
  ... --path D:/tmp/metrics.jsonl --json

只读、只打印：指标文件是趋势材料，汇总脚本不改任何运行数据。分位数用最近秩
（ceil(p·n)），样本少时 P95 就是最大值——不插值，不把 3 个样本编成一条平滑曲线。
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))
    return round(ordered[index], 1)


def _ms(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    started: dict[str, list[float]] = defaultdict(list)
    finished: dict[str, list[float]] = defaultdict(list)
    finished_status: Counter[str] = Counter()
    stages: dict[str, list[float]] = defaultdict(list)
    resumed = 0
    episodes = 0
    mining_episodes = 0
    mining_hits = 0
    export_failures: Counter[str] = Counter()
    export_tts: Counter[str] = Counter()

    for row in rows:
        event = str(row.get("event", ""))
        if event == "job_started":
            queue = _ms(row.get("queue_ms"))
            if queue is not None:
                started[str(row.get("job_type", "?"))].append(queue)
        elif event == "job_finished":
            job_type = str(row.get("job_type", "?"))
            total = _ms(row.get("total_ms"))
            if total is not None:
                finished[job_type].append(total)
            finished_status[f"{job_type}/{row.get('status', '?')}"] += 1
        elif event in ("analysis_episode", "analysis_episode_failed"):
            episodes += 1
            resumed += 1 if row.get("resumed") else 0
            for name, seconds in (row.get("stages") or {}).items():
                value = _ms(seconds)
                if value is not None:
                    stages[str(name)].append(value)
        elif event == "analysis_mining":
            mining_episodes += int(row.get("episodes") or 0)
            mining_hits += int(row.get("cache_hits") or 0)
        elif event == "export_finished":
            export_tts["tts" if row.get("tts_needed") else "no_tts"] += 1
            if row.get("status") == "failed":
                export_failures[str(row.get("error_category", "unknown"))] += 1

    return {
        "events": len(rows),
        "jobs": {
            job_type: {
                "count": len(values),
                "queue_p50_ms": _percentile(values, 0.5),
                "queue_p95_ms": _percentile(values, 0.95),
            }
            for job_type, values in started.items()
        },
        "durations": {
            job_type: {
                "count": len(values),
                "p50_ms": _percentile(values, 0.5),
                "p95_ms": _percentile(values, 0.95),
            }
            for job_type, values in finished.items()
        },
        "statuses": dict(finished_status),
        "analysis": {
            "episodes": episodes,
            "resume_rate": round(resumed / episodes, 3) if episodes else None,
            "stage_p50_s": {
                name: _percentile(values, 0.5) for name, values in stages.items()
            },
        },
        "mining": {
            "episodes": mining_episodes,
            "cache_hit_rate": (
                round(mining_hits / mining_episodes, 3) if mining_episodes else None
            ),
        },
        "export": {
            "runs": dict(export_tts),
            "failures": dict(export_failures),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=str(REPO / "data" / "logs" / "metrics.jsonl"))
    args = ap.parse_args()
    path = Path(args.path)
    if not path.is_file():
        print(f"没有指标文件：{path}（跑过分析/导出后才会生成）")
        return 0
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    summary = summarize(rows)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
