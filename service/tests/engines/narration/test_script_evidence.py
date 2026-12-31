"""写稿证据索引与跨集称谓表：渲染、预算与两条写稿链接入。"""

from __future__ import annotations

from dramaclip.engines.narration import flow_prompt, script_evidence, scriptwriter


def _episode(
    number: int,
    *,
    cast: tuple[str, ...] = (),
    segments: list[dict] | None = None,
    highlights: list[dict] | None = None,
    conflicts: list[dict] | None = None,
) -> dict:
    return {
        "number": number,
        "episode_id": f"ep{number}",
        "duration": 120.0,
        "cast": list(cast),
        "segments": list(segments or []),
        "highlights": list(highlights or []),
        "conflict_scores": list(conflicts or []),
    }


def _seg(start: float, end: float, text: str, speaker: str = "") -> dict:
    return {"start": start, "end": end, "text": text, "speaker": speaker}


def test_evidence_index_lists_windows_chronologically_with_quotes() -> None:
    episode = _episode(
        1,
        segments=[
            _seg(0.0, 10.0, "你先坐下。"),
            _seg(20.0, 24.0, "她当众撕了婚书。"),
            _seg(24.0, 28.0, "顾家没人敢拦。"),
        ],
        highlights=[{"start": 20.0, "end": 28.0, "score": 9.0, "reason": "撕婚书"}],
        conflicts=[{"start": 0.0, "end": 10.0, "score": 5.0, "reason": ""}],
    )
    text = script_evidence.format_evidence_index([episode])
    assert "关键时刻索引" in text
    assert "【第1集·关键时刻】" in text
    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert len(lines) == 2
    assert "00:00-00:10 冲突 5.0" in lines[0]
    assert "「你先坐下。」" in lines[0]
    assert "00:20-00:28 高光 9.0｜撕婚书" in lines[1]
    assert "「她当众撕了婚书。」" in lines[1] and "「顾家没人敢拦。」" in lines[1]
    assert lines[0].split(" ")[1].startswith("00:00")
    assert lines[1].split(" ")[1].startswith("00:20")


def test_evidence_index_skips_episodes_without_windows() -> None:
    inputs = [
        _episode(1, segments=[_seg(0.0, 2.0, "没有窗口")]),
        _episode(
            2,
            segments=[_seg(5.0, 8.0, "有窗口")],
            highlights=[{"start": 5.0, "end": 8.0, "score": 7.0, "reason": ""}],
        ),
    ]
    text = script_evidence.format_evidence_index(inputs)
    assert "第1集" not in text
    assert "第2集" in text
    assert script_evidence.format_evidence_index([inputs[0]]) == ""


def test_evidence_index_dedupes_overlapping_windows() -> None:
    episode = _episode(
        1,
        highlights=[{"start": 10.0, "end": 30.0, "score": 9.0, "reason": "高光"}],
        conflicts=[{"start": 12.0, "end": 20.0, "score": 8.0, "reason": "重叠"}],
    )
    text = script_evidence.format_evidence_index([episode])
    assert text.count("- 00:10") == 1
    assert "重叠" not in text


def test_evidence_index_budget_keeps_one_window_per_episode() -> None:
    inputs = [
        _episode(
            number,
            highlights=[
                {"start": 10.0, "end": 20.0, "score": 4.0, "reason": ""},
                {"start": 40.0, "end": 50.0, "score": 9.0, "reason": ""},
            ],
        )
        for number in range(1, 81)
    ]
    text = script_evidence.format_evidence_index(inputs)
    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert len(lines) == 80
    assert "00:40-00:50" in lines[0]
    assert "00:10-00:20" not in text


def test_character_table_aggregates_cast_and_named_speakers() -> None:
    inputs = [
        _episode(
            1,
            cast=("大哥", "老板"),
            segments=[_seg(0.0, 3.0, "台词一", "沈修远")],
        ),
        _episode(
            2,
            cast=("大哥",),
            segments=[
                _seg(0.0, 2.0, "台词二", "角色A"),
                _seg(2.0, 4.0, "台词三", "未标注"),
            ],
        ),
        _episode(3, segments=[_seg(0.0, 2.0, "台词四", "沈修远")]),
    ]
    text = script_evidence.format_character_table(inputs)
    assert "跨集人物与称谓表" in text
    assert "大哥（第1-2集）" in text
    assert "老板（第1集）" in text
    assert "沈修远（第1、3集）" in text
    assert "角色A" not in text
    assert "未标注" not in text


def test_character_table_attaches_speaker_and_quote_context() -> None:
    inputs = [
        _episode(
            1,
            cast=("顾总", "顾太太"),
            segments=[
                _seg(0.0, 3.0, "顾总，合同我放桌上了。", "林晚"),
                _seg(3.0, 6.0, "顾总不会见你。", "角色A"),
            ],
        ),
    ]
    text = script_evidence.format_character_table(inputs)
    assert "顾总（第1集；林晚说过「顾总，合同我放桌上了。」）" in text
    assert "顾太太（第1集）" in text
    assert "角色A" not in text


def test_character_table_absent_without_evidence() -> None:
    inputs = [_episode(1, segments=[_seg(0.0, 2.0, "台词", "角色A")])]
    assert script_evidence.format_character_table(inputs) == ""
    assert script_evidence.script_context_suffix(inputs) == ""


def test_context_suffix_orders_blocks_and_skips_empty() -> None:
    episode = _episode(
        1,
        cast=("老板",),
        highlights=[{"start": 0.0, "end": 4.0, "score": 6.0, "reason": ""}],
    )
    text = script_evidence.script_context_suffix([episode], "画面轨块", "哑段块")
    assert text.startswith("\n\n关键时刻索引")
    assert text.index("跨集人物与称谓表") < text.index("画面轨块") < text.index("哑段块")
    no_mute = script_evidence.script_context_suffix([episode], "", "")
    assert "哑段块" not in no_mute


def _episode_for_prompt() -> list[dict]:
    return [
        _episode(
            1,
            cast=("大姐", "姐夫"),
            segments=[
                _seg(0.0, 3.0, "你嫁进顾家三年。", "林晚"),
                _seg(3.0, 6.0, "她当众撕了婚书。", "林晚"),
            ],
            highlights=[{"start": 3.0, "end": 6.0, "score": 9.0, "reason": "撕婚书"}],
        )
    ]


def test_script_request_includes_evidence_and_character_table() -> None:
    _, user = scriptwriter.build_script_request(
        _episode_for_prompt(),
        project_name="测试剧",
        angle_block="角度：她当众撕婚书。",
    )
    assert "关键时刻索引" in user
    assert "跨集人物与称谓表" in user
    assert "大姐（第1集）" in user
    assert "林晚（第1集）" in user
    assert "撕婚书" in user


def test_flow_request_includes_evidence_and_character_table() -> None:
    _, user = flow_prompt.build_flow_request(
        _episode_for_prompt(),
        project_name="测试剧",
        angle_block="角度：她当众撕婚书。",
    )
    assert "关键时刻索引" in user
    assert "跨集人物与称谓表" in user
    assert "林晚（第1集）" in user
