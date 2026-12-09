"""聚合 R5-0 多批 run.json：口径一致才标 baseline，否则保持 smoke。"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

_EXPECTED_BATCHES = 3
_EXPECTED_EPISODES = 10
_EXPECTED_MODES = ["full_narration", "cross_narration"]
_MAX_FAILED_PLANS = 1


def _run_path(path: Path) -> Path:
    run_path = path / "run.json"
    return run_path if run_path.is_file() else path / "out" / "run.json"


def _load(path: Path) -> dict[str, Any]:
    run_path = _run_path(path)
    payload = json.loads(run_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{run_path} 不是对象")
    return payload


def _weighted(rows: list[dict[str, Any]], field: str) -> float:
    total = sum(int(row.get("sample_size") or 0) for row in rows)
    if total <= 0:
        return 0.0
    value = sum(float(row.get(field) or 0) * int(row.get("sample_size") or 0) for row in rows)
    return round(value / total, 4)


def _cost_sum(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    costs: list[dict[str, Any]] = []
    for row in rows:
        cost = row.get("cost")
        if isinstance(cost, dict):
            costs.append(cost)
    if not costs:
        return None
    out: dict[str, Any] = {"currency": "CNY", "cache_hit_split": "unknown"}
    for period in ("off_peak", "peak"):
        out[period] = {
            "min_cny": round(sum(float(cost[period]["min_cny"]) for cost in costs), 6),
            "max_cny": round(sum(float(cost[period]["max_cny"]) for cost in costs), 6),
        }
    return out


def summarize_runs(run_dirs: list[Path]) -> dict[str, Any]:
    rows = [_load(path) for path in run_dirs]
    missing: list[str] = []
    if not rows:
        return {"tier": "smoke", "missing": ["没有批次证据"], "sample_size": 0}

    by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_project[str(row.get("project_id") or "")].append(row)

    projects = sorted(by_project)
    if len(projects) < 2:
        missing.append(f"只有 {len(projects)} 个项目，基线需要 2 个")
    for project, project_rows in by_project.items():
        if len(project_rows) != _EXPECTED_BATCHES:
            missing.append(f"项目 {project} 只有 {len(project_rows)} 批")

    prompt_hashes = {str(row.get("prompt_hash") or "") for row in rows}
    models = {str(row.get("model") or "") for row in rows}
    if len(prompt_hashes) != 1 or "" in prompt_hashes:
        missing.append("prompt_hash 不一致或缺失")
    if len(models) != 1 or "" in models:
        missing.append("model 不一致或缺失")
    for project, project_rows in by_project.items():
        input_hashes = {str(row.get("input_hash") or "") for row in project_rows}
        if len(input_hashes) != 1 or "" in input_hashes:
            missing.append(f"项目 {project} 的 input_hash 不一致或缺失")
    for row in rows:
        if row.get("modes") != _EXPECTED_MODES:
            missing.append(f"批次 {row.get('job_id')} 模式不是 {_EXPECTED_MODES}")
        if int(row.get("k") or 0) != 3:
            missing.append(f"批次 {row.get('job_id')} K 不是 3")
        if int(row.get("episode_count") or 0) != _EXPECTED_EPISODES:
            missing.append(f"批次 {row.get('job_id')} 集数不是 {_EXPECTED_EPISODES}")
        if int(row.get("judges") or 0) < 2:
            missing.append(f"批次 {row.get('job_id')} 不是双裁")
        missing.extend(f"批次 {row.get('job_id')}：{item}" for item in row.get("missing") or [])

    sample_size = sum(int(row.get("sample_size") or 0) for row in rows)
    expected_sample_size = len(rows) * 6
    total_tokens = sum(int(row.get("total_tokens") or 0) for row in rows)
    judge1_passed = sum(int((row.get("pass_at_1") or {}).get("judge1_passed") or 0) for row in rows)
    judge1_total = sum(int((row.get("pass_at_1") or {}).get("total") or 0) for row in rows)
    strict_dual = sum(int((row.get("pass_at_1") or {}).get("strict_dual") or 0) for row in rows)
    judge2_passed = sum(int((row.get("pass_at_1") or {}).get("judge2_passed") or 0) for row in rows)
    judge2_total = sum(int((row.get("pass_at_1") or {}).get("judge2_total") or 0) for row in rows)
    failed_plans = max(expected_sample_size - sample_size, 0)
    if failed_plans > _MAX_FAILED_PLANS:
        missing.append(
            f"失败方案 {failed_plans} > {_MAX_FAILED_PLANS}"
            f"（成功 {sample_size}/{expected_sample_size}）"
        )

    tier = "baseline" if not missing else "smoke"
    return {
        "tier": tier,
        "projects": projects,
        "batches": len(rows),
        "expected_sample_size": expected_sample_size,
        "sample_size": sample_size,
        "failed_plans": failed_plans,
        "model": next(iter(models), ""),
        "prompt_hash": next(iter(prompt_hashes), ""),
        "total_tokens": total_tokens,
        "tokens_per_plan": total_tokens // max(sample_size, 1),
        "pass_at_1": {
            "judge1_passed": judge1_passed,
            "total": judge1_total,
            "rate": round(judge1_passed / max(judge1_total, 1), 4),
            "strict_dual": strict_dual,
            "judge2_passed": judge2_passed,
            "judge2_total": judge2_total,
            "judge2_rate": round(judge2_passed / max(judge2_total, 1), 4),
        },
        "hard_violation_rate": _weighted(rows, "hard_violation_rate"),
        "trace_hard_retry_rate": _weighted(rows, "trace_hard_retry_rate"),
        "rewrite_trigger_rate": _weighted(rows, "rewrite_trigger_rate"),
        "failure_stages": [
            f"{row.get('project_name')}/{row.get('job_id')}：{detail}"
            for row in rows
            for detail in (row.get("failure_stages") or [])
        ],
        "cost": _cost_sum(rows),
        "evidence": [str(_run_path(path)) for path in run_dirs],
        "missing": missing,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", required=True, help="批次目录，可重复")
    parser.add_argument("--out", required=True, help="汇总 JSON 路径")
    args = parser.parse_args(argv)
    summary = summarize_runs([Path(path) for path in args.run])
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
