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
    assert payload["ai_covers"]["status"] == "disabled"


def _seed_export(memory_db: sqlite3.Connection, tmp_path, name: str):
    project_id = projects_repo.create(memory_db, name, f"D:/shows/{name}")["id"]
    plan = plans_repo.create(
        memory_db, project_id, "quick_cut", ["e1"], {"clips": []}, batch_id="batch-1"
    )
    export_id = exports_repo.create(memory_db, project_id, plan["id"], "quick_cut")
    film = tmp_path / "film.mp4"
    exports_repo.mark_completed(memory_db, export_id, str(film))
    return project_id, plan, export_id, film


def test_archive_pack_lists_covers_for_all_platforms(
    memory_db: sqlite3.Connection, tmp_path, monkeypatch
) -> None:
    from dramaclip.api import export_covers

    project_id, plan, export_id, film = _seed_export(memory_db, tmp_path, "剧 E")
    base = tmp_path / "cover.jpg"
    base.write_bytes(b"jpg")
    exports_repo.set_cover(memory_db, export_id, str(base))
    crops = {}
    for name in ("视频号", "小红书", "B站"):
        item = tmp_path / f"{name}.jpg"
        item.write_bytes(b"jpg")
        crops[name] = str(item)

    monkeypatch.setattr(
        export_covers,
        "generate_platform_covers",
        lambda context, eid, row: {"ok": True, "covers": crops, "skipped": {}},
    )

    result = publish_archive.archive_pack(
        _context(memory_db),
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
    )

    assert result is not None
    payload = json.loads(result.read_text(encoding="utf-8"))
    covers = payload["covers"]
    assert set(covers) == {"抖音", "视频号", "快手", "小红书", "B站"}
    assert covers["抖音"]["status"] == "ready"
    assert covers["抖音"]["path"] == str(base)
    assert covers["抖音"]["ratio"] == [9, 16]
    assert covers["快手"]["path"] == str(base)
    assert covers["视频号"]["status"] == "ready"
    assert covers["视频号"]["ratio"] == [6, 7]
    assert covers["B站"]["path"] == crops["B站"]


def test_archive_pack_crop_exception_marks_skipped_without_blocking(
    memory_db: sqlite3.Connection, tmp_path, monkeypatch
) -> None:
    from dramaclip.api import export_covers

    project_id, plan, export_id, film = _seed_export(memory_db, tmp_path, "剧 F")
    base = tmp_path / "cover.jpg"
    base.write_bytes(b"jpg")
    exports_repo.set_cover(memory_db, export_id, str(base))

    def boom(context, eid, row):
        raise RuntimeError("ffmpeg 不可用")

    monkeypatch.setattr(export_covers, "generate_platform_covers", boom)

    result = publish_archive.archive_pack(
        _context(memory_db),
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
    )

    assert result is not None
    payload = json.loads(result.read_text(encoding="utf-8"))
    covers = payload["covers"]
    assert covers["抖音"]["status"] == "ready"
    assert covers["视频号"]["status"] == "skipped"
    assert covers["视频号"]["reason"] == "封面重裁失败"
    assert covers["小红书"]["status"] == "skipped"
    assert covers["B站"]["status"] == "skipped"


def test_archive_pack_marks_base_cover_skipped_when_missing(
    memory_db: sqlite3.Connection, tmp_path, monkeypatch
) -> None:
    from dramaclip.api import export_covers

    project_id, plan, export_id, film = _seed_export(memory_db, tmp_path, "剧 G")
    monkeypatch.setattr(
        export_covers,
        "generate_platform_covers",
        lambda context, eid, row: {"ok": True, "covers": {}, "skipped": {"视频号": "截帧失败"}},
    )

    result = publish_archive.archive_pack(
        _context(memory_db),
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
    )

    assert result is not None
    payload = json.loads(result.read_text(encoding="utf-8"))
    covers = payload["covers"]
    assert covers["抖音"]["status"] == "skipped"
    assert covers["抖音"]["reason"] == "基础封面缺失"
    assert covers["快手"]["status"] == "skipped"
    assert covers["视频号"]["status"] == "skipped"
    assert covers["视频号"]["reason"] == "截帧失败"
    assert covers["B站"]["status"] == "skipped"


def test_archive_pack_includes_ai_covers_when_configured(
    memory_db: sqlite3.Connection, tmp_path, monkeypatch
) -> None:
    from PIL import Image

    from dramaclip.engines.image_gen import cloud as image_cloud
    from dramaclip.infra.ffmpeg import cover as ffmpeg_cover
    from dramaclip.infra.storage.repos import engine_configs as configs_repo

    project_id, plan, export_id, film = _seed_export(memory_db, tmp_path, "剧 H")
    film.write_bytes(b"mp4")
    plans_repo.set_titles(
        memory_db,
        plan["id"],
        json.dumps([{"text": "备选封面标题", "selected": True}], ensure_ascii=False),
    )
    created = configs_repo.create(
        memory_db, "image_gen", "封面", "https://api.example.com/v1", "sk-ai", "gpt-image-1"
    )
    configs_repo.set_enabled(memory_db, "image_gen", str(created["id"]))
    monkeypatch.setattr(
        ffmpeg_cover,
        "extract_cover",
        lambda src, out, **kw: (out.write_bytes(b"frame"), True)[1],
    )

    def fake_compose(image_path, out_path, **kwargs):
        Image.new("RGB", (1080, 1920), (0, 0, 0)).save(out_path, format="JPEG")
        return True

    monkeypatch.setattr(ffmpeg_cover, "compose_titled_image", fake_compose)
    monkeypatch.setattr(image_cloud, "edit_image", lambda **kw: [b"png"])
    context = SimpleNamespace(
        conn=memory_db, settings={}, notifier=None, data_dir=tmp_path / "data"
    )

    result = publish_archive.archive_pack(
        context,
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
    )

    assert result is not None
    payload = json.loads(result.read_text(encoding="utf-8"))
    assert payload["ai_covers"]["status"] == "ready"
    assert len(payload["ai_covers"]["candidates"]) == 2


def test_failed_selfcheck_is_not_archived_until_human_accepts(
    memory_db: sqlite3.Connection, tmp_path
) -> None:
    project_id, plan, export_id, film = _seed_export(memory_db, tmp_path, "剧自检红")
    exports_repo.set_selfcheck(
        memory_db,
        export_id,
        json.dumps({"caption_placement": {"pass": False}}),
        "failed",
    )

    skipped = publish_archive.archive_pack(
        _context(memory_db),
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
    )

    assert skipped is None
    assert not film.with_suffix(".publish.json").exists()

    accepted = publish_archive.archive_pack(
        _context(memory_db),
        export_id=export_id,
        plan_id=plan["id"],
        project_id=project_id,
        output_path=str(film),
        include_failed=True,
    )

    assert accepted is not None
    payload = json.loads(accepted.read_text(encoding="utf-8"))
    assert payload["selfcheck_state"] == "failed"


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
