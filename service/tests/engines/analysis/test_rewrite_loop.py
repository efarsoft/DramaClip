"""retell 驱动的文案重写循环：gate 报告择优 + 反馈注入（批 ① 下半）。

被测执行体已下沉 flows/narration.py（工程债 ② 首切）；打桩随读者迁移——
gate/write_plan_copy 的 setattr 都打在 flows.narration 上（调用发生的模块）。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)
from dramaclip.engines.narration.retell import RetellReport


class _FakeNotifier:
    def log(self, *args, **kwargs):
        pass


def _report(
    confusions: int,
    *,
    passed: bool = False,
    retell: str = "复述",
    goal_gap: str = "",
    suspense_gap: str = "",
    has_goal: bool | None = None,
) -> RetellReport:
    goal_missing = has_goal is False or (has_goal is None and bool(goal_gap))
    return RetellReport(
        retell=retell,
        answers={
            "protagonist": "主角",
            "goal": "" if goal_missing else "明确目标",
            "transfer": "没有",
            "unresolved": "" if suspense_gap else "未决动作",
        },
        confusions=[{"note": f"卡点{i}"} for i in range(confusions)],
        passed=passed,
        goal_gap=goal_gap,
        suspense_gap=suspense_gap,
    )


def _plan(text: str) -> PlanData:
    segment = TimelineSegment(
        episode_id="ep", start=0.0, end=2.0, audio="narration", narration_id="n0"
    )
    return PlanData(
        mode="cross_narration",
        timeline=[segment],
        narration_texts=[NarrationText(id="n0", text=text, brief="")],
    )


def test_gate_returns_report_and_writes_trace(tmp_path, monkeypatch):
    """gate 返回报告本体（重写循环取卡点），trace 落盘。"""
    import dramaclip.engines.semantic.llm_client as llm_client_mod
    from dramaclip.engines.narration import retell as retell_mod
    from dramaclip.flows import narration as narration_plans

    def fake_retell(text, client, *, audio_context=""):
        return RetellReport(retell="复述", confusions=[{"note": "没听懂"}], passed=False)

    class _Client:
        def chat_json(self, *args, **kwargs):
            return {"retell": "复述", "confusions": [], "passed": True, "reasons": []}

    monkeypatch.setattr(retell_mod, "retell_check", fake_retell)
    monkeypatch.setattr(llm_client_mod, "client_for", lambda _settings: _Client())

    report = narration_plans._retell_gate(
        _plan("文本"), {"narration.retell_check": "1"}, tmp_path, _FakeNotifier()
    )
    assert report is not None and report.passed is False
    saved_file = next(tmp_path.glob("retell_1*.json"))
    saved = json.loads(saved_file.read_text(encoding="utf-8"))
    assert saved["report"]["confusions"][0]["note"] == "没听懂"


def test_rewrite_loop_adopts_passing_rewrite(tmp_path, monkeypatch):
    """重写循环：初稿不达标 → 带卡点重写一次 → 重写稿复述达标才换血。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([_report(4), _report(1, passed=True)])
    copies = iter(["重写稿文本"])

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        assert "复述卡点" in rewrite_notes, "重写必须携带卡点反馈"
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(copies), brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
    )
    assert out.narration_texts[0].text == "重写稿文本"


def test_rewrite_loop_injects_blind_retell(tmp_path, monkeypatch):
    """闭卷复述的具体错位要进重写反馈：只给「persona_mix」标签模型仍要猜。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([
        _report(4, retell="小雨把钱给了洛依，但洛依其实是新娘的姐姐"),
        _report(1, passed=True),
    ])
    copies = iter(["重写稿文本"])

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        assert "观众闭卷复述" in rewrite_notes, "闭卷复述必须进重写反馈"
        assert "小雨把钱给了洛依" in rewrite_notes, "具体错位不能被截掉"
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(copies), brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
    )
    assert out.narration_texts[0].text == "重写稿文本"


def test_rewrite_loop_injects_goal_gap_quote(tmp_path, monkeypatch):
    """has_goal=false 时喂「哪句没交代目标」，不追加「开场三句必须…」这类模板约束。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([
        _report(4, goal_gap="娇娇坐在婚房里先撂话", retell="没看懂她到底要什么"),
        _report(1, passed=True),
    ])
    copies = iter(["重写稿文本"])

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        assert "主角目标缺口原句：「娇娇坐在婚房里先撂话」" in rewrite_notes
        assert "开场三句内" not in rewrite_notes, "不要用模板句替代原句定位"
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(copies), brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
    )
    assert out.narration_texts[0].text == "重写稿文本"


def test_rewrite_loop_injects_scoring_suggestion(tmp_path, monkeypatch):
    """①审计落地：重写反馈并流评分器六维诊断——复述抓听不懂，评分抓不吸引。"""
    from dramaclip.engines.narration import variant_scoring as vs
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([_report(4), _report(1, passed=True)])
    copies = iter(["重写稿文本"])

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        assert "评分建议：钩子再具体一点" in rewrite_notes, "评分诊断必须随卡点入重写"
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(copies), brief="")]
        })

    def fake_score_one(plan_data, angle, settings, *, trace_dir=None):
        assert angle == "角度名"
        return {"dims": {"hook_power": 6.0}, "total": 6.0, "suggestion": "钩子再具体一点"}

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    monkeypatch.setattr(vs, "score_one", fake_score_one)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
        angle_name="角度名",
    )
    assert out.narration_texts[0].text == "重写稿文本"


def test_rewrite_loop_survives_scoring_failure(tmp_path, monkeypatch):
    """评分诊断是增益不是依赖：score_one 抛异常时只缺建议，重写照常进行。"""
    from dramaclip.engines.narration import variant_scoring as vs
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([_report(4), _report(1, passed=True)])
    copies = iter(["重写稿文本"])
    seen_notes: list[str] = []

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        seen_notes.append(rewrite_notes)
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(copies), brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    def _boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(vs, "score_one", _boom)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
        angle_name="角度名",
    )
    assert out.narration_texts[0].text == "重写稿文本"
    assert seen_notes and "评分建议" not in seen_notes[0], "诊断失败不挡重写"


def test_rewrite_loop_keeps_original_when_rewrite_worse(tmp_path, monkeypatch):
    """重写稿复述仍未达标 → 择优保留原稿，不盲采。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([_report(1), _report(6)])
    writes = iter(["重写稿文本"])

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text=next(writes), brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
    )
    assert out.narration_texts[0].text == "初稿文本", "重写更差：保留原稿"


def test_second_round_with_missing_goal_stops_rewrite(tmp_path, monkeypatch):
    """首轮有目标原句可修、修完仍问不出目标：连续两轮，停止换血，不再掷第三轮。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    reports = iter([
        _report(3, goal_gap="初稿文本"),
        _report(3, goal_gap="重写稿文本"),
    ])
    calls: list[int] = []

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        calls.append(round_index)
        return next(reports)

    def fake_write(_plan, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        return _plan.model_copy(update={
            "narration_texts": [NarrationText(id="n0", text="重写稿文本", brief="")]
        })

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
    )
    assert calls == [1, 2], "只允许一轮重写，第二轮仍缺目标就停"
    assert out.narration_texts[0].text == "初稿文本", "目标连续缺失时不采信重写稿"


def test_no_single_goal_goes_back_to_selection_without_spending_a_rewrite(
    tmp_path, monkeypatch,
):
    """找不到可定位的目标原句：这是选材问题，不重写，直接退回选题换角度。"""
    from dramaclip.flows import narration as narration_plans

    plan = _plan("初稿文本")
    wrote: list[Any] = []

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return _report(4, has_goal=False)

    def fake_write(*args, **kwargs):
        wrote.append(kwargs)
        return args[0]

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    with pytest.raises(ValueError, match="回选题"):
        narration_plans._rewrite_copy_until_retellable(
            SimpleNamespace(notifier=_FakeNotifier()),
            plan, {}, {}, mode_label="交叉解说", angle_block="", trace_dir=None,
        )
    assert wrote == [], "无单一目标时不许再付一轮文案调用"


def test_rewrite_loop_only_touches_the_slots_named_by_the_gap(tmp_path, monkeypatch):
    """卡点/缺口能定位到槽位时只改那几槽，通过的槽位逐字保留。"""
    from dramaclip.flows import narration as narration_plans

    timeline = [
        TimelineSegment(
            episode_id="ep", start=float(index * 2), end=float(index * 2 + 2),
            audio="narration", narration_id=f"n{index}",
        )
        for index in range(3)
    ]
    plan = PlanData(
        mode="full_narration",
        timeline=timeline,
        narration_texts=[
            NarrationText(id="n0", text="他叫沈修远", role="身份与目标"),
            NarrationText(id="n1", text="族长扣着药方逼他断亲", role="压力"),
            NarrationText(id="n2", text="真药方到底在谁手里", role="悬念"),
        ],
    )
    reports = iter([
        _report(2, goal_gap="他叫沈修远"),
        _report(0, passed=True),
    ])
    seen_targets: list[list[str]] = []

    def fake_gate(_plan, _settings, _trace, _notifier, *, context=None, round_index=1):
        return next(reports)

    def fake_write(base, _material, _settings, *, mode_label, angle_block,
                   trace_dir, rewrite_notes="", target_ids=None):
        seen_targets.append(list(target_ids or []))
        texts = [
            text.model_copy(update={"text": f"{text.id} 新稿"})
            if text.id in (target_ids or [])
            else text
            for text in base.narration_texts
        ]
        return base.model_copy(update={"narration_texts": texts})

    monkeypatch.setattr(narration_plans, "_retell_gate", fake_gate)
    monkeypatch.setattr(narration_plans.copywriter, "write_plan_copy", fake_write)
    out = narration_plans._rewrite_copy_until_retellable(
        SimpleNamespace(notifier=_FakeNotifier()),
        plan, {}, {}, mode_label="全片解说", angle_block="", trace_dir=None,
    )

    assert seen_targets and "n0" in seen_targets[0]
    assert "n2" not in seen_targets[0], "没被卡点指到的悬念槽不许一起重写"
    assert out.narration_texts[0].text == "n0 新稿"
    assert out.narration_texts[2].text == "真药方到底在谁手里", "通过槽位必须逐字保留"



def test_retell_trace_names_stay_unique_without_trace_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-8：trace_id 为空（LLM 桩/旁路调用）时 fallback 名仍唯一——并发任务不互覆。

    两个「任务」先后各写一份 retell_1：固定名 retell_1.json 会让第二份覆盖
    第一份；job_id 兜底后两份都在。用 monkeypatch 模拟不同 job 上下文。
    """
    import json as _json

    import dramaclip.engines.semantic.llm_client as llm_client_mod
    from dramaclip.engines.narration import retell as retell_mod
    from dramaclip.flows import narration as narration_plans
    from dramaclip.transport import notify as notify_mod

    def fake_retell(text, client, *, audio_context=""):
        return RetellReport(retell="复述", confusions=[{"note": "没听懂"}], passed=False)

    class _Client:
        def chat_json(self, *args, **kwargs):
            return {"retell": "复述", "confusions": [], "passed": True, "reasons": []}

    monkeypatch.setattr(retell_mod, "retell_check", fake_retell)
    monkeypatch.setattr(llm_client_mod, "client_for", lambda _settings: _Client())

    settings = {"narration.retell_check": "1"}
    reports: list[str] = []
    for job_id in ("job-a", "job-b"):
        token = notify_mod._JOB_ID.set(job_id)
        try:
            narration_plans._retell_gate(
                _plan("文本"), settings, tmp_path, _FakeNotifier()
            )
        finally:
            notify_mod._JOB_ID.reset(token)
        saved = next(tmp_path.glob(f"retell_1_{job_id}.json"))
        reports.append(_json.loads(saved.read_text(encoding="utf-8"))["report"]["retell"])
    assert len(list(tmp_path.glob("retell_1*.json"))) == 2, "两份 trace 必须共存，不许覆盖"
