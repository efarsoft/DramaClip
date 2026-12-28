"""识别候选组合：返回形状解析、分离认领与按句切分。"""

from __future__ import annotations

from dramaclip.engines.analysis.asr import candidates
from dramaclip.engines.analysis.models import AsrSegment, WordSpan


def test_text_only_result_gets_times_from_native_words() -> None:
    result = {
        "text": "你好世界",
        "words": [
            {"word": "你好", "start": 1.0, "end": 1.4},
            {"word": "世界", "start": 1.5, "end": 2.0},
        ],
    }
    segments = candidates.parse_segments(result)
    assert len(segments) == 1
    assert segments[0].start == 1.0
    assert segments[0].end == 2.0
    assert [span.word for span in segments[0].words] == ["你", "好", "世", "界"]


def test_diarization_attaches_speaker_by_overlap() -> None:
    segments = [
        AsrSegment(start=0.0, end=2.0, text="你好"),
        AsrSegment(start=1.2, end=2.5, text="世界"),
    ]
    diar = {
        "speaker_turns": [
            {"start": 0.0, "end": 1.0, "speaker_id": "S1"},
            {"start": 1.1, "end": 3.0, "speaker_id": "S2"},
        ]
    }
    assigned = candidates.apply_diarization(diar, segments)
    assert [item.speaker for item in assigned] == ["S1", "S2"]


def test_native_segment_speaker_id_is_not_hidden_by_turn_overlap() -> None:
    """分段自带 speaker_id 时必须直接读取；旧代码误读成 speker_id 后会被相邻轮次覆盖。"""
    result = {
        "segments": [
            {"start": 0.0, "end": 1.0, "speaker_id": "S02", "text": "你好"}
        ],
        "speaker_turns": [
            {"start": 0.0, "end": 1.0, "speaker_id": "S01", "text": "你好"}
        ],
    }
    segments = candidates.parse_segments(result)
    assert segments[0].speaker == "S02"


def test_punctuation_split_keeps_word_spans() -> None:
    segment = AsrSegment(
        start=0.0,
        end=2.0,
        text="你好。世界！",
        words=[
            WordSpan(start=0.0, end=0.4, word="你"),
            WordSpan(start=0.4, end=0.8, word="好"),
            WordSpan(start=1.2, end=1.6, word="世"),
            WordSpan(start=1.6, end=2.0, word="界"),
        ],
    )
    sentences = candidates.split_sentences([segment], "punctuation")
    assert [item.text for item in sentences] == ["你好。", "世界！"]
    assert [span.word for span in sentences[1].words] == ["世", "界"]


def test_pause_split_breaks_on_gap() -> None:
    segment = AsrSegment(
        start=0.0,
        end=2.0,
        text="你好世界",
        words=[
            WordSpan(start=0.0, end=0.4, word="你"),
            WordSpan(start=0.4, end=0.8, word="好"),
            WordSpan(start=1.5, end=1.8, word="世"),
            WordSpan(start=1.8, end=2.0, word="界"),
        ],
    )
    sentences = candidates.split_sentences([segment], "pause")
    assert [item.text for item in sentences] == ["你好", "世界"]


def test_candidate_capabilities_match_the_combination_design() -> None:
    assert candidates.candidate_for("audiocpp-moss-asr") is not None
    vibe = candidates.candidate_for("audiocpp-vibevoice-asr")
    assert vibe is not None and vibe.speakers == "builtin" and vibe.hotword == "context"
    sense = candidates.candidate_for("audiocpp-sensevoice-asr")
    assert sense is not None and sense.stamps == "native" and sense.speakers == "diarize"
    assert sense.options["keep_tags"] is True
    whisper = candidates.candidate_for("audiocpp-whisper-large-v3-turbo")
    assert whisper is not None
    assert whisper.family == "crisperwhisper"
    assert whisper.speakers == "diarize" and whisper.stamps == "native"
    assert whisper.split == "punctuation" and whisper.options["return_timestamps"] is True


def test_punctuation_split_keeps_commas_in_place() -> None:
    """句中标点跟着它前面的字走，不能挪到句尾。"""
    segment = AsrSegment(
        start=0.0,
        end=2.0,
        text="你好，世界。再见！",
        words=[
            WordSpan(start=0.0, end=0.4, word="你"),
            WordSpan(start=0.4, end=0.8, word="好"),
            WordSpan(start=0.8, end=1.2, word="世"),
            WordSpan(start=1.2, end=1.6, word="界"),
            WordSpan(start=1.6, end=1.8, word="再"),
            WordSpan(start=1.8, end=2.0, word="见"),
        ],
    )
    sentences = candidates.split_sentences([segment], "punctuation")
    assert [item.text for item in sentences] == ["你好，世界。", "再见！"]
    assert [(item.start, item.end) for item in sentences] == [(0.0, 1.6), (1.6, 2.0)]
    assert [span.word for span in sentences[0].words] == ["你", "好", "世", "界"]


def test_text_without_words_still_splits_by_punctuation() -> None:
    segment = AsrSegment(start=0.0, end=0.0, text="第一句。 第二句？")
    sentences = candidates.split_sentences([segment], "punctuation")
    assert [item.text for item in sentences] == ["第一句。", "第二句？"]
    assert all(item.words == [] for item in sentences)


def test_halfwidth_punctuation_and_sound_tags_are_cleaned() -> None:
    result = {
        "text": "[Environmental Sounds] 怎么了?没事儿,肩膀有点酸。",
        "words": [
            {"word": "怎", "start": 0.1, "end": 0.2},
            {"word": "么", "start": 0.2, "end": 0.3},
            {"word": "了", "start": 0.3, "end": 0.4},
            {"word": "没", "start": 0.5, "end": 0.6},
            {"word": "事", "start": 0.6, "end": 0.7},
            {"word": "儿", "start": 0.7, "end": 0.8},
            {"word": "肩", "start": 0.8, "end": 0.9},
            {"word": "膀", "start": 0.9, "end": 1.0},
            {"word": "有", "start": 1.0, "end": 1.1},
            {"word": "点", "start": 1.1, "end": 1.2},
            {"word": "酸", "start": 1.2, "end": 1.3},
        ],
    }
    segments = candidates.parse_segments(result)
    assert [item.text for item in segments] == ["怎么了？没事儿，肩膀有点酸。"]
    sentences = candidates.split_sentences(segments, "punctuation")
    assert [item.text for item in sentences] == ["怎么了？", "没事儿，肩膀有点酸。"]


def test_native_words_missing_characters_get_fild_times() -> None:
    """原生逐词时间缺了几个字（Cohere 实测会缺）：对不上的字按相邻实测插值，不造零时长。"""
    result = {
        "text": "怎么肩膀酸",
        "words": [
            {"word": "怎么", "start": 1.0, "end": 1.4},
            {"word": "酸", "start": 2.0, "end": 2.4},
        ],
    }
    (segment,) = candidates.parse_segments(result)
    assert [span.word for span in segment.words] == ["怎", "么", "肩", "膀", "酸"]
    assert all(span.end > span.start for span in segment.words)
    assert [round(span.start, 2) for span in segment.words] == [1.0, 1.2, 1.4, 1.7, 2.0]
    assert fusion_units_ok([segment])


def fusion_units_ok(segments: list[AsrSegment]) -> bool:
    from dramaclip.engines.analysis import fusion

    return fusion._char_units(segments) is not None


def test_segments_take_speaker_from_turns_and_normalize_names() -> None:
    """VibeVoice 这类自带说话人的返回：说话人只在轮次里，按重叠认领；编号归一成 S01。"""
    result = {
        "sample_rate": 16000,
        "segments": [
            {"start_sample": 0, "end_sample": 32000, "text": "[Environmental Sounds]"},
            {"start_sample": 32000, "end_sample": 64000, "text": "第一句？"},
            {"start_sample": 64000, "end_sample": 96000, "text": "第二句！"},
        ],
        "speaker_turns": [
            {"start_sample": 0, "end_sample": 32000, "speaker_id": "", "text": ""},
            {"start_sample": 32000, "end_sample": 64000, "speaker_id": "0", "text": "第一句？"},
            {"start_sample": 64000, "end_sample": 96000, "speaker_id": "1", "text": "第二句！"},
        ],
    }
    segments = candidates.parse_segments(result)
    assert [item.text for item in segments] == ["第一句？", "第二句！"]
    assert [item.speaker for item in segments] == ["S01", "S02"]
    assert [(item.start, item.end) for item in segments] == [(2.0, 4.0), (4.0, 6.0)]


def test_diarization_names_are_normalized() -> None:
    segments = [AsrSegment(start=0.0, end=2.0, text="你好")]
    diar = {"speaker_turns": [{"start": 0.0, "end": 3.0, "speaker_id": "speaker_0"}]}
    assigned = candidates.apply_diarization(diar, segments)
    assert assigned[0].speaker == "S01"


def test_every_engine_candidate_is_registered_as_a_combo() -> None:
    """引擎认的候选与资产登记表里登记的转写候选一一对应，且每个都声明了要哪些伴随模型。"""
    from dramaclip.infra.model_manager.registry import builtin_specs

    combos = {
        spec.model_id
        for spec in builtin_specs()
        if spec.kind == "asr"
        and spec.engine == "audiocpp"
        and not spec.companion
        and spec.repo_id != ""
    }
    assert combos == set(candidates.CANDIDATES)
    for spec in builtin_specs():
        if spec.model_id in candidates.CANDIDATES:
            assert spec.requires, spec.model_id
