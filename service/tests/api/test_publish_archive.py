"""发布物料边车：成片旁的 .publish.json 正常归档与失败降级。"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

from dramaclip.api import publish_archive
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _context(db: sqlite3.Connection):
    return SimpleNamespace(conn=db, settings={}, notifier=None)


def test_archive_rows_writes_publish_pack(
    memory_db: sqlite3.Connection, tmp_path
) -> None:
    project_id = projects_repo.create(memory_db, "剧 B", "D:/shows/b")["id"]
    plan = plans_repo.create(
        memory_db, project_id, "quick_cut", ["e1"], {"clips": []}, batch_id="batch-1"
    )
    plans_repo.set_titles(
        memory_db,
        plan["id"],
        json.dumps([{"text": "她转身那一刻", "selected": True}], ensure_ascii=False),
    )
    plans_repo.set_publish_meta(
        memory_db, plan["id"], json.dumps({"caption": "钩子", "tags": ["逆袭"]})
    )
    export_id = exports_repo.create(memory_db, project_id, plan["id"], "quick_cut")
    film = tmp_path / "film.mp4"
    exports_repo.mark_completed(memory_db, export_id, str(film))
    row = exports_repo.get(memory_db, export_id)
    assert row is not None

    archived = publish_archive.archive_rows(_context(memory_db), [row])

    assert archived == [export_id]
    payload = json.loads(film.with_suffix(".publish.json").read_text(encoding="utf-8"))
    assert payload["schema"] == publish_archive.SCHEMA
    assert payload["title"] == "她转身那一刻"
    assert payload["platforms"]["抖音"]["title_fits"] is True


def test_archive_pack_returns_none_when_write_fails(
    memory_db: sqlite3.Connection, tmp_path
) -> None:
    project_id = projects_repo.create(memory_db, "剧 C", "D:/shows/c")["id"]
    plan = plans_repo.create(
        memory_db, project_id, "quick_cut", ["e1"], {"clips": []}, batch_id="batch-1"
    )

    result = publish_archive.archive_pack(
        _context(memory_db),
        export_id="e1",
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(tmp_path / "missing_dir" / "film.mp4"),
    )

    assert result is None
