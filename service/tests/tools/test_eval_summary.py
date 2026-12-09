"""R5-0 多批汇总：同口径才升 baseline，缺证据保持 smoke。"""

from __future__ import annotations

import json
from pathlib import Path

from tools.eval_summary import summarize_runs


def _run(
    path: Path,
    *,
    project: str,
    batch: str,
    input_hash: str,
    sample_size: int = 6,
) -> None:
    path.mkdir(parents=True)
    (path / "run.json").write_text(
        json.dumps({
            "tier": "smoke",
            "project_id": project,
            "project_name": project,
            "job_id": batch,
            "modes": ["full_narration", "cross_narration"],
            "k": 3,
            "episode_count": 10,
            "judges": 2,
            "model": "deepseek-flash",
            "prompt_hash": "same-prompt",
            "input_hash": input_hash,
            "sample_size": sample_size,
            "total_tokens": 60_000,
            "tokens_per_plan": 10_000,
            "pass_at_1": {
                "judge1_passed": 5, "total": 6, "rate": 0.8333, "strict_dual": 4,
                "judge2_passed": 5, "judge2_total": 6, "judge2_rate": 0.8333,
            },
            "hard_violation_rate": 0.0,
            "rewrite_trigger_rate": 0.0,
            "failure_stages": [],
            "cost": {
                "off_peak": {"min_cny": 0.3, "max_cny": 0.4},
                "peak": {"min_cny": 0.6, "max_cny": 0.8},
            },
            "missing": [],
        }),
        encoding="utf-8",
    )


def test_summary_is_baseline_only_with_two_projects_three_batches_each(
    tmp_path: Path,
) -> None:
    runs: list[Path] = []
    for project in ("a", "b"):
        for index in range(1, 4):
            path = tmp_path / project / f"b{index}"
            _run(
                path,
                project=project,
                batch=f"{project}-{index}",
                input_hash=f"{project}-input",
            )
            runs.append(path)

    summary = summarize_runs(runs)

    assert summary["tier"] == "baseline"
    assert summary["expected_sample_size"] == 36
    assert summary["sample_size"] == 36
    assert summary["failed_plans"] == 0
    assert summary["total_tokens"] == 360_000
    assert summary["tokens_per_plan"] == 10_000
    assert summary["pass_at_1"]["judge2_passed"] == 30
    assert summary["pass_at_1"]["judge2_total"] == 36
    assert summary["projects"] == ["a", "b"]


def test_summary_stays_smoke_when_project_batches_missing(tmp_path: Path) -> None:
    for index in range(1, 4):
        _run(tmp_path / "a" / f"b{index}", project="a", batch=f"a-{index}", input_hash="a-input")
    _run(tmp_path / "b" / "b1", project="b", batch="b-1", input_hash="b-input")

    runs = [tmp_path / "a" / f"b{index}" for index in range(1, 4)]
    runs.append(tmp_path / "b" / "b1")
    summary = summarize_runs(runs)

    assert summary["tier"] == "smoke"
    assert "项目 b 只有 1 批" in summary["missing"]


def test_summary_allows_at_most_one_failed_plan(tmp_path: Path) -> None:
    runs: list[Path] = []
    for project in ("a", "b"):
        for index in range(1, 4):
            path = tmp_path / project / f"b{index}"
            _run(
                path,
                project=project,
                batch=f"{project}-{index}",
                input_hash=f"{project}-input",
                sample_size=5 if project == "a" and index == 1 else 6,
            )
            runs.append(path)

    summary = summarize_runs(runs)

    assert summary["tier"] == "baseline"
    assert summary["sample_size"] == 35
    assert summary["failed_plans"] == 1


def test_summary_rejects_two_failed_plans(tmp_path: Path) -> None:
    runs: list[Path] = []
    for project in ("a", "b"):
        for index in range(1, 4):
            path = tmp_path / project / f"b{index}"
            _run(
                path,
                project=project,
                batch=f"{project}-{index}",
                input_hash=f"{project}-input",
                sample_size=5 if project == "a" and index <= 2 else 6,
            )
            runs.append(path)

    summary = summarize_runs(runs)

    assert summary["tier"] == "smoke"
    assert summary["sample_size"] == 34
    assert summary["failed_plans"] == 2
    assert any("失败方案 2 > 1" in item for item in summary["missing"])


def test_summary_rejects_half_failed_baseline(tmp_path: Path) -> None:
    runs: list[Path] = []
    for project in ("a", "b"):
        for index in range(1, 4):
            path = tmp_path / project / f"b{index}"
            _run(
                path,
                project=project,
                batch=f"{project}-{index}",
                input_hash=f"{project}-input",
                sample_size=3,
            )
            runs.append(path)

    summary = summarize_runs(runs)

    assert summary["tier"] == "smoke"
    assert summary["sample_size"] == 18
    assert summary["failed_plans"] == 18
    assert any("失败方案 18 > 1" in item for item in summary["missing"])
