"""export.quick_cut RPC：薄入口的参数校验、项目归属与一键受理。

选择/去重/音色的分支逻辑在 tests/flows/test_quick_cut.py 覆盖；这里只钉
RPC 边界：方法已注册、入参非法返回域错误、跨项目方案按不存在拒绝、可导出
方案真正建出导出任务，未就绪方案不产生导出记录。
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest
from tests.conftest import register_job_executor


def _harness(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache" / "analysis",
        settings={},
        notifier=Notifier(lambda _m: None),
        executor=register_job_executor(ThreadPoolExecutor(max_workers=2)),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
    )
    router = Router()
    export_api.register(router, context)  # type: ignore[arg-type]
    return SimpleNamespace(context=context, router=router)


def _dispatch(harness: SimpleNamespace, params: dict[str, Any]) -> Any:
    return harness.router.dispatch(
        RpcRequest(id="export.quick_cut", method="export.quick_cut", params=params)
    )


def _voiced_plan() -> PlanData:
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=1.25, audio="ducked", narration_id="n1"
            )
        ],
        narration_texts=[NarrationText(id="n1", text="第一段解说", duration=1.25)],
    )


def _seed_plan(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    project_id: str | None = None,
    status: str = "ready",
) -> tuple[str, str]:
    if project_id is None:
        project_id = str(projects_repo.create(conn, "一键剧", str(tmp_path))["id"])
    plan = _voiced_plan()
    plan_id = str(
        plans_repo.create(
            conn,
            project_id,
            plan.mode,
            ["ep1"],
            plan.model_dump(),
            status=status,
        )["id"]
    )
    return project_id, plan_id


def test_quick_cut_submits_exportable_plan(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    project_id, plan_id = _seed_plan(memory_db, tmp_path)
    harness = _harness(memory_db, tmp_path)

    response = _dispatch(harness, {"project_id": project_id, "plan_ids": [plan_id]})

    assert response.error is None, response.error
    result = response.result
    assert result["selected"] == plan_id
    assert len(result["exports"]) == 1
    entry = result["exports"][0]
    assert entry["plan_id"] == plan_id and entry["export_id"] and entry["job_id"]
    assert result["rejected"] == [] and result["deduped"] is False
    assert len(exports_repo.list_by_project(memory_db, project_id)) == 1


def test_quick_cut_rejects_empty_params(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    harness = _harness(memory_db, tmp_path)

    missing_project = _dispatch(harness, {"plan_ids": ["x"]})
    missing_plans = _dispatch(harness, {"project_id": "p", "plan_ids": []})

    assert missing_project.error is not None
    assert missing_plans.error is not None


def test_quick_cut_cross_project_plan_is_not_found(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _owner_id, plan_id = _seed_plan(memory_db, tmp_path)
    other_id = str(projects_repo.create(memory_db, "另一个剧", str(tmp_path / "b"))["id"])
    harness = _harness(memory_db, tmp_path)

    response = _dispatch(harness, {"project_id": other_id, "plan_ids": [plan_id]})

    assert response.error is None, response.error
    result = response.result
    assert result["selected"] is None and result["exports"] == []
    assert result["rejected"][0]["reason_code"] == "plan_not_found"
    assert exports_repo.list_by_project(memory_db, other_id) == []


def test_quick_cut_unready_plan_creates_no_export(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    submit_calls = 0

    def _fake_submit(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal submit_calls
        submit_calls += 1
        return {"exports": [], "rejected": []}

    monkeypatch.setattr(export_api, "submit", _fake_submit)
    project_id, plan_id = _seed_plan(memory_db, tmp_path, status="draft")
    harness = _harness(memory_db, tmp_path)

    response = _dispatch(harness, {"project_id": project_id, "plan_ids": [plan_id]})

    assert response.error is None, response.error
    result = response.result
    assert result["selected"] is None
    assert result["rejected"][0]["reason_code"] == "plan_not_ready"
    assert submit_calls == 0
    assert exports_repo.list_by_project(memory_db, project_id) == []
