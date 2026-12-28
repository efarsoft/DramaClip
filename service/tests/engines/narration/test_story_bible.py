"""剧集档案：名字只来自人、证据只取原句、爆点只落在真时间轴。

回归动机（2026-12-08 业主「具体的你规划和实施吧」）：文档里的档案层原本交给 LLM 概括，
上一轮抽检已经抓到「大哥被列成石头别名」「沈修远买凶」这类编造的具体感。这一版把骨架做成
确定性的：分人靠人工映射或集标签、证据取 ASR 原句、爆点取已有高光/冲突分。所以这里的用例
大多是在守「不许编」——编出来的东西比没有更糟。
"""

from __future__ import annotations

import json
import sqlite3

from dramaclip.engines.narration import story_bible as engine
from dramaclip.infra.storage.repos import story_bible as repo

EPISODES = [
    {"id": "ep1", "episode_number": 1},
    {"id": "ep2", "episode_number": 2},
]


def _asr(*lines: tuple[float, float, str, str]) -> str:
    return json.dumps(
        [{"start": s, "end": e, "text": t, "speaker": sp} for s, e, t, sp in lines],
        ensure_ascii=False,
    )


def _analyses() -> dict[str, dict[str, object]]:
    return {
        "ep1": {
            "asr_segments": _asr(
                (0.0, 2.0, "行嘛，你叫啥子名字？", "角色A"),
                (2.5, 4.0, "我叫石头。", "角色B"),
            ),
            "highlights": json.dumps([{"start": 3.0, "end": 5.0, "score": 67.5}]),
            "analyzed_at": 1000,
        },
        "ep2": {
            "asr_segments": _asr((1.0, 3.0, "姐在这条街上低着头。", "角色B")),
            "conflict_scores": json.dumps(
                [{"scene_index": 0, "start": 6.0, "end": 10.0, "score": 40}]
            ),
            "analyzed_at": 2000,
        },
    }


def test_character_names_come_only_from_mapping() -> None:
    payload = engine.build(
        title="莞城那条街",
        episodes=EPISODES,
        analyses=_analyses(),
        mapping={"1|角色B": "石头"},
    )
    named = [c for c in payload["characters"] if c["named"]]
    assert [c["canonical"] for c in named] == ["石头"], "只有映射过的标签才配叫名字"
    unnamed = [c for c in payload["characters"] if not c["named"]]
    assert all("（第" in c["canonical"] for c in unnamed), "没映射的必须显式降级成集级代称"


def test_same_name_across_episodes_merges_into_one_person() -> None:
    payload = engine.build(
        title="莞城那条街",
        episodes=EPISODES,
        analyses=_analyses(),
        mapping={"1|角色B": "石头", "2|角色B": "石头"},
    )
    stone = [c for c in payload["characters"] if c["canonical"] == "石头"]
    assert len(stone) == 1
    assert stone[0]["episodes"] == [1, 2], "人工把两集标成同一个名字，跨集才合并"
    assert stone[0]["evidence"] == ["我叫石头。", "姐在这条街上低着头。"]
    assert stone[0]["first_seen"] == "第1集 2.5s"


def test_without_mapping_labels_do_not_merge_across_episodes() -> None:
    """声纹标签跨集不是同一个人（同一标签会混进几个人的台词），没映射就不许合并。"""
    payload = engine.build(title="t", episodes=EPISODES, analyses=_analyses(), mapping={})
    stones = [c for c in payload["characters"] if c["labels"] == ["角色B"]]
    assert len(stones) == 2
    assert {tuple(c["episodes"]) for c in stones} == {(1,), (2,)}


def test_evidence_is_the_original_line_not_a_rewrite() -> None:
    payload = engine.build(title="t", episodes=EPISODES, analyses=_analyses(), mapping={})
    analyses = _analyses()
    raw = "".join(str(analyses[eid]["asr_segments"]) for eid in analyses)
    for character in payload["characters"]:
        assert character["evidence"], "每个角色至少一条证据"
        for quote in character["evidence"]:
            assert quote in raw, "证据必须是 ASR 原句，改写一句都不许"


def test_climax_prefers_highlights_then_conflict_middle() -> None:
    payload = engine.build(title="t", episodes=EPISODES, analyses=_analyses(), mapping={})
    by_no = {entry["no"]: entry for entry in payload["episodes"]}
    assert by_no[1]["climax_at"] == 3.0, "有高光就取最高分的 start"
    assert by_no[2]["climax_at"] == 8.0, "没有高光退到冲突分最高场景的中点"


def test_climax_is_absent_rather_than_invented() -> None:
    payload = engine.build(
        title="t",
        episodes=EPISODES,
        analyses={"ep1": {"asr_segments": _asr((0.0, 2.0, "嗯。", "角色A"))}},
        mapping={},
    )
    assert payload["episodes"][0]["climax_at"] is None


def test_summary_is_labelled_as_quotes_and_never_claims_a_logline() -> None:
    payload = engine.build(title="t", episodes=EPISODES, analyses=_analyses(), mapping={})
    entry = payload["episodes"][0]
    assert entry["summary_kind"] == "quotes"
    assert "「行嘛，你叫啥子名字？」" in entry["summary"]
    assert payload["logline"] is None and payload["throughline"] is None, "概括层留给会引用的那层"


def test_silent_label_does_not_become_a_character() -> None:
    payload = engine.build(
        title="t",
        episodes=[{"id": "ep1", "episode_number": 1}],
        analyses={"ep1": {"asr_segments": _asr((0.0, 0.4, "嗯。", "角色C"))}},
        mapping={},
    )
    assert payload["characters"] == []


def test_broken_json_degrades_to_empty_not_crash() -> None:
    """坏列不许炸链条：留一集空壳（0 句台词）比抛异常好——它说明这一集真没转写。"""
    payload = engine.build(
        title="t",
        episodes=[{"id": "ep1", "episode_number": 1}],
        analyses={"ep1": {"asr_segments": "{not json", "highlights": "[]"}},
        mapping={},
    )
    assert payload["characters"] == []
    assert payload["episodes"][0]["line_count"] == 0
    assert payload["episodes"][0]["climax_at"] is None


def test_ocr_only_episode_contributes_quotes_without_fake_speakers() -> None:
    ocr = json.dumps(
        [
            {"start": 0.0, "end": 1.8, "text": "嫂子：爸救我", "conf": 0.92},
            {"start": 2.2, "end": 4.0, "text": "今天工地上只有小念来过", "conf": 0.9},
        ],
        ensure_ascii=False,
    )
    payload = engine.build(
        title="工地回旋镖",
        episodes=[{"id": "ep1", "episode_number": 1}],
        analyses={"ep1": {"asr_segments": "[]", "ocr_segments": ocr}},
        mapping={},
    )
    entry = payload["episodes"][0]

    assert payload["dialogue_basis"] == "ocr_draft"
    assert entry["dialogue_source"] == "ocr"
    assert entry["line_count"] == 2
    assert entry["cast"] == []
    assert "2 条字幕（OCR 草稿，尚无说话人分离）" in entry["summary"]
    assert "爸救我" in entry["summary"]
    assert payload["characters"] == [], "OCR 没有 speaker，不能造一个“字幕”角色桶"
    assert payload["character_clues"] == [
        {
            "name": "嫂子",
            "basis": "subtitle_prefix",
            "confidence": "medium",
            "speaker_binding": False,
            "count": 1,
            "episodes": [1],
            "first_seen": "第1集 0.0s",
            "evidence": [
                {
                    "episode": 1,
                    "start": 0.0,
                    "end": 1.8,
                    "kind": "subtitle_prefix",
                    "text": "嫂子：爸救我",
                }
            ],
        }
    ]
    assert engine.opening_quotes({"ocr_segments": ocr}, limit=1) == ["嫂子：爸救我"]
    assert engine.has_dialogue({"asr_segments": "[]", "ocr_segments": ocr}) is True

    corrected_ocr = json.dumps(
        [
            {"start": 0.0, "end": 1.8, "text": "嫂子：爸救我！", "conf": 0.95},
            {"start": 2.2, "end": 4.0, "text": "今天工地上只有小念来过", "conf": 0.9},
        ],
        ensure_ascii=False,
    )
    episodes = [{"id": "ep1", "episode_number": 1}]
    before = engine.fingerprint(
        title="工地回旋镖",
        episodes=episodes,
        analyses={"ep1": {"asr_segments": "[]", "ocr_segments": ocr}},
    )
    after = engine.fingerprint(
        title="工地回旋镖",
        episodes=episodes,
        analyses={"ep1": {"asr_segments": "[]", "ocr_segments": corrected_ocr}},
    )
    assert before != after, "OCR 文本修正后，人物线索和摘录可能变化，档案应判过期"


def test_asr_takes_precedence_over_ocr_when_both_present() -> None:
    record = {
        "asr_segments": _asr((0.0, 2.0, "语音转写", "角色A")),
        "ocr_segments": json.dumps([{"start": 0.0, "end": 2.0, "text": "嫂子：语音转写"}]),
    }
    payload = engine.build(
        title="t",
        episodes=[{"id": "ep1", "episode_number": 1}],
        analyses={"ep1": record},
        mapping={},
    )
    entry = payload["episodes"][0]
    assert payload["dialogue_basis"] == "asr"
    assert entry["dialogue_source"] == "asr"
    assert entry["line_count"] == 1
    assert "语音转写" in entry["summary"]
    assert len(payload["characters"]) == 1
    assert [clue["name"] for clue in payload["character_clues"]] == ["嫂子"]
    assert payload["character_clues"][0]["speaker_binding"] is False


def test_fingerprint_distinguishes_ocr_and_asr_same_timing() -> None:
    base = engine.fingerprint(
        title="t", episodes=EPISODES, analyses=_analyses(), mapping={"1|角色B": "石头"}
    )
    assert base == engine.fingerprint(
        title="t", episodes=EPISODES, analyses=_analyses(), mapping={"1|角色B": "石头"}
    ), "同一快照必须同哈希"
    assert base != engine.fingerprint(
        title="t", episodes=EPISODES, analyses=_analyses(), mapping={"1|角色B": "石頭"}
    ), "改名后档案应当过期"
    moved = _analyses()
    moved["ep2"] = {**moved["ep2"], "analyzed_at": 2001}
    assert base != engine.fingerprint(
        title="t", episodes=EPISODES, analyses=moved, mapping={"1|角色B": "石头"}
    ), "任一集重分析后档案应当过期"


def test_repo_round_trip(memory_db: sqlite3.Connection) -> None:
    repo.save(
        memory_db,
        "p1",
        payload={"title": "莞城那条街", "characters": []},
        source_hash="abc",
        model=engine.STORY_BIBLE_MODEL,
    )
    record = repo.get(memory_db, "p1")
    assert record is not None and record["source_hash"] == "abc"
    assert record["payload"]["title"] == "莞城那条街"
    repo.save(
        memory_db, "p1", payload={"title": "新", "characters": []}, source_hash="def", model="m"
    )
    assert (repo.get(memory_db, "p1") or {})["source_hash"] == "def", "一个项目只留一份，重算即覆盖"
