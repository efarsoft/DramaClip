"""语义情绪翻译层：认得出的档要落到正确的维度，认不出的一律不动。"""

from __future__ import annotations

import pytest

from dramaclip.engines.tts import emotion


def test_each_label_lands_on_its_own_dimension() -> None:
    """angry 是第二维、sad 第三维、afraid 第四维——顺序错了情绪就串味。"""
    assert emotion.to_vector("angry")[1] == 0.8
    assert emotion.to_vector("sad")[2] == 0.8
    # afraid 系数 1.25（0.8×1.25=1.0）：它和 urgent 同落第四维，全靠强度区分。
    assert emotion.to_vector("afraid")[3] == 1.0
    assert emotion.to_vector("urgent")[3] == 0.8
    assert emotion.to_vector("surprised")[6] == 0.8
    assert emotion.to_vector("calm")[7] == 0.8


def test_suspense_no_longer_shares_the_afraid_dimension() -> None:
    """2026-12-09：urgent/afraid/suspense 原本全落 afraid 维且强度相同，标了不同档
    配音参数逐字一样。suspense 改走 melancholic（压低留白），并按系数收着给。"""
    assert emotion.to_vector("suspense")[5] == 0.64
    assert emotion.to_vector("suspense")[3] == 0.0


def test_unknown_emotion_is_silence_not_a_guess() -> None:
    """认不出的情绪返回全零：宁可不干预音色，也不猜一个维度去改人家的声音。"""
    assert emotion.to_vector("") == [0.0] * 8
    assert emotion.to_vector("略带忧郁") == [0.0] * 8
    assert emotion.to_instruct("") == ""


def test_intensity_is_clamped_to_the_official_range() -> None:
    """单维上限 1.2、总和上限 1.5：超界会被模型糊成一团，不能交给上游随手写。"""
    assert emotion.to_vector("angry", 5.0)[1] == 1.2
    assert emotion.to_vector("angry", -1.0)[1] == 0.0
    assert sum(emotion.to_vector("angry", 1.2)) <= 1.5


@pytest.mark.parametrize("word", ["紧张", "紧迫"])
def test_chinese_aliases_resolve_to_a_label(word: str) -> None:
    """上游写中文也认——但只认少数常见写法，不建同义词词典。"""
    assert emotion.normalize_emotion(word) == "urgent"


def test_cosyvoice_gets_instructions_not_a_vector() -> None:
    """没有八维向量的引擎拿指令文本：同一语义档，两种翻译。"""
    assert "紧迫" in emotion.to_instruct("urgent")
    assert "怒气" in emotion.to_instruct("angry")


def test_explicit_emo_beats_the_role_fallback() -> None:
    """两路来源：模型标了语气就用它，没标才按 role/brief 推（强拍 → urgent）。
    推不出返回空串——空串是有效答案，写死默认档会让全片一个腔调。"""

    class Slot:
        def __init__(self, **kw: str) -> None:
            self.emo = kw.get("emo", "")
            self.role = kw.get("role", "")
            self.brief = kw.get("brief", "")

    assert emotion.for_item(Slot(emo="sad", role="强拍")) == "sad"
    assert emotion.for_item(Slot(role="强拍")) == "urgent"
    assert emotion.for_item(Slot(role="收尾引导")) == "suspense"
    assert emotion.for_item(Slot(emo="勃然大怒", role="强拍")) == "urgent"
    assert emotion.for_item(Slot()) == ""
    assert emotion.for_item(None) == ""
