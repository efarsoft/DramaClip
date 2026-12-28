"""规划链落库：有效增量报告写 increment_json，不混进 plan_data。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import increment as increment_mod
from dramaclip.infra.storage.repos import plans as plans_repo
from tests.api.test_plan_variants import (
    _LLM_SETTINGS,
    Harness,
    _seed_project_with_episodes,
    _stub_language_and_tts,
    _wait_terminal,
)


class _FakeJudge:
    def chat_json(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"thesis": "", "viewpoint_clarity": 2, "units": [], "blind_spots": []}


def test_plan_variants_persists_increment_report(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 3)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(
        {**_LLM_SETTINGS, "narration.increment_level": "advisory"}
    )
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)
    monkeypatch.setattr(
        increment_mod, "client_for", lambda *_args, **_kwargs: _FakeJudge()
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    rows = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    row = rows[0]
    assert isinstance(row["increment"], dict)
    assert row["increment"]["level"] == "advisory"
    assert row["increment"]["status"] == "untested"
    assert "increment" not in row["plan_data"]

    listed = harness.rpc("narration.list_plans", {"project_id": project_id})
    assert listed[0]["increment"]["status"] == "untested"
