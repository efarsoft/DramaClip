"""槽位 brief 走提示词登记表（B 批模式配置化）：覆盖真生效、默认零漂移、无死登记。

背景：逐槽填词编排器的槽位 brief 原是各自模块里的匿名串，用户改不到。B 批把它们
提名为具名常量并登记进 ``llm_prompts.SPECS``（键 ``brief.*``），编排器一律经
``llm_prompts.current_text(settings, key)`` 取值——覆盖非空回覆盖，否则回默认。

三条判据（2026-12-15 立案时各自抓到过一次真问题）：
1. **无死登记**：每张 ``brief.*`` 卡都必须有槽位真的读它。立案当天两张卡就是这么被
   撤掉的——「开场钩子」角色 ``roles_for`` 从不产出；剧情解说的文案由编剧提示词
   现写、不逐槽填词（复述质检不达标只留痕不自动重写），开场钩子槽的 brief 没有
   任何读取方。登记它们只是改了不生效的假卡。
2. **覆盖真到槽位**：``build_plan(settings=...)`` 吃到覆盖后，用到该卡的槽位逐条换掉，
   没用到的槽位一个字不变（``cta_cross`` 与 ``cta_full`` 默认文本相同，更要靠这条
   分清谁读谁）。
3. **默认零漂移**：不写覆盖时每条槽位都是登记表默认——出厂行为与提名前逐字节一致
   （另有 HEAD 对拍记录在案，见计划文档 M2 证据栏）。
"""

from __future__ import annotations

import functools
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines import llm_prompts
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import pipeline, script_driver
from dramaclip.engines.narration.casting import EpisodeMaterial, EpisodeScene
from dramaclip.engines.narration.story_contract import ROLE_BRIEF_KEYS, roles_for
from dramaclip.transport.rpc import Router, RpcRequest

_NARRATION_DIR = (
    Path(__file__).resolve().parents[3] / "dramaclip" / "engines" / "narration"
)
_RULE_MODES = (
    "intro_narration",
    "cross_narration",
    "full_narration",
    "dual_host_chat",
    "inner_monologue",
    "long_story",
)
#: 覆盖后写进槽位的记号：与任何出厂文案都不同串，断言不会被子串巧合放过。
_TOKEN = "【覆盖】只此一句"

#: (集号, [各场景冲突分…])。七组布局合起来要让每张 brief 卡都至少被一条槽位读到：
#: 场景数 1–8（角色档随槽位数变：5 槽出反转/后果、6 槽出交易、8 槽出推进与收尾），
#: 冲突分含 ≥85 的情绪峰（独白高潮位）与低分过渡，集数 1–4（长剧情首集/承接导语）。
_LAYOUTS: tuple[tuple[str, list[tuple[int, list[int]]]], ...] = (
    ("3x3", [(1, [92, 70, 61]), (2, [88, 75, 66]), (3, [95, 68, 59])]),
    ("1x5", [(1, [95, 60, 84, 72, 88])]),
    ("2x6", [(1, [95, 62, 87, 70, 58, 91]), (2, [86, 64, 59, 93, 71, 61])]),
    ("1x2", [(1, [90, 62])]),
    (
        "4x4",
        [
            (1, [90, 60, 70, 65]),
            (2, [88, 61, 71, 66]),
            (3, [93, 62, 72, 67]),
            (4, [85, 63, 73, 68]),
        ],
    ),
    ("1x8", [(1, [96, 63, 86, 71, 59, 92, 67, 89])]),
    ("1x1", [(1, [91])]),
)

Case = tuple[list[EpisodeScene], dict[str, EpisodeMaterial], dict[str, float]]


def _brief_specs() -> list[llm_prompts.PromptSpec]:
    return [spec for spec in llm_prompts.SPECS if spec.key.startswith("brief.")]


def _case(layout: list[tuple[int, list[int]]]) -> Case:
    """场景在集内顺次排开、每 3 秒一句台词（有台词才过得了各模式的哑段过滤）。"""
    scenes: list[EpisodeScene] = []
    material: dict[str, EpisodeMaterial] = {}
    durations: dict[str, float] = {}
    for number, scores in layout:
        episode_id = f"ep{number}"
        cursor = 0.0
        asr: list[AsrSegment] = []
        for scene_index, score in enumerate(scores, start=1):
            start, end = cursor, cursor + 6.0 + (scene_index % 4) * 3.0
            t = start + 0.3
            while t + 1.5 <= end:
                asr.append(
                    AsrSegment(start=round(t, 3), end=round(t + 1.5, 3), text="一句话台词")
                )
                t += 3.0
            scenes.append(
                EpisodeScene(
                    scene_index=scene_index,
                    start=round(start, 3),
                    end=round(end, 3),
                    score=score,
                    number=number,
                    episode_id=episode_id,
                )
            )
            cursor = end + 1.0
        material[episode_id] = EpisodeMaterial(number=number, asr=asr)
        durations[episode_id] = cursor + 20.0
    return scenes, material, durations


def _all_briefs(settings: dict[str, str]) -> dict[tuple[str, str], str]:
    """规则链的全部槽位 brief + 剧情解说编剧重点（brief.dialogue_focus 经剧本链取读）。"""
    out: dict[tuple[str, str], str] = {}
    for name, layout in _LAYOUTS:
        scenes, material, durations = _case(layout)
        for mode in _RULE_MODES:
            plan = pipeline.build_plan(
                mode, scenes, [], material, settings, source_durations=durations
            )
            for text in plan.narration_texts or []:
                out[(f"{name}/{mode}", str(text.id))] = str(text.brief)
    # 剧情解说不是逐槽填词：它的 brief.dialogue_focus 由 script_driver 拼进解说风格要求。
    out[("dialogue_narration", "style_directives")] = script_driver._style_with_focus(
        settings
    )
    return out


@functools.lru_cache(maxsize=1)
def _defaults() -> dict[tuple[str, str], str]:
    return _all_briefs({})


def test_every_brief_default_is_reached_by_some_slot() -> None:
    """每张 brief 卡都有槽位读它——读不到的就是死登记（改了不生效的假卡）。"""
    spoken = list(_defaults().values())
    unreached = [spec.key for spec in _brief_specs() if not any(spec.default in b for b in spoken)]
    assert unreached == []


@pytest.mark.parametrize("spec", _brief_specs(), ids=lambda spec: spec.key.replace(".", "_"))
def test_override_replaces_exactly_the_slots_that_read_that_card(
    spec: llm_prompts.PromptSpec,
) -> None:
    defaults = _defaults()
    overridden = _all_briefs({spec.key: _TOKEN})
    changed = {key for key, before in defaults.items() if overridden[key] != before}
    readers = {key for key, before in defaults.items() if spec.default in before}
    assert changed, f"{spec.key} 改了没有任何槽位变（死登记）"
    assert changed <= readers, f"{spec.key} 动了不读它的槽位：{sorted(changed - readers)}"
    for key in changed:
        assert overridden[key] == defaults[key].replace(spec.default, _TOKEN)


def test_brief_keys_are_not_only_declared_but_never_called() -> None:
    """登记表的键必须出现在 narration 引擎源码里（写错键名=静默读默认，这里当场红）。"""
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(_NARRATION_DIR.rglob("*.py"))
    )
    assert [spec.key for spec in _brief_specs() if f'"{spec.key}"' not in source] == []


def test_role_key_map_covers_exactly_the_roles_orchestrators_produce() -> None:
    """ROLE_BRIEF_KEYS 只收 roles_for 真能产出的角色：多一条是假卡，少一条是 KeyError。"""
    reachable = {
        role
        for mode in ("cross_narration", "full_narration")
        for count in range(1, 10)
        for role in roles_for(mode, count)
    }
    assert set(ROLE_BRIEF_KEYS) == reachable


def test_current_text_blank_override_falls_back_and_unknown_key_raises() -> None:
    spec = llm_prompts.SPEC_BY_KEY["brief.intro_hook"]
    assert llm_prompts.current_text({}, spec.key) == spec.default
    assert llm_prompts.current_text({spec.key: ""}, spec.key) == spec.default
    with pytest.raises(KeyError):
        llm_prompts.current_text({}, "brief.nope")


def test_orchestrator_called_without_settings_still_speaks_defaults() -> None:
    """旧调用方直调编排器（不传 settings）走默认——取值路径变了，出厂文案没变。"""
    from dramaclip.engines.narration.models import StrategySpec
    from dramaclip.engines.narration.modes import INTRO_CTA_BRIEF, INTRO_HOOK_BRIEF, build_intro

    scenes, _material, _durations = _case(_LAYOUTS[3][1])
    plan = build_intro(scenes, StrategySpec())
    spoken = {str(text.id): str(text.brief) for text in plan.narration_texts or []}
    assert spoken == {"intro-1": INTRO_HOOK_BRIEF, "cta-1": INTRO_CTA_BRIEF}


def test_saved_override_reaches_planning_through_the_runtime_snapshot(memory_db) -> None:
    """库改了就等于生效是假话：规划读的是启动快照 context.settings，存库与快照要一起动。"""
    from dramaclip.api import prompts as prompts_api

    context = SimpleNamespace(conn=memory_db, settings={})
    router = Router()
    prompts_api.register(router, context)  # type: ignore[arg-type]
    scenes, material, durations = _case(_LAYOUTS[3][1])

    def intro_hook(settings: dict[str, str]) -> str:
        plan = pipeline.build_plan(
            "intro_narration", scenes, [], material, settings, source_durations=durations
        )
        return str(plan.narration_texts[0].brief)

    default = llm_prompts.SPEC_BY_KEY["brief.intro_hook"].default
    assert intro_hook(context.settings) == default
    saved = router.dispatch(
        RpcRequest(
            id=1,
            method="prompts.save",
            params={"key": "brief.intro_hook", "text": "存库的钩子要求"},
        )
    )
    assert saved.error is None
    assert intro_hook(context.settings) == "存库的钩子要求"
    reset = router.dispatch(
        RpcRequest(id=2, method="prompts.reset", params={"key": "brief.intro_hook"})
    )
    assert reset.error is None
    assert intro_hook(context.settings) == default
