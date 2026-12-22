"""角色命名建议 RPC/采纳闭环：解析 → 采纳写精确集键 → 故事档案立即按名聚合。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import analysis_characters as api
from dramaclip.flows import character_resolve_flow
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo
from dramaclip.infra.storage.repos import story_bible as story_bible_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError


def _caller_replier_segments(turns: int = 3) -> str:
    lines = []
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
    return json.dumps(lines, ensure_ascii=False)


def _project(conn: sqlite3.Connection) -> str:
    project = projects_repo.create(conn, "测试剧", "D:/media/naming-demo")
    project_id = str(project["id"])
    episodes_repo.replace_all(
        conn,
        project_id,
        [
            {
                "episode_number": 1,
                "name": "第1集",
                "source_path": "D:/media/naming-demo/ep1.mp4",
                "duration": 60.0,
                "has_audio": True,
            }
        ],
    )
    episode = episodes_repo.list_by_project(conn, project_id)[0]
    analysis_repo.upsert(
        conn,
        str(episode["id"]),
        asr_segments=_caller_replier_segments(),
        scene_data=None,
        audio_features=None,
        genre="逆袭",
    )
    episodes_repo.mark_done(conn, str(episode["id"]))
    return project_id


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    yield SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(lambda _event: None),
        data_dir=tmp_path,
    )


def test_resolve_list_adopt_writes_episode_key_and_rebuilds_bible(ctx) -> None:
    project_id = _project(ctx.conn)

    resolved = api.resolve(ctx, {"project_id": project_id})
    assert resolved["generated"] == 1
    key = resolved["suggestions"][0]["speaker_key"]
    assert key == "1|S02"

    result = api.adopt(ctx, {"project_id": project_id, "keys": [key]})
    assert result["count"] == 1
    assert result["adopted"][0]["name"] == "子瑶"
    assert result["bible"]["rebuilt"] is True, result["bible"].get("error")

    settings = projects_repo.get_settings(ctx.conn, project_id)
    mapping = json.loads(settings[character_resolve_flow.SPEAKER_MAPPING_KEY])
    # 只写精确集号键，绝不写裸 S02 跨集覆盖。
    assert mapping == {"1|S02": "子瑶"}

    stored = suggestions_repo.list_by_project(ctx.conn, project_id)
    assert stored[0]["status"] == "adopted"

    bible = story_bible_repo.get(ctx.conn, project_id)
    assert bible is not None
    names = {
        str(character.get("canonical"))
        for character in bible["payload"].get("characters", [])
    }
    assert "子瑶" in names


def test_dismiss_does_not_write_mapping(ctx) -> None:
    project_id = _project(ctx.conn)
    resolved = api.resolve(ctx, {"project_id": project_id})
    key = resolved["suggestions"][0]["speaker_key"]

    result = api.dismiss(ctx, {"project_id": project_id, "keys": [key]})
    assert result["dismissed"] == 1
    assert result["pending"] == []

    settings = projects_repo.get_settings(ctx.conn, project_id)
    assert not settings.get(character_resolve_flow.SPEAKER_MAPPING_KEY)
    assert (
        suggestions_repo.list_by_project(ctx.conn, project_id, status="dismissed")[0][
            "speaker_key"
        ]
        == key
    )


def test_adopt_without_keys_is_invalid_params(ctx) -> None:
    project_id = _project(ctx.conn)
    api.resolve(ctx, {"project_id": project_id})
    with pytest.raises(RpcDomainError) as exc:
        api.adopt(ctx, {"project_id": project_id})
    assert exc.value.code == -32207


def test_unknown_project_returns_not_found(ctx) -> None:
    with pytest.raises(RpcDomainError) as exc:
        api.resolve(ctx, {"project_id": "missing"})
    assert exc.value.code == -32101


def test_merge_warning_flags_two_labels_same_name_in_episode() -> None:
    warnings = character_resolve_flow._merge_warnings(
        {1: {"S01": "子瑶", "S02": "子瑶"}}
    )
    assert warnings and "都会叫「子瑶」" in warnings[0]
