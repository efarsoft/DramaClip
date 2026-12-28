"""离线有效增量校准工具：读方案、跑判官、导出复核表。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import increment
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from tools import increment_eval

_NARRATION = "她推门进来，全场安静。这段婚姻本来就是一场交易。其实她要的不是钱，而是认错。"


class _Judge:
    def chat_json(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "thesis": "她要的是一句认错",
            "viewpoint_clarity": 4,
            "units": [
                {
                    "quote": "这段婚姻本来就是一场交易。",
                    "label": "context",
                    "basis": {"type": "pack", "ref": "bg-1"},
                    "note": "行业背景",
                },
                {
                    "quote": "其实她要的不是钱，而是认错。",
                    "label": "thesis",
                    "basis": {"type": "opinion", "ref": ""},
                    "note": "主观点",
                },
            ],
            "blind_spots": [],
        }


def _seed(memory_db) -> str:
    project = projects_repo.create(memory_db, "校准剧", "/tmp/eval")
    project_id = str(project["id"])
    projects_repo.update_settings(
        memory_db,
        project_id,
        {
            "background_pack": {
                "items": [
                    {
                        "id": "bg-1",
                        "type": "industry",
                        "title": "婚姻财产",
                        "content": "婚后出资加名常见争议",
                        "source": "用户资料",
                        "rights": "user_supplied",
                    }
                ]
            }
        },
    )
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=4.0, audio="ducked", narration_id="n1"
            )
        ],
        narration_texts=[NarrationText(id="n1", text=_NARRATION)],
    )
    row = plans_repo.create(memory_db, project_id, plan.mode, ["ep1"], plan.model_dump())
    return str(row["id"])


def test_evaluate_and_write_review_sheet(
    memory_db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_id = _seed(memory_db)
    monkeypatch.setattr(increment, "client_for", lambda *_a, **_k: _Judge())
    reports = increment_eval.evaluate_plans(memory_db, {"llm.base_url": "x"}, limit=5)
    assert len(reports) == 1
    assert reports[0]["plan_id"] == plan_id
    assert reports[0]["increment"]["status"] == "ok"
    assert reports[0]["increment"]["metrics"]["ungrounded_external_claims"] == 0

    reports_path, sheet_path = increment_eval.write_outputs(tmp_path / "out", reports)
    loaded = json.loads(reports_path.read_text(encoding="utf-8"))
    assert loaded[0]["plan_id"] == plan_id
    with sheet_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["plan_id"] == plan_id
    assert rows[0]["judge_status"] == "ok"
    assert rows[0]["human_label"] == ""
    assert rows[0]["narration"] == _NARRATION
    assert (tmp_path / "out" / "README.txt").is_file()


def test_llm_failure_still_produces_untested_row(
    memory_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(memory_db)
    monkeypatch.setattr(
        increment, "client_for", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("down"))
    )
    reports = increment_eval.evaluate_plans(memory_db, {"llm.base_url": "x"})
    assert reports[0]["increment"]["status"] == "untested"
