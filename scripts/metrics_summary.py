"""汇总 metrics.jsonl：队列、分析阶段、配音/渲染/转写/画面/LLM 性能与失败画像。

用法（仓库根目录）：
  service/.venv/Scripts/python.exe scripts/metrics_summary.py
  service/.venv/Scripts/python.exe scripts/metrics_summary.py --path D:/tmp/metrics.jsonl
  service/.venv/Scripts/python.exe scripts/metrics_summary.py --path D:/.../data --json
  npm run metrics:summary

``--path`` 可给单个 jsonl、``logs`` 目录或数据根目录（自动找 logs/metrics*.jsonl，
含轮转文件）。默认输出人类可读文本；``--json`` 输出结构化结果。

只读、只打印：指标文件是趋势材料，汇总脚本不改任何运行数据。聚合逻辑与分位数
口径在 ``dramaclip.infra.metrics_report``，由后端测试覆盖。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "service"))

from dramaclip.infra.metrics_report import (  # noqa: E402
    candidate_files,
    filter_window,
    format_text,
    load_rows,
    parse_time_arg,
    summarize,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="DramaClip 本地指标回收汇总")
    ap.add_argument(
        "--path",
        default=str(REPO / "data" / "logs" / "metrics.jsonl"),
        help="metrics.jsonl 文件，或 logs/数据目录（默认 data/logs/metrics.jsonl）",
    )
    ap.add_argument("--json", action="store_true", help="输出 JSON 而非可读文本")
    ap.add_argument(
        "--since",
        help="只统计该时间之后（含）：YYYY-MM-DD 或 'YYYY-MM-DD HH:MM[:SS]'（本地时间）",
    )
    ap.add_argument(
        "--until",
        help="只统计该时间之前（含）：格式同 --since",
    )
    ap.add_argument(
        "--last-hours",
        type=float,
        help="只统计最近 N 小时（与 --since/--until 可叠加，取交集）",
    )
    args = ap.parse_args()

    since_ms = parse_time_arg(args.since) if args.since else None
    until_ms = parse_time_arg(args.until) if args.until else None
    if args.last_hours is not None:
        if args.last_hours < 0:
            ap.error("--last-hours 不能为负数")
        hours_floor = int(time.time() * 1000) - int(args.last_hours * 3600 * 1000)
        since_ms = max(since_ms or hours_floor, hours_floor)

    target = Path(args.path)
    files = candidate_files(target)
    if not files:
        print(f"没有找到指标文件：{target}（跑过分析/导出后才会生成）")
        return 0

    rows = filter_window(
        load_rows(files), since_ms=since_ms, until_ms=until_ms
    )
    report = summarize(rows)
    if args.json:
        import json

        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        sources = ", ".join(path.name for path in files)
        window = ""
        if since_ms is not None or until_ms is not None:
            import datetime

            def _fmt(ms: float | None) -> str:
                if ms is None:
                    return "…"
                return datetime.datetime.fromtimestamp(ms / 1000).strftime(
                    "%Y-%m-%d %H:%M"
                )

            window = f"，时间窗 {_fmt(since_ms)} ~ {_fmt(until_ms)}"
        print(f"指标来源：{sources}{window}")
        print(format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
