"""R3-1：导出最终取消竞态与段目录全路径清理。"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.engines.narration.models import PlanData
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier


def _seed(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> tuple[SimpleNamespace, str, str, PlanData]:
    project_id = str(projects_repo.create(memory_db, "取消剧", str(tmp_path))["id"])
    plan_data = PlanData(mode="raw_clip")
    plan_id = str(
        plans_repo.create(
            memory_db, project_id, "raw_clip", [], plan_data.model_dump(), status="ready"
        )["id"]
    )
    export_id = exports_repo.create(memory_db, project_id, plan_id, "raw_clip")
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda _message: None),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
    )
    return context, export_id, plan_id, plan_data


def _run(
    context: SimpleNamespace,
    export_id: str,
    plan_id: str,
    plan_data: PlanData,
    cancel: threading.Event,
) -> str:
    job_id = context.job_store.create("export", ref_id=export_id)
    context.cancel_events[job_id] = cancel
    plan_row = plans_repo.get(context.conn, plan_id)
    assert plan_row is not None
    export_api._run_export(  # noqa: SLF001
        context,  # type: ignore[arg-type]
        job_id,
        export_api.ExportRun(
            export_id=export_id,
            project_id=str(plan_row["project_id"]),
            plan_row=plan_row,
            plan_data=plan_data,
            cancel_event=cancel,
        ),
    )
    return job_id


def _segment_dir(context: SimpleNamespace, export_id: str) -> Path:
    work = context.work_dir / "export" / export_id
    work.mkdir(parents=True, exist_ok=True)
    (work / "seg_0000.mp4").write_bytes(b"segment")
    (work / "concat.concat.txt").write_text("concat", encoding="utf-8")
    (work / "keep.sig").write_text("signature", encoding="utf-8")
    return work


def test_cancel_after_render_does_not_mark_completed(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, export_id, plan_id, plan_data = _seed(memory_db, tmp_path)
    cancel = threading.Event()
    monkeypatch.setattr(export_api, "_needs_voice", lambda _plan: False)
    monkeypatch.setattr(export_api, "_ensure_voiced", lambda _c, _r, p, **_k: p)
    monkeypatch.setattr(export_api, "_ensure_titles", lambda *_a: None)
    monkeypatch.setattr(export_api, "_verify_tts_by_asr", lambda *_a: None)
    monkeypatch.setattr(export_api, "record_export_result", lambda *_a, **_k: None)

    def render(*_args: Any, **_kwargs: Any) -> Path:
        cancel.set()
        return tmp_path / "film.mp4"

    monkeypatch.setattr(export_api, "render_export", render)
    job_id = _run(context, export_id, plan_id, plan_data, cancel)

    assert context.job_store.get(job_id)["status"] == "cancelled"
    assert exports_repo.get(memory_db, export_id)["status"] == exports_repo.STATUS_CANCELLED


@pytest.mark.parametrize("cancel", [False, True])
def test_segment_cleanup_runs_on_failure_and_cancel(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cancel: bool,
) -> None:
    context, export_id, plan_id, plan_data = _seed(memory_db, tmp_path)
    work = _segment_dir(context, export_id)
    event = threading.Event()
    monkeypatch.setattr(export_api, "_needs_voice", lambda _plan: False)
    monkeypatch.setattr(export_api, "_ensure_voiced", lambda _c, _r, p, **_k: p)
    monkeypatch.setattr(export_api, "_ensure_titles", lambda *_a: None)
    monkeypatch.setattr(export_api, "_verify_tts_by_asr", lambda *_a: None)
    monkeypatch.setattr(export_api, "record_export_result", lambda *_a, **_k: None)

    def fail(*_args: Any, **_kwargs: Any) -> Path:
        if cancel:
            event.set()
        raise RuntimeError("渲染失败")

    monkeypatch.setattr(export_api, "render_export", fail)
    job_id = _run(context, export_id, plan_id, plan_data, event)

    expected = "cancelled" if cancel else "failed"
    assert context.job_store.get(job_id)["status"] == expected
    assert not (work / "seg_0000.mp4").exists()
    assert not (work / "concat.concat.txt").exists()
    assert (work / "keep.sig").exists(), "签名文件供断点续跑，必须保留"
