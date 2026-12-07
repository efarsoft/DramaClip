"""标题生成消费 VL hook_strategy：visual_hooks 行带策略后缀，旧帧不带后缀。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import narration as narration_api
from dramaclip.engines.narration import titles as titles_engine
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def test_generate_titles_appends_hook_strategy_suffix(
    monkeypatch: pytest.MonkeyPatch, memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    project_id = str(projects_repo.create(memory_db, "钩子剧", str(tmp_path))["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [{"episode_number": 1, "source_path": str(tmp_path / "e1.mp4"), "duration": 60.0}],
    )
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments="[]",
        scene_data=None,
        audio_features=None,
        visual_track=json.dumps(
            {
                "frames": [
                    {
                        "action": "她当众掀桌",
                        "mood": "决绝",
                        "watch_score": 9,
                        "hook_strategy": "视觉悖论",
                    },
                    {
                        "action": "他低头沉默",
                        "mood": "压抑",
                        "watch_score": 8,
                    },
                ]
            },
            ensure_ascii=False,
        ),
    )
    plan = PlanData(
        mode="full_narration",
        timeline=[TimelineSegment(episode_id=episode_id, start=0.0, end=10.0, audio="ducked")],
    )
    plan_id = str(
        plans_repo.create(memory_db, project_id, "full_narration", [episode_id], plan.model_dump())[
            "id"
        ]
    )
    captured: dict[str, Any] = {}

    def fake_generate(
        _plan: dict[str, Any], _settings: dict[str, str], **kwargs: Any
    ) -> dict[str, Any]:
        captured.update(kwargs)
        return {"titles": ["标题"], "caption": "文案", "tags": ["标签"]}

    monkeypatch.setattr(titles_engine, "generate", fake_generate)
    context = SimpleNamespace(conn=memory_db, settings={}, data_dir=tmp_path)
    result = narration_api.generate_titles(context, {"plan_id": plan_id})  # type: ignore[arg-type]
    assert result["titles"] == ["标题"]
    assert "她当众掀桌 决绝（视觉悖论）" in captured["visual_hooks"]
    assert "他低头沉默 压抑" in captured["visual_hooks"]
    assert all("（无）" not in line for line in captured["visual_hooks"])
