"""character_resolve_flow：扫描 ASR 落建议、重跑不覆盖用户裁决。"""

from __future__ import annotations

import json
import types

import pytest

from dramaclip.flows import character_resolve_flow
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo

NOW = 1_700_000_000_000


def _project(conn, project_id: str = "p1") -> None:
    conn.execute(
        "INSERT INTO projects (id, name, source_path, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'ready', ?, ?)",
        (project_id, "测试剧", f"/src/{project_id}", NOW, NOW),
    )


def _episode(conn, episode_id: str, number: int, segments: list[dict]) -> None:
    conn.execute(
        "INSERT INTO episodes (id, project_id, episode_number, source_path, status, created_at)"
        " VALUES (?, 'p1', ?, ?, 'done', ?)",
        (episode_id, number, f"/src/{number}.mp4", NOW),
    )
    conn.execute(
        "INSERT INTO episode_analysis (id, episode_id, asr_segments, analyzed_at)"
        " VALUES (?, ?, ?, ?)",
        (f"a-{episode_id}", episode_id, json.dumps(segments, ensure_ascii=False), NOW),
    )
    conn.commit()


def _caller_replier_lines(turns: int = 3) -> list[dict]:
    lines: list[dict] = []
    for turn in range(turns):
        base = turn * 4.0
        lines.append(
            {"speaker": "S01", "text": "子瑶，你听我解释。", "start": base, "end": base + 1.5}
        )
        lines.append(
            {
                "speaker": "S02",
                "text": f"我不听，第{turn}次。",
                "start": base + 2.0,
                "end": base + 3.5,
            }
        )
    return lines


def _ctx(conn):
    return types.SimpleNamespace(conn=conn)


def test_resolve_persists_vocative_suggestion(memory_db) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())

    result = character_resolve_flow.resolve(_ctx(memory_db), "p1")

    assert result["episodes_scanned"] == 1
    assert result["generated"] == 1
    pending = result["suggestions"]
    assert len(pending) == 1
    item = pending[0]
    assert item["speaker_key"] == "1|S02"
    assert item["episode_id"] == "e1"
    assert item["name"] == "子瑶"
    assert item["status"] == "pending"
    assert item["vocative_replies"] == 3
    assert item["evidence"] and item["evidence"][0]["kind"] == "vocative_reply"


def test_rerun_keeps_adopted_and_dismissed_decisions(memory_db) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())
    ctx = _ctx(memory_db)

    first = character_resolve_flow.resolve(ctx, "p1")
    key = first["suggestions"][0]["speaker_key"]
    suggestions_repo.set_status(memory_db, "p1", [key], suggestions_repo.ADOPTED)

    # 重跑：pending 被清空重建，但已采纳行不被顶回 pending。
    second = character_resolve_flow.resolve(ctx, "p1")
    assert second["suggestions"] == []

    all_rows = suggestions_repo.list_by_project(memory_db, "p1")
    assert len(all_rows) == 1
    assert all_rows[0]["speaker_key"] == key
    assert all_rows[0]["status"] == "adopted"
    assert all_rows[0]["name"] == "子瑶"


def test_episode_without_asr_produces_nothing(memory_db) -> None:
    _project(memory_db)
    memory_db.execute(
        "INSERT INTO episodes (id, project_id, episode_number, source_path, status, created_at)"
        " VALUES ('e-empty', 'p1', 2, '/src/2.mp4', 'done', ?)",
        (NOW,),
    )
    memory_db.commit()

    result = character_resolve_flow.resolve(_ctx(memory_db), "p1")
    assert result["generated"] == 0
    assert result["episodes_scanned"] == 0
    assert suggestions_repo.list_by_project(memory_db, "p1") == []


def test_resolve_unknown_project_raises(memory_db) -> None:
    with pytest.raises(ValueError):
        character_resolve_flow.resolve(_ctx(memory_db), "missing")
