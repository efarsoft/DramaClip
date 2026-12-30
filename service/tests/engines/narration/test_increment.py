"""有效增量自检：判官校验、指标门槛、背景资料包与质量门联动。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.narration import (
    background_pack,
    conversion,
    increment,
    quality_gate,
)
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.flows import increment_gate
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo

_NARRATION = "她推门进来，全场安静。这段婚姻本来就是一场交易。其实她要的不是钱，而是认错。"


class _Client:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls = 0

    def chat_json(self, *_args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _units(*items: dict[str, Any]) -> dict[str, Any]:
    return {"thesis": "她要的是一句认错", "viewpoint_clarity": 4, "units": list(items)}


def _unit(
    quote: str,
    label: str,
    *,
    basis_type: str = "opinion",
    ref: str = "",
    note: str = "",
) -> dict[str, Any]:
    return {
        "quote": quote,
        "label": label,
        "basis": {"type": basis_type, "ref": ref},
        "note": note,
    }


def test_pure_retell_warns_in_advisory_and_fails_in_strict() -> None:
    answer = {
        "thesis": "",
        "viewpoint_clarity": 1,
        "units": [
            _unit("她推门进来，全场安静。", "plot_retell"),
            _unit("这段婚姻本来就是一场交易。", "plot_retell", basis_type="source", ref="婚姻交易"),
            _unit("其实她要的不是钱，而是认错。", "plot_retell"),
        ],
    }
    for level, expected in (("advisory", "warn"), ("strict", "fail")):
        report = increment.increment_check(
            _NARRATION,
            _Client(answer),  # type: ignore[arg-type]
            retell_passed=True,
            duration_s=40.0,
            level=level,
        )
        assert report.status == expected
        assert report.metrics["increment_units"] == 0
        assert report.metrics["pure_retell_ratio"] == 1.0
        rules = {issue["rule"] for issue in report.issues}
        assert {"increment.low_units", "increment.low_ratio", "increment.no_thesis"} <= rules
        assert "increment.low_viewpoint" in rules
        assert "increment.pure_retell_streak" in rules
        assert report.rewrite_hints


def test_original_led_bridge_density_gap_is_diagnostic_in_advisory() -> None:
    answer = {
        "thesis": "",
        "viewpoint_clarity": 1,
        "units": [
            _unit("她推门进来，全场安静。", "plot_retell"),
            _unit("这段婚姻本来就是一场交易。", "plot_retell"),
            _unit("其实她要的不是钱，而是认错。", "plot_retell"),
        ],
    }

    report = increment.increment_check(
        _NARRATION,
        _Client(answer),  # type: ignore[arg-type]
        retell_passed=True,
        duration_s=900.0,
        level="advisory",
        mode="intro_narration",
    )

    assert report.status == "ok"
    assert report.metrics["evaluation_scope"] == "original_led_bridge"
    assert report.metrics["density_gate"] == "diagnostic"
    # 诊断明细仍保留，只是不把结构桥接稿的稀疏旁白判成整篇失败。
    assert {
        "increment.low_units",
        "increment.low_ratio",
        "increment.no_thesis",
        "increment.low_viewpoint",
    } <= {issue["rule"] for issue in report.issues}

    strict = increment.increment_check(
        _NARRATION,
        _Client(answer),  # type: ignore[arg-type]
        retell_passed=True,
        duration_s=900.0,
        level="strict",
        mode="intro_narration",
    )
    assert strict.status == "fail"
    assert strict.metrics["density_gate"] == "enforced"


def test_original_led_bridge_still_fails_ungrounded_claim_in_advisory() -> None:
    answer = {
        "thesis": "她要的是认错",
        "viewpoint_clarity": 4,
        "units": [
            _unit("根据民法典她能分走一半财产。", "context", basis_type="pack", ref="bg-missing"),
        ],
    }

    narration = "根据民法典她能分走一半财产。"
    report = increment.increment_check(
        narration,
        _Client(answer),  # type: ignore[arg-type]
        retell_passed=True,
        duration_s=900.0,
        level="advisory",
        mode="dialogue_narration",
    )

    assert report.status == "warn"
    assert report.metrics["ungrounded_external_claims"] == 1
    assert any(
        issue["rule"] == "increment.ungrounded_external" for issue in report.issues
    )


def test_good_increment_passes() -> None:
    answer = _units(
        _unit("她推门进来，全场安静。", "plot_retell"),
        _unit("这段婚姻本来就是一场交易。", "analysis", note="点出交易本质"),
        _unit("其实她要的不是钱，而是认错。", "thesis", note="主观点"),
    )
    report = increment.increment_check(
        _NARRATION,
        _Client(answer),  # type: ignore[arg-type]
        retell_passed=True,
        duration_s=40.0,
        level="advisory",
    )
    assert report.status == "ok"
    assert report.metrics["increment_units"] == 2
    assert report.metrics["increment_ratio"] == pytest.approx(0.667, abs=0.002)
    assert report.metrics["type_coverage"] == 2
    assert report.metrics["viewpoint_clarity"] == 4
    assert report.issues == []


def test_external_claim_without_pack_is_ungrounded() -> None:
    answer = _units(
        _unit("她推门进来，全场安静。", "plot_retell"),
        _unit("这段婚姻本来就是一场交易。", "context", basis_type="pack", ref="bg-999"),
    )
    report = increment.increment_check(
        _NARRATION,
        _Client(answer),  # type: ignore[arg-type]
        retell_passed=True,
        duration_s=40.0,
        level="strict",
    )
    assert report.status == "fail"
    assert report.metrics["ungrounded_external_claims"] == 1
    assert any(issue["rule"] == "increment.ungrounded_external" for issue in report.issues)


def test_pack_basis_respects_rights() -> None:
    pack = [
        {
            "id": "bg-001",
            "type": "industry",
            "title": "婚姻财产",
            "content": "婚后出资加名的争议很常见",
            "source": "用户提供文章",
            "rights": "user_supplied",
        },
        {
            "id": "bg-002",
            "type": "genre",
            "title": "同类剧参考",
            "content": "同类剧常把交易婚姻作为开局",
            "source": "研究资料",
            "rights": "study_reference",
        },
    ]
    ok = _units(
        _unit("这段婚姻本来就是一场交易。", "context", basis_type="pack", ref="bg-001"),
    )
    report = increment.increment_check(
        _NARRATION, _Client(ok), background_pack_items=pack,  # type: ignore[arg-type]
        retell_passed=True, duration_s=40.0, level="strict",
    )
    assert report.metrics["ungrounded_external_claims"] == 0
    bad = _units(
        _unit("这段婚姻本来就是一场交易。", "comparison", basis_type="pack", ref="bg-002"),
    )
    report2 = increment.increment_check(
        _NARRATION, _Client(bad), background_pack_items=pack,  # type: ignore[arg-type]
        retell_passed=True, duration_s=40.0, level="strict",
    )
    assert report2.metrics["ungrounded_external_claims"] == 1
    assert report2.status == "fail"


def test_ungrounded_quote_is_dropped_to_blind_spots() -> None:
    answer = _units(
        _unit("她推门进来，全场安静。", "thesis"),
        _unit("这句完全不在解说里", "thesis"),
    )
    report = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=True,  # type: ignore[arg-type]
        duration_s=40.0, level="advisory",
    )
    assert len(report.units) == 1
    assert any("引文不在解说正文" in item for item in report.blind_spots)


def test_retell_failure_or_missing_never_passes() -> None:
    answer = _units(
        _unit("这段婚姻本来就是一场交易。", "thesis"),
        _unit("其实她要的不是钱，而是认错。", "analysis"),
    )
    failed = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=False,  # type: ignore[arg-type]
        duration_s=40.0, level="strict",
    )
    assert failed.status == "fail"
    assert any(issue["rule"] == "increment.retell_failed" for issue in failed.issues)
    missing = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=None,  # type: ignore[arg-type]
        duration_s=40.0, level="advisory",
    )
    assert missing.status == "untested"
    assert missing.metrics["off_screen_retell"]["passed"] is None


def test_source_basis_description_is_not_treated_as_ungrounded() -> None:
    """source 是软出处标签：判官常写「原剧台词」这类概述，不能因此清掉有效增量。"""
    answer = _units(
        _unit("这段婚姻本来就是一场交易。", "analysis", basis_type="source", ref="原剧台词"),
    )
    report = increment.increment_check(
        _NARRATION,
        _Client(answer),  # type: ignore[arg-type]
        source_context="她推门进来，全场安静。",
        retell_passed=True,
        duration_s=40.0,
        level="advisory",
    )
    assert report.units[0]["increment"] is True
    assert "ungrounded" not in report.units[0]
    assert report.metrics["increment_units"] == 1


def test_long_form_requires_two_increment_units() -> None:
    answer = _units(_unit("这段婚姻本来就是一场交易。", "thesis"))
    report = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=True,  # type: ignore[arg-type]
        duration_s=90.0, level="advisory",
    )
    assert report.status == "warn"
    assert any(issue["rule"] == "increment.low_units" for issue in report.issues)


def test_viewpoint_clarity_is_clamped() -> None:
    answer = {"thesis": "观点", "viewpoint_clarity": 99, "units": []}
    report = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=True,  # type: ignore[arg-type]
        duration_s=30.0, level="advisory",
    )
    assert report.metrics["viewpoint_clarity"] == 5
    answer["viewpoint_clarity"] = "bad"
    report2 = increment.increment_check(
        _NARRATION, _Client(answer), retell_passed=True,  # type: ignore[arg-type]
        duration_s=30.0, level="advisory",
    )
    assert report2.metrics["viewpoint_clarity"] == 1


def test_bad_judge_output_raises_for_caller_fallback() -> None:
    with pytest.raises(ValueError):
        increment.increment_check(
            _NARRATION, _Client(["not", "object"]),  # type: ignore[arg-type]
            retell_passed=True,
        )


def test_untested_report_has_no_pass() -> None:
    report = increment.untested_report("advisory", "网络失败")
    assert report.status == "untested"
    assert report.issues[0]["rule"] == "increment.untested"


def test_background_pack_validation_and_parse() -> None:
    raw = {
        "items": [
            {
                "id": "bg-001",
                "type": "industry",
                "title": "标题",
                "content": "内容",
                "source": "来源",
                "rights": "user_supplied",
            },
            {"id": "bad id", "type": "industry", "title": "x", "content": "x", "source": "x"},
        ]
    }
    with pytest.raises(ValueError, match="id 不合法"):
        background_pack.validate_pack(raw)
    with pytest.raises(ValueError, match="type 不合法"):
        background_pack.validate_pack(
            [{"id": "bg-1", "type": "bogus", "title": "t", "content": "c", "source": "s"}]
        )
    with pytest.raises(ValueError, match="id 重复"):
        background_pack.validate_pack(
            [
                {"id": "bg-1", "type": "other", "title": "t", "content": "c", "source": "s"},
                {"id": "bg-1", "type": "other", "title": "t", "content": "c", "source": "s"},
            ]
        )
    parsed = background_pack.parse_pack(
        '{"items": [{"id":"bg-1","type":"other","title":"t","content":"c",'
        '"source":"s","rights":"licensed"}]}'
    )
    assert [item["id"] for item in parsed] == ["bg-1"]
    assert background_pack.citable_ids(parsed) == {"bg-1"}
    study = [{**parsed[0], "rights": "study_reference"}]
    assert background_pack.citable_ids(study) == set()
    block = background_pack.pack_block(parsed, query="t")
    assert "bg-1" in block and "licensed" in block


def test_guides_respect_level_and_pack() -> None:
    assert increment.angle_guide({}) == ""
    assert increment.writing_context({}) == ""
    advisory = {"narration.increment_level": "advisory"}
    assert "analysis / thesis / reframe" in increment.angle_guide(advisory)
    assert "禁止 context/comparison/real_world" in increment.angle_guide(advisory)
    assert "未提供" in increment.writing_context(advisory)
    with_pack = {
        **advisory,
        background_pack.SETTINGS_KEY: {
            "items": [
                {
                    "id": "bg-001",
                    "type": "industry",
                    "title": "婚姻财产",
                    "content": "婚后出资加名的争议",
                    "source": "用户资料",
                    "rights": "user_supplied",
                }
            ]
        },
    }
    assert "bg-001" in increment.angle_guide(with_pack)
    assert "bg-001" in increment.writing_context(with_pack)
    assert "有效增量写法" in increment.writing_context(with_pack)


def _flow_plan() -> PlanData:
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=4.0, audio="ducked", narration_id="n1"
            )
        ],
        narration_texts=[NarrationText(id="n1", text=_NARRATION)],
    )


class _Notifier:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, level: str, message: str) -> None:
        self.lines.append(f"{level}:{message}")


def test_increment_gate_attaches_report_and_skips_off(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = _units(_unit("这段婚姻本来就是一场交易。", "thesis"))
    client = _Client(answer)
    monkeypatch.setattr(increment, "client_for", lambda *_a, **_k: client)
    notifier = _Notifier()
    plan = _flow_plan().model_copy(update={"retell_passed": True})
    out = increment_gate.apply_increment_gate(
        notifier,
        plan,
        {"narration.increment_level": "advisory"},
    )
    assert out.increment is not None
    assert out.increment["status"] == "ok"
    assert any("有效增量自检" in line for line in notifier.lines)
    off = increment_gate.apply_increment_gate(notifier, plan, {})
    assert off.increment is None
    raw = PlanData(mode="raw_clip", timeline=plan.timeline)
    assert increment_gate.apply_increment_gate(
        notifier, raw, {"narration.increment_level": "advisory"}
    ).increment is None


def test_increment_gate_degrades_to_untested_on_llm_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        increment, "client_for", lambda *_a, **_k: _Client(RuntimeError("down"))
    )
    notifier = _Notifier()
    plan = _flow_plan().model_copy(update={"retell_passed": True})
    out = increment_gate.apply_increment_gate(
        notifier, plan, {"narration.increment_level": "advisory"}
    )
    assert out.increment is not None
    assert out.increment["status"] == "untested"
    assert any("跳过" in line for line in notifier.lines)


def test_increment_gate_targeted_rewrite_for_retell_streak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """advisory 下出现连续纯复述也定向重写一次，且只重写复述槽位。"""
    first = _units(
        _unit("她推门进来，全场安静。", "plot_retell"),
        _unit("这段婚姻本来就是一场交易。", "plot_retell"),
        _unit("其实她要的不是钱，而是认错。", "plot_retell"),
    )
    rewritten_text = "她要的不是钱，而是认错。这段婚姻不是交易，是两个人都等着对方先低头。"
    second = {
        "thesis": "她要的不是钱，而是认错",
        "viewpoint_clarity": 4,
        "units": [
            _unit("她要的不是钱，而是认错。", "thesis"),
            _unit("这段婚姻不是交易，是两个人都等着对方先低头。", "analysis"),
        ],
    }

    class _SequenceClient:
        def __init__(self) -> None:
            self.answers = [first, second]
            self.calls = 0

        def chat_json(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return self.answers.pop(0)

    client = _SequenceClient()
    monkeypatch.setattr(increment, "client_for", lambda *_a, **_k: client)
    notifier = _Notifier()
    plan = _flow_plan().model_copy(
        update={
            "retell_passed": True,
            "template_policy": {
                "template_id": "t_a0000004",
                "base": "dialogue_narration",
            },
        }
    )
    seen: list[tuple[list[str], list[str]]] = []

    def rewrite(current: PlanData, hints: list[str]) -> PlanData:
        seen.append((hints, increment_gate.retell_streak_target_ids(current, current.increment)))
        return current.model_copy(
            update={
                "narration_texts": [
                    NarrationText(id="n1", text=rewritten_text)
                ]
            }
        )

    out = increment_gate.apply_increment_gate(
        notifier,
        plan,
        {"narration.increment_level": "advisory"},
        rewrite=rewrite,
    )
    assert len(seen) == 1
    assert seen[0][0][0].startswith("连续复述段")
    assert seen[0][1] == ["n1"]
    assert client.calls == 2
    assert out.increment is not None and out.increment["status"] == "ok"
    assert out.narration_texts[0].text == rewritten_text


def test_advisory_viewpoint_gap_rewrites_commentary_mode_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _units(
        _unit("她推门进来，全场安静。", "plot_retell"),
        _unit("这段婚姻本来就是一场交易。", "plot_retell"),
        _unit("其实她要的不是钱，而是认错。", "plot_retell"),
    )
    rewritten_text = "她要的不是钱，而是认错。这场婚姻不是交易，是两个人都在等对方先低头。"
    second = {
        "thesis": "她要的不是钱，而是认错",
        "viewpoint_clarity": 4,
        "units": [
            _unit("她要的不是钱，而是认错。", "thesis"),
            _unit("这场婚姻不是交易，是两个人都在等对方先低头。", "analysis"),
        ],
    }

    class _SequenceClient:
        def __init__(self) -> None:
            self.answers = [first, second]
            self.calls = 0

        def chat_json(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return self.answers.pop(0)

    client = _SequenceClient()
    monkeypatch.setattr(increment, "client_for", lambda *_a, **_k: client)
    notifier = _Notifier()
    plan = _flow_plan().model_copy(
        update={"mode": "full_narration", "retell_passed": True}
    )
    seen: list[list[str]] = []

    def rewrite(current: PlanData, hints: list[str]) -> PlanData:
        seen.append(hints)
        return current.model_copy(
            update={"narration_texts": [NarrationText(id="n1", text=rewritten_text)]}
        )

    out = increment_gate.apply_increment_gate(
        notifier,
        plan,
        {"narration.increment_level": "advisory"},
        rewrite=rewrite,
    )

    assert len(seen) == 1
    assert any("主观点" in hint for hint in seen[0])
    assert client.calls == 2
    assert out.increment is not None and out.increment["status"] == "ok"
    assert out.narration_texts[0].text == rewritten_text


def test_dialogue_mode_does_not_use_commentary_viewpoint_rewrite() -> None:
    report = increment.IncrementReport(
        level="advisory",
        status="warn",
        issues=[{"rule": "increment.no_thesis"}],
    )
    dialogue = _flow_plan().model_copy(update={"mode": "dialogue_narration"})
    commentary = _flow_plan().model_copy(update={"mode": "full_narration"})
    narrative = _flow_plan().model_copy(update={"mode": "cross_narration"})

    assert not increment_gate._advisory_viewpoint_gap(report, dialogue)
    assert increment_gate._advisory_viewpoint_gap(report, commentary)
    # 叙事代入型模式不因「缺观点」触发定向重写
    assert not increment_gate._advisory_viewpoint_gap(report, narrative)


def test_dialogue_advisory_increment_warn_has_no_quality_row() -> None:
    base = _flow_plan().model_copy(update={"mode": "dialogue_narration"})
    warned = base.model_copy(
        update={
            "increment": {
                "level": "advisory",
                "status": "warn",
                "metrics": {"increment_units": 0, "viewpoint_clarity": 1},
                "issues": [{"rule": "increment.no_thesis", "impact": "缺主观点"}],
                "rewrite_hints": ["补观点"],
            }
        }
    )

    out = quality_gate.apply(warned, score_dims={"hook_power": 8.0})

    assert not [
        row
        for row in out.defects
        if row.get("reason_code") == quality_gate.REASON_INCREMENT_FAILED
    ]

    strict = warned.model_copy(
        update={
            "increment": {
                **warned.increment,
                "level": "strict",
                "status": "fail",
            }
        }
    )
    strict_out = quality_gate.apply(strict, score_dims={"hook_power": 8.0})
    assert any(
        row.get("reason_code") == quality_gate.REASON_INCREMENT_FAILED
        and row.get("quality_level") == "L1"
        for row in strict_out.defects
    )


def test_intro_bridge_advisory_increment_warn_has_no_quality_row() -> None:
    base = _flow_plan().model_copy(update={"mode": "intro_narration"})
    warned = base.model_copy(
        update={
            "increment": {
                "level": "advisory",
                "status": "warn",
                "metrics": {"increment_units": 0, "viewpoint_clarity": 1},
                "issues": [{"rule": "increment.no_thesis", "impact": "缺主观点"}],
                "rewrite_hints": ["补观点"],
            }
        }
    )

    out = quality_gate.apply(warned, score_dims={"hook_power": 8.0})

    assert not [
        row
        for row in out.defects
        if row.get("reason_code") == quality_gate.REASON_INCREMENT_FAILED
    ]

    strict = warned.model_copy(
        update={
            "increment": {
                **warned.increment,
                "level": "strict",
                "status": "fail",
            }
        }
    )
    strict_out = quality_gate.apply(strict, score_dims={"hook_power": 8.0})
    assert any(
        row.get("reason_code") == quality_gate.REASON_INCREMENT_FAILED
        and row.get("quality_level") == "L1"
        for row in strict_out.defects
    )


def test_quality_gate_heeds_increment_report() -> None:
    base = _flow_plan()
    ok = base.model_copy(
        update={"increment": {"level": "advisory", "status": "ok", "metrics": {}}}
    )
    cleaned = quality_gate.apply(ok, score_dims={"hook_power": 8.0})
    assert quality_gate.state_of_defects(cleaned.defects) == "pass"
    warn = base.model_copy(
        update={
            "increment": {
                "level": "advisory",
                "status": "warn",
                "metrics": {"increment_units": 0, "viewpoint_clarity": 1},
                "issues": [],
                "rewrite_hints": [],
            }
        }
    )
    warned = quality_gate.apply(warn, score_dims={'hook_power': 8.0})
    assert quality_gate.state_of_defects(warned.defects) == "pass"
    rows = [row for row in warned.defects if row.get("target") == "quality"]
    assert rows and rows[0]["quality_level"] == "L2"
    strict = base.model_copy(
        update={
            "increment": {
                "level": "strict",
                "status": "fail",
                "metrics": {"increment_units": 0, "viewpoint_clarity": 1},
                "issues": [],
                "rewrite_hints": ["补观点"],
            }
        }
    )
    failed = quality_gate.apply(strict, score_dims={'hook_power': 8.0})
    assert quality_gate.state_of_defects(failed.defects) == "fail"
    assert conversion.grade(failed) == "needs_review"


def test_plans_repo_persists_increment(memory_db) -> None:
    project_id = str(projects_repo.create(memory_db, "增量测试剧", "/tmp/increment")["id"])
    plan = _flow_plan()
    report = {"level": "advisory", "status": "ok", "metrics": {"increment_units": 1}}
    row = plans_repo.create(
        memory_db,
        project_id,
        plan.mode,
        ["ep1"],
        plan.model_dump(),
        increment_json=json.dumps(report, ensure_ascii=False),
    )
    stored = plans_repo.get(memory_db, str(row["id"]))
    assert stored is not None and stored["increment"] == report


def test_angle_increment_prompt_block() -> None:
    from dramaclip.engines.narration import angles

    brief = angles.AngleBrief(
        name="观点",
        reason="理由",
        hook="钩子",
        episode_numbers=[1],
        increment=increment.AngleIncrement(type="thesis", thesis="她要的是认错", basis=""),
    )
    block = angles.prompt_block(brief)
    assert "本条片增量锚点" in block
    assert "她要的是认错" in block
    assert "thesis" in block


def test_notifier_fallback_shape() -> None:
    report = increment.untested_report("advisory")
    assert report.metrics["off_screen_retell"]["passed"] is None
    assert isinstance(SimpleNamespace(report=report).report, increment.IncrementReport)
