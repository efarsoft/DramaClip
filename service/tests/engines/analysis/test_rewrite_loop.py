"""retell 驱动的文案重写循环：gate 报告择优 + 反馈注入（批 ① 下半）。

被测执行体已下沉 flows/narration.py（工程债 ② 首切）；打桩随读者迁移——
gate/write_plan_copy 的 setattr 都打在 flows.narration 上（调用发生的模块）。
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines import llm_trace
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)
from dramaclip.engines.narration.retell import RetellReport


class _FakeNotifier:
    def log(self, *args, **kwargs):
        pass


def _report(confusions: int, *, passed: bool = False) -> RetellReport:
    return RetellReport(
        retell="复述",
        confusions=[{"note": f"卡点{i}"} for i in range(confusions)],
        passed=passed,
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


def _six_plan() -> PlanData:
    texts = [
        "汪言刚到酒店门口就被人堵住，红包塞了一轮又一轮，门还是没开。",
        "许娇娇把话撂下：钻戒不买就不领证，今天这钱他掏也得掏，不掏也得掏。",
        "洛依踩着高跟鞋进门，一张黑卡拍在前台：这场婚礼，现在我说了算。",
        "许娇娇一把拽住汪言胳膊，当着满堂宾客嚷：我才是你今天要娶的人。",
        "汪言没接她的话，反手把洛依拉到身边：她才是我的新娘。",
        "许娇娇手还攥着汪言的袖子，下一张牌已经捏在手里，谁也不知道她还要闹到哪一步。",
    ]
    segments = [
        TimelineSegment(
            episode_id="ep",
            start=float(index),
            end=float(index + 2),
            audio="narration",
            narration_id=f"c{index + 1}",
        )
        for index in range(len(texts))
    ]
    return PlanData(
        mode="cross_narration",
        timeline=segments,
        narration_texts=[
            NarrationText(id=f"c{index + 1}", text=text, brief="")
            for index, text in enumerate(texts)
        ],
    )


def test_rewrite_targets_follow_gap_quotes_and_cap_at_three():
    """缺口原句定位到槽，句句有据；最多三槽，不让重写又摊成全稿。"""
    from dramaclip.flows import narration as narration_plans

    report = RetellReport(
        retell="复述",
        answers={"goal": "", "unresolved": "", "protagonist": "汪言", "transfer": "没有"},
        confusions=[
            {"quote": "一把拽住汪言胳膊", "note": "人物关系没讲清"},
            {"quote": "她才是我的新娘", "note": "跳接"},
        ],
        goal_gap="钻戒不买就不领证",
        suspense_gap="下一张牌已经捏在手里",
    )
    assert narration_plans._rewrite_target_ids(_six_plan(), report) == ["c2", "c6", "c4"]


def test_rewrite_targets_fall_back_to_identity_role():
    """目标缺失但裁判没给原句：按槽位分工改身份槽，不盲改全稿。"""
    from dramaclip.flows import narration as narration_plans

    plan = _six_plan()
    plan.narration_texts[0] = plan.narration_texts[0].model_copy(
        update={"role": "身份与目标"}
    )
    report = RetellReport(
        retell="复述",
        answers={"goal": "", "unresolved": "卡在婚礼归属", "protagonist": "汪言"},
    )
    assert narration_plans._rewrite_target_ids(plan, report) == ["c1"]


def test_rewrite_targets_empty_when_nothing_is_locatable():
    """一句都定位不到 = 病因在选题，返回空表让调用方回选题、不付重写钱。"""
    from dramaclip.flows import narration as narration_plans

    report = RetellReport(
        retell="复述",
        answers={"goal": "办婚礼", "unresolved": "婚礼归属", "protagonist": "汪言"},
        confusions=[{"quote": "一句稿子里没有的话", "note": "卡"}],
    )
    assert narration_plans._rewrite_target_ids(_six_plan(), report) == []


def test_gate_returns_report_and_writes_trace(tmp_path, monkeypatch):
    """gate 返回报告本体（重写循环取卡点），trace 落盘。"""
    import dramaclip.engines.semantic.llm_client as llm_client_mod
    from dramaclip.engines.narration import retell as retell_mod
    from dramaclip.flows import narration as narration_plans

    def fake_retell(text, client):
        return RetellReport(retell="复述", confusions=[{"note": "没听懂"}], passed=False)

    class _Client:
        def chat_json(self, *args, **kwargs):
            return {"retell": "复述", "confusions": [], "passed": True, "reasons": []}

    monkeypatch.setattr(retell_mod, "retell_check", fake_retell)
    monkeypatch.setattr(llm_client_mod, "client_for", lambda _settings: _Client())

    with llm_trace.trace_context(
        job_id="job-a",
        angle="逆袭",
        variant_index=3,
        trace_id="trace-a",
    ):
        report = narration_plans._retell_gate(
            _plan("文本"), {"narration.retell_check": "1"}, tmp_path, _FakeNotifier()
        )
    assert report is not None and report.passed is False
    saved_path = tmp_path / "retell_job-a_逆袭_3_r1_trace-a.json"
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved["confusions"][0]["note"] == "没听懂"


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
        assert target_ids == ["n0"], "重写必须点名到具体槽位，不回到全稿"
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


def test_retell_trace_names_stay_unique_without_trace_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无 trace_context 的旁路调用也必须生成不同文件并能回读。"""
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

    settings = {"narration.retell_check": "1"}
    for _ in range(2):
        narration_plans._retell_gate(
            _plan("文本"), settings, tmp_path, _FakeNotifier()
        )
    names = [path.name for path in tmp_path.glob("retell_*_r1_*.json")]
    assert len(names) == 2 and len(set(names)) == 2, names
    assert all(
        json.loads(path.read_text(encoding="utf-8"))["retell"] == "复述"
        for path in tmp_path.glob("*.json")
    )


def test_concurrent_retell_traces_are_distinct_and_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个并发方案各自落一份复述 trace，文件名带完整身份且不含正文。"""
    import dramaclip.engines.semantic.llm_client as llm_client_mod
    from dramaclip.engines.narration import retell as retell_mod
    from dramaclip.flows import narration as narration_plans

    def fake_retell(text, client, *, audio_context=""):
        return RetellReport(retell=text, passed=True)

    class _Client:
        def chat_json(self, *args, **kwargs):
            return {}

    monkeypatch.setattr(retell_mod, "retell_check", fake_retell)
    monkeypatch.setattr(llm_client_mod, "client_for", lambda _settings: _Client())
    barrier = threading.Barrier(2)

    def run(index: int) -> None:
        with llm_trace.trace_context(
            job_id=f"job-{index}",
            angle="角度/甲",
            variant_index=index + 1,
            trace_id=f"trace-{index}",
        ):
            barrier.wait(timeout=5)
            narration_plans._retell_gate(
                _plan(f"敏感正文-{index}"),
                {"narration.retell_check": "1"},
                tmp_path,
                _FakeNotifier(),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, range(2)))

    files = list(tmp_path.glob("retell_job-*_角度_甲_*_r1_trace-*.json"))
    assert len(files) == 2, [path.name for path in files]
    assert {json.loads(path.read_text(encoding="utf-8"))["retell"] for path in files} == {
        "敏感正文-0",
        "敏感正文-1",
    }
    assert all("敏感正文" not in path.name for path in files)


def test_scripted_retell_rewrites_with_feedback(monkeypatch: pytest.MonkeyPatch) -> None:
    from dramaclip.flows import narration as narration_plans

    reports = iter([_report(3), _report(1, passed=True)])
    calls: list[str] = []

    def fake_script(scoped, settings, *, angle_block, trace_dir, past_copies):
        calls.append(angle_block)
        return _plan("重写后的剧本"), ["ep"]

    monkeypatch.setattr(narration_plans, "_retell_gate", lambda *a, **k: next(reports))
    monkeypatch.setattr(narration_plans.script_driver, "script_dialogue_plan", fake_script)

    out = narration_plans._finalize_scripted_retell(
        SimpleNamespace(notifier=_FakeNotifier()),
        _plan("初稿剧本"),
        scoped=[],
        settings={"narration.retell_check": "1"},
        angle_block="原角度",
        trace_dir=None,
        past_copies=None,
        meta={"promo_task": "pull_new"},
    )
    assert out.narration_texts[0].text == "重写后的剧本"
    assert out.promo_task == "pull_new"
    assert calls and "原角度" in calls[0] and "复述卡点" in calls[0]
    assert not any(row.get("reason_code") == "quality_retell_failed" for row in out.defects)


def test_scripted_retell_keeps_original_when_rewrite_not_better(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.flows import narration as narration_plans

    reports = iter([_report(3), _report(3)])
    monkeypatch.setattr(narration_plans, "_retell_gate", lambda *a, **k: next(reports))
    monkeypatch.setattr(
        narration_plans.script_driver,
        "script_dialogue_plan",
        lambda *_a, **_k: (_plan("没有变好的剧本"), ["ep"]),
    )

    out = narration_plans._finalize_scripted_retell(
        SimpleNamespace(notifier=_FakeNotifier()),
        _plan("原稿剧本"),
        scoped=[],
        settings={"narration.retell_check": "1"},
        angle_block="",
        trace_dir=None,
        past_copies=None,
        meta={},
    )
    assert out.narration_texts[0].text == "原稿剧本"
    assert any(row.get("reason_code") == "quality_retell_failed" for row in out.defects)


def test_scripted_retell_rewrite_failure_keeps_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.flows import narration as narration_plans

    monkeypatch.setattr(narration_plans, "_retell_gate", lambda *a, **k: _report(2))

    def boom(*_args, **_kwargs):
        raise RuntimeError("LLM 不可用")

    monkeypatch.setattr(narration_plans.script_driver, "script_dialogue_plan", boom)
    out = narration_plans._finalize_scripted_retell(
        SimpleNamespace(notifier=_FakeNotifier()),
        _plan("原稿剧本"),
        scoped=[],
        settings={"narration.retell_check": "1"},
        angle_block="",
        trace_dir=None,
        past_copies=None,
        meta={},
    )
    assert out.narration_texts[0].text == "原稿剧本"
    assert any(row.get("reason_code") == "quality_retell_failed" for row in out.defects)
