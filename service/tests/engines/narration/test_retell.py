"""复述测试（retell）：四项事实、旁白引用校验与降级。"""

from __future__ import annotations

from typing import Any

import pytest

from dramaclip.engines.narration.retell import _FAIL_CONFUSIONS, retell_check
from dramaclip.engines.semantic.llm_client import LlmUnavailable


class _StubClient:
    """桩 LlmClient：chat_json 返回预置 answer，记录收到的 prompt。"""

    def __init__(self, answer: Any, fail: bool = False) -> None:
        self._answer = answer
        self._fail = fail
        self.calls: list[tuple[str, str]] = []

    def chat_json(self, system: str, user: str, temperature: float | None = None, **_k: Any) -> Any:
        if self._fail:
            raise LlmUnavailable("LLM 未配置")
        self.calls.append((system, user))
        return self._answer


def _answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "retell": "林昭想救女儿，被卷入案子，结尾停在警察敲门。",
        "answers": {
            "protagonist": "林昭，父亲，和前妻争女儿",
            "goal": "把女儿从案子里捞出来",
            "transfer": "没有",
            "unresolved": "警察敲门时他开不开门",
        },
        "confusions": [],
    }
    base.update(overrides)
    return base


TEXT = "林昭站在门口。\n林昭想救女儿。\n结尾停在警察敲门。"


def test_retell_pass_on_clean_answer() -> None:
    client = _StubClient(_answer())
    report = retell_check(TEXT, client)  # type: ignore[arg-type]
    assert report.passed is True
    assert report.reasons == []
    assert report.answer("goal") == "把女儿从案子里捞出来"
    # 旁白作为 user 消息原样进 prompt；没有原声时不出现第二个通道
    assert client.calls[0][1] == f"【解说旁白】\n{TEXT}"
    assert "普通观众" in client.calls[0][0]


def test_retell_fails_on_missing_goal_or_ending() -> None:
    text = "她站在门口。\n她转身走了。"
    report = retell_check(  # type: ignore[arg-type]
        text,
        _StubClient(
            _answer(
                answers={
                    "protagonist": "她，新娘",
                    "goal": "",
                    "transfer": "没有",
                    "unresolved": "",
                },
                goal_gap="她站在门口",
                suspense_gap="她转身走了",
            )
        ),
    )
    assert report.passed is False
    assert "主角目标不明" in report.reasons
    assert "结尾处境与悬念不明" in report.reasons
    assert report.goal_gap == "她站在门口"
    assert report.suspense_gap == "她转身走了"


def test_retell_fails_on_missing_protagonist() -> None:
    report = retell_check(  # type: ignore[arg-type]
        TEXT,
        _StubClient(
            _answer(
                answers={
                    "protagonist": "",
                    "goal": "救女儿",
                    "transfer": "没有",
                    "unresolved": "开不开门",
                }
            )
        ),
    )
    assert report.passed is False
    assert "主角不明" in report.reasons


def test_retell_drops_quotes_not_in_narration() -> None:
    """裁判改写或误引原声：只留痕，不进 confusions、不触发阈值。"""
    confusions = [
        {"quote": "原声里的脏字幕", "issue": "unclear", "note": "听不清"}
        for _ in range(_FAIL_CONFUSIONS)
    ]
    report = retell_check(TEXT, _StubClient(_answer(confusions=confusions)))  # type: ignore[arg-type]
    assert report.passed is True
    assert report.confusions == []
    assert len(report.ungrounded) == _FAIL_CONFUSIONS


def test_retell_fails_when_grounded_confusions_reach_threshold() -> None:
    text = "\n".join(f"片段{i}。" for i in range(_FAIL_CONFUSIONS))
    confusions = [
        {"quote": f"片段{i}", "issue": "dense", "note": "太密"}
        for i in range(_FAIL_CONFUSIONS)
    ]
    report = retell_check(text, _StubClient(_answer(confusions=confusions)))  # type: ignore[arg-type]
    assert report.passed is False
    assert f"卡点达 {_FAIL_CONFUSIONS} 处" in report.reasons
    # 低于阈值（1-3 处）仍通过——单点卡顿可能是观众个体差异
    few = retell_check(text, _StubClient(_answer(confusions=confusions[:2])))  # type: ignore[arg-type]
    assert few.passed is True


def test_retell_audio_context_is_not_citable() -> None:
    client = _StubClient(
        _answer(
            confusions=[{"quote": "原声脏字幕", "issue": "unclear", "note": "卡"}],
        )
    )
    report = retell_check(TEXT, client, audio_context="原声脏字幕")  # type: ignore[arg-type]
    assert "【解说旁白】" in client.calls[0][1]
    assert "【原声摘录·只作理解上下文，不得引用】" in client.calls[0][1]
    assert report.confusions == []
    assert len(report.ungrounded) == 1


def test_retell_sanitizes_malformed_confusions() -> None:
    answer = _answer(confusions=[{"quote": 123, "issue": None}, "不是字典", {"note": "缺 quote"}])
    report = retell_check(TEXT, _StubClient(answer))  # type: ignore[arg-type]
    # 非字典条目丢弃；字典条目字段强制转字符串截断；不在旁白里的进 ungrounded
    assert report.confusions == []
    assert len(report.ungrounded) == 2
    assert all(set(c) == {"quote", "issue", "note"} for c in report.ungrounded)
    assert all(isinstance(v, str) for c in report.ungrounded for v in c.values())


def test_retell_missing_answers_degrades_to_fail() -> None:
    report = retell_check(TEXT, _StubClient({"retell": "没记住", "confusions": []}))  # type: ignore[arg-type]
    assert report.passed is False
    assert "主角不明" in report.reasons


def test_retell_raises_on_non_dict_answer() -> None:
    with pytest.raises(ValueError, match="JSON 对象"):
        retell_check(TEXT, _StubClient(["不是对象"]))  # type: ignore[arg-type]


def test_retell_propagates_llm_unavailable() -> None:
    # 软质检的降级发生在调用方（管线/gateway 捕获），模块本身如实抛出
    with pytest.raises(LlmUnavailable):
        retell_check(TEXT, _StubClient(None, fail=True))  # type: ignore[arg-type]
