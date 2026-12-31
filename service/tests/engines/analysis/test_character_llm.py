"""character_llm：Prompt 构造、模型输出清洗防幻觉、多来源融合优先级。"""

from __future__ import annotations

from dramaclip.engines.analysis import character_llm


def _segments(*items: tuple[str, str]) -> list[dict]:
    return [{"speaker": speaker, "text": text} for speaker, text in items]


def test_build_prompt_contains_keys_lines_and_hints() -> None:
    per_episode = [(1, _segments(("S01", "子瑶，别走"), ("S02", "我不听")))]
    prompt = character_llm.build_user_prompt(
        per_episode, rule_hints={"1|S02": "子瑶"}
    )

    assert "1|S01：子瑶，别走" in prompt
    assert "1|S02：我不听" in prompt
    assert "1|S02 → 子瑶" in prompt


def test_build_prompt_contains_global_identity_hints() -> None:
    prompt = character_llm.build_user_prompt(
        [(1, _segments(("S01", "顾总好")))],
        known_mapping={"1|S01": "顾总"},
        aliases={"顾总": "顾晏辰"},
    )

    assert "1|S01 → 顾总" in prompt
    assert "顾总 = 顾晏辰" in prompt


def test_parse_keeps_structured_aliases() -> None:
    rows = character_llm.parse_suggestions(
        {
            "characters": [
                {
                    "speaker_key": "1|S01",
                    "name": "顾晏辰",
                    "confidence": "high",
                    "aliases": ["顾总", "晏辰", "顾晏辰", "这是一个不该作为别名的长句子"],
                }
            ]
        },
        {"1|S01"},
    )

    assert rows[0]["aliases"] == ["顾总", "晏辰"]


def test_parse_accepts_valid_and_maps_episode_label() -> None:
    valid = {"1|S01", "2|S03"}
    raw = {
        "characters": [
            {"speaker_key": "1|S01", "name": "母亲", "confidence": "high",
             "reason": "被喊妈"},
            {"speaker_key": "2|S03", "name": "顾晏辰", "confidence": "中"},
        ]
    }

    rows = character_llm.parse_suggestions(raw, valid)

    by_key = {row["speaker_key"]: row for row in rows}
    assert set(by_key) == {"1|S01", "2|S03"}
    first = by_key["1|S01"]
    assert first["episode_number"] == 1
    assert first["label"] == "S01"
    assert first["source"] == "llm"
    assert first["confidence"] == "high"
    assert first["evidence"][0]["kind"] == "llm"
    assert first["evidence"][0]["text"] == "被喊妈"
    # 中文置信度归一。
    assert by_key["2|S03"]["confidence"] == "medium"


def test_parse_drops_hallucinated_keys_bad_names_and_low_confidence() -> None:
    valid = {"1|S01"}
    raw = [
        {"speaker_key": "9|S99", "name": "不存在", "confidence": "high"},  # 幻觉键
        {"speaker_key": "1|S01", "name": "S07", "confidence": "high"},      # 编号名
        {"speaker_key": "1|S01", "name": "他", "confidence": "high"},       # 代词
        {"speaker_key": "1|S01", "name": "你到底想怎么样啊", "confidence": "high"},  # 整句
        {"speaker_key": "1|S01", "name": "路人甲", "confidence": "low"},    # 低置信
        {"speaker_key": "1|S01", "name": "母亲", "confidence": "high"},     # 唯一合法
    ]

    rows = character_llm.parse_suggestions(raw, valid)

    assert len(rows) == 1
    assert rows[0]["name"] == "母亲"


def test_parse_dedupes_and_accepts_data_wrapper() -> None:
    valid = {"1|S01"}
    raw = {"data": [
        {"speaker_key": "1|S01", "name": "顾总", "confidence": "medium"},
        {"speaker_key": "1|S01", "name": "顾总", "confidence": "high"},
    ]}

    rows = character_llm.parse_suggestions(raw, valid)
    assert len(rows) == 1


def _row(key: str, confidence: str, source: str, name: str) -> dict:
    return {"speaker_key": key, "confidence": confidence, "source": source, "name": name}


def test_merge_prefers_higher_confidence_then_hard_rule_evidence() -> None:
    # LLM high 压过规则 medium。
    merged = character_llm.merge_candidates(
        [_row("1|S01", "medium", "rule", "妈妈")],
        [_row("1|S01", "high", "llm", "苏婉清")],
    )
    assert merged[0]["name"] == "苏婉清"

    # 同 high 档时规则的可回溯原句优先于模型推断。
    merged_tie = character_llm.merge_candidates(
        [_row("1|S02", "high", "rule", "子瑶")],
        [_row("1|S02", "high", "llm", "顾子瑶")],
    )
    assert merged_tie[0]["name"] == "子瑶"

    # 不同键各自保留。
    merged_distinct = character_llm.merge_candidates(
        [_row("1|S01", "medium", "rule", "妈")],
        [_row("2|S02", "high", "llm", "顾晏辰")],
    )
    assert {row["speaker_key"] for row in merged_distinct} == {"1|S01", "2|S02"}
