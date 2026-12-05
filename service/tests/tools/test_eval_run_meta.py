"""B1 run 元数据：任一批次可回答四问（什么模型/什么 prompt/多少样本/花了多少）。

分层口径（smoke/baseline/claim）的硬校验是 fail-closed：宁可降回 smoke 重跑，
也不留一个名实不符的"基线"——历史上六批不同 rubric 的"基线"就是这么来的。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tools.eval_plan import _prompt_hash, _write_run_meta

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
    )
    assert meta["model"] == "test-model-x"
    assert len(meta["prompt_hash"]) == 16
    assert len(meta["input_hash"]) == 16
    assert meta["sample_size"] == 9
    assert meta["total_tokens"] == 390_000
    assert meta["pass_at_1"]["rate"] == round(6 / 9, 4)
    assert meta["pass_at_1"]["strict_dual"] == 4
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


def test_input_hash_changes_when_angles_change(
    tmp_path: Path, memory_db: sqlite3.Connection
) -> None:
    """冻结角度文件字节进 hash：换角度就是换输入，hash 必须变。"""
    from tools.eval_plan import _input_hash

    angles_a = tmp_path / "angles_a.json"
    angles_a.write_text('[{"angle": "A"}]', encoding="utf-8")
    angles_b = tmp_path / "angles_b.json"
    angles_b.write_text('[{"angle": "B"}]', encoding="utf-8")
    hash_a = _input_hash(memory_db, "p1", ["full_narration"], 3, angles_a)
    hash_b = _input_hash(memory_db, "p1", ["full_narration"], 3, angles_b)
    assert hash_a != hash_b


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
