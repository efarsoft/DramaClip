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


def _pending_row(
    key: str = "1|S02",
    *,
    name: str = "子瑶",
    confidence: str = "high",
    source: str = "rule",
    episode_number: int = 1,
    label: str = "S02",
    **extra,
) -> dict:
    return {
        "speaker_key": key,
        "episode_number": episode_number,
        "label": label,
        "name": name,
        "confidence": confidence,
        "source": source,
        "status": suggestions_repo.PENDING,
        **extra,
    }


def test_auto_adoptable_accepts_high_rule_or_llm_but_not_lower_confidence() -> None:
    chosen, _ = character_resolve_flow._auto_adoptable_keys([_pending_row()], {})
    assert chosen == ["1|S02"]

    llm_high, _ = character_resolve_flow._auto_adoptable_keys(
        [_pending_row(source="llm")], {}
    )
    assert llm_high == ["1|S02"]

    for row in (
        _pending_row(confidence="medium"),
        _pending_row(confidence="low"),
        _pending_row(name=""),
    ):
        keys, _ = character_resolve_flow._auto_adoptable_keys([row], {})
        assert keys == [], "中低置信或空名不能自动落映射"


def test_auto_adoptable_skips_existing_different_name() -> None:
    mapping = {"1|S02": "另一个名字"}
    chosen, _ = character_resolve_flow._auto_adoptable_keys([_pending_row()], mapping)
    assert chosen == [], "已有集号名（自报或人工）与建议不同时不覆盖，留人工裁决"


def test_auto_adoptable_normalizes_existing_alias_before_conflict_check() -> None:
    mapping = {"1|S02": "顾总"}
    aliases = {"顾总": "顾晏辰"}

    chosen, deferred = character_resolve_flow._auto_adoptable_keys(
        [_pending_row(name="顾晏辰")], mapping, aliases
    )

    assert chosen == ["1|S02"]
    assert deferred == []


def test_auto_adoptable_accepts_high_confidence_split_clusters_with_same_name() -> None:
    rows = [
        _pending_row("1|S01", label="S01", name="子瑶"),
        _pending_row("1|S02", label="S02", name="子瑶"),
    ]
    chosen, deferred = character_resolve_flow._auto_adoptable_keys(rows, {})
    assert set(chosen) == {"1|S01", "1|S02"}
    assert deferred == []


def test_auto_adoptable_accepts_single_llm_high_without_manual_anchor() -> None:
    single = _pending_row("3|S02", episode_number=3, source="llm", name="陈岩")
    chosen, deferred = character_resolve_flow._auto_adoptable_keys([single], {})
    assert chosen == ["3|S02"]
    assert deferred == []

    recurring = [
        _pending_row("2|S01", episode_number=2, label="S01", source="llm", name="陈岩"),
        _pending_row("3|S02", episode_number=3, label="S02", source="llm", name="陈岩"),
    ]
    chosen, _ = character_resolve_flow._auto_adoptable_keys(recurring, {})
    assert set(chosen) == {"2|S01", "3|S02"}


def test_auto_adoptable_does_not_let_medium_duplicate_block_high_row() -> None:
    rows = [
        _pending_row(
            "1|S03",
            label="S03",
            source="llm",
            name="周大强",
            vocative_replies=1,
        ),
        _pending_row(
            "1|S04",
            label="S04",
            source="llm",
            confidence="medium",
            score=2,
            name="周大强",
        ),
    ]
    chosen, deferred = character_resolve_flow._auto_adoptable_keys(rows, {})
    assert chosen == ["1|S03"]
    assert deferred == []


def test_adopt_auto_candidates_is_idempotent(memory_db) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())
    ctx = _ctx(memory_db)
    character_resolve_flow.resolve(ctx, "p1")

    first = character_resolve_flow.adopt_auto_candidates(ctx, "p1")
    second = character_resolve_flow.adopt_auto_candidates(ctx, "p1")

    assert first["auto_adopted"] == 1
    assert first["adopted_keys"] == ["1|S02"]
    assert second["auto_adopted"] == 0
    assert second["adopted_keys"] == []
    mapping = json.loads(
        memory_db.execute(
            "SELECT settings FROM projects WHERE id='p1'"
        ).fetchone()[0]
    )
    assert json.loads(mapping["speaker.mapping"]) == {"1|S02": "子瑶"}
    row = suggestions_repo.get(memory_db, "p1", "1|S02")
    assert row is not None and row["status"] == suggestions_repo.ADOPTED


def test_remember_aliases_skips_conflicting_common_appellation(memory_db) -> None:
    _project(memory_db)

    character_resolve_flow._remember_aliases(
        _ctx(memory_db),
        "p1",
        [
            {"name": "王妈", "aliases": ["妈"]},
            {"name": "苏婉清", "aliases": ["妈"]},
        ],
    )

    raw = memory_db.execute(
        "SELECT settings FROM projects WHERE id='p1'"
    ).fetchone()[0]
    assert "character.aliases" not in json.loads(raw)


def test_adopt_auto_candidates_writes_canonical_alias_name(memory_db) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())
    memory_db.execute(
        "UPDATE projects SET settings=? WHERE id='p1'",
        (
            json.dumps(
                {"character.aliases": json.dumps({"子瑶": "顾子瑶"})},
                ensure_ascii=False,
            ),
        ),
    )
    memory_db.commit()
    suggestions_repo.replace_pending(
        memory_db,
        "p1",
        [{**_pending_row(), "episode_id": "e1"}],
    )

    result = character_resolve_flow.adopt_auto_candidates(_ctx(memory_db), "p1")

    assert result["auto_adopted"] == 1
    settings = json.loads(
        memory_db.execute(
            "SELECT settings FROM projects WHERE id='p1'"
        ).fetchone()[0]
    )
    assert json.loads(settings["speaker.mapping"]) == {"1|S02": "顾子瑶"}


def test_auto_settle_adopts_recurring_llm_high(memory_db, monkeypatch) -> None:
    _project(memory_db)
    for episode_id, number in (("e1", 1), ("e2", 2)):
        _episode(
            memory_db,
            episode_id,
            number,
            [{"speaker": "S09", "text": "环境声台词", "start": 0.0, "end": 1.0}],
        )

    ctx = _ctx(memory_db)
    monkeypatch.setattr(
        character_resolve_flow.llm_client, "is_configured", lambda _settings: True
    )

    def _fake_ai_resolve(context, project_id):
        suggestions_repo.replace_pending(
            memory_db,
            project_id,
            [
                {
                    "episode_id": "e1",
                    "episode_number": 1,
                    "speaker_key": "1|S01",
                    "label": "S01",
                    "name": "陈岩",
                    "confidence": "high",
                    "score": 3,
                    "source": "llm",
                },
                {
                    "episode_id": "e2",
                    "episode_number": 2,
                    "speaker_key": "2|S02",
                    "label": "S02",
                    "name": "陈岩",
                    "confidence": "high",
                    "score": 3,
                    "source": "llm",
                },
            ],
        )
        return {"generated": 2}

    monkeypatch.setattr(character_resolve_flow, "resolve_ai", _fake_ai_resolve)

    result = character_resolve_flow.auto_settle(ctx, "p1", run_ai=True)

    assert result["ai"] == "ok"
    assert result["auto_adopted"] == 2
    mapping = json.loads(
        json.loads(
            memory_db.execute(
                "SELECT settings FROM projects WHERE id='p1'"
            ).fetchone()[0]
        )["speaker.mapping"]
    )
    assert mapping == {"1|S01": "陈岩", "2|S02": "陈岩"}
    statuses = {
        row["speaker_key"]: row["status"]
        for row in suggestions_repo.list_by_project(memory_db, "p1")
    }
    assert statuses == {"1|S01": "adopted", "2|S02": "adopted"}

def test_auto_settle_adopts_high_rule_and_skips_unconfigured_ai(memory_db) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())
    ctx = _ctx(memory_db)

    result = character_resolve_flow.auto_settle(ctx, "p1", run_ai=True)

    assert result["ai"] == "unconfigured", "未配置大模型时静默跳过 AI，不抛错"
    assert result["auto_adopted"] == 1
    assert result["adopted_keys"] == ["1|S02"]

    mapping = json.loads(
        memory_db.execute(
            "SELECT settings FROM projects WHERE id='p1'"
        ).fetchone()[0]
    )
    assert mapping["speaker.mapping"]
    assert json.loads(mapping["speaker.mapping"])["1|S02"] == "子瑶"
    rows = suggestions_repo.list_by_project(memory_db, "p1")
    assert rows[0]["status"] == suggestions_repo.ADOPTED


def test_auto_settle_respects_ai_switch(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _caller_replier_lines())
    ctx = _ctx(memory_db)

    def _boom(*_a, **_k):  # pragma: no cover - 开关关闭时绝不能调用
        raise AssertionError("AI 消解被关闭时不应调用 resolve_ai")

    monkeypatch.setattr(character_resolve_flow, "resolve_ai", _boom)
    result = character_resolve_flow.auto_settle(ctx, "p1", run_ai=False)
    assert result["ai"] == "off"
    assert result["auto_adopted"] == 1
