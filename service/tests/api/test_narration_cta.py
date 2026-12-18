"""set_cta：词表校验 + publish_meta 合并写 + 重生成标题不丢话术选择。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import narration as narration_api
from dramaclip.engines.narration import titles as titles_engine
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import RpcDomainError


def _plan(memory_db: sqlite3.Connection, tmp_path: Path) -> str:
    project_id = str(projects_repo.create(memory_db, "话术剧", str(tmp_path))["id"])
    plans_repo.create(
        memory_db,
        project_id,
        "full_narration",
        [],
        {"mode": "full_narration", "timeline": []},
        status="ready",
    )
    return str(plans_repo.list_by_project(memory_db, project_id)[0]["id"])


def test_set_cta_validates_and_merges(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    plan_id = _plan(memory_db, tmp_path)
    context = SimpleNamespace(conn=memory_db, settings={}, data_dir=tmp_path)
    plans_repo.set_publish_meta(
        memory_db, plan_id, json.dumps({"caption": "钩子", "tags": ["爽剧"]})
    )
    result = narration_api.set_cta(context, {"plan_id": plan_id, "cta_id": "iaa_free"})  # type: ignore[arg-type]
    assert result == {"ok": True, "cta_id": "iaa_free"}
    meta = plans_repo.get(memory_db, plan_id)["publish_meta"]
    assert meta["cta_id"] == "iaa_free"
    assert meta["caption"] == "钩子" and meta["tags"] == ["爽剧"]
    pack = narration_api.publish_pack(context, {"plan_id": plan_id})  # type: ignore[arg-type]
    assert pack["cta_id"] == "iaa_free" and "免费看全集" in pack["caption"]
    narration_api.set_cta(context, {"plan_id": plan_id, "cta_id": None})  # type: ignore[arg-type]
    assert plans_repo.get(memory_db, plan_id)["publish_meta"]["cta_id"] is None


def test_set_cta_rejects_unknown(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    plan_id = _plan(memory_db, tmp_path)
    with pytest.raises(RpcDomainError) as exc_info:
        narration_api.set_cta(  # type: ignore[arg-type]
            SimpleNamespace(conn=memory_db), {"plan_id": plan_id, "cta_id": "bogus"}
        )
    assert exc_info.value.code == -32307


def test_regenerate_titles_keeps_selected_cta(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_id = _plan(memory_db, tmp_path)
    plans_repo.set_publish_meta(
        memory_db, plan_id, json.dumps({"caption": "旧文案", "tags": [], "cta_id": "iaa_free"})
    )

    def fake_generate(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "titles": [{"text": "新标题", "selected": True}],
            "caption": "新文案",
            "tags": ["新标签"],
        }

    monkeypatch.setattr(titles_engine, "generate", fake_generate)
    context = SimpleNamespace(conn=memory_db, settings={}, data_dir=tmp_path)
    narration_api.generate_titles(context, {"plan_id": plan_id})  # type: ignore[arg-type]
    meta = plans_repo.get(memory_db, plan_id)["publish_meta"]
    assert meta["cta_id"] == "iaa_free"
    assert meta["caption"] == "新文案" and meta["tags"] == ["新标签"]


def test_publish_pack_falls_back_to_project_cta(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """① 项目级 CTA 默认：方案没逐条选过时，回退到该剧的 publish.cta_id。"""
    plan_id = _plan(memory_db, tmp_path)
    project_id = str(plans_repo.get(memory_db, plan_id)["project_id"])
    context = SimpleNamespace(conn=memory_db, settings={}, data_dir=tmp_path)
    plans_repo.set_publish_meta(memory_db, plan_id, json.dumps({"caption": "钩子", "tags": []}))
    assert narration_api.publish_pack(context, {"plan_id": plan_id})["cta_id"] is None  # type: ignore[arg-type]

    projects_repo.update_settings(memory_db, project_id, {"publish.cta_id": "paid_suspense"})
    pack = narration_api.publish_pack(context, {"plan_id": plan_id})  # type: ignore[arg-type]
    assert pack["cta_id"] == "paid_suspense" and "解锁全集" in pack["caption"]

    # 逐方案显式选择覆盖剧默认
    narration_api.set_cta(context, {"plan_id": plan_id, "cta_id": "iaa_free"})  # type: ignore[arg-type]
    assert narration_api.publish_pack(context, {"plan_id": plan_id})["cta_id"] == "iaa_free"  # type: ignore[arg-type]

    # 脏剧默认值当未设，不炸、不误挂话术
    plans_repo.set_publish_meta(memory_db, plan_id, json.dumps({"caption": "钩子", "tags": []}))
    projects_repo.update_settings(memory_db, project_id, {"publish.cta_id": "bogus"})
    assert narration_api.publish_pack(context, {"plan_id": plan_id})["cta_id"] is None  # type: ignore[arg-type]
