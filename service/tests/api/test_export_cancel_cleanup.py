"""R3-1：导出最终取消竞态与段目录全路径清理。"""

from __future__ import annotations

import sqlite3
import threading
from datetime import date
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


def _capturing_notifier() -> tuple[Notifier, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []
    return Notifier(sent.append), sent


def _logs(sent: list[dict[str, Any]]) -> list[str]:
    return [
        str(note["params"]["message"]) for note in sent if note.get("method") == "log.append"
    ]


def _stub_the_pre_render_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export_api, "_needs_voice", lambda _plan: False)
    monkeypatch.setattr(export_api, "_ensure_voiced", lambda _c, _r, p, **_k: p)
    monkeypatch.setattr(export_api, "_ensure_titles", lambda *_a: None)
    monkeypatch.setattr(export_api, "_verify_tts_by_asr", lambda *_a: None)
    monkeypatch.setattr(export_api, "record_export_result", lambda *_a, **_k: None)


def test_cancel_after_render_moves_the_finished_film_to_trash(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真渲染在返回前已把记录写成 completed 并落了产物，取消闸随后只翻状态——
    成片、旁挂字幕、封面留在盘上。按取消处理的导出不进作品库，而删成片的入口只在
    作品库：不收走就是一条谁也删不掉的成片。收走走删除成片同一条路（.trash 可找回）。"""
    context, export_id, plan_id, plan_data = _seed(memory_db, tmp_path)
    context.notifier, sent = _capturing_notifier()
    plan_row = plans_repo.get(memory_db, plan_id)
    assert plan_row is not None
    out_dir = tmp_path / "outputs" / str(plan_row["project_id"])
    out_dir.mkdir(parents=True)
    film = out_dir / f"film_{export_id[:6]}.mp4"
    srt = film.with_suffix(".srt")
    cover = out_dir / f"{export_id}.jpg"
    cancel = threading.Event()
    _stub_the_pre_render_steps(monkeypatch)

    def render(*_args: Any, **_kwargs: Any) -> Path:
        film.write_bytes(b"film")
        srt.write_text("1\n00:00:02,000 --> 00:00:04,000\n台词\n", encoding="utf-8")
        cover.write_bytes(b"jpg")
        exports_repo.mark_completed(memory_db, export_id, str(film))
        exports_repo.set_cover(memory_db, export_id, str(cover))
        cancel.set()
        return film

    monkeypatch.setattr(export_api, "render_export", render)
    job_id = _run(context, export_id, plan_id, plan_data, cancel)

    trash_dir = tmp_path.resolve() / ".trash" / date.today().isoformat()
    row = exports_repo.get(memory_db, export_id)
    assert row is not None
    assert context.job_store.get(job_id)["status"] == "cancelled"
    assert row["status"] == exports_repo.STATUS_CANCELLED
    assert not film.exists() and not srt.exists() and not cover.exists()
    assert (trash_dir / film.name).read_bytes() == b"film"
    assert (trash_dir / srt.name).is_file() and (trash_dir / cover.name).is_file()
    assert row["output_path"] is None, "界面据此如实显示「成片文件还不在盘上」"
    assert row["cover_path"] is None and row["completed_at"] is None
    assert str(trash_dir / film.name) in "".join(_logs(sent)), "日志要说出成片移去了哪"


def test_cancel_after_render_drops_a_path_whose_file_is_not_on_disk(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """记录指向的成片盘上已经没有：路径不能留着——界面会去加载一个不存在的文件。"""
    context, export_id, plan_id, plan_data = _seed(memory_db, tmp_path)
    context.notifier, sent = _capturing_notifier()
    film = tmp_path / "outputs" / "nowhere.mp4"
    cancel = threading.Event()
    _stub_the_pre_render_steps(monkeypatch)

    def render(*_args: Any, **_kwargs: Any) -> Path:
        exports_repo.mark_completed(memory_db, export_id, str(film))
        cancel.set()
        return film

    monkeypatch.setattr(export_api, "render_export", render)
    _run(context, export_id, plan_id, plan_data, cancel)

    row = exports_repo.get(memory_db, export_id)
    assert row is not None and row["status"] == exports_repo.STATUS_CANCELLED
    assert row["output_path"] is None
    assert not (tmp_path / ".trash").exists(), "没有文件可收就不该建回收站目录"
    assert not any("回收站" in line for line in _logs(sent))


def test_trash_failure_keeps_the_cancel_and_leaves_the_file(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """收产物失败不许改写已落定的取消终态，也不许把文件删掉顶替「收走」：
    文件原地保留、记录上的路径跟着保留（至少还指得过去），并留一条告警。"""
    context, export_id, plan_id, plan_data = _seed(memory_db, tmp_path)
    context.notifier, sent = _capturing_notifier()
    film = tmp_path / "outputs" / "film.mp4"
    film.parent.mkdir(parents=True)
    film.write_bytes(b"film")
    cancel = threading.Event()
    _stub_the_pre_render_steps(monkeypatch)

    def render(*_args: Any, **_kwargs: Any) -> Path:
        exports_repo.mark_completed(memory_db, export_id, str(film))
        cancel.set()
        return film

    def refuse_to_move(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(export_api, "render_export", render)
    monkeypatch.setattr(export_api.shutil, "move", refuse_to_move)
    job_id = _run(context, export_id, plan_id, plan_data, cancel)

    row = exports_repo.get(memory_db, export_id)
    assert row is not None
    assert row["status"] == exports_repo.STATUS_CANCELLED
    assert context.job_store.get(job_id)["status"] == "cancelled"
    assert film.read_bytes() == b"film"
    assert row["output_path"] == str(film)
    assert any("未能移入回收站" in line for line in _logs(sent))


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
