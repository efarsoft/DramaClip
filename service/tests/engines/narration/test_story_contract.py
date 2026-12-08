"""story_contract：角色功能与故事事实的绑定。"""

from __future__ import annotations

from dramaclip.engines.narration.models import NarrationText, PlanData, StorySpine
from dramaclip.engines.narration.story_contract import (
    CTA_SENTENCE,
    ROLE_BRIEFS,
    bind_contract,
    closing_brief,
    roles_for,
)


def _spine() -> StorySpine:
    return StorySpine(
        protagonist="洛依",
        goal="拿回母亲的婚礼",
        counterpart="许娇娇扣着婚书逼她让位",
        transaction="汪言用黑卡换酒店场地",
        turn="洛依才是真正的继承人",
        cliffhanger="许娇娇下一步要打什么牌",
        cast=["洛依", "许娇娇", "汪言"],
        evidence=["洛依把黑卡拍在前台", "许娇娇拽着汪言不放"],
    )


def test_full_eight_slots_bind_roles_and_contract_facts() -> None:
    plan = PlanData(
        mode="full_narration",
        narration_texts=[NarrationText(id=f"full-{i + 1}") for i in range(8)],
    )
    bound = bind_contract(plan, _spine())
    assert [t.role for t in bound.narration_texts] == [
        "身份与目标",
        "压力",
        "交易",
        "反转",
        "后果",
        "推进",
        "悬念",
        "收尾引导",
    ]
    facts = {t.id: t.fact for t in bound.narration_texts}
    assert facts["full-1"] == "主角：洛依；他要：拿回母亲的婚礼"
    assert facts["full-2"] == "挡他的人：许娇娇扣着婚书逼她让位"
    assert facts["full-3"] == "交易：汪言用黑卡换酒店场地"
    assert facts["full-4"] == "反转：洛依才是真正的继承人"
    assert facts["full-7"] == "悬念：许娇娇下一步要打什么牌"
    assert facts["full-8"] == ""


def test_intro_two_slots_are_hook_and_cta_not_identity() -> None:
    plan = PlanData(
        mode="intro_narration",
        narration_texts=[NarrationText(id="intro"), NarrationText(id="cta")],
    )
    bound = bind_contract(plan, _spine())
    assert [t.role for t in bound.narration_texts] == ["开场钩子", "收尾引导"]
    assert all(not t.fact for t in bound.narration_texts), "钩子/CTA 不背脊柱事实"


def test_bind_is_idempotent_and_keeps_existing_roles() -> None:
    plan = PlanData(
        mode="cross_narration",
        narration_texts=[
            NarrationText(id="cross-1", role="压力", fact="已有事实"),
            NarrationText(id="cross-2"),
        ],
    )
    bound = bind_contract(plan, _spine())
    assert bound.narration_texts[0].role == "压力"
    assert bound.narration_texts[0].fact == "已有事实"
    assert bound.narration_texts[1].role == "收尾引导"


def test_bind_uses_plan_spine_when_argument_omitted() -> None:
    plan = PlanData(
        mode="full_narration",
        spine=_spine(),
        narration_texts=[NarrationText(id="full-1"), NarrationText(id="full-2")],
    )
    bound = bind_contract(plan)
    assert bound.narration_texts[0].role == "身份与目标"
    assert bound.narration_texts[0].fact == "主角：洛依；他要：拿回母亲的婚礼"


def test_roles_for_handles_extra_slots_without_key_error() -> None:
    roles = roles_for("dialogue_narration", 10)
    assert len(roles) == 10
    assert roles[0] == "身份与目标" and roles[-1] == "收尾引导"
