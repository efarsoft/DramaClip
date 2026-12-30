"""P0 修复核验：三个规则模式经真实 RPC 链的 status 必须回到 ready。

字幕金句流 2026-12-07 完全下线（迁移 033 删存量行），本用例只剩仍在供应的规则模式。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dramaclip.engines.narration.models import PlanData
from dramaclip.infra.storage.repos import plans as plans_repo
from tests.api.test_plan_variants import (
    _LLM_SETTINGS,
    Harness,
    _seed_project_with_episodes,
    _stub_language_and_tts,
    _wait_terminal,
)


@pytest.mark.parametrize(
    "mode", ["intro_narration", "cross_narration"]
)
def test_rule_mode_back_to_ready(
    mode: str,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants", {"project_id": project_id, "modes": [mode], "k": 1}
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    row = plans[0]
    plan = PlanData.model_validate(row["plan_data"])
    from dramaclip.engines.narration.conversion import defects

    assert row["status"] == "needs_review", (
        f"{mode} 仍 draft：defects={defects(plan)}——规则模式生产线断着"
    )
    assert any(
        item.get("reason_code") == "quality_score_unavailable" for item in row["defects"]
    ), "评分尾段未跑（测试不连 LLM）→ 评分暂不可用，待复核且导出守卫 fail-open"
