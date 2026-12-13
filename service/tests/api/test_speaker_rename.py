"""F 线验收（0.2.8 角色名归一）。

三条纪律各有一组用例守着：①只动称呼、ASR 原文零改动；②只写「集号|标签」集内键，
绝不写裸标签键（跨集覆盖=把两个人并成一个还不报错）；③应用前先给影响。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import analysis_speakers as analysis_api
from dramaclip.engines.analysis.speaker_identity import speaker_key
from dramaclip.flows import speaker_rename_flow, story_bible_flow
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError


def _segments(speakers: list[str], text: str = "台词") -> str:
    return json.dumps(
        [
            {"start": float(i), "end": float(i) + 0.9, "text": f"{text}{i}", "speaker": speaker}
            for i, speaker in enumerate(speakers)
        ],
        ensure_ascii=False,
    )


def _project(
    conn: sqlite3.Connection,
    *,
    speakers: dict[int, list[str]],
    mapping: dict[str, str] | None = None,
) -> str:
    """按「集号 → 每句的说话人」造一集对齐的测试剧；没列的集不分析。"""
    project = projects_repo.create(conn, "测试剧", "D:/media/demo")
    project_id = str(project["id"])
    episodes_repo.replace_all(
        conn,
        project_id,
        [
            {
                "episode_number": number,
                "name": f"第{number}集",
                "source_path": f"D:/media/demo/ep{number}.mp4",
                "duration": 60.0,
                "has_audio": True,
            }
            for number in sorted(speakers)
        ],
    )
    rows = {
        int(row["episode_number"]): row
        for row in episodes_repo.list_by_project(conn, project_id)
    }
    for number, per_line in speakers.items():
        analysis_repo.upsert(
            conn,
            str(rows[number]["id"]),
            asr_segments=_segments(per_line),
            scene_data=None,
            audio_features=None,
            genre="逆袭",
        )
        episodes_repo.mark_done(conn, str(rows[number]["id"]))
    if mapping:
        projects_repo.update_settings(
            conn, project_id, {speaker_rename_flow.SPEAKER_MAPPING_KEY: json.dumps(mapping)}
        )
    return project_id


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    yield SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(lambda _e: None),
        data_dir=tmp_path,
    )


def test_inventory_counts_across_episodes(ctx: SimpleNamespace) -> None:
    """①清单从真分析里数：一个标签跨几集、共多少句，按句数降序。"""
    project_id = _project(
        ctx.conn,
        speakers={1: ["角色A", "角色A", "角色B"], 3: ["角色A", "角色B"]},
    )
    inventory = speaker_rename_flow.inventory(ctx, project_id)
    assert [entry["label"] for entry in inventory] == ["角色A", "角色B"]
    assert inventory[0]["episodes"] == [1, 3]
    assert inventory[0]["sentences"] == 3
    assert inventory[1]["episodes"] == [1, 3]
    assert inventory[0]["current_names"] == []


def test_inventory_skips_unlabelled_and_reads_current_names(ctx: SimpleNamespace) -> None:
    """②没标注的行不是「一个人」；已有集内称呼要回显（裸键也算，旧数据兼容）。"""
    project_id = _project(
        ctx.conn,
        speakers={1: ["角色A", "未标注", ""], 2: ["角色A"]},
        mapping={speaker_key(1, "角色A"): "林晚"},
    )
    inventory = speaker_rename_flow.inventory(ctx, project_id)
    assert [entry["label"] for entry in inventory] == ["角色A"]
    assert inventory[0]["sentences"] == 2
    assert inventory[0]["current_names"] == ["林晚"]


def test_preview_reports_reach_and_override(ctx: SimpleNamespace) -> None:
    """③预览说清代价：跨集几集几句、有几集会被改名。"""
    project_id = _project(
        ctx.conn,
        speakers={1: ["角色A", "角色A"], 2: ["角色A"]},
        mapping={speaker_key(2, "角色A"): "旧名"},
    )
    data = speaker_rename_flow.preview(ctx, project_id, {"角色A": "林晚"})
    row = data["rows"][0]
    assert row["episodes"] == [1, 2]
    assert row["sentences"] == 3
    assert row["overrides"] == 1
    assert data["total_sentences"] == 3
    assert any("旧名" in warning for warning in data["warnings"])


def test_preview_warns_about_absent_alias(ctx: SimpleNamespace) -> None:
    """④手打错一个标签也要说话，不能静默不生效。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A"]})
    data = speaker_rename_flow.preview(ctx, project_id, {"角色Z": "林晚"})
    assert data["rows"][0]["episodes"] == []
    assert data["total_sentences"] == 0
    assert any("都没出现" in warning for warning in data["warnings"])


def test_preview_warns_when_two_people_merge_in_one_episode(ctx: SimpleNamespace) -> None:
    """⑤同一集两个标签叫同一个名字 = 并人，必须提前说（这是最难回滚的一种错）。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A", "角色B"]})
    data = speaker_rename_flow.preview(ctx, project_id, {"角色A": "林晚", "角色B": "林晚"})
    assert any("并成一个" in warning for warning in data["warnings"])


def test_apply_writes_episode_scoped_keys_only_and_keeps_asr_text(
    ctx: SimpleNamespace,
) -> None:
    """⑥只写「集号|标签」，不写裸键；ASR 原文与说话人标签一字不动。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A", "角色A"], 2: ["角色A"]})
    before = [
        json.loads(str(analysis_repo.get(ctx.conn, str(row["id"]))["asr_segments"]))
        for row in episodes_repo.list_by_project(ctx.conn, project_id)
    ]
    result = speaker_rename_flow.apply(ctx, project_id, {"角色A": "林晚"})
    assert result["keys"] == 2
    assert result["episodes"] == [1, 2]

    settings = projects_repo.get_settings(ctx.conn, project_id)
    mapping = json.loads(settings[speaker_rename_flow.SPEAKER_MAPPING_KEY])
    assert mapping == {speaker_key(1, "角色A"): "林晚", speaker_key(2, "角色A"): "林晚"}
    assert "角色A" not in mapping, "写裸标签键会跨集覆盖，等于把不同集的人并成一个"

    table = json.loads(settings[speaker_rename_flow.ALIAS_TABLE_KEY])
    assert table == {"角色A": "林晚"}

    after = [
        json.loads(str(analysis_repo.get(ctx.conn, str(row["id"]))["asr_segments"]))
        for row in episodes_repo.list_by_project(ctx.conn, project_id)
    ]
    assert after == before, "字幕是证据：改名不许碰 asr_segments"


def test_apply_raises_when_nothing_matched(ctx: SimpleNamespace) -> None:
    """⑦一条都没命中就没有可改的称呼——报错，不写空表冒充成功。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A"]})
    with pytest.raises(ValueError):
        speaker_rename_flow.apply(ctx, project_id, {"角色Z": "林晚"})
    assert projects_repo.get_settings(ctx.conn, project_id) == {}


def test_apply_marks_bible_stale_without_recomputing(ctx: SimpleNamespace) -> None:
    """⑧档案过期由哈希现算：改名后 stale=true，但这里**不**自动重算（不偷偷烧模型）。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A", "角色A"]})
    story_bible_flow.rebuild(ctx, project_id)
    assert story_bible_flow.status(ctx, project_id)["stale"] is False
    speaker_rename_flow.apply(ctx, project_id, {"角色A": "林晚"})
    assert story_bible_flow.status(ctx, project_id)["stale"] is True


def test_api_maps_invalid_mapping_to_domain_error(ctx: SimpleNamespace) -> None:
    """⑨RPC 层：没命中 → -32207（前端据此提示，不当成成功刷新）。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A"]})
    params: dict[str, Any] = {"project_id": project_id, "aliases": {"角色Z": "林"}}
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.speaker_rename_apply(ctx, params)
    assert excinfo.value.code == analysis_api._ERR_MAPPING_INVALID


def test_api_table_save_does_not_touch_mapping(ctx: SimpleNamespace) -> None:
    """⑩存草稿与落键分开：存表不动映射，预览才有意义。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A"]})
    analysis_api.speaker_alias_table(
        ctx, {"project_id": project_id, "aliases": {"角色A": "林晚"}}
    )
    settings = projects_repo.get_settings(ctx.conn, project_id)
    assert json.loads(settings[speaker_rename_flow.ALIAS_TABLE_KEY]) == {"角色A": "林晚"}
    assert speaker_rename_flow.SPEAKER_MAPPING_KEY not in settings
    read = analysis_api.speaker_alias_table(ctx, {"project_id": project_id})
    assert read["aliases"] == {"角色A": "林晚"}
    assert read["inventory"][0]["label"] == "角色A"


def test_api_unknown_project_is_project_not_found(ctx: SimpleNamespace) -> None:
    """⑪不存在的项目给 -32101，别让前端以为「这剧没人」。"""
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.speaker_rename_preview(ctx, {"project_id": "nope", "aliases": {}})
    assert excinfo.value.code == analysis_api._ERR_PROJECT_NOT_FOUND


def test_apply_defaults_to_saved_table(ctx: SimpleNamespace) -> None:
    """⑫apply 不带 aliases 时用已存的表——前端「先存草稿、再应用」不用重传。"""
    project_id = _project(ctx.conn, speakers={1: ["角色A"]})
    analysis_api.speaker_alias_table(ctx, {"project_id": project_id, "aliases": {"角色A": "林晚"}})
    result: dict[str, Any] = analysis_api.speaker_rename_apply(ctx, {"project_id": project_id})
    assert result["keys"] == 1
    assert result["names"] == {"角色A": "林晚"}

