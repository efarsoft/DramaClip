"""B1 run 元数据：任一批次可回答四问（什么模型/什么 prompt/多少样本/花了多少）。

分层口径（smoke/baseline/claim）的硬校验是 fail-closed：宁可降回 smoke 重跑，
也不留一个名实不符的"基线"——历史上六批不同 rubric 的"基线"就是这么来的。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tools.eval_plan import (
    _cost_range,
    _episode_inputs,
    _filter_retells_for_batch,
    _input_hash,
    _prompt_hash,
    _resume_job_id,
    _trace_quality_metrics,
    _usage_summary,
    _write_resume_meta,
    _write_run_meta,
)

# SPECS 里登记的全部提示词 key（至少有一批登记项，hash 才有意义）。
_SAMPLE_SETTINGS: dict[str, str] = {"llm.model": "test-model-x", "llm.base_url": "http://x"}


def test_prompt_hash_stable_and_override_sensitive() -> None:
    """同一 settings 两次 hash 相同；提示词覆盖一变 hash 必变。"""
    from dramaclip.engines import llm_prompts

    spec_key = llm_prompts.SPECS[0].key
    base = _prompt_hash(_SAMPLE_SETTINGS)
    again = _prompt_hash(_SAMPLE_SETTINGS)
    assert base == again, "同输入两次 hash 必须一致"

    overridden = dict(_SAMPLE_SETTINGS)
    overridden[spec_key] = "完全不同的一段提示词"
    assert _prompt_hash(overridden) != base, "提示词覆盖必须改变 hash"


def test_write_run_meta_answers_four_questions(
    tmp_path: Path, memory_db: sqlite3.Connection
) -> None:
    """字段齐全：model/prompt_hash/input_hash/sample_size/cost/pass@1 全部可读。"""
    angles = tmp_path / "angles.json"
    angles.write_text("[]", encoding="utf-8")
    meta = _write_run_meta(
        tmp_path,
        conn=memory_db,
        tier="smoke",
        job_id="job-1",
        project_id="p1",
        project_name="测试剧",
        modes=["full_narration"],
        k=3,
        judges=2,
        judge2_temp=0.3,
        settings=_SAMPLE_SETTINGS,
        episode_count=10,
        plan_count=9,
        total_tokens=390_000,
        judge1_passed=6,
        judge1_total=9,
        strict_dual=4,
        angles_path=angles,
        episode_limit=10,
    )
    assert meta["model"] == "test-model-x"
    assert len(meta["prompt_hash"]) == 16
    assert len(meta["input_hash"]) == 16
    assert meta["sample_size"] == 9
    assert meta["episode_limit"] == 10
    assert meta["total_tokens"] == 390_000
    assert meta["pass_at_1"]["rate"] == round(6 / 9, 4)
    assert meta["pass_at_1"]["strict_dual"] == 4
    assert meta["pass_at_1"]["judge2_total"] == 0
    # 双裁齐备 + token 有数 + model 有名：四问全答得上，missing 应为空
    assert meta["missing"] == []
    on_disk = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert on_disk["tier"] == "smoke"


def test_write_run_meta_lists_missing_explicitly(
    tmp_path: Path, memory_db: sqlite3.Connection
) -> None:
    """答不上的进 missing 显式列出：单裁、token 缺、无模型名，一个都不假装记得。"""
    angles = tmp_path / "angles.json"
    angles.write_text("[]", encoding="utf-8")
    meta = _write_run_meta(
        tmp_path,
        conn=memory_db,
        tier="smoke",
        job_id="job-2",
        project_id="p1",
        project_name="测试剧",
        modes=["full_narration"],
        k=3,
        judges=1,
        judge2_temp=0.3,
        settings={},
        episode_count=10,
        plan_count=6,
        total_tokens=0,
        judge1_passed=6,
        judge1_total=6,
        strict_dual=0,
        angles_path=angles,
    )
    assert any("judge2" in item for item in meta["missing"])
    assert any("token" in item for item in meta["missing"])
    assert any("llm.model" in item for item in meta["missing"])
    assert meta["pass_at_1"]["strict_dual"] is None


def test_episode_inputs_limit_selects_first_done_episodes(
    memory_db: sqlite3.Connection,
) -> None:
    project_id = "p1"
    memory_db.execute(
        "INSERT INTO projects (id,name,source_path,status,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (project_id, "测试剧", "/tmp", "ready", 1, 1),
    )
    for number in range(1, 5):
        memory_db.execute(
            "INSERT INTO episodes (id,project_id,episode_number,source_path,status,created_at)"
            " VALUES (?,?,?,?,?,?)",
            (f"e{number}", project_id, number, f"/tmp/{number}.mp4", "done", 1),
        )
    memory_db.commit()

    selected = _episode_inputs(memory_db, project_id, episode_limit=2)

    assert [row["episode_number"] for row in selected] == [1, 2]


def test_usage_summary_deduplicates_cumulative_trace_usage(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "a.json").write_text(
        json.dumps({"trace": {"job_id": "j1", "trace_id": "t1", "usage": {
            "prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30,
        }}}),
        encoding="utf-8",
    )
    (logs / "b.json").write_text(
        json.dumps({"trace": {"job_id": "j1", "trace_id": "t1", "usage": {
            "prompt_tokens": 15, "completion_tokens": 25, "total_tokens": 40,
        }}}),
        encoding="utf-8",
    )
    (logs / "c.json").write_text(
        json.dumps({"trace": {"job_id": "j1", "trace_id": "t2", "usage": {
            "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10,
        }}}),
        encoding="utf-8",
    )

    usage = _usage_summary(logs, "j1")

    assert usage["prompt_tokens"] == 20
    assert usage["completion_tokens"] == 30
    assert usage["total_tokens"] == 50


def test_trace_quality_metrics_counts_hard_retry_and_rewrite(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "copy.json").write_text(
        json.dumps({
            "trace": {"job_id": "j1", "mode": "full_narration", "angle": "a", "variant_index": 1},
            "attempts": [{"error": "ValueError: 槽位超长"}],
        }),
        encoding="utf-8",
    )
    (logs / "retell_job_a_1_r2_trace.json").write_text(
        json.dumps({
            "trace": {
                "job_id": "j1", "mode": "full_narration", "angle": "a",
                "variant_index": 1, "prompt_key": "prompt.retell_system",
            },
        }),
        encoding="utf-8",
    )

    metrics = _trace_quality_metrics(logs, "j1", 2)

    assert metrics == {"trace_hard_retry_rate": 0.5, "rewrite_trigger_rate": 0.5}


def test_cost_range_uses_official_deepseek_flash_prices() -> None:
    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000}

    cost = _cost_range(usage, "deepseek-flash")

    assert cost is not None
    assert cost["off_peak"]["min_cny"] == 4.02
    assert cost["off_peak"]["max_cny"] == 5.0
    assert cost["peak"]["min_cny"] == 8.04
    assert cost["peak"]["max_cny"] == 10.0


def test_input_hash_changes_when_angles_change(
    tmp_path: Path, memory_db: sqlite3.Connection
) -> None:
    """冻结角度文件字节进 hash：换角度就是换输入，hash 必须变。"""
    angles_a = tmp_path / "angles_a.json"
    angles_a.write_text('[{"angle": "A"}]', encoding="utf-8")
    angles_b = tmp_path / "angles_b.json"
    angles_b.write_text('[{"angle": "B"}]', encoding="utf-8")
    hash_a = _input_hash(memory_db, "p1", ["full_narration"], 3, angles_a)
    hash_b = _input_hash(memory_db, "p1", ["full_narration"], 3, angles_b)
    assert hash_a != hash_b


def test_resume_uses_output_dir_batch_and_rejects_parameter_drift(tmp_path: Path) -> None:
    _write_resume_meta(
        tmp_path,
        job_id="job-old",
        project_id="p1",
        modes=["full_narration", "cross_narration"],
        k=3,
        episode_limit=10,
    )
    assert _resume_job_id(
        tmp_path,
        project_id="p1",
        modes=["full_narration", "cross_narration"],
        k=3,
        episode_limit=10,
    ) == "job-old"
    with pytest.raises(SystemExit, match="模式不一致"):
        _resume_job_id(
            tmp_path,
            project_id="p1",
            modes=["full_narration"],
            k=3,
            episode_limit=10,
        )


def test_resume_falls_back_to_run_meta_but_never_guesses_latest_batch(
    tmp_path: Path,
) -> None:
    (tmp_path / "run.json").write_text(
        json.dumps(
            {
                "job_id": "job-run",
                "project_id": "p1",
                "modes": ["full_narration"],
                "k": 3,
                "episode_limit": 10,
            }
        ),
        encoding="utf-8",
    )
    assert _resume_job_id(
        tmp_path,
        project_id="p1",
        modes=["full_narration"],
        k=3,
        episode_limit=10,
    ) == "job-run"
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match="拒绝按项目最近批次猜测"):
        _resume_job_id(
            empty,
            project_id="p1",
            modes=["full_narration"],
            k=3,
            episode_limit=10,
        )


def test_resume_filters_retells_from_other_batches() -> None:
    rows = [{"id": "plan-1"}, {"id": "plan-2"}]
    existing = [
        {"plan_id": "plan-1", "judge": 1},
        {"plan_id": "plan-old", "judge": 1},
    ]
    assert _filter_retells_for_batch(rows, existing) == [
        {"plan_id": "plan-1", "judge": 1}
    ]


def test_tier_baseline_hard_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """baseline/claim 的入口硬校验：单裁不许标 baseline，claim 必须附证据引用。"""
    from tools.eval_plan import main

    # 单裁 + baseline → 当场拒绝（在碰库之前就拦）
    with pytest.raises(SystemExit, match="双裁"):
        main(
            [
                "run", "--db", "unused.db", "--project", "p", "--modes", "full_narration",
                "--out", "unused-out", "--judges", "1", "--tier", "baseline",
            ]
        )
    # claim 缺证据引用 → 当场拒绝
    with pytest.raises(SystemExit, match="claim-evidence"):
        main(
            [
                "run", "--db", "unused.db", "--project", "p", "--modes", "full_narration",
                "--out", "unused-out", "--judges", "2", "--tier", "claim",
            ]
        )
