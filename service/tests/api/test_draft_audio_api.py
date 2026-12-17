"""narration.draft_audio 的接口层：参数透传、旧库/坏方案报错、失败原因原样带出。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import draft_audio as draft_api
from dramaclip.engines.narration import draft as draft_engine
from dramaclip.transport.rpc import RpcDomainError


def _context(tmp_path: Path, conn: Any) -> Any:
    return SimpleNamespace(
        conn=conn,
        settings={"tts.engine": "audiocpp", "tts.voice": "zf_xiaoxiao"},
        work_dir=tmp_path / "work",
        data_dir=tmp_path / "data",
        notifier=SimpleNamespace(log=lambda *_args: None),
    )


def _plan_row(project_id: str = "proj-1") -> dict[str, Any]:
    plan = {
        "mode": "dialogue_narration",
        "timeline": [],
        "narration_texts": [
            {"id": "n0", "text": "第一段"},
            {"id": "n1", "text": "第二段"},
        ],
    }
    return {"id": "p1", "project_id": project_id, "plan_data": json.dumps(plan)}


def test_draft_audio_passes_only_ids_and_engine_override(
    tmp_path: Path, memory_db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_synth(
        plan: Any, settings: dict[str, str], work_dir: Path, *_args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        seen["ids"] = [item.id for item in plan.narration_texts]
        seen["only"] = kwargs.get("only_ids")
        seen["engine"] = settings.get(draft_engine.DRAFT_ENGINE_SETTING)
        seen["work_dir"] = work_dir
        return {"engine": "edge", "items": [], "total_s": 0.1}

    monkeypatch.setattr(draft_api.plans_repo, "get", lambda *_a, **_k: _plan_row())
    monkeypatch.setattr(draft_api.draft_engine, "synthesize_draft_audio", fake_synth)

    result = draft_api.draft_audio(
        _context(tmp_path, memory_db),
        {"plan_id": "p1", "narration_ids": ["n1"], "engine": "audiocpp"},
    )

    assert result["engine"] == "edge"
    assert seen["ids"] == ["n0", "n1"]
    assert seen["only"] == ["n1"]
    assert seen["engine"] == "audiocpp"
    assert seen["work_dir"] == tmp_path / "work" / draft_api.DRAFT_DIR


def test_draft_audio_reports_missing_plan(
    tmp_path: Path, memory_db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(draft_api.plans_repo, "get", lambda *_a, **_k: None)
    with pytest.raises(RpcDomainError, match="编排方案不存在"):
        draft_api.draft_audio(_context(tmp_path, memory_db), {"plan_id": "nope"})


def test_draft_audio_maps_engine_failure_to_domain_error(
    tmp_path: Path, memory_db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("草稿配音失败，快引擎全不可用: edge: 全部段落合成失败")

    monkeypatch.setattr(draft_api.plans_repo, "get", lambda *_a, **_k: _plan_row())
    monkeypatch.setattr(draft_api.draft_engine, "synthesize_draft_audio", boom)
    with pytest.raises(RpcDomainError, match="快引擎全不可用"):
        draft_api.draft_audio(_context(tmp_path, memory_db), {"plan_id": "p1"})
