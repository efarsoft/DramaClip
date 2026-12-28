"""ModeSpec 注册表契约：五张派生表与注册行一致，加模式只动一行不另抄表。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.narration.mode_vocab import (
    _MODE_SPECS,
    _NARRATION_MODES,
    _NO_TTS_MODES,
    _SCRIPT_DRIVEN_MODES,
    _ZERO_COPY_MODES,
    MODE_POLICIES,
    SUPPORTED_MODES,
    expected_copy_source,
    policy_of,
    spec_of,
)


def test_registry_covers_supported_exactly_once_in_order() -> None:
    """注册表是 SUPPORTED 的唯一来源：一行一模式、无重名、顺序即白名单顺序。"""
    assert tuple(spec.name for spec in _MODE_SPECS) == SUPPORTED_MODES
    assert len({spec.name for spec in _MODE_SPECS}) == len(_MODE_SPECS)


def test_partitions_are_complete_and_disjoint() -> None:
    """有配音/无配音恰好二分全部模式；零文案就是无配音的别名，不另立第四张表。"""
    assert set(SUPPORTED_MODES) == _NO_TTS_MODES | _NARRATION_MODES
    assert not _NO_TTS_MODES & _NARRATION_MODES
    assert _ZERO_COPY_MODES is _NO_TTS_MODES


def test_script_driven_subset_matches_spec_rows() -> None:
    """剧本驱动是注册行属性：集合可由行推出，且今天的唯一成员是 dialogue_narration。"""
    assert set(SUPPORTED_MODES) >= _SCRIPT_DRIVEN_MODES
    assert {spec.name for spec in _MODE_SPECS if spec.script_driven} == _SCRIPT_DRIVEN_MODES
    assert {"dialogue_narration"} == _SCRIPT_DRIVEN_MODES


def test_copy_source_follows_tts_row() -> None:
    """文案来源逐模式跟 tts 注册行：无 TTS=rule（规则预算），其余=llm_script。"""
    for spec in _MODE_SPECS:
        want = "rule" if not spec.tts else "llm_script"
        assert expected_copy_source(spec.name) == want
    assert expected_copy_source("raw_clip") == "rule"
    assert expected_copy_source("cross_narration") == "llm_script"


def test_spec_of_round_trips_and_rejects_unknown() -> None:
    for mode in SUPPORTED_MODES:
        assert spec_of(mode).name == mode
    with pytest.raises(KeyError):
        spec_of("highlight_cut")  # 下线模式不在注册表（migrations/027 已清）


def test_policy_rows_declare_dispatch_and_rule_tiers() -> None:
    dims = {"Q1", "Q2", "Q3", "Q4", "Q5"}
    for policy in MODE_POLICIES:
        assert policy.audit, f"{policy.name} 缺结构审查入口"
        assert policy.builder or policy.script_driven, f"{policy.name} 缺规则编排入口"
        assert {"MODE_EMPTY_TIMELINE", "MODE_NONPOSITIVE_DURATION"} <= set(policy.l0)
        assert set(policy.l1) <= dims
        assert set(policy.l0).isdisjoint(policy.l2)
        assert set(policy.l0).isdisjoint(policy.l1_rules)
        assert set(policy.l2).isdisjoint(policy.l1_rules)


def test_policy_carries_cost_and_structure_flags() -> None:
    assert policy_of("raw_clip").order_exempt_promo == ("pull_new", "retain")
    assert policy_of("raw_clip").task_scoped is True
    assert policy_of("long_story").task_scoped is False
    assert policy_of("long_story").episode_intros is True
    assert policy_of("full_narration").costs["narration.cost.full_max_scenes"] == "8"
    assert policy_of("dual_host_chat").costs["narration.cost.dual_max_scenes"] == "5"
    assert policy_of("long_story").costs["narration.cost.long_max_episodes"] == "3"
    dialogue = policy_of("dialogue_narration")
    assert dialogue.script_driven and dialogue.builder == ""


def test_pipeline_and_audit_dispatch_follow_policy_registry() -> None:
    import inspect

    from dramaclip.engines.narration import mode_audit, pipeline

    source = Path(inspect.getsourcefile(pipeline) or "").read_text(encoding="utf-8")
    start = source.index("def build_plan(")
    end = source.index("_NEAR_GAP_S", start)
    block = source[start:end]
    assert "if mode ==" not in block
    assert "if plan.mode ==" not in block
    for policy in MODE_POLICIES:
        if policy.builder:
            assert callable(getattr(pipeline, policy.builder))
        assert mode_audit._CHECKERS[policy.name] is getattr(mode_audit, policy.audit)
    assert set(mode_audit._CHECKERS) == set(SUPPORTED_MODES)


def test_policy_carries_prompt_cards_and_strategy_flags() -> None:
    assert policy_of("intro_narration").brief_keys == (
        "brief.intro_hook", "brief.cta_intro",
    )
    assert policy_of("dialogue_narration").brief_keys == ("brief.dialogue_focus",)
    assert policy_of("raw_clip").variant_axis == "storyline"
    assert policy_of("long_story").variant_axis == "windows"
    assert policy_of("full_narration").slot_layout == "full"
    assert policy_of("cross_narration").slot_layout == "cross"
    assert policy_of("full_narration").sidechain_ratio == 4
    assert policy_of("full_narration").key_dialogue is True
    assert policy_of("raw_clip").bgm_default is False
    assert policy_of("intro_narration").bgm_default is True
    assert policy_of("dual_host_chat").dual_person_rule is True
    assert policy_of("inner_monologue").dual_person_rule is False
