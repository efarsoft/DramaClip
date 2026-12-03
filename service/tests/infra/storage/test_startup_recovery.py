"""Cross-table startup recovery contracts."""

from __future__ import annotations

import sqlite3

from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import prescreen as prescreen_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def test_startup_recovery_returns_interrupted_pipeline_to_retryable_states(
    memory_db: sqlite3.Connection,
) -> None:
    project = projects_repo.create(memory_db, "恢复测试", "/recovery")
    project_id = str(project["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [
            {"episode_number": 1, "source_path": "/recovery/1.mp4", "duration": 1.0},
            {"episode_number": 2, "source_path": "/recovery/2.mp4", "duration": 1.0},
        ],
    )
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    with_prescreen = str(episodes[0]["id"])
    without_prescreen = str(episodes[1]["id"])
    prescreen_repo.upsert(
        memory_db,
        with_prescreen,
        audio_peak_density=0.1,
        scene_cut_density=0.2,
        voice_activity_ratio=0.3,
        motion_intensity=0.4,
        prescreen_score=0.5,
        recommended=True,
    )
    memory_db.execute(
        "UPDATE episodes SET status = 'analyzing' WHERE id IN (?, ?)",
        (with_prescreen, without_prescreen),
    )
    projects_repo.set_status(memory_db, project_id, "analyzing")

    plan_id = "plan-recovery"
    memory_db.execute(
        "INSERT INTO narration_plans "
        "(id, project_id, narration_mode, episode_ids, plan_data, created_at) "
        "VALUES (?, ?, 'raw_clip', '[]', '{}', 1)",
        (plan_id, project_id),
    )
    export_id = exports_repo.create(memory_db, project_id, plan_id, "raw_clip")
    memory_db.execute(
        "UPDATE export_jobs SET status = 'running', progress = 58 WHERE id = ?",
        (export_id,),
    )
    memory_db.commit()

    store = jobs_mod.JobStore(memory_db)
    analysis_job = store.create("analysis", ref_id=project_id)
    store.mark_running(analysis_job)
    export_job = store.create("export", ref_id=export_id)
    store.mark_running(export_job)

    assert store.sweep_interrupted() == 2
    assert episodes_repo.reset_stale_analyzing(memory_db) == 2
    assert exports_repo.reset_stale_pending(memory_db) == 1
    assert projects_repo.reset_stale_analyzing(memory_db) == 1

    assert store.get(analysis_job)["status"] == "failed"
    assert store.get(export_job)["status"] == "failed"
    restored = {
        row["id"]: row["status"]
        for row in episodes_repo.list_by_project(memory_db, project_id)
    }
    assert restored == {with_prescreen: "prescreened", without_prescreen: "pending"}
    assert projects_repo.get(memory_db, project_id)["status"] == "ready"
    export = exports_repo.get(memory_db, export_id)
    assert export is not None
    assert export["status"] == "failed"
    assert export["progress"] == 58
