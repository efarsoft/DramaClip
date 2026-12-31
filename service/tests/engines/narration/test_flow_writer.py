"""整篇叙事试验线（W6）：锚定铺轴与解析/重掷行为钉。

铺轴三钉：锚定 quote 精确定位转写段（start/end 取自台词区间，LLM 不再产时间
戳）；无锚句沿用上一句集与光标续写（转场句跟随叙事流）；quote 失配走 difflib
模糊（≥0.55）。重掷一钉：硬审查不过带规则原句重掷。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import flow_prompt, flow_writer
from dramaclip.engines.narration.scriptwriter import Script, ScriptSegment
from dramaclip.engines.semantic.llm_client import (
    LlmResponseFormatError,
    LlmUnavailable,
)
from tests.llm_stub import FakeLlm


def _episode_inputs() -> list[dict[str, Any]]:
    return [
        {
            "number": 1,
            "episode_id": "ep1",
            "duration": 60.0,
            "segments": [
                {"start": 0.0, "end": 4.0, "text": "她把丈夫的药倒进了老鼠洞"},
                {"start": 5.0, "end": 9.0, "text": "丈夫的病总不见好，是药里有人动了手脚"},
                {"start": 10.0, "end": 14.0, "text": "她照常烧水做饭，等着那人露出马脚"},
            ],
        },
        {
            "number": 2,
            "episode_id": "ep2",
            "duration": 50.0,
            "segments": [
                {"start": 0.0, "end": 5.0, "text": "那人终于登门，手里拎着两盒补品"},
            ],
        },
    ]


def _flow_json() -> str:
    return json.dumps(
        {
            "hook": {"quote": "她把丈夫的药倒进了老鼠洞", "text": "一碗药，毒死的不只是老鼠。"},
            "segments": [
                {"quote": "是药里有人动了手脚", "text": "她很快想明白了药的来历。"},
                {"quote": "", "text": "她不动声色地等着。"},
                {"quote": "那人终于登门", "text": "戏中人自己送上了门。"},
                {"quote": "她照常烧水做饭", "text": "收网的时辰到了。"},
            ],
            "cta": {"quote": "等着那人露出马脚", "text": "真相的反转，点左下角看全集。"},
        },
        ensure_ascii=False,
    )


class _FakeLlm(FakeLlm):
    def __init__(self, payload: str) -> None:
        super().__init__()
        self._payload = payload

    def produce(self, _system: str, _user: str) -> Any:
        if len(self.calls) == 1:
            raise ValueError("mock: 第一轮硬审查不过")
        return json.loads(self._payload)


class _AlwaysOkLlm:
    """每轮都产出同一份合法稿（评审层单独打桩，生成层零干扰）。"""

    def __init__(self, payload: str) -> None:
        self._payload = payload
        self.prompts: list[str] = []

    def chat_json(self, _system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.prompts.append(user)
        return json.loads(self._payload)


def test_flow_prompt_carries_hook_forms_and_rhythm_hint() -> None:
    """W7-1：system 带钩子四形态库、user 带语速节奏参考（正向指导）。

    语速口径只有一个数（pace.CHAR_PER_SECOND=3.4）：旧提示词写「每秒约四个字」，
    门禁按 3.4 判超窗，模型照着教的话写、每一句都被自己的门禁判超窗。
    """
    system, user = flow_prompt.build_flow_request(
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
    )
    assert "结局前置" in system and "反常识断言" in system
    assert "绝境点名" in system and "诡异疑问" in system
    assert "每秒约 3.4 个字" in user
    assert "参考不是硬性上限" in user


def test_flow_prompt_carries_scene_emotion_self_check() -> None:
    system, _user = flow_prompt.build_flow_request(
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
    )
    assert "首句是不是正在发生的现场" in system
    assert "环境/肢体/刺痛细节" in system
    assert "人物有没有一丝矛盾或羁绊" in system
    assert "cta 是可选项" in system, "CTA 非必填，'可选' 这句话必须进提示词"


def test_anchor_maps_quote_to_transcript_window(tmp_path: Path) -> None:
    """锚定 quote 精确定位转写段：start/end 取自台词区间（LLM 不产时间戳）。"""
    llm = _FakeLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    # hook 锚在 ep1 的 0-4s 段（hook 窗由 build 铺首窗）；segments[0] 是首个
    # body 句，锚 5-9 段——起点取锚段区间（LLM 不产时间戳）
    first = script.segments[0]
    assert first.episode == 1
    assert first.start == pytest.approx(5.0)
    assert first.end == pytest.approx(9.0)
    assert script.hook.startswith("一碗药")
    assert json.loads(json.dumps(script.model_dump()))  # 可落库


def test_unanchored_line_follows_previous_cursor(tmp_path: Path) -> None:
    """无锚句（quote 空串）：沿用上一句的集与光标续写（转场句跟随叙事流）。"""
    llm = _FakeLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    # 第三个 body 句无锚：episode 沿用上一句（ep1）、起点接其窗尾
    unanchored = script.segments[1]
    assert unanchored.episode == 1
    assert unanchored.start >= script.segments[0].end - 0.01


def test_fuzzy_anchor_catches_close_paraphrase(tmp_path: Path) -> None:
    """quote 与台词高重叠（LLM 摘录带了标点差异）：difflib 模糊兜住。"""
    payload = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药,倒进了老鼠洞", "text": "锚定句。"},
                {"quote": "", "text": "后续。"},
                {"quote": "", "text": "再后续。"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _FakeLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert script.segments[0].episode == 1
    assert script.segments[0].start == pytest.approx(0.0)


def test_llm_unavailable_backoff_then_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(flow_writer.time, "sleep", lambda _s: None)
    llm = _FakeLlm(_flow_json())

    attempts = {"n": 0}

    def _fail_then_ok(_s: str, _u: str, **_k: object) -> Any:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise LlmUnavailable("端点停顿")
        return json.loads(_flow_json())

    monkeypatch.setattr(llm, "chat_json", _fail_then_ok)
    # LlmUnavailable 在轮内被退避吞掉重试（与剧本链同款）；第 2 轮成功即正常返回
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert attempts["n"] == 2, "第 1 轮失败 + 第 2 轮成功 = 恰好两次调用"
    assert script.segments


class _AlwaysRaiseLlm:
    """每轮 chat_json 都抛同一异常，并记录每轮实际发出的 user prompt。"""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc
        self.prompts: list[str] = []
        self.calls = 0

    def chat_json(self, _system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.calls += 1
        self.prompts.append(user)
        raise self._exc


def test_format_failure_feeds_correction_and_skips_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(flow_writer.time, "sleep", lambda s: sleeps.append(s))
    # 异常消息里带模型输出的散文片段；终态用户错误不应把它整段回显。
    prose_marker = "二十万的高定西装五万的表"
    llm = _AlwaysRaiseLlm(
        LlmResponseFormatError(f"LLM 未返回有效 JSON（输出开头：{prose_marker}）")
    )

    with pytest.raises(ValueError) as exc_info:
        flow_writer.write_flow_script(
            llm,
            _episode_inputs(),
            project_name="测试剧",
            angle_block="",
            trace_path=tmp_path / "trace.json",
        )

    assert llm.calls == flow_writer._MAX_ATTEMPTS
    assert sleeps == [], "格式错误不应走 15/30s 网络退避"
    assert "没有返回可解析的 JSON" in llm.prompts[1], "第 2 轮必须带上格式纠错反馈"
    terminal = str(exc_info.value)
    assert "JSON 结构" in terminal and "切换" in terminal
    assert prose_marker not in terminal, "终态错误不得回显模型散文原文"


def test_service_failure_backs_off_without_format_nag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(flow_writer.time, "sleep", lambda s: sleeps.append(s))
    llm = _AlwaysRaiseLlm(LlmUnavailable("端点停顿"))

    with pytest.raises(ValueError, match="端点停顿"):
        flow_writer.write_flow_script(
            llm,
            _episode_inputs(),
            project_name="测试剧",
            angle_block="",
            trace_path=tmp_path / "trace.json",
        )

    assert llm.calls == flow_writer._MAX_ATTEMPTS
    assert len(sleeps) == flow_writer._MAX_ATTEMPTS - 1, "非末轮服务失败按退避等待"
    assert "没有返回可解析的 JSON" not in llm.prompts[1], "网络错误不刷格式纠错"


def test_final_round_hard_audit_is_accepted_with_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T0-1：末轮 audit hard 不再丢稿——返回 script，trace 留 accepted_with_notes。

    非末轮仍按原纪律带规则重掷（调用次数恰好打满 _MAX_ATTEMPTS）。
    """
    from types import SimpleNamespace

    monkeypatch.setattr(
        flow_writer,
        "_audit_hard",
        lambda attempts, script, transcript, durations, prior_texts, by_number=False: (
            [SimpleNamespace(rule_id="HARD_DEMO")],
            [],
        ),
    )
    llm = _AlwaysOkLlm(_flow_json())

    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )

    assert len(llm.prompts) == flow_writer._MAX_ATTEMPTS
    assert len(script.segments) == 4, "末轮收下的是模型最后一稿，不删段"
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert "HARD_DEMO" in trace["attempts"][-1].get("accepted_with_notes", [])
    assert trace["attempts"][-1].get("accepted") is True


def _write_with_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    llm: _AlwaysOkLlm,
    score_one: Any,
    settings: dict[str, str] | None = None,
) -> Any:
    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", score_one)
    return flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings=settings or {"llm.model": "stub", "narration.flow_retell": "0"},
    )


def test_judge_low_score_feeds_suggestion_into_reroll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W7-2：评审总分过低 → 拒稿一次，评审建议原文进下一轮 ask（软反馈）。"""
    llm = _AlwaysOkLlm(_flow_json())
    verdicts = iter(
        [
            {"total": 4.5, "suggestion": "把身份反差提到第一句"},
            {"total": 8.2, "suggestion": "已经是好稿"},
        ]
    )

    def _score_one(plan_data: Any, _angle: str, _settings: Any, **_k: object) -> Any:
        assert plan_data["narration_texts"], "评审喂进来的必须是解说全文"
        return next(verdicts)

    script = _write_with_settings(tmp_path, monkeypatch, llm, _score_one)
    assert script.segments
    assert "上一稿按这些意见重写" not in llm.prompts[0]
    assert "把身份反差提到第一句" in llm.prompts[1]


def test_low_hook_power_rewrites_hook_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """总分过线但 hook_power 低：定向重写一次开场钩子，反馈带具体扣分原因。"""
    llm = _AlwaysOkLlm(_flow_json())
    verdicts = iter(
        [
            {
                "total": 8.1,
                "dims": {"hook_power": 5.0, "cta_pull": 8.0},
                "suggestion": "中段不错",
            },
            {
                "total": 8.2,
                "dims": {"hook_power": 8.0, "cta_pull": 8.0},
                "suggestion": "钩子立住了",
            },
        ]
    )

    def _score_one(*_a: object, **_k: object) -> Any:
        return next(verdicts)

    script = _write_with_settings(tmp_path, monkeypatch, llm, _score_one)
    assert script.segments
    assert len(llm.prompts) == 2
    assert "开头钩子力 5/10" in llm.prompts[1]
    assert "只重写开场钩子" in llm.prompts[1]
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][0]["rejected_by"] == "hook"
    assert trace["attempts"][0]["judge"]["hook_power"] == 5.0


@pytest.mark.parametrize(
    ("field", "needle", "rejected_by"),
    [
        ("cta_pull", "收尾导看力 4/10", "cta"),
        ("rhythm", "节奏力 4/10", "rhythm"),
    ],
)
def test_low_q5_dimension_rewrites_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    needle: str,
    rejected_by: str,
) -> None:
    """Q5 单维低分也定向重写一次，反馈指向对应位置而不是整篇重掷。"""
    llm = _AlwaysOkLlm(_flow_json())
    verdicts = iter(
        [
            {"total": 8.0, "dims": {field: 4.0}, "suggestion": "重点修这一项"},
            {"total": 8.2, "dims": {field: 8.0}, "suggestion": "已修正"},
        ]
    )

    def _score_one(*_a: object, **_k: object) -> Any:
        return next(verdicts)

    script = _write_with_settings(tmp_path, monkeypatch, llm, _score_one)
    assert script.segments
    assert len(llm.prompts) == 2
    assert needle in llm.prompts[1]
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][0]["rejected_by"] == rejected_by


def test_judge_failure_skips_silently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """评审失败返 None：一轮即采纳，生成流程零感知（评审是增益不是依赖）。"""

    def _none(*_a: object, **_k: object) -> None:
        return None

    llm = _AlwaysOkLlm(_flow_json())
    script = _write_with_settings(tmp_path, monkeypatch, llm, _none)
    assert script.segments
    assert len(llm.prompts) == 1


def test_judge_reject_capped_then_adopt_with_annotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """语义预算封顶（2 次）：连拒两轮后第三轮强制采纳（评审低分不挡片），批注进 trace。"""
    calls = {"n": 0}

    def _always_low(*_a: object, **_k: object) -> dict[str, Any]:
        calls["n"] += 1
        return {"total": 3.0, "suggestion": "还是不够狠"}

    llm = _AlwaysOkLlm(_flow_json())
    script = _write_with_settings(tmp_path, monkeypatch, llm, _always_low)
    assert script.segments
    assert calls["n"] == 3  # 轮0/轮1 拒稿烧完共享预算、轮2 强制采纳
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][-1]["judge"]["total"] == pytest.approx(3.0)
    assert trace["attempts"][-1]["judge"]["tier"] == "reject"


def test_default_settings_skips_judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """settings 缺省（测试/直调路径）完全不触发评审——W6 行为逐字节不变。"""

    def _forbid(*_a: object, **_k: object) -> Any:
        raise AssertionError("未传 settings 不该跑评审")

    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", _forbid)
    llm = _AlwaysOkLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert script.segments


class _TwoPhaseLlm:
    """前一轮返 first、之后返 second（闸链拒稿→改稿路径的生成层桩）。"""

    def __init__(self, first: str, second: str) -> None:
        self._first = first
        self._second = second
        self.calls = 0
        self.prompts: list[str] = []

    def chat_json(self, _system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.calls += 1
        self.prompts.append(user)
        return json.loads(self._first if self.calls == 1 else self._second)


def test_same_anchor_deduped_to_unanchored(tmp_path: Path) -> None:
    """W8 同锚去重：两处引用同一句台词，第二句降级无锚续写并留痕。"""
    payload = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "第一处。"},
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "第二处紧挨复读。"},
                {"quote": "那人终于登门", "text": "第三处。"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert script.segments[1].start == pytest.approx(script.segments[0].end)
    assert script.segments[1].end >= script.segments[0].end - 0.01  # 接前尾不重叠
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][-1]["anchor_deduped"] == 1


def test_budget_overs_rejected_then_fixed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """W8 预算闸（先排片后成稿）：画面装不下的句子生成期退回收短。"""
    long_text = "她把丈夫的药倒进了老鼠洞之后" * 8  # ~112 字 est≈25s ≫ 锚窗
    fixed_text = "药的来历她早已看穿。"
    payload_long = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": long_text},
                {"quote": "", "text": "承。"},
                {"quote": "那人终于登门", "text": "转。"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    payload_fixed = payload_long.replace(long_text, fixed_text)
    llm = _TwoPhaseLlm(payload_long, payload_fixed)
    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", lambda *_a, **_k: None)
    # 短集（6s）：锚窗到集尾只有 ~6s，长句 est 才会真超预算
    tight_inputs = [
        {**ep, "duration": 6.0} for ep in _episode_inputs() if ep["number"] == 1
    ]
    script = flow_writer.write_flow_script(
        llm,
        tight_inputs,
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings={"llm.model": "stub", "narration.flow_retell": "0"},
    )
    assert script.segments[0].text == fixed_text
    assert "画面窗只有" in llm.prompts[1]
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][0]["rejected_by"] == "budget"


def test_by_number_overs_no_longer_reject_but_leave_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B：按号链的超窗句不再拒稿——落位已兜底，只把位置意见搭便车进反馈。

    实测稿里预算闸最后一轮不拦（semantic_left=False），2 条超窗句直接进成片；
    而前两轮它又白吃掉语义预算，让复述与评审再无否决权。现在预算只管记账。
    """
    payload = json.dumps(
        {
            "hook": {"text": "一碗药，毒死的不只是老鼠。"},
            "segments": [
                {"no": 1, "text": "她早就知道药里有人动了手脚，只是一直在等那人自己露馅的那一刻。"},
                {"no": 2, "text": "收网的时辰到了。"},
                {"no": None, "text": "她不动声色地等着。"},
                {"no": None, "text": "屋里安静得只剩水壶在响。"},
            ],
            "cta": {"text": "点左下角看全集。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", lambda *_a, **_k: None)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings={"llm.model": "stub", "narration.flow_retell": "0"},
        candidates=_candidate_table(),
    )
    assert len(llm.prompts) == 1, "一轮就交付：超窗不再触发重掷"
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    attempt = trace["attempts"][0]
    assert "rejected_by" not in attempt
    assert attempt["accepted"] is True, "accepted 只在全链通过后写"
    assert attempt["budget_overs"], "位置兜底仍要记账"
    assert "挪到上一段之后" in "\n".join(attempt.get("rewrite_feedback", []))
    assert len(script.segments) == 4, "降级不删句"


def test_retell_gate_rejects_with_typed_fixes_then_adopts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W8 复述闸：缺口分类修订指令进重掷；第二轮通过即采纳。"""
    from dramaclip.engines.narration.retell import RetellReport

    fail = RetellReport(
        retell="她不动声色，但没说她是谁、想要什么",
        answers={
            "protagonist": "她",
            "goal": "",
            "transfer": "没有",
            "unresolved": "她走了",
        },
        confusions=[{"quote": "她不动声色", "issue": "persona_mix", "note": "谁？"}],
        passed=False,
        reasons=["主角目标不明"],
        goal_gap="她不动声色",
    )
    ok = RetellReport(
        retell="主线清楚",
        answers={
            "protagonist": "她，新娘",
            "goal": "保住婚礼",
            "transfer": "没有",
            "unresolved": "婚礼办不办",
        },
        passed=True,
    )
    reports = iter([fail, ok])
    monkeypatch.setattr(
        flow_writer, "retell_check", lambda _t, _c: next(reports)
    )
    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", lambda *_a, **_k: None)
    llm = _AlwaysOkLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings={"llm.model": "stub"},
    )
    assert script.segments
    assert "重写目标" in llm.prompts[1]
    assert "谁、要什么、钱/物从谁到谁" in llm.prompts[1]
    assert "主角目标缺口原句：「她不动声色」" in llm.prompts[1]
    assert "观众闭卷复述" in llm.prompts[1]
    assert "没说她是谁" in llm.prompts[1]
    assert "首次出现处点名身份" in llm.prompts[1]
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][0]["rejected_by"] == "retell"
    assert trace["attempts"][-1]["retell"]["passed"] is True


def test_hook_alt_takes_over_when_primary_weak(tmp_path: Path) -> None:
    """W8 多候选挑优：首选钩子空/过短时备选接管。"""
    payload = json.dumps(
        {
            "hook": {
                "quote": "",
                "text": "",
                "alt": {"quote": "", "text": "备选钩子顶上来了"},
            },
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "一。"},
                {"quote": "", "text": "二。"},
                {"quote": "那人终于登门", "text": "三。"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert script.hook == "备选钩子顶上来了"


def test_hook_alt_replaces_greeting_opening(tmp_path: Path) -> None:
    """首选是寒暄时即使够长也让备选接管（非寒暄 > 长度）。"""
    payload = json.dumps(
        {
            "hook": {
                "quote": "",
                "text": "大家好，今天给大家讲一个家庭故事",
                "alt": {"quote": "", "text": "她把丈夫的药倒进了老鼠洞"},
            },
            "segments": [
                {"quote": "", "text": "一。"},
                {"quote": "丈夫的病总不见好，是药里有人动了手脚", "text": "二。"},
                {"quote": "那人终于登门", "text": "三。"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    script = flow_writer.write_flow_script(
        _AlwaysOkLlm(payload),
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert script.hook == "她把丈夫的药倒进了老鼠洞"


def test_judge_note_tier_recorded_without_reject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W8 双阈值：总分 7~8 记 note 批注不拒稿（tier 进 trace）。"""
    monkeypatch.setattr(
        flow_writer.variant_scoring,
        "score_one",
        lambda *_a, **_k: {"total": 7.5, "suggestion": "略平"},
    )
    llm = _AlwaysOkLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings={"llm.model": "stub", "narration.flow_retell": "0"},
    )
    assert script.segments
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][-1]["judge"]["tier"] == "note"


def test_highlight_flag_carried_into_script(tmp_path: Path) -> None:
    """W8 强拍标注：LLM highlight 透传进 ScriptSegment（铺轴留白窗的消费源）。"""
    payload = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "一。", "highlight": True},
                {"quote": "", "text": "二。"},
                {"quote": "那人终于登门", "text": "三。", "highlight": True},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert [seg.highlight for seg in script.segments] == [True, False, True, False]


def test_emo_flag_carried_into_script_and_garbage_dropped(tmp_path: Path) -> None:
    """语气档透传：合法档进 ScriptSegment.emo，不认识的词静默丢弃（等于平读）。
    2026-12-09 实测：整篇线 12 段里 11 段推不出情绪、全部平读——标语气是正文
    唯一的情绪来源，但「拿不准就不写」必须是真话，不能让一个野词改音色。"""
    payload = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "一。", "emo": "afraid"},
                {"quote": "", "text": "二。", "emo": "勃然大怒"},
                {"quote": "那人终于登门", "text": "三。", "emo": "紧张"},
                {"quote": "", "text": "收尾。"},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert [seg.emo for seg in script.segments] == ["afraid", "", "urgent", ""]


def test_highlight_clamped_to_cap(tmp_path: Path) -> None:
    """W8 钳制：LLM 全标 true 时按句序保留前 4 个，裁剪数进 trace
    （prompt 遵从率不稳是已知问题，代码兜底防退化成拍拍都停）。"""
    payload = json.dumps(
        {
            "hook": {"quote": "", "text": "开场。"},
            "segments": [
                {"quote": "她把丈夫的药倒进了老鼠洞", "text": "一。", "highlight": True},
                {"quote": "", "text": "二。", "highlight": True},
                {"quote": "是药里有人动了手脚", "text": "三。", "highlight": True},
                {"quote": "", "text": "四。", "highlight": True},
                {"quote": "那人终于登门", "text": "五。", "highlight": True},
                {"quote": "", "text": "六。", "highlight": True},
            ],
            "cta": {"quote": "", "text": "引导。"},
        },
        ensure_ascii=False,
    )
    llm = _AlwaysOkLlm(payload)
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
    )
    assert [seg.highlight for seg in script.segments][:4] == [True] * 4
    assert [seg.highlight for seg in script.segments][4:] == [False, False]
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][-1]["highlights_clamped"] == 2


def test_past_copies_injected_and_dice_gate_rejects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W9 跨片避重：历史基准随 <past_copy> 注入 prompt；3-gram 过似的稿被
    语义拒稿一次、第二轮放行——批内三件套同款判据（diversity.too_similar）。"""
    system, user = flow_prompt.build_flow_request(
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        past_copies=["旧稿正文一段足够长的文本用于注入断言占位。"],
    )
    assert "<past_copy>" in user and "旧稿正文" in user

    calls = {"n": 0}

    def _fake_too_similar(_new: str, _old: list[str]) -> bool:
        calls["n"] += 1
        return calls["n"] == 1  # 首轮过似、次轮干净

    monkeypatch.setattr(flow_writer.diversity, "too_similar", _fake_too_similar)
    monkeypatch.setattr(flow_writer.variant_scoring, "score_one", lambda *_a, **_k: None)
    llm = _AlwaysOkLlm(_flow_json())
    script = flow_writer.write_flow_script(
        llm,
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        trace_path=tmp_path / "trace.json",
        settings={"llm.model": "stub", "narration.flow_retell": "0"},
        past_copies=["近期成稿文案。"],
    )
    assert script.segments
    assert calls["n"] == 2  # 首轮被闸拒、次轮放行
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["attempts"][0]["rejected_by"] == "diversity"
    assert "近期成稿文案" in llm.prompts[0]  # 注入侧：基准进生成题目


def test_tail_overflow_falls_forward_to_next_episode() -> None:
    """集尾装不下整句：顺延到下一集开头，绝不留零长度段。

    业主 2026-12-09 裁决「允许一段跨集」。此前 end 被钳在集尾，连续几句无锚续写
    会把 start 顶到集尾、end 也等于集尾（实测 5 句塌成 80.55–80.55）——渲染期
    ``end <= start`` 直接丢弃，文案在时间轴上整段消失。
    """
    episodes = [
        {
            "number": 1,
            "duration": 10.0,
            "segments": [{"start": 8.5, "end": 10.0, "text": "她把门反锁了"}],
        },
        {
            "number": 2,
            "duration": 30.0,
            "segments": [{"start": 0.0, "end": 3.0, "text": "楼下有人敲门"}],
        },
        {
            "number": 3,
            "duration": 30.0,
            "segments": [{"start": 0.0, "end": 3.0, "text": "他没等到回应"}],
        },
    ]
    raw = {
        "hook": {"quote": "", "text": "她把门反锁了"},
        "segments": [
            {"quote": "她把门反锁了", "text": "她把门反锁，谁敲都不开。"},
            {"quote": "", "text": "楼下的脚步停了又走。"},
            {"quote": "", "text": "她靠在门上一直没动。"},
            {"quote": "他没等到回应", "text": "他最后连门都没再敲。"},
        ],
        "cta": {"quote": "", "text": ""},
    }
    script, *_rest = flow_writer._parse_and_layout(raw, episodes)
    assert all(seg.end > seg.start for seg in script.segments), [
        (seg.episode, seg.start, seg.end) for seg in script.segments
    ]
    assert script.segments[1].episode == 2, "集尾装不下应顺延到下一集开头"
    assert script.segments[1].start == 0.0
    assert script.segments[2].episode == 2


def _candidate_table() -> list[Any]:
    """两段真实候选（第 1 集）：4.00-9.00（含台词）与 10.00-14.00。"""
    return [
        flow_writer.Candidate(
            number=1,
            episode_id="ep1",
            episode_number=1,
            start=4.0,
            end=9.0,
            score=88.0,
            scene_count=2,
            quote="丈夫的病总不见好，是药里有人动了手脚",
        ),
        flow_writer.Candidate(
            number=2,
            episode_id="ep1",
            episode_number=1,
            start=10.0,
            end=14.0,
            score=72.0,
            scene_count=1,
            quote="她照常烧水做饭",
        ),
    ]


def test_candidate_block_only_when_table_is_given() -> None:
    """S4：给了候选表才进提示词，没表就是旧链路（不额外塞块）。"""
    _system, plain = flow_prompt.build_flow_request(
        _episode_inputs(), project_name="测试剧", angle_block=""
    )
    assert "选段表" not in plain
    _system, with_table = flow_prompt.build_flow_request(
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        candidates=_candidate_table(),
    )
    assert "选段表·本轮按号选段" in with_table
    assert "1. 第1集 4.00-9.00s" in with_table
    assert "冲突 88" in with_table
    assert '"no": 选段号' in with_table
    assert '"emo": "语气档，可选"' in with_table
    assert "不必填满" in with_table


def test_by_number_system_drops_time_and_count_self_check() -> None:
    """按号链不教「查时间起止 / 段数达下限」——那两件都不是模型能管的事。

    时间由候选段真实起止 + 落位决定，模型不写时间码；「段数达到要求下限」还与选段表
    的「不必填满」正面冲突。引文链（无候选表）照旧保留这句。
    """
    by_number, _user = flow_prompt.build_flow_request(
        _episode_inputs(),
        project_name="测试剧",
        angle_block="",
        candidates=_candidate_table(),
    )
    assert "段数达到要求下限" not in by_number
    assert "时间起止真实递增" not in by_number
    assert "句子数跟着故事走" in by_number
    quote_chain, _user = flow_prompt.build_flow_request(
        _episode_inputs(), project_name="测试剧", angle_block=""
    )
    assert "段数达到要求下限" in quote_chain, "引文链仍由模型给时间，这句不能删"


def test_placement_owned_hard_rules_recorded_not_rejected() -> None:
    """按号链上时间/重叠违例只记账不拒稿：模型改不动时间码，拒稿只白烧一轮。"""
    script = Script(
        hook="一碗药，毒死的不只是老鼠。",
        segments=[
            ScriptSegment(
                episode=1, start=90.0, end=95.0, text="她把这句话咽回肚子里。"
            ),
            ScriptSegment(
                episode=1, start=95.0, end=99.0, text="她照常烧水做饭，等那人露马脚。"
            ),
        ],
        cta="点开全集看结局。",
    )
    attempts: list[dict[str, Any]] = [{"parsed": True}]
    hard, _soft = flow_writer._audit_hard(
        attempts,
        script,
        transcript=[{"episode": 1, "start": 0.0, "end": 10.0, "text": "台词"}],
        durations={1: 20.0},
        prior_texts=None,
        by_number=True,
    )
    assert hard == [], "落位-owned 的时间/重叠违例不该进拒稿清单"
    assert attempts[-1]["audit"]["placement"], "必须记账，漏账就查不到落位 bug"
    assert "STRUCT_TIME_BOUNDS" in attempts[-1]["audit"]["placement"]
    # 引文链照旧拒稿
    attempts2: list[dict[str, Any]] = [{"parsed": True}]
    hard2, _soft2 = flow_writer._audit_hard(
        attempts2,
        script,
        transcript=[{"episode": 1, "start": 0.0, "end": 10.0, "text": "台词"}],
        durations={1: 20.0},
        prior_texts=None,
    )
    assert [f.rule_id for f in hard2] == ["STRUCT_TIME_BOUNDS"]


def test_candidate_no_places_on_the_true_span() -> None:
    """按号落位用的是候选真实起止：不按估算外推、不吸附引文。"""
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 1, "text": "药的来历，她早就清楚了。"},
            {"no": 2, "text": "收网的时辰到了。"},
            {"no": None, "text": "她不动声色地等着。"},
            {"no": None, "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, overs, _deduped, _clamped, invalid = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    assert invalid == []
    first, second, third, _fourth = script.segments
    assert (first.episode, first.start, first.end) == (1, 4.0, 9.0)
    assert (second.episode, second.start, second.end) == (1, 10.0, 14.0)
    assert third.start >= second.end, "无号续写跟随光标，不倒序"
    assert overs == []


def test_candidate_no_text_longer_than_window_borrows_then_degrades() -> None:
    """B（业主 2026-12-10 裁决）：超窗句不删句，先借空隙，借不到降级无锚续写。

    旧行为是「超窗进 overs → 拒稿让模型收短」，实测三处失灵：模型不会算字数、
    最后一轮照样带批注进成片、收短会删事实。现在位置问题由落位兜底，只记账。
    """
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 1, "text": "她早就知道药里有人动了手脚，只是一直在等那人自己露馅的那一刻。"},
            {"no": 2, "text": "收网的时辰到了。"},
            {"no": None, "text": "她不动声色地等着。"},
            {"no": None, "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, overs, _d, _c, _i = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    # 第 1 段窗 4.0-9.0（5s），这句估算 ~9.7s；下一段被用到的候选从 10.0 起，
    # 只借到 6.0s → 借不到，降级为无锚续写（首句从本集开头起）。
    assert overs and overs[0]["no"] == 1
    assert overs[0]["kind"] == "degraded"
    assert overs[0]["avail_s"] == 5.0
    assert len(script.segments) == 4, "降级不删句：四句都还在"
    assert script.segments[0].text.startswith("她早就知道药里有人动了手脚")


def test_candidate_no_borrows_gap_when_next_used_segment_is_far() -> None:
    """借空隙：超窗句顺延到装得下，不越集尾、不压下一段**被用到**的候选。"""
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 1, "text": "她早就知道药里有人动了手脚，只是一直在等。"},
            {"no": 2, "text": "收网的时辰到了。"},
            {"no": None, "text": "她不动声色地等着。"},
            {"no": None, "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, overs, _d, _c, _i = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    # 第 1 段窗 4.0-9.0（5s），这句估算 ~6.2s；下一段被用到的候选从 10.0 起，
    # 空隙 6.0s 装得下 → 借空隙，窗口顺延到 10.0，不压第 2 段。
    assert overs and overs[0]["kind"] == "borrowed"
    first, second = script.segments[0], script.segments[1]
    assert first.start == 4.0, "起点仍是候选真实起点"
    assert first.end == pytest.approx(10.0), "顺延到装得下，且不越过下一段起点"
    assert (second.episode, second.start, second.end) == (1, 10.0, 14.0)


def test_unknown_candidate_no_is_reported_not_silently_moved() -> None:
    """号写错：记账 + 退回重写，这句降级走引文而不是落到随机位置。"""
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 99, "quote": "是药里有人动了手脚", "text": "她很快想明白了药的来历。"},
            {"no": 2, "text": "收网的时辰到了。"},
            {"quote": "", "text": "她不动声色地等着。"},
            {"quote": "", "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, _overs, _d, _c, invalid = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    assert invalid == [99]
    assert script.segments[0].episode == 1


def test_same_candidate_twice_deduped_to_continuation() -> None:
    """一段被两句引用＝紧挨复读：第二句降级无锚续写（W8 纪律在新链路上照旧）。"""
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 1, "text": "药的来历，她早就清楚了。"},
            {"no": 1, "text": "她甚至算准了那人来的日子。"},
            {"no": 2, "text": "收网的时辰到了。"},
            {"no": None, "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, _o, deduped, _c, _i = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    assert deduped == 1
    assert script.segments[0].start == 4.0
    assert script.segments[1].start >= script.segments[0].end

def test_candidate_out_of_order_is_reported_and_never_zero_length() -> None:
    """跳序选号：不把已铺过的位置倒回去压盖，也不留 end<start 的零长度段。"""
    raw = {
        "hook": {"quote": "", "text": "一碗药，毒死的不只是老鼠。"},
        "segments": [
            {"no": 2, "text": "收网的时辰到了。"},
            {"no": 1, "text": "药的来历，她早就清楚了。"},
            {"no": None, "text": "她不动声色地等着。"},
            {"no": None, "text": "屋里安静得只剩水壶在响。"},
        ],
        "cta": {"quote": "", "text": "点左下角看全集。"},
    }
    script, _o, _d, _c, invalid = flow_writer._parse_and_layout(
        raw, _episode_inputs(), _candidate_table()
    )
    assert invalid == [1]
    assert all(seg.end > seg.start for seg in script.segments)


