"""变体的卡片 id 流到导出链时必须归到基础模式（0.2.9 C 批消费面 sweep 的回归钉）。

方案行/导出行存的是卡片 id（变体是 ``v_`` 号）。导出链上有两处按**引擎身份**查表：
成片自检的旁白段期望（``EXPECT_NARRATION``：片头解说只要求 1 段）与输出文件名的
模式段。卡片 id 直接查表会落进默认档「多段」——一条正确的片头解说变体会被判成
旁白段不足（本案 2026-12-15 sweep 时实测发现，非假设）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.api import export_audit
from dramaclip.api import export_render as export_render_mod
from dramaclip.engines.exporter import selfcheck
from dramaclip.engines.narration import mode_templates
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier


def _seed(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> tuple[SimpleNamespace, mode_templates.ModeTemplate, str]:
    """项目 + 一条「片头解说变体」方案（卡片 id=变体，引擎身份=片头解说）+ 已完成的导出行。"""
    table, variant = mode_templates.create(
        {}, base="intro_narration", label="片头·悬念加强版", briefs={"brief.intro_hook": "x"}
    )
    project_id = str(projects_repo.create(memory_db, "变体剧", str(tmp_path))["id"])
    plan_data = PlanData(
        mode="intro_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=10.0, audio="narration", narration_id="intro-1"
            )
        ],
        narration_texts=[NarrationText(id="intro-1", text="钩子", brief="x")],
    )
    plans_repo.create(memory_db, project_id, variant.id, ["ep1"], plan_data.model_dump())
    plan_id = str(plans_repo.list_by_project(memory_db, project_id)[0]["id"])
    export_id = exports_repo.create(memory_db, project_id, plan_id, variant.id)
    out_path = tmp_path / "out.mp4"
    out_path.write_bytes(b"x")
    exports_repo.mark_completed(memory_db, export_id, str(out_path))
    sent: list[dict[str, Any]] = []
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={mode_templates.SETTINGS_KEY: mode_templates.dump(table)},
        notifier=Notifier(sent.append),
        sent=sent,
    )
    return context, variant, export_id


def test_card_id_directly_would_misjudge_the_variant() -> None:
    """先钉住「为什么必须归一」：变体号查自检表会落进默认档，1 段旁白的片头解说变体被判不足。"""
    table, variant = mode_templates.create(
        {}, base="intro_narration", label="x", briefs={"brief.intro_hook": "x"}
    )
    assert set(table) == {variant.id}
    assert selfcheck.check_narration(True, variant.id, 1)["pass"] is False
    assert selfcheck.check_narration(True, "intro_narration", 1)["pass"] is True


def test_selfcheck_looks_up_the_base_mode_not_the_card_id(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, variant, export_id = _seed(memory_db, tmp_path)
    seen: dict[str, Any] = {}

    def fake_run(_video: Path, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"silence": {"pass": True}}

    monkeypatch.setattr(export_api.selfcheck, "run", fake_run)
    monkeypatch.setattr(
        export_api.probe, "probe", lambda _p: SimpleNamespace(duration_s=10.0, has_audio=True)
    )
    monkeypatch.setattr(export_api, "_load_plan_data", lambda *_a, **_k: None)
    monkeypatch.setattr(export_api, "_load_film_map", lambda *_a, **_k: None)
    monkeypatch.setattr(export_api, "_film_ending_of", lambda *_a, **_k: (None, []))
    monkeypatch.setattr(export_api.export_sheet, "ensure_sheet", lambda *_a, **_k: None)
    monkeypatch.setattr(export_api.selfcheck, "overall_state", lambda _payload: "pass")

    assert export_api._selfcheck_one(context, export_id) is True  # noqa: SLF001
    assert seen["mode"] == "intro_narration", f"自检拿到了卡片 id {seen['mode']!r}"
    assert variant.id.startswith("t_") and seen["mode"] != variant.id


def test_output_filename_tag_is_the_base_mode(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context, variant, _export_id = _seed(memory_db, tmp_path)
    assert export_render_mod._engine_mode(variant.id, context) == "intro_narration"  # noqa: SLF001
    assert export_render_mod._engine_mode("full_narration", context) == "full_narration"  # noqa: SLF001


def test_silence_probe_treats_a_variant_as_narrated(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, variant, _export_id = _seed(memory_db, tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(
        export_audit, "_run_silencedetect", lambda path: calls.append(path) or ""
    )
    export_audit._probe_silence_quality(context, "x.mp4", variant.id)  # noqa: SLF001
    assert calls == ["x.mp4"], "变体有旁白，静默体检不该被当成零文案模式跳过"
