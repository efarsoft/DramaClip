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
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "service"))

from dramaclip.infra.metrics_report import (  # noqa: E402
    candidate_files,
    format_text,
    load_rows,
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
    args = ap.parse_args()

    target = Path(args.path)
    files = candidate_files(target)
    if not files:
        print(f"没有找到指标文件：{target}（跑过分析/导出后才会生成）")
        return 0

    rows = load_rows(files)
    report = summarize(rows)
    if args.json:
        import json

        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        sources = ", ".join(path.name for path in files)
        print(f"指标来源：{sources}")
        print(format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
