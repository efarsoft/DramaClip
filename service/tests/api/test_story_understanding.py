"""故事理解 RPC/流程：只读、过期现算、导出落盘、不覆盖档案与映射。

回归动机：
- 读：没有时 present=false 不是错误；stale 由服务端按分析快照哈希现算；
- 重算：零分析集报 `_ERR_NO_ANALYSIS`，成功后落 `story_understandings`；
- 导出：只读产物，写独立 exports/story 目录的 MD + JSON；未生成时不静默写库；
- 边界：不修改 `story_bibles` 行与 `speaker.mapping` 设置，不提供改写/新剧入口。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import story as api_story
from dramaclip.engines.semantic import llm_client
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import story as story_repo
from dramaclip.infra.storage.repos import story_bible as story_bible_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_NO_ANALYSIS = -32203


def _lines(rows: list[tuple[float, float, str, str]]) -> str:
    return json.dumps(
        [
            {
                "start": start,
                "end": end,
                "text": text,
                **({"speaker": speaker} if speaker else {}),
            }
            for start, end, text, speaker in rows
        ],
        ensure_ascii=False,
    )


def _context(
    conn: sqlite3.Connection, tmp_path: Path, settings: dict[str, str] | None = None
) -> SimpleNamespace:
    sent: list[dict[str, Any]] = []
    return SimpleNamespace(
        conn=conn,
        settings=dict(settings or {}),
        notifier=Notifier(sent.append),
        data_dir=tmp_path,
        _sent=sent,
    )


def _project(
    conn: sqlite3.Connection,
    *,
    name: str = "测试剧",
    episodes: int = 2,
    analyzed: int = 2,
) -> str:
    project = projects_repo.create(conn, name, "D:/media/demo")
    pid = str(project["id"])
    if episodes:
        episodes_repo.replace_all(
            conn,
            pid,
            [
                {
                    "episode_number": number,
                    "name": f"第{number}集",
                    "source_path": f"D:/media/demo/ep{number}.mp4",
                    "duration": 90.0,
                    "has_audio": True,
                }
                for number in range(1, episodes + 1)
            ],
        )
    rows = episodes_repo.list_by_project(conn, pid)
    for index, row in enumerate(rows[:analyzed], start=1):
        analysis_repo.upsert(
            conn,
            str(row["id"]),
            asr_segments=_lines(
                [
                    (0.0, 2.0, "你害死了我爸，我要你血债血偿！", "角色A"),
                    (2.0, 3.5, "别过来。", "角色B"),
                ]
            ),
            ocr_segments=_lines([(0.2, 3.6, "你害死了我爸，我要你血债血偿！", "")]),
            scene_data=json.dumps([{"start": 0.0, "end": 4.0}, {"start": 4.0, "end": 8.0}]),
            audio_features=None,
            conflict_scores=json.dumps(
                [{"scene_index": 0, "start": 0.0, "end": 2.0, "score": 60.0, "reason": "争吵"}],
                ensure_ascii=False,
            ),
            highlights=json.dumps(
                [{"start": 2.0, "end": 3.5, "score": 80.0, "reason": "爆发"}], ensure_ascii=False
            ),
            genre="逆袭",
            visual_track=json.dumps(
                {"frames": [{"t": 2.2, "scene": "客厅", "shot": "特写"}]}, ensure_ascii=False
            ),
        )
        episodes_repo.mark_done(conn, str(row["id"]))
        assert index >= 1
    return pid


def test_read_before_rebuild_reports_absent(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db)
    result = api_story.story_understanding(ctx, {"project_id": pid})
    assert result == {
        "present": False,
        "stale": None,
        "model": None,
        "created_at": None,
        "payload": None,
    }


@pytest.mark.parametrize(
    "handler",
    [
        api_story.story_understanding,
        api_story.rebuild_story_understanding,
        api_story.export_story_understanding,
    ],
)
def test_project_not_found_is_domain_error(
    handler: Any, memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError) as exc:
        handler(ctx, {"project_id": "missing-project"})
    assert exc.value.code == _ERR_PROJECT_NOT_FOUND


def test_rebuild_without_analysis_is_domain_error(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, episodes=2, analyzed=0)
    with pytest.raises(RpcDomainError) as exc:
        api_story.rebuild_story_understanding(ctx, {"project_id": pid})
    assert exc.value.code == _ERR_NO_ANALYSIS
    assert story_repo.get(memory_db, pid) is None, "没有分析时不许落库"


def test_rebuild_then_read_is_present_and_fresh(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("故事理解不许调 LLM")

    monkeypatch.setattr(llm_client, "client_for", _refuse)
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, episodes=2, analyzed=2)

    rebuilt = api_story.rebuild_story_understanding(ctx, {"project_id": pid})
    assert rebuilt["present"] is True
    assert rebuilt["stale"] is False
    payload = rebuilt["payload"]
    assert payload["schema"] == "story-understanding-v1"
    assert payload["model"] == "evidence-v1"
    assert payload["llm_used"] is False
    assert payload["analyzed_episodes"] == 2
    assert payload["title"] == "测试剧"
    assert payload["genre"]["value"] == "逆袭"
    assert any(m["id"] == "revenge" for m in payload["motifs"])
    assert payload["episodes"][0]["ending_hook"]["candidate"] is True
    assert payload["episodes"][0]["beats"]["climax"]["episode"] == 1

    row = story_repo.get(memory_db, pid)
    assert row is not None and row["payload"] == payload and row["model"] == "evidence-v1"

    read = api_story.story_understanding(ctx, {"project_id": pid})
    assert read["present"] is True and read["stale"] is False
    assert read["payload"] == payload
    assert read["created_at"] == rebuilt["created_at"]


def test_read_marks_stale_after_analysis_or_mapping_changes(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, episodes=1, analyzed=1)
    first = api_story.rebuild_story_understanding(ctx, {"project_id": pid})
    old_payload = first["payload"]

    projects_repo.update_settings(
        memory_db, pid, {"speaker.mapping": json.dumps({"1|角色A": "张三"}, ensure_ascii=False)}
    )
    stale_mapping = api_story.story_understanding(ctx, {"project_id": pid})
    assert stale_mapping["stale"] is True, "人工映射变了，旧故事理解立刻过期"
    assert stale_mapping["payload"] == old_payload, "过期只标记，不偷偷重写旧结果"
    assert any("故事理解已过期" in json.dumps(item, ensure_ascii=False) for item in ctx._sent)

    rebuilt = api_story.rebuild_story_understanding(ctx, {"project_id": pid})
    assert rebuilt["stale"] is False
    named = [c for c in rebuilt["payload"]["characters"] if c["named"]]
    assert [c["canonical"] for c in named] == ["张三"], "映射只读合并成称呼"

    rows = episodes_repo.list_by_project(memory_db, pid)
    analysis_repo.upsert(
        memory_db,
        str(rows[0]["id"]),
        asr_segments=_lines([(0.0, 2.0, "完全不同的台词", "角色A")]),
        scene_data=None,
        audio_features=None,
        genre="都市",
    )
    stale_analysis = api_story.story_understanding(ctx, {"project_id": pid})
    assert stale_analysis["stale"] is True, "重分析/改台词后故事理解必须过期"
    assert stale_analysis["payload"] == rebuilt["payload"]


def test_rebuild_does_not_touch_story_bible_or_speaker_mapping(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, episodes=2, analyzed=2)
    bible_payload = {"characters": [{"canonical": "旧档案", "named": True}]}
    story_bible_repo.save(
        memory_db, pid, payload=bible_payload, source_hash="bible-hash", model="bible-v1"
    )
    mapping_json = json.dumps(
        {"1|角色A": "张三", "2|角色A": "张三"}, ensure_ascii=False
    )
    projects_repo.update_settings(memory_db, pid, {"speaker.mapping": mapping_json})

    api_story.rebuild_story_understanding(ctx, {"project_id": pid})

    bible = story_bible_repo.get(memory_db, pid)
    assert bible is not None
    assert bible["payload"] == bible_payload
    assert bible["source_hash"] == "bible-hash" and bible["model"] == "bible-v1"
    settings = projects_repo.get_settings(memory_db, pid)
    assert settings["speaker.mapping"] == mapping_json


def test_export_before_rebuild_is_domain_error(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, episodes=1, analyzed=1)
    with pytest.raises(RpcDomainError) as exc:
        api_story.export_story_understanding(ctx, {"project_id": pid})
    assert exc.value.code == _ERR_NO_ANALYSIS
    assert not (tmp_path / "exports").exists(), "未生成时不导出、不写库"


def test_export_writes_markdown_and_json(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    ctx = _context(memory_db, tmp_path)
    pid = _project(memory_db, name="测试:剧/名", episodes=2, analyzed=2)
    rebuilt = api_story.rebuild_story_understanding(ctx, {"project_id": pid})

    result = api_story.export_story_understanding(ctx, {"project_id": pid})
    assert result["ok"] is True
    out_dir = tmp_path / "exports" / "story" / "测试_剧_名"
    assert Path(result["dir"]) == out_dir
    md_path = Path(result["md_path"])
    json_path = Path(result["json_path"])
    assert md_path.name == "测试_剧_名_故事理解报告.md"
    assert json_path.name == "测试_剧_名_故事理解.json"
    assert md_path.is_file() and json_path.is_file()

    markdown = md_path.read_text(encoding="utf-8")
    assert "# 《测试:剧/名》故事理解与反推报告 v0" in markdown
    assert "LLM 调用：否（确定性证据抽取）" in markdown
    assert "血债血偿" in markdown
    assert "阈值：长镜 > 4.0s" in markdown
    assert "盲区清单" in markdown
    assert "不提供改写或生成新剧的入口" in markdown
    assert "不覆盖故事档案骨架（story_bible）与人工人物映射" in markdown

    exported = json.loads(json_path.read_text(encoding="utf-8"))
    assert exported == rebuilt["payload"]
    assert story_repo.get(memory_db, pid)["payload"] == rebuilt["payload"]
    assert projects_repo.get_settings(memory_db, pid) == {}
