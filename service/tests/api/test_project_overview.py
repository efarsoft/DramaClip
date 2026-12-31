"""B 线验收（方案 §13.8 的八条，逐条落成用例）。

铁律：`project.overview` 一次 LLM 都不许调——端点挂了、模型慢，首屏也得开；梗概是
另一条 RPC，它失败只影响自己那一块。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.narration import bible_narrative
from dramaclip.engines.semantic import llm_client
from dramaclip.flows import overview_flow, story_bible_flow
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier

_LLM = {"llm.base_url": "http://fake.local/v1", "llm.api_key": "k", "llm.model": "fake-model"}


def _segments(texts: list[str], speaker: str = "角色A") -> str:
    return json.dumps(
        [
            {"start": float(i), "end": float(i) + 0.9, "text": text, "speaker": speaker}
            for i, text in enumerate(texts)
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
    episodes: int = 0,
    analyzed: int = 0,
    genres: dict[int, str] | None = None,
    text_of: dict[int, list[str]] | None = None,
) -> str:
    project = projects_repo.create(conn, "测试剧", "D:/media/demo")
    if episodes:
        episodes_repo.replace_all(
            conn,
            str(project["id"]),
            [
                {
                    "episode_number": number,
                    "name": f"第{number}集",
                    "source_path": f"D:/media/demo/ep{number}.mp4",
                    "duration": 60.0,
                    "has_audio": True,
                }
                for number in range(1, episodes + 1)
            ],
        )
    rows = episodes_repo.list_by_project(conn, str(project["id"]))
    for row in rows[:analyzed]:
        number = int(row["episode_number"])
        texts = (text_of or {}).get(number) or [f"第{number}集的台词"]
        analysis_repo.upsert(
            conn,
            str(row["id"]),
            asr_segments=_segments(texts),
            scene_data=None,
            audio_features=None,
            genre=(genres or {}).get(number, "逆袭"),
        )
        episodes_repo.mark_done(conn, str(row["id"]))
    return str(project["id"])


def _fake_llm(
    monkeypatch: pytest.MonkeyPatch,
    reply: dict[str, Any],
    *,
    seen: list[str] | None = None,
) -> None:
    class _Client:
        def chat_json(
            self, system: str, user: str, temperature: float | None = None, **_kw: Any
        ) -> Any:
            if seen is not None:
                seen.append(user)
            return reply

    monkeypatch.setattr(llm_client, "client_for", lambda *_a, **_k: _Client())


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    yield _context(memory_db, tmp_path, _LLM)


def test_empty_project_points_at_intake(ctx: SimpleNamespace) -> None:
    """① 空项目：没有集 → 只给「去加素材」，梗概与档案都报缺席。"""
    project_id = _project(ctx.conn)
    data = overview_flow.build(ctx, project_id)
    assert data["next_step"]["kind"] == "intake"
    assert data["pending_episodes"] == []
    assert data["genre"] is None
    assert data["bible"]["present"] is False
    assert data["narrative"]["state"] == "empty"


def test_pending_episodes_and_prompt_excludes_unanalyzed(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """② 6/10 集：缺口是 7–10；送进模型的 prompt 里不含第 7 集以后的台词。"""
    project_id = _project(
        ctx.conn,
        episodes=10,
        analyzed=6,
        text_of={7: ["第七集的秘密"]},
    )
    story_bible_flow.rebuild(ctx, project_id)
    data = overview_flow.build(ctx, project_id)
    assert data["pending_episodes"] == [7, 8, 9, 10]
    assert data["narrative"]["state"] == "empty"
    assert data["next_step"]["label"] == "继续分析第 7 集"
    seen: list[str] = []
    _fake_llm(
        monkeypatch,
        {"logline": "一句话", "throughline": "主线", "basis_episodes": [1, 2]},
        seen=seen,
    )
    result = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert result["state"] == "ready"
    assert set(result["basis_episodes"]) <= set(range(1, 7))
    assert "第七集的秘密" not in seen[0]
    assert "第1集的台词" in seen[0]


def test_narrative_follows_only_analyzed_episodes(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """②⑦ 正例：只喂已分析集，生成成功；全程不碰 `overview` 的 LLM 依赖。"""
    project_id = _project(ctx.conn, episodes=10, analyzed=6, text_of={7: ["第七集的秘密"]})
    story_bible_flow.rebuild(ctx, project_id)
    seen: list[str] = []
    _fake_llm(
        monkeypatch,
        {
            "logline": "被退婚的姑娘把摊子支到对家门口",
            "throughline": "她先被赶出门，再把生意做到对方服软",
            "basis_episodes": [1, 2, 3],
        },
        seen=seen,
    )
    result = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert result["state"] == "ready"
    assert result["logline"] is not None
    assert result["basis_episodes"] == [1, 2, 3]
    assert result["stale"] is False
    assert seen and "第七集的秘密" not in seen[0]


def test_ocr_only_narrative_uses_bible_numbers_but_keeps_asr_progress(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OCR 草稿可生成梗概且不被误判过期；但集进度仍不算 ASR 分析完成。"""
    project_id = _project(ctx.conn, episodes=1)
    episode = episodes_repo.list_by_project(ctx.conn, project_id)[0]
    ocr = json.dumps(
        [
            {"start": 0.0, "end": 1.5, "text": "嫂子：爸救我"},
            {"start": 2.0, "end": 3.5, "text": "今天工地上只有小念来过"},
        ],
        ensure_ascii=False,
    )
    analysis_repo.save_ocr_snapshot(ctx.conn, str(episode["id"]), ocr)

    _fake_llm(
        monkeypatch,
        {"logline": "工地事故背后另有隐情", "throughline": "女儿寻找证据", "basis_episodes": [1]},
    )
    result = overview_flow.generate_narrative(ctx, project_id)
    assert result["state"] == "ready"
    assert result["basis_episodes"] == [1]
    assert result["stale"] is False

    data = overview_flow.build(ctx, project_id)
    assert data["analyzed_numbers"] == []
    assert data["pending_episodes"] == [1]
    assert data["narrative"]["stale"] is False
    assert data["narrative"]["basis_episodes"] == [1]


def test_unnamed_characters_stay_out_of_prompt() -> None:
    """③ 代称不进 prompt：model 会把「角色A」当人名用（方案 §13.5 硬约束 1）。"""
    payload = {
        "title": "测试剧",
        "episodes": [{"no": 1, "line_count": 3, "climax_at": 12.0}],
        "characters": [
            {"canonical": "石头", "named": True, "episodes": [1]},
            {"canonical": "角色A（第3集）", "named": False, "episodes": [3]},
        ],
    }
    text = bible_narrative.build_user_prompt(payload, {1: ["石头：这摊子我接了"]})
    assert "石头" in text
    assert "角色A" not in text
    assert "这摊子我接了" in text


def test_narrative_prompt_uses_full_dialogue_and_visual_track(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """梗概不能只看开头三句：中后段台词与 VL 画面观察都要进入模型输入。"""
    lines = [f"第1集第{i}句关键台词" for i in range(1, 7)]
    project_id = _project(ctx.conn, episodes=1, analyzed=1, text_of={1: lines})
    projects_repo.update_settings(
        ctx.conn,
        project_id,
        {"speaker.mapping": json.dumps({"1|角色A": "顾晏辰"}, ensure_ascii=False)},
    )
    episode = episodes_repo.list_by_project(ctx.conn, project_id)[0]
    analysis_repo.update_visual_track(
        ctx.conn,
        str(episode["id"]),
        json.dumps(
            {
                "engine": "cloud-vl-test",
                "frames": [
                    {
                        "t": 5.0,
                        "scene": "顾家客厅",
                        "shot": "近景",
                        "people": "女主",
                        "action": "摔碎玉佩并质问对方",
                        "mood": "决裂",
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )
    story_bible_flow.rebuild(ctx, project_id)
    seen: list[str] = []
    _fake_llm(
        monkeypatch,
        {"logline": "一句话", "throughline": "完整主线", "basis_episodes": [1]},
        seen=seen,
    )

    result = overview_flow.generate_narrative(ctx, project_id, force=True)

    assert result["state"] == "ready"
    prompt = seen[0]
    assert "第1集第6句关键台词" in prompt
    assert "顾晏辰：" in prompt
    assert "角色A" not in prompt
    assert "00:05" in prompt
    assert "摔碎玉佩并质问对方" in prompt
    assert "顾家客厅" in prompt


def test_narrative_discards_unanalyzed_basis(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """④ 模型编集号（第 9 集没分析）→ 整份丢弃，不落库。"""
    project_id = _project(ctx.conn, episodes=10, analyzed=6)
    story_bible_flow.rebuild(ctx, project_id)
    _fake_llm(monkeypatch, {"logline": "编的", "throughline": "编的", "basis_episodes": [1, 9]})
    result = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert result["state"] == "failed"
    assert result["logline"] is None
    assert "集号" in str(result["failure"])
    assert story_bible_flow.status(ctx, project_id)["payload"]["narrative"]["state"] == "failed"


def test_generate_without_bible_auto_builds(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有档案行也能直接生成：用已有分析就地建档再写梗概，不要求先手动 rebuild。"""
    project_id = _project(ctx.conn, episodes=3, analyzed=2)
    assert story_bible_flow.status(ctx, project_id)["present"] is False
    _fake_llm(
        monkeypatch,
        {"logline": "自动建档梗概", "throughline": "主线", "basis_episodes": [1, 2]},
    )
    result = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert result["state"] == "ready"
    assert result["logline"] == "自动建档梗概"
    saved = story_bible_flow.status(ctx, project_id)
    assert saved["present"] is True
    assert saved["payload"]["narrative"]["state"] == "ready"


def test_generate_without_analysis_refuses_and_leaves_no_bible(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一集都没真分析：不建空档案、不调 LLM，把 rebuild 的可行动错误抛给 RPC 层。"""
    project_id = _project(ctx.conn, episodes=3, analyzed=0)

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("没有分析时不许构造 LLM 客户端")

    monkeypatch.setattr(llm_client, "client_for", _boom)
    with pytest.raises(ValueError):
        overview_flow.generate_narrative(ctx, project_id, force=True)
    assert story_bible_flow.status(ctx, project_id)["present"] is False


def test_llm_unconfigured_never_calls(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """⑤ LLM 未配置：不发调用、报 unavailable；梗概位不显示空引号。"""
    bare = _context(ctx.conn, tmp_path, {})
    project_id = _project(ctx.conn, episodes=3, analyzed=2)

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("未配置时不许构造客户端")

    monkeypatch.setattr(llm_client, "client_for", _boom)
    story_bible_flow.rebuild(bare, project_id)
    result = overview_flow.generate_narrative(bare, project_id, force=True)
    assert result["state"] == "unavailable"
    assert result["logline"] is None
    assert overview_flow.build(bare, project_id)["narrative"]["state"] == "unavailable"


def test_stale_after_reanalysis_keeps_old_logline(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """⑥ 只重分析一集：旧梗概照常显示，另标「分析已变」，不自动重算。"""
    project_id = _project(ctx.conn, episodes=4, analyzed=3, text_of={4: ["新加的一集"]})
    story_bible_flow.rebuild(ctx, project_id)
    calls: list[str] = []
    _fake_llm(monkeypatch, {"logline": "旧梗概", "throughline": "旧主线", "basis_episodes": [1]})
    first = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert first["state"] == "ready"

    rows = episodes_repo.list_by_project(ctx.conn, project_id)
    analysis_repo.upsert(
        ctx.conn,
        str(rows[3]["id"]),
        asr_segments=_segments(["新加的一集"]),
        scene_data=None,
        audio_features=None,
        genre="逆袭",
    )
    episodes_repo.mark_done(ctx.conn, str(rows[3]["id"]))
    story_bible_flow.rebuild(ctx, project_id)
    extra_calls: list[str] = []

    class _ShouldNotRun:
        def chat_json(self, *_a: Any, **_k: Any) -> Any:
            extra_calls.append("called")
            return {}

    monkeypatch.setattr(llm_client, "client_for", lambda *_a, **_k: _ShouldNotRun())
    data = overview_flow.build(ctx, project_id)
    assert data["narrative"]["state"] == "ready"
    assert data["narrative"]["logline"] == "旧梗概"
    assert data["narrative"]["stale"] is True
    assert extra_calls == [], "读概览时不许顺手重算梗概"
    assert calls == []


def test_regenerate_refreshes_stale_bible_to_new_episodes(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新增分析后直接点「重新生成」：先追平档案骨架，新集进 prompt 且集号不越界。

    旧实现只在档案行不存在时 rebuild；档案已存在但停在旧集时，force 生成仍读旧
    payload，模型引用新集还会被 parse 判越界整份丢弃。
    """
    project_id = _project(ctx.conn, episodes=10, analyzed=6)
    story_bible_flow.rebuild(ctx, project_id)
    _fake_llm(
        monkeypatch,
        {"logline": "旧梗概", "throughline": "旧主线", "basis_episodes": [1, 2]},
    )
    first = overview_flow.generate_narrative(ctx, project_id, force=True)
    assert first["state"] == "ready"

    # 第 7 集分析完成，但不手动 rebuild 档案（模拟分析作业只刷新计数）。
    episode = next(
        row
        for row in episodes_repo.list_by_project(ctx.conn, project_id)
        if int(row["episode_number"]) == 7
    )
    analysis_repo.upsert(
        ctx.conn,
        str(episode["id"]),
        asr_segments=_segments(["第七集摊牌的关键台词"]),
        scene_data=None,
        audio_features=None,
        genre="逆袭",
    )
    episodes_repo.mark_done(ctx.conn, str(episode["id"]))
    assert story_bible_flow.status(ctx, project_id)["stale"] is True

    seen: list[str] = []
    _fake_llm(
        monkeypatch,
        {
            "logline": "新梗概",
            "throughline": "纳入第七集后的主线",
            "basis_episodes": [1, 7],
        },
        seen=seen,
    )
    result = overview_flow.generate_narrative(ctx, project_id, force=True)

    assert result["state"] == "ready"
    assert result["basis_episodes"] == [1, 7]
    assert result["stale"] is False
    assert "第七集摊牌的关键台词" in seen[0]
    assert 7 in bible_narrative.analyzed_numbers(
        story_bible_flow.status(ctx, project_id)["payload"]
    )


def test_overview_does_not_need_llm(ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """⑦ `client_for` 抛错也照开：首屏不等模型。"""
    project_id = _project(ctx.conn, episodes=2, analyzed=1)

    def _refuse(*_a: Any, **_k: Any) -> Any:
        raise llm_client.LlmUnavailable("端点没配")

    monkeypatch.setattr(llm_client, "client_for", _refuse)
    data = overview_flow.build(ctx, project_id)
    assert data["project"]["id"] == project_id
    assert data["analyzed_numbers"] == [1]


def test_genre_comes_from_first_episode_only(ctx: SimpleNamespace) -> None:
    """⑧ 题材口径：取第 1 集（与 `narration._genre` 同一口位），第 1 集没分析就是未判定。"""
    project_id = _project(ctx.conn, episodes=3, analyzed=0)
    rows = episodes_repo.list_by_project(ctx.conn, project_id)
    analysis_repo.upsert(
        ctx.conn,
        str(rows[1]["id"]),
        asr_segments=_segments(["第二集"]),
        scene_data=None,
        audio_features=None,
        genre="复仇",
    )
    episodes_repo.mark_done(ctx.conn, str(rows[1]["id"]))
    assert overview_flow.build(ctx, project_id)["genre"] is None

    analysis_repo.upsert(
        ctx.conn,
        str(rows[0]["id"]),
        asr_segments=_segments(["第一集"]),
        scene_data=None,
        audio_features=None,
        genre="逆袭",
    )
    episodes_repo.mark_done(ctx.conn, str(rows[0]["id"]))
    assert overview_flow.build(ctx, project_id)["genre"] == "逆袭"


def test_rebuild_keeps_narrative(ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """重算档案不许把梗概烧掉：那是另一次模型往返，不是骨架的一部分。"""
    project_id = _project(ctx.conn, episodes=3, analyzed=2)
    story_bible_flow.rebuild(ctx, project_id)
    _fake_llm(monkeypatch, {"logline": "留下的梗概", "throughline": "主线", "basis_episodes": [1]})
    overview_flow.generate_narrative(ctx, project_id, force=True)
    story_bible_flow.rebuild(ctx, project_id)
    payload = story_bible_flow.status(ctx, project_id)["payload"]
    assert payload["narrative"]["logline"] == "留下的梗概"
    assert len(bible_narrative.analyzed_numbers(payload)) == 2


def test_next_step_walks_the_pipeline(ctx: SimpleNamespace) -> None:
    """下一步状态机：一个动作、按优先级，文案与阶段条同一套词。"""
    project_id = _project(ctx.conn, episodes=2, analyzed=0)
    assert overview_flow.build(ctx, project_id)["next_step"]["label"] == "开始分析"
    rows = episodes_repo.list_by_project(ctx.conn, project_id)
    for row in rows:
        analysis_repo.upsert(
            ctx.conn,
            str(row["id"]),
            asr_segments=_segments(["台词"]),
            scene_data=None,
            audio_features=None,
            genre="逆袭",
        )
        episodes_repo.mark_done(ctx.conn, str(row["id"]))
    step = overview_flow.build(ctx, project_id)["next_step"]
    assert step["kind"] == "planning"
    assert step["label"] == "去规划"
