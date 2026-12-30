"""故事理解引擎：证据优先、缺来源标 unknown、候选不越权、零 LLM。

回归动机：这一层只读已有分析产物做确定性抽取，
所有结论必须能回到集号 + 真秒数 + 原句/帧；缺来源就写 unknown，不许硬估；母题/尾钩/功能位
一律标「候选」；不覆盖 story_bible 与人物映射；引擎里不允许出现任何 LLM/改写入口。
"""

from __future__ import annotations

import inspect
import json

import pytest

from dramaclip.engines.semantic import llm_client
from dramaclip.engines.story import aggregate, extract, report, rules, sources

TITLE = "测试剧"


def _lines_json(rows: list[tuple[float, float, str, str]]) -> str:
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


def _episodes(*count: int) -> list[dict[str, object]]:
    return [
        {"id": f"ep{no}", "episode_number": no, "name": f"第{no}集", "duration": 90.0}
        for no in range(1, (count[0] if count else 2) + 1)
    ]


def _rich_record() -> dict[str, object]:
    return {
        "asr_segments": _lines_json(
            [
                (0.0, 2.0, "你害死了我爸，我要你血债血偿！", "角色A"),
                (2.5, 4.0, "别过来。", "角色B"),
            ]
        ),
        "ocr_segments": _lines_json(
            [
                (0.2, 1.8, "你害死了我爸", ""),
                (2.4, 3.8, "我要你血债血偿！", ""),
            ]
        ),
        "scene_data": json.dumps([{"start": 0.0, "end": 5.0}, {"start": 5.0, "end": 6.0}]),
        "visual_track": json.dumps(
            {
                "frames": [
                    {"t": 0.5, "scene": "街头", "shot": "特写", "action": "对峙"},
                    {"t": 2.6, "scene": "街头", "shot": "中景"},
                ]
            },
            ensure_ascii=False,
        ),
        "highlights": json.dumps(
            [{"start": 2.5, "end": 4.0, "score": 88.0, "reason": "冲突爆发"}],
            ensure_ascii=False,
        ),
        "conflict_scores": json.dumps(
            [{"scene_index": 0, "start": 0.0, "end": 2.0, "score": 70.0, "reason": "争吵"}],
            ensure_ascii=False,
        ),
        "genre": "逆袭",
        "analyzed_at": 1000,
    }


def test_rich_episode_sources_and_metrics() -> None:
    payload = aggregate.build(
        title=TITLE,
        episodes=_episodes(1),
        analyses={"ep1": _rich_record()},
        mapping={},
    )
    assert payload["schema"] == sources.STORY_SCHEMA
    assert payload["model"] == sources.STORY_MODEL
    assert payload["llm_used"] is False
    assert payload["analyzed_episodes"] == 1
    entry = payload["episodes"][0]
    assert entry["dialogue_source"] == "ocr", "对白文本优先 OCR 字幕条"
    assert entry["timeline_source"] == "asr", "时间轴优先 ASR 段"
    assert entry["metrics"]["dialogue_lines"] == 2, "对白行数按 OCR 计"
    assert entry["metrics"]["duration_s"] == 90.0
    assert entry["metrics"]["speech_seconds"] == 3.5, "ASR 区间并集时长"
    assert entry["metrics"]["closing_gap_s"] == 86.0
    assert entry["metrics"]["scene_count"] == 2
    assert entry["metrics"]["long_shot_ratio"] == round(5.0 / 6.0, 3)
    assert entry["metrics"]["frame_count"] == 2
    assert entry["unknown"] == []


def test_ocr_only_and_asr_only_fallbacks() -> None:
    ocr_only = {"ocr_segments": _lines_json([(0.2, 1.8, "你来了", "")]), "analyzed_at": 1}
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": ocr_only}, mapping={}
    )
    entry = payload["episodes"][0]
    assert entry["dialogue_source"] == "ocr"
    assert entry["timeline_source"] == "ocr", "没有 ASR 时时间轴回退 OCR 驻留区间"
    assert entry["metrics"]["closing_gap_s"] == round(90.0 - 1.8, 3)

    asr_only = {"asr_segments": _lines_json([(1.0, 3.0, "你来了", "角色A")]), "analyzed_at": 1}
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": asr_only}, mapping={}
    )
    entry = payload["episodes"][0]
    assert entry["dialogue_source"] == "asr"
    assert entry["timeline_source"] == "asr"


def test_every_beat_and_hook_links_back_to_episode_time_text_or_frame() -> None:
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": _rich_record()}, mapping={}
    )
    entry = payload["episodes"][0]
    beats = entry["beats"]
    for name in ("opening", "conflict", "climax", "ending"):
        beat = beats[name]
        assert beat is not None, f"{name} 应有证据"
        assert beat["episode"] == 1
        assert isinstance(beat["t"], (int, float))
        assert beat["source"] in {"ocr", "asr", "frame", "semantic"}
    assert beats["opening"]["t"] == 0.0, "开场取时间轴第一句"
    assert beats["opening"]["text"] == "你害死了我爸，我要你血债血偿！"
    assert beats["climax"]["from_layer"] == "highlights"
    assert beats["climax"]["text"] == "别过来。" or beats["climax"]["text"] == "", (
        "高潮文本只能取窗口内最近原句，不许编"
    )
    assert beats["climax"]["frame"]["scene"] == "街头"
    hook = entry["ending_hook"]
    assert hook["candidate"] is True
    assert hook["kind"] in rules.ENDING_KINDS
    assert hook["evidence"]["episode"] == 1
    assert hook["evidence"]["text"] == "别过来。"
    assert hook["evidence"]["t"] == 4.0


def test_conflict_falls_back_to_climax_when_no_highlights() -> None:
    record = {"conflict_scores": json.dumps([{"start": 6.0, "end": 10.0, "score": 40}])}
    record["asr_segments"] = _lines_json([(8.0, 9.0, "你凭什么？", "角色A")])
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": record}, mapping={}
    )
    climax = payload["episodes"][0]["beats"]["climax"]
    assert climax is not None
    assert climax["from_layer"] == "conflict_scores"
    assert climax["t"] == 8.0, "没有高光时取冲突分最高区间中点"
    assert climax["text"] == "你凭什么？"


def test_missing_sources_mark_unknown_instead_of_guessing() -> None:
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(2), analyses={"ep1": {}}, mapping={}
    )
    assert payload["analyzed_episodes"] == 1, "没有分析记录的集不进入样本统计"
    assert payload["total_episodes"] == 2
    entry = payload["episodes"][0]
    for key in ("dialogue", "timeline", "scenes", "visual_frames", "genre", "conflict", "climax"):
        assert key in entry["unknown"], f"缺 {key} 必须进 unknown"
    metric_keys = ("speech_ratio", "chars_per_second", "closing_gap_s", "avg_shot_s")
    for key in (*metric_keys, "long_shot_ratio"):
        assert entry["metrics"][key] is None
        assert key in entry["unknown"]
    assert entry["dialogue_source"] is None and entry["timeline_source"] is None
    assert all(beat is None for beat in entry["beats"].values())
    hook = entry["ending_hook"]
    assert hook["kind"] == "停帧留白" and hook["candidate"] is True
    assert hook["rule"] == "no_dialogue_line" and hook["evidence"]["t"] == 90.0
    assert hook["gap_s"] is None
    empty = aggregate.build(
        title=TITLE,
        episodes=[{"id": "ep1", "episode_number": 1, "name": "第1集"}],
        analyses={"ep1": {}},
        mapping={},
    )
    bare = empty["episodes"][0]["ending_hook"]
    assert bare["kind"] == "unknown" and bare["evidence"] is None and bare["gap_s"] is None
    assert "duration" in empty["episodes"][0]["unknown"]
    assert payload["genre"]["kind"] == "unknown" and payload["genre"]["value"] is None
    assert payload["motifs"] == []
    scopes = {row["scope"] for row in payload["unknowns"]}
    assert {"genre", "motifs", "dialogue", "visual_frames"} <= scopes
    assert payload["patterns"]["ending_hooks"]["dominant"]["kind"] == "停帧留白"
    assert empty["patterns"]["ending_hooks"]["dominant"] is None


def test_ending_hook_without_dialogue_uses_frame_or_stays_unknown() -> None:
    record = {
        "visual_track": json.dumps({"frames": [{"t": 88.0, "scene": "空镜"}]}),
        "analyzed_at": 1,
    }
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": record}, mapping={}
    )
    hook = payload["episodes"][0]["ending_hook"]
    assert hook["kind"] == "停帧留白"
    assert hook["evidence"]["t"] == 88.0
    assert hook["evidence"]["frame"]["scene"] == "空镜"


def test_motifs_are_keyword_candidates_with_evidence() -> None:
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": _rich_record()}, mapping={}
    )
    motifs = {item["id"]: item for item in payload["motifs"]}
    assert "revenge" in motifs, "台词命中「害死/血债」才列复仇候选"
    revenge = motifs["revenge"]
    assert revenge["kind"] == "candidate"
    assert revenge["episodes"] == [1]
    assert revenge["evidence"][0]["episode"] == 1
    assert revenge["evidence"][0]["keyword"] in {"害死", "血债"}
    assert revenge["evidence"][0]["text"] == "你害死了我爸"
    assert "血债" in revenge["evidence"][0]["text"] or revenge["evidence"][0]["keyword"] == "害死"

    plain = {"asr_segments": _lines_json([(0.0, 2.0, "今天天气不错", "角色A")])}
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": plain}, mapping={}
    )
    assert payload["motifs"] == [], "未命中关键词不许推断母题"
    assert any(row["scope"] == "motifs" for row in payload["unknowns"])


def test_characters_ranked_by_speaking_time_and_mapping_only_merges() -> None:
    ep1 = {
        "asr_segments": _lines_json(
            [
                (0.0, 2.0, "第一句", "角色A"),
                (2.0, 3.5, "第二句", "角色B"),
                (3.5, 4.0, "嗯。", "角色C"),
            ]
        ),
        "ocr_segments": _lines_json([(0.0, 1.0, "字幕里的旁人", "")]),
        "analyzed_at": 1,
    }
    ep2 = {
        "asr_segments": _lines_json([(0.0, 3.0, "跨集台词", "角色A")]),
        "analyzed_at": 2,
    }
    payload = aggregate.build(
        title=TITLE,
        episodes=_episodes(2),
        analyses={"ep1": ep1, "ep2": ep2},
        mapping={"1|角色A": "张三", "2|角色A": "张三"},
    )
    chars = payload["characters"]
    assert payload["characters_total"] == 2, "开口不足 MIN_SPEAK_SECONDS 的标签不算人物"
    assert [c["canonical"] for c in chars] == ["张三", "角色B（第1集）"]
    assert [c["rank"] for c in chars] == [1, 2]
    assert chars[0]["named"] is True and chars[0]["episodes"] == [1, 2]
    assert chars[0]["seconds"] == 5.0
    assert chars[0]["role"] == rules.ROLE_LABELS[0]
    assert chars[0]["kind"] == "candidate"
    assert chars[0]["role_note"] == rules.ROLE_NOTE
    assert all(c["canonical"] != "字幕里的旁人" for c in chars), "OCR 字幕不伪造说话人"
    assert all(ev["episode"] in (1, 2) for c in chars for ev in c["evidence"])
    assert len(chars[0]["evidence"]) == 2


def test_genre_takes_episode_analysis_genre_with_episode_evidence() -> None:
    rec_a = {"genre": "逆袭", "analyzed_at": 1}
    rec_b = {"genre": "逆袭", "analyzed_at": 2}
    rec_c = {"genre": "都市", "analyzed_at": 3}
    payload = aggregate.build(
        title=TITLE,
        episodes=_episodes(3),
        analyses={"ep1": rec_a, "ep2": rec_b, "ep3": rec_c},
        mapping={},
    )
    genre = payload["genre"]
    assert genre["value"] == "逆袭"
    assert genre["kind"] == "source"
    assert genre["episodes"] == [1, 2]
    assert [ev["source"] for ev in genre["evidence"]] == ["episode_analysis.genre"] * 2
    assert [ev["episode"] for ev in genre["evidence"]] == [1, 2]
    assert {row["value"]: row["count"] for row in genre["all"]} == {"逆袭": 2, "都市": 1}
    assert genre["confidence"] == 0.667


def test_ending_rules_cover_six_candidates() -> None:
    assert rules.classify_ending("你到底是谁？")[0] == "逼问"
    assert rules.classify_ending("你给我等着")[0] == "放狠话"
    assert rules.classify_ending("其实我才是亲生女儿")[0] == "抛真相"
    assert rules.classify_ending("我告诉你……")[0] == "半句被打断"
    assert rules.classify_ending("明天见")[0] == "日常话藏暗雷"
    assert rules.classify_ending("")[0] == "停帧留白"
    assert rules.role_for_rank(1) == rules.ROLE_LABELS[0]
    assert rules.role_for_rank(2) == rules.ROLE_LABELS[1]
    assert rules.role_for_rank(4) == rules.ROLE_LABELS[2]


def test_engine_never_touches_llm_and_fingerprint_tracks_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _refuse(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("故事理解引擎不许调 LLM")

    monkeypatch.setattr(llm_client, "client_for", _refuse)
    payload = aggregate.build(
        title=TITLE, episodes=_episodes(1), analyses={"ep1": _rich_record()}, mapping={}
    )
    assert payload["llm_used"] is False
    for module in (sources, rules, extract, aggregate, report):
        source = inspect.getsource(module)
        assert "llm_client" not in source
        assert "chat_json" not in source, "引擎层没有生成/改写入口"

    episodes = _episodes(1)
    first = _rich_record()
    fp1 = aggregate.fingerprint(title=TITLE, episodes=episodes, analyses={"ep1": first}, mapping={})
    fp2 = aggregate.fingerprint(title=TITLE, episodes=episodes, analyses={"ep1": first}, mapping={})
    assert fp1 == fp2, "同一快照哈希稳定"
    changed = {**first, "ocr_segments": _lines_json([(0.2, 1.8, "改了台词", "")])}
    fp3 = aggregate.fingerprint(
        title=TITLE, episodes=episodes, analyses={"ep1": changed}, mapping={}
    )
    assert fp3 != fp1, "台词改动必须让快照过期"
    fp4 = aggregate.fingerprint(
        title=TITLE, episodes=episodes, analyses={"ep1": first}, mapping={"1|角色A": "张三"}
    )
    assert fp4 != fp1, "人工映射改动必须让快照过期"


def test_report_is_pure_function_with_evidence_and_boundary() -> None:
    payload = aggregate.build(
        title=TITLE,
        episodes=_episodes(2),
        analyses={"ep1": _rich_record(), "ep2": {}},
        mapping={"1|角色A": "张三"},
    )
    markdown = report.render_markdown(payload)
    assert "# 《测试剧》故事理解与反推报告 v0" in markdown
    assert "LLM 调用：否（确定性证据抽取）" in markdown
    assert "样本范围：已分析 2 / 共 2 集" in markdown
    assert "题材：逆袭" in markdown and "集号：1" in markdown
    assert "复仇/血债" in markdown and "关键词：害死" in markdown
    assert "张三（主角候选，候选）" in markdown
    assert "### 第1集" in markdown and "### 第2集" in markdown
    assert "未测" in markdown, "缺证据的项必须显式写未测"
    assert "尾钩候选：" in markdown
    assert "边界声明" in markdown
    assert "不提供改写或生成新剧的入口" in markdown
    assert "不覆盖故事档案骨架（story_bible）与人工人物映射" in markdown
