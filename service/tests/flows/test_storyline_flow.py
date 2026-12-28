"""故事线候选档案（分析批次收尾沉淀）：生成 / 缓存 / 概览 / 规划优先候选。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.narration import angles
from dramaclip.flows import overview_flow, storyline_flow
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier

_LLM = {"llm.base_url": "http://fake.local/v1", "llm.api_key": "k", "llm.model": "fake-model"}


def _segments(texts: list[str]) -> str:
    return json.dumps(
        [
            {"start": float(i), "end": float(i) + 0.9, "text": text, "speaker": "角色A"}
            for i, text in enumerate(texts)
        ],
        ensure_ascii=False,
    )


def _project(conn: sqlite3.Connection, count: int = 3) -> str:
    project = projects_repo.create(conn, "测试剧", "D:/media/storyline")
    episodes_repo.replace_all(
        conn,
        str(project["id"]),
        [
            {
                "episode_number": number,
                "name": f"第{number}集",
                "source_path": f"D:/media/storyline/ep{number}.mp4",
                "duration": 60.0,
                "has_audio": True,
            }
            for number in range(1, count + 1)
        ],
    )
    rows = episodes_repo.list_by_project(conn, str(project["id"]))
    for index, row in enumerate(rows[: count - 1], start=1):
        analysis_repo.upsert(
            conn,
            str(row["id"]),
            asr_segments=_segments([f"第{index}集埋线台词", f"第{index}集冲突台词"]),
            scene_data=None,
            audio_features=None,
            genre="逆袭",
        )
    return str(project["id"])


def _brief(name: str, episodes: list[int]) -> angles.AngleBrief:
    return angles.AngleBrief(
        name=name,
        reason="跨越两集的因果链",
        episode_numbers=episodes,
        beats=[
            angles.StoryBeat(episode=episodes[0], quote="第1集埋线台词"),
            angles.StoryBeat(episode=episodes[-1], quote="第2集冲突台词"),
        ],
        climax=angles.StoryBeat(episode=episodes[-1], quote="第2集冲突台词"),
        ending=angles.StoryBeat(episode=episodes[-1], quote="第2集冲突台词"),
    )


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    sent: list[dict[str, Any]] = []
    yield SimpleNamespace(
        conn=memory_db,
        settings=dict(_LLM),
        notifier=Notifier(sent.append),
        data_dir=tmp_path,
        _sent=sent,
    )


def test_generate_once_then_cached_and_shown_in_overview(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _project(ctx.conn)
    calls: list[dict[str, Any]] = []

    def fake_select(mode: str, **kwargs: Any) -> list[angles.AngleBrief]:
        calls.append({"mode": mode, **kwargs})
        return [_brief("身世反转", [1, 2]), _brief("继承迷局", [2])]

    monkeypatch.setattr(angles, "select_angles", fake_select)

    first = storyline_flow.generate(ctx, project_id)
    assert first["state"] == "ready"
    assert [item["name"] for item in first["items"]] == ["身世反转", "继承迷局"]
    assert first["stale"] is False
    assert calls[0]["zero_copy"] is True
    assert calls[0]["k"] == storyline_flow.CANDIDATE_COUNT
    assert [int(ep["number"]) for ep in calls[0]["episode_inputs"]] == [1, 2]

    # 同一批分析再调用：缓存新鲜，不再烧模型。
    assert storyline_flow.generate(ctx, project_id)["items"] == first["items"]
    assert len(calls) == 1
    # 用户点「重新生成」才强制重调。
    storyline_flow.generate(ctx, project_id, force=True)
    assert len(calls) == 2

    view = overview_flow.build(ctx, project_id)
    assert view["storylines"]["state"] == "ready"
    assert view["storylines"]["items"][0]["name"] == "身世反转"
    assert storyline_flow.ready_candidates(ctx, project_id)[0]["name"] == "身世反转"


def test_ocr_only_episode_can_generate_draft_without_speakers(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _project(ctx.conn, count=1)
    episode = episodes_repo.list_by_project(ctx.conn, project_id)[0]
    analysis_repo.save_ocr_snapshot(
        ctx.conn,
        str(episode["id"]),
        json.dumps(
            [
                {"start": 0.0, "end": 1.5, "text": "爸救我"},
                {"start": 2.0, "end": 4.0, "text": "今天工地上只有小念来过"},
            ],
            ensure_ascii=False,
        ),
    )
    seen: dict[str, Any] = {}

    def fake_select(mode: str, **kwargs: Any) -> list[angles.AngleBrief]:
        seen.update(kwargs)
        return [_brief("工地疑云", [1])]

    monkeypatch.setattr(angles, "select_angles", fake_select)

    result = storyline_flow.generate(ctx, project_id)

    assert result["state"] == "ready"
    assert result["basis_episodes"] == [1]
    assert result["dialogue_basis"] == "ocr_draft"
    episode_input = seen["episode_inputs"][0]
    assert episode_input["dialogue_source"] == "ocr"
    assert [seg["speaker"] for seg in episode_input["segments"]] == ["", ""]
    assert episode_input["segments"][0]["text"] == "爸救我"


def test_new_analysis_batch_marks_candidates_stale(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _project(ctx.conn)
    monkeypatch.setattr(
        angles, "select_angles", lambda *_a, **_k: [_brief("身世反转", [1, 2])]
    )
    storyline_flow.generate(ctx, project_id)

    # 新一批分析补上了第 3 集：source_hash 变 → 旧候选标过期，规划不再优先取用。
    rows = episodes_repo.list_by_project(ctx.conn, project_id)
    third = next(row for row in rows if int(row["episode_number"]) == 3)
    analysis_repo.upsert(
        ctx.conn,
        str(third["id"]),
        asr_segments=_segments(["第3集新台词"]),
        scene_data=None,
        audio_features=None,
        genre="逆袭",
    )
    view = overview_flow.build(ctx, project_id)
    assert view["storylines"]["state"] == "ready"
    assert view["storylines"]["stale"] is True
    assert storyline_flow.ready_candidates(ctx, project_id) == []


def test_planning_passes_unexcluded_candidates_to_selector(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.flows import narration

    project_id = _project(ctx.conn)
    monkeypatch.setattr(
        angles, "select_angles", lambda *_a, **_k: [_brief("身世反转", [1, 2])]
    )
    storyline_flow.generate(ctx, project_id)
    candidates = storyline_flow.ready_candidates(ctx, project_id)

    seen: dict[str, Any] = {}

    def fake_select(mode: str, **kwargs: Any) -> list[angles.AngleBrief]:
        seen.update(kwargs)
        return [_brief("继承迷局", [2])]

    monkeypatch.setattr(angles, "select_angles", fake_select)
    episodes = episodes_repo.list_by_project(ctx.conn, project_id)[:2]
    inputs = narration._inject_run_settings(ctx, dict(_LLM), episodes, ["raw_clip"])
    narration._angle_variants(
        ctx, "raw_clip", "纯原片剪辑", inputs, {}, 1, ["身世反转"],
        zero_copy=True, candidate_storylines=candidates,
    )
    assert seen["candidates"] == []  # 已被排除的候选不再进提示词

    narration._angle_variants(
        ctx, "raw_clip", "纯原片剪辑", inputs, {}, 1, [],
        zero_copy=True, candidate_storylines=candidates,
    )
    assert [item["name"] for item in seen["candidates"]] == ["身世反转"]
