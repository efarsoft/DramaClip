"""多稿竞争（flows.draft_race）：择优键、并列保首稿、竞争循环的失败语义。"""

from __future__ import annotations

import pytest

from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.flows import draft_race


def _plan(*, empty: bool = False, l1: bool = False) -> PlanData:
    plan = PlanData(
        mode="full_narration",
        timeline=[] if empty else [
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=1.5,
                audio="ducked",
                narration_id="n1",
            )
        ],
        narration_texts=[] if empty else [
            NarrationText(id="n1", text="总裁忽然摔门，她抬头冷笑。")
        ],
    )
    if l1:
        plan = plan.model_copy(
            update={
                "defects": [
                    {
                        "target": "quality",
                        "rule_id": "quality_hook_failed",
                        "reason_code": "quality_hook_failed",
                        "layer": "quality",
                        "dimension": "Q1",
                        "quality_level": "L1",
                        "message": "开场是问候/自介/铺垫",
                    }
                ]
            }
        )
    return plan


def test_drafts_per_variant_uses_default_and_clamps() -> None:
    assert draft_race.drafts_per_variant({}) == 2
    assert draft_race.drafts_per_variant({"narration.drafts_per_variant": "2"}) == 2
    assert draft_race.drafts_per_variant({"narration.drafts_per_variant": "1"}) == 1
    assert draft_race.drafts_per_variant(
        {"narration.drafts_per_variant": "9"}
    ) == draft_race.MAX_DRAFTS
    assert draft_race.drafts_per_variant({"narration.drafts_per_variant": "0"}) == 1
    assert draft_race.drafts_per_variant({"narration.drafts_per_variant": "x"}) == 2


def test_raceable_excludes_deterministic_builders() -> None:
    assert draft_race.raceable("dialogue_narration") is True
    assert draft_race.raceable("full_narration") is True
    assert draft_race.raceable("raw_clip") is False


def test_best_of_prefers_ready_over_needs_review() -> None:
    winner, index = draft_race.best_of([_plan(l1=True), _plan()])
    assert index == 1 and winner.defects == []


def test_best_of_prefers_fewer_l1_fails_within_same_grade() -> None:
    winner, index = draft_race.best_of([_plan(l1=True), _plan(), _plan(l1=True)])
    assert index == 1


def test_best_of_keeps_first_on_tie() -> None:
    winner, index = draft_race.best_of([_plan(), _plan(), _plan()])
    assert index == 0 and winner is not None


def test_best_of_never_picks_blocker_draft() -> None:
    winner, index = draft_race.best_of([_plan(empty=True), _plan(l1=True)])
    assert index == 1


def test_race_single_draft_is_plain_call(monkeypatch: pytest.MonkeyPatch) -> None:
    logs: list[tuple[str, str]] = []
    calls = {"n": 0}

    def build() -> PlanData:
        calls["n"] += 1
        return _plan()

    winner, index = draft_race.race(
        build, 1, label="复仇线", log=lambda lv, m: logs.append((lv, m))
    )
    assert calls["n"] == 1 and index == 0
    assert not any("多稿竞争" in m for _, m in logs)


def test_race_skips_later_failures_and_keeps_going() -> None:
    logs: list[tuple[str, str]] = []
    calls = {"n": 0}

    def build() -> PlanData:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("网关超时")
        return _plan(l1=(calls["n"] == 3))

    winner, index = draft_race.race(
        build, 3, label="复仇线", log=lambda lv, m: logs.append((lv, m))
    )
    assert calls["n"] == 3 and index == 0
    assert any("第2稿生成失败" in m for _, m in logs)


def test_race_first_failure_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    def build() -> PlanData:
        raise ValueError("没有带转写的已完成集")

    with pytest.raises(ValueError, match="没有带转写的已完成集"):
        draft_race.race(build, 1, label="复仇线", log=lambda *_a: None)


def test_race_all_failures_raise_first(monkeypatch: pytest.MonkeyPatch) -> None:
    counter = {"n": 0}

    def build() -> PlanData:
        counter["n"] += 1
        raise RuntimeError(f"第{counter['n']}稿失败")

    with pytest.raises(RuntimeError, match="第1稿失败"):
        draft_race.race(build, 3, label="复仇线", log=lambda *_a: None)


def test_plan_data_fixture_shape_is_valid_for_grading() -> None:
    """守卫：测试夹具本身要能被 grade 区分三态，否则上面的择优断言是空的。"""
    assert draft_race._key(_plan())[0] == 2
    assert draft_race._key(_plan(l1=True))[0] == 1
    assert draft_race._key(_plan(empty=True))[0] == 0


def _stub_scores(totals: dict[int, float]) -> object:
    def fake(rows: list[dict], settings: dict[str, str], **kwargs: object) -> dict:
        return {
            str(row["id"]): {"dims": {"hook_power": 8.0}, "total": totals[i], "suggestion": ""}
            for i, row in enumerate(rows)
            if i in totals
        }

    return fake


def test_best_of_uses_six_dim_score_within_same_grade() -> None:
    first, second = _plan(), _plan()
    winner, index = draft_race.best_of([first, second], scores=[7.0, 8.5])
    assert index == 1 and winner is second


def test_best_of_score_never_overrides_grade() -> None:
    bad, good = _plan(l1=True), _plan()
    winner, index = draft_race.best_of([bad, good], scores=[9.8, 5.0])
    assert index == 1 and winner is good


def test_race_uses_six_dim_scores_when_settings_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[dict], dict[str, str]]] = []
    stub = _stub_scores({0: 6.0, 1: 8.5})

    def fake(rows: list[dict], settings: dict[str, str], **kwargs: object) -> dict:
        calls.append((rows, settings))
        return stub(rows, settings, **kwargs)  # type: ignore[operator]

    monkeypatch.setattr(draft_race.variant_scoring, "score_variants", fake)
    drafts = iter([_plan(), _plan()])
    winner, index = draft_race.race(
        lambda: next(drafts),
        2,
        label="复仇线",
        log=lambda *_a: None,
        settings={"llm.provider": "stub"},
    )
    assert index == 1, "同 grade 同缺陷时应按六维总分取第二稿"
    assert len(calls) == 1 and len(calls[0][0]) == 2
    assert calls[0][0][0]["id"] == "draft0" and calls[0][1] == {"llm.provider": "stub"}
    assert isinstance(winner, PlanData)


def test_race_falls_back_when_scoring_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    logs: list[tuple[str, str]] = []

    def fake(rows: list[dict], settings: dict[str, str], **kwargs: object) -> dict:
        raise RuntimeError("网关超时")

    monkeypatch.setattr(draft_race.variant_scoring, "score_variants", fake)
    drafts = iter([_plan(l1=True), _plan()])
    winner, index = draft_race.race(
        lambda: next(drafts),
        2,
        label="复仇线",
        log=lambda lv, m: logs.append((lv, m)),
        settings={},
    )
    assert index == 1 and winner.defects == []
    assert any(lv == "warning" and "六维评分跳过" in m for lv, m in logs)


def test_race_falls_back_when_scores_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    logs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        draft_race.variant_scoring, "score_variants", _stub_scores({0: 9.0})
    )
    winner, index = draft_race.race(
        lambda: _plan(),
        2,
        label="复仇线",
        log=lambda lv, m: logs.append((lv, m)),
        settings={},
    )
    assert index == 0 and isinstance(winner, PlanData)
    assert any(lv == "warning" and "六维评分不全" in m for lv, m in logs)
