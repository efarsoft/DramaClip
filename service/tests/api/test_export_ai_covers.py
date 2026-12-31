"""AI 备选封面编排：未配置关闭、两版候选、缓存免重复计费、失败降级不挡归档。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

from dramaclip.api import export_ai_covers
from dramaclip.engines.image_gen import cloud as image_cloud
from dramaclip.infra.ffmpeg import cover as ffmpeg_cover
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo

_PNG = b"\x89PNG\r\n\x1a\n fake png"


def _context(db: sqlite3.Connection, tmp_path: Path | None):
    data_dir = tmp_path / "data" if tmp_path is not None else None
    return SimpleNamespace(conn=db, settings={}, notifier=None, data_dir=data_dir)


def _enable_image_gen(db: sqlite3.Connection) -> None:
    created = configs_repo.create(
        db,
        "image_gen",
        "封面模型",
        "https://api.example.com/v1",
        "sk-img-secret",
        "gpt-image-1",
    )
    configs_repo.set_enabled(db, "image_gen", str(created["id"]))


def _seed(db: sqlite3.Connection, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    project_id = projects_repo.create(db, "剧 AI", "D:/shows/ai")["id"]
    plan = plans_repo.create(
        db, project_id, "quick_cut", ["e1"], {"clips": []}, batch_id="batch-1"
    )
    plans_repo.set_titles(
        db,
        plan["id"],
        json.dumps([{"text": "她转身那一刻", "selected": True}], ensure_ascii=False),
    )
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")
    row = {
        "id": "export-ai-1",
        "narration_plan_id": plan["id"],
        "project_id": project_id,
        "output_path": str(film),
    }
    return plan["id"], row


def _stub_frame(monkeypatch: Any) -> None:
    def fake_extract(film: Path, out: Path, **kwargs: Any) -> bool:
        out.write_bytes(b"fake-frame")
        return True

    monkeypatch.setattr(ffmpeg_cover, "extract_cover", fake_extract)


def _stub_compose(
    monkeypatch: Any, *, size: tuple[int, int] = (1080, 1920), ok: bool = True
) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def fake_compose(
        image_path: Path,
        out_path: Path,
        *,
        title: str | None = None,
        font_face: Path | None = None,
        composition_vf: str | None = None,
    ) -> bool:
        seen["title"] = title
        seen["vf"] = composition_vf
        if not ok:
            return False
        Image.new("RGB", size, (20, 30, 40)).save(out_path, format="JPEG")
        return True

    monkeypatch.setattr(ffmpeg_cover, "compose_titled_image", fake_compose)
    return seen


def test_disabled_without_image_gen_config(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _, row = _seed(memory_db, tmp_path)

    def boom(**_kwargs: Any) -> list[bytes]:
        raise AssertionError("未配置时不应调用图片接口")

    monkeypatch.setattr(image_cloud, "edit_image", boom)

    result = export_ai_covers.generate_ai_covers(
        _context(memory_db, tmp_path), row["id"], row
    )

    assert result["status"] == "disabled"
    assert result["candidates"] == []


def test_ready_generates_two_candidates_and_caches(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)
    _stub_frame(monkeypatch)
    seen = _stub_compose(monkeypatch)
    prompts: list[str] = []

    def fake_edit(**_kwargs: Any) -> list[bytes]:
        prompts.append(str(_kwargs["prompt"]))
        return [_PNG]

    monkeypatch.setattr(image_cloud, "edit_image", fake_edit)
    context = _context(memory_db, tmp_path)

    first = export_ai_covers.generate_ai_covers(context, row["id"], row)

    assert first["status"] == "ready"
    assert first["model"] == "gpt-image-1"
    assert first["provider"] == "openai_compatible"
    assert [c["id"] for c in first["candidates"]] == ["clean", "poster"]
    assert len(prompts) == 2
    assert seen["title"] == "她转身那一刻"
    assert "crop=1080:1920" in str(seen["vf"])
    for candidate in first["candidates"]:
        assert candidate["ai_generated"] is True
        assert candidate["model"] == "gpt-image-1"
        assert candidate["prompt"]
        assert candidate["safe_zone"]["pass"] is True
        assert candidate["safe_zone"]["size"] == [1080, 1920]
        assert Path(candidate["path"]).is_file()
    manifest_path = (
        Path(context.data_dir) / "covers" / "exports" / f"{row['id']}.ai_covers.json"
    )
    assert manifest_path.is_file()

    second = export_ai_covers.generate_ai_covers(context, row["id"], row)

    assert second["status"] == "ready"
    assert len(prompts) == 2, "命中缓存不应再次调用计费接口"


def test_single_version_failure_does_not_block_other(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)
    _stub_frame(monkeypatch)
    _stub_compose(monkeypatch)
    calls = {"n": 0}

    def fake_edit(**_kwargs: Any) -> list[bytes]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise image_cloud.ImageGenError("HTTP 429: busy")
        return [_PNG]

    monkeypatch.setattr(image_cloud, "edit_image", fake_edit)

    result = export_ai_covers.generate_ai_covers(
        _context(memory_db, tmp_path), row["id"], row
    )

    assert result["status"] == "ready"
    assert [c["id"] for c in result["candidates"]] == ["poster"]
    assert result["skipped"][0]["id"] == "clean"
    assert "HTTP 429" in result["skipped"][0]["reason"]


def test_safe_zone_failure_marks_skipped_and_caches(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)
    _stub_frame(monkeypatch)
    _stub_compose(monkeypatch, size=(640, 480))
    calls = {"n": 0}

    def fake_edit(**_kwargs: Any) -> list[bytes]:
        calls["n"] += 1
        return [_PNG]

    monkeypatch.setattr(image_cloud, "edit_image", fake_edit)
    context = _context(memory_db, tmp_path)

    result = export_ai_covers.generate_ai_covers(context, row["id"], row)

    assert result["status"] == "skipped"
    assert result["candidates"] == []
    assert len(result["skipped"]) == 2
    assert "安全区" in result["skipped"][0]["reason"]
    assert calls["n"] == 2

    again = export_ai_covers.generate_ai_covers(context, row["id"], row)
    assert again["status"] == "skipped"
    assert calls["n"] == 2, "已落盘的 skipped 清单也应复用，避免反复计费"


def test_compose_false_marks_skipped(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)
    _stub_frame(monkeypatch)
    _stub_compose(monkeypatch, ok=False)
    monkeypatch.setattr(image_cloud, "edit_image", lambda **_kwargs: [_PNG])

    result = export_ai_covers.generate_ai_covers(
        _context(memory_db, tmp_path), row["id"], row
    )

    assert result["status"] == "skipped"
    assert "成图合成失败" in result["skipped"][0]["reason"]


def test_missing_data_dir_skips_without_network(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)

    def boom(**_kwargs: Any) -> list[bytes]:
        raise AssertionError("缺数据目录时不应调用图片接口")

    monkeypatch.setattr(image_cloud, "edit_image", boom)

    result = export_ai_covers.generate_ai_covers(_context(memory_db, None), row["id"], row)

    assert result["status"] == "skipped"
    assert result["reason"] == "缺少数据目录"


def test_missing_reference_frame_skips(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: Any
) -> None:
    _enable_image_gen(memory_db)
    _, row = _seed(memory_db, tmp_path)
    row["output_path"] = str(tmp_path / "missing.mp4")
    monkeypatch.setattr(
        image_cloud,
        "edit_image",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("不应调接口")),
    )

    result = export_ai_covers.generate_ai_covers(
        _context(memory_db, tmp_path), row["id"], row
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "缺少可用参考帧"
