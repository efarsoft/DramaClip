"""模式变体内核（0.2.9 C 批）：基数白名单、brief 白名单实测钉住、清洗、归档、合并视图。

三条判据：

1. **模板必须真的有别于基础卡**：全部内置模式都能挂出片模板（合并 modes.template + 出片模板）；
    带可改提示词的为六个逐槽填词模式 + 剧本驱动的剧情解说（brief.dialogue_focus），
    raw_clip 只能靠出片参数/交付形态区分。能覆盖的 brief 键 = 该模式「真的会读」的
    那几张（用覆盖差分实测钉住声明表——多一条是死覆盖，少一条是想改却改不到）。
2. **内置路径零行为变化**：内置模式卡的 ``resolve`` 是恒等映射，``layer`` 返回同一个
   settings 对象（不是相等，是同一个）；内置出片模板卡（如单冲突高密版）归一到其基础
   模式并叠上自己的 brief 覆盖。
3. **坏数据不掀桌**：一条手改坏的变体条目只丢它自己；归档是软下架，历史方案照常
   按名渲染。
"""

from __future__ import annotations

import json

import pytest

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_meta, mode_templates, mode_vocab
from dramaclip.engines.narration.models import PlanData
from tests.engines.narration import test_slot_briefs

_HOOK = "brief.intro_hook"


def _stored(table: dict[str, mode_templates.ModeTemplate]) -> dict[str, str]:
    return {mode_templates.SETTINGS_KEY: mode_templates.dump(table)}


def _intro_variant(**overrides: str) -> dict[str, mode_templates.ModeTemplate]:
    table, _variant = mode_templates.create(
        {}, base="intro_narration", label="片头·悬念加强版", briefs=overrides
    )
    return table


def test_template_bases_are_exactly_the_slot_filling_modes() -> None:
    """能改提示词的 = 逐槽填词的六个 + 剧情解说；能挂出片模板的 = 全部内置模式。"""
    assert frozenset(
        set(mode_vocab.SLOT_FILLED_MODES) | {"dialogue_narration"}
    ) == mode_templates.VARIANT_BASES
    assert set(mode_templates.TEMPLATE_BASES) == set(mode_vocab.SUPPORTED_MODES)
    assert "raw_clip" not in mode_templates.VARIANT_BASES
    assert "raw_clip" in mode_templates.TEMPLATE_BASES  # 只配参数也是合法模板
    assert "dialogue_narration" in mode_templates.VARIANT_BASES
    assert set(mode_templates.BASE_BRIEF_KEYS) == set(mode_templates.VARIANT_BASES)


def test_base_brief_keys_pinned_by_measured_readers() -> None:
    """声明表必须等于实测：改白名单里的一个键，该模式至少一条槽位变；不在表里的键，
    该模式一条槽位都不变。"""
    defaults = test_slot_briefs._defaults()
    measured: dict[str, set[str]] = {base: set() for base in mode_templates.VARIANT_BASES}
    for spec in test_slot_briefs._brief_specs():
        overridden = test_slot_briefs._all_briefs({spec.key: test_slot_briefs._TOKEN})
        for key, before in defaults.items():
            if overridden[key] != before:
                measured[key[0].split("/", 1)[-1]].add(spec.key)
    for base, keys in mode_templates.BASE_BRIEF_KEYS.items():
        assert set(keys) == measured[base], base


def test_every_whitelisted_key_is_a_registered_card() -> None:
    """白名单里的键都必须是登记表里真有的卡（键名写错=向导里一张空卡）。"""
    for keys in mode_templates.BASE_BRIEF_KEYS.values():
        assert all(key in llm_prompts.SPEC_BY_KEY for key in keys)
        assert all(key.startswith("brief.") for key in keys)


def test_builtin_resolve_is_identity_and_layer_returns_the_same_object() -> None:
    settings = _stored(_intro_variant(**{_HOOK: "第一句必须是悬念问句"}))
    for mode in mode_vocab.SUPPORTED_MODES:
        resolved = mode_templates.resolve(mode, settings)
        assert (resolved.mode, resolved.base, dict(resolved.briefs)) == (mode, mode, {})
        assert resolved.layer(settings) is settings


def test_variant_resolves_to_base_and_layers_briefs_without_touching_settings() -> None:
    variant = next(iter(_intro_variant(**{_HOOK: "第一句必须是悬念问句"}).values()))
    settings = _stored({variant.id: variant})
    before = dict(settings)
    resolved = mode_templates.resolve(variant.id, settings)
    assert (resolved.mode, resolved.base) == (variant.id, "intro_narration")
    layered = resolved.layer(settings)
    assert layered[_HOOK] == "第一句必须是悬念问句"
    assert settings == before and _HOOK not in settings
    assert mode_templates.base_of(variant.id, settings) == "intro_narration"


def test_builtin_template_card_resolves_to_dialogue_and_layers_dense_focus() -> None:
    builtin = mode_templates.BUILTIN_TEMPLATES["t_a0000001"]
    assert builtin.base == "dialogue_narration"
    settings = {"_style_directives": "口语一点"}
    resolved = mode_templates.resolve(builtin.id, settings)
    assert (resolved.mode, resolved.base) == (builtin.id, "dialogue_narration")
    layered = resolved.layer(settings)
    assert layered["brief.dialogue_focus"] == builtin.briefs["brief.dialogue_focus"]
    assert layered["_style_directives"] == "口语一点" and "brief.dialogue_focus" not in settings


def test_unknown_id_resolves_to_itself() -> None:
    """受理校验在 api 层拦未知；内核对未知 id 不抛，原样返回（调用方不会走到这）。"""
    resolved = mode_templates.resolve("nope", {})
    assert (resolved.mode, resolved.base) == ("nope", "nope")


def test_card_ids_are_builtins_plus_active_variants() -> None:
    table = _intro_variant(**{_HOOK: "第一句必须是悬念问句"})
    variant = next(iter(table.values()))
    settings = _stored(table)
    builtin_ids = tuple(mode_templates.BUILTIN_TEMPLATES)
    assert mode_templates.card_ids(settings) == (
        *mode_vocab.SUPPORTED_MODES, *builtin_ids, variant.id
    )
    archived = mode_templates.set_archived(table, variant.id, True)
    assert mode_templates.card_ids(_stored(archived)) == (
        *mode_vocab.SUPPORTED_MODES, *builtin_ids
    )


@pytest.mark.parametrize(
    ("base", "briefs", "fragment"),
    [
        # 全部内置模式都能挂模板；纯剪辑没有提示词卡，硬给 brief 才报这条
        ("raw_clip", {_HOOK: "x"}, "没有可覆盖的提示词卡"),
        ("dialogue_narration", {_HOOK: "x"}, "不读这张卡"),
        ("t_00000000", {_HOOK: "x"}, "不能带预设"),
        ("intro_narration", {}, "至少要改一条"),
        ("intro_narration", None, "至少要改一条"),
        ("intro_narration", {_HOOK: "  "}, "不能为空"),
        ("intro_narration", {"brief.role_deal": "x"}, "不读这张卡"),
        ("intro_narration", "钩子", "必须是对象"),
    ],
)
def test_create_rejects_templates_that_would_be_fake_cards(
    base: str, briefs: object, fragment: str
) -> None:
    with pytest.raises(ValueError, match=fragment):
        mode_templates.create({}, base=base, label="x", briefs=briefs)


def test_params_only_template_is_valid_even_on_no_prompt_modes() -> None:
    """合并的核心红利：raw_clip 不改任何提示词、只配出片参数，也是一张合法的出片模板。"""
    table, variant = mode_templates.create(
        {}, base="raw_clip", label="原片·快节奏三切", params={"narration.variants_per_mode": "3"}
    )
    assert variant.params == {"narration.variants_per_mode": "3"}
    assert variant.briefs == {}
    # 引擎身份仍是基础模式：出片链路不认模板 params
    assert mode_templates.base_of(variant.id, _stored(table)) == "raw_clip"


def test_dialogue_template_can_override_its_focus_brief() -> None:
    table, variant = mode_templates.create(
        {},
        base="dialogue_narration",
        label="单冲突高密版·试用",
        briefs={"brief.dialogue_focus": "只要一条因果线"},
    )
    assert variant.briefs == {"brief.dialogue_focus": "只要一条因果线"}
    assert mode_templates.base_of(variant.id, _stored(table)) == "dialogue_narration"


def test_params_neither_brief_nor_param_is_rejected() -> None:
    with pytest.raises(ValueError, match="至少要改一条"):
        mode_templates.create({}, base="intro_narration", label="空壳", briefs={}, params={})


@pytest.mark.parametrize(
    ("params", "fragment"),
    [
        ({"asr.api_key": "sk-secret"}, "不能进出片预设"),
        ({"export.output_dir": "D:\\x"}, "不能进出片预设"),
        ({"tts.base_url": "http://x"}, "不能进出片预设"),
        ({"narration.variants_per_mode": "abc"}, "必须是数字"),
        ({"narration.variants_per_mode": "5"}, None),  # 合法
    ],
)
def test_validate_params_whitelist_and_shape(params: dict[str, str], fragment: str | None) -> None:
    if fragment is None:
        assert mode_templates.validate_params(params) == params
        return
    with pytest.raises(ValueError, match=fragment):
        mode_templates.validate_params(params)


def test_create_issues_an_id_and_keeps_the_input_table_untouched() -> None:
    empty: dict[str, mode_templates.ModeTemplate] = {}
    first, variant = mode_templates.create(
        empty, base="intro_narration", label="甲", briefs={_HOOK: "x"}
    )
    assert empty == {} and variant.id.startswith("t_") and len(variant.id) == 10
    snapshot = dict(first)
    second, again = mode_templates.create(
        first, base="intro_narration", label="乙", briefs={_HOOK: "y"}
    )
    assert first == snapshot, "入参表不能被改"
    assert set(second) == {variant.id, again.id} and again.id != variant.id
    assert second[variant.id].label == "甲"


def test_update_changes_only_mentioned_fields_and_requires_a_brief() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    renamed = mode_templates.update(
        table, variant.id, label="新名", briefs={"brief.cta_intro": "y"}
    )
    assert (renamed[variant.id].label, renamed[variant.id].desc) == ("新名", "")
    assert renamed[variant.id].briefs == {"brief.cta_intro": "y"}
    assert table[variant.id].label == "片头·悬念加强版", "入参表不能被改"
    with pytest.raises(ValueError, match="至少要改一条"):
        mode_templates.update(table, variant.id, briefs={})
    with pytest.raises(ValueError, match="未知预设"):
        mode_templates.update(table, "t_ffffffff", label="z")


def test_archive_is_soft_offline_and_restore_respects_the_cap() -> None:
    table: dict[str, mode_templates.ModeTemplate] = {}
    for index in range(mode_templates.MAX_ACTIVE):
        table, _variant = mode_templates.create(
            table, base="intro_narration", label=f"变体{index}", briefs={_HOOK: "x"}
        )
    with pytest.raises(ValueError, match="最多"):
        mode_templates.create(table, base="intro_narration", label="超额", briefs={_HOOK: "x"})
    first = next(iter(table))
    archived = mode_templates.set_archived(table, first, True)
    assert archived[first].archived is True and len(archived) == len(table)
    _table, extra = mode_templates.create(
        archived, base="intro_narration", label="补位", briefs={_HOOK: "x"}
    )
    with pytest.raises(ValueError, match="最多"):
        mode_templates.set_archived({**_table, extra.id: extra}, first, False)


def test_dump_round_trips_through_parse() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    parsed = mode_templates.parse_templates(_stored(table))
    assert parsed == table
    assert parsed[variant.id].briefs == {_HOOK: "x"}


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("{oops", None),
        ("[]", None),
        (json.dumps({"intro_narration": {"label": "x"}}), {}),
        (json.dumps({"t_BAD": {"base": "intro_narration", "label": "x"}}), {}),
        (
            json.dumps(
                {
                    "t_a0000001": {
                        "base": "intro_narration",
                        "label": "冒充内置卡",
                        "briefs": {_HOOK: "x"},
                    }
                }
            ),
            {},
        ),
        (
            json.dumps({"t_00000001": {"base": "raw_clip", "label": "x"}}),
            {},
        ),
        (json.dumps({"t_00000002": {"base": "intro_narration", "label": "  "}}), {}),
    ],
)
def test_parse_tolerates_corrupt_blobs(raw: str, kept: dict[str, str] | None) -> None:
    """坏 JSON / 非对象 → 空表；单条坏 → 只丢那条（kept 列出应当留下的 id）。"""
    settings = {mode_templates.SETTINGS_KEY: raw}
    parsed = mode_templates.parse_templates(settings)
    assert set(parsed) == set(kept or {})


def test_parse_drops_out_of_whitelist_briefs_but_keeps_the_variant() -> None:
    raw = json.dumps(
        {
            "t_0000000a": {
                "base": "intro_narration",
                "label": "甲",
                "desc": "  说明  ",
                "briefs": {_HOOK: "x", "brief.role_deal": "读不到", "brief.cta_intro": "  "},
                "archived": "yes",
            }
        }
    )
    (variant,) = mode_templates.parse_templates({mode_templates.SETTINGS_KEY: raw}).values()
    assert variant.briefs == {_HOOK: "x"}
    assert (variant.desc, variant.archived, variant.base) == ("说明", False, "intro_narration")


def test_merged_cards_place_variants_after_their_base_and_inherit_its_flags() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    settings = _stored(table)
    cards = {card.mode: card for card in mode_meta.merged_cards(settings)}
    order = [card.mode for card in mode_meta.merged_cards(settings)]
    assert order[order.index("intro_narration") + 1] == variant.id
    card = cards[variant.id]
    base = cards["intro_narration"]
    assert card.template_of == "intro_narration" and base.template_of is None
    assert (card.needs, card.task_scoped, card.order) == (base.needs, base.task_scoped, base.order)
    assert (card.label, card.hidden, card.overridden) == ("片头·悬念加强版", False, True)
    assert mode_meta.merged_labels(settings)[variant.id] == "片头·悬念加强版"


def test_hidden_base_hides_its_variants_and_archived_stays_renderable() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    settings = {
        **_stored(table),
        mode_meta.SETTINGS_KEY: json.dumps({"intro_narration": {"hidden": True}}),
    }
    cards = {card.mode: card for card in mode_meta.merged_cards(settings)}
    assert cards[variant.id].hidden is True, "用户藏的是整个模式，变体一并藏"
    archived = _stored(mode_templates.set_archived(table, variant.id, True))
    by_mode = {item.mode: item for item in mode_meta.merged_cards(archived)}
    card, base = by_mode[variant.id], by_mode["intro_narration"]
    assert card.hidden is True and base.hidden is False
    assert mode_meta.merged_labels(archived)[variant.id] == "片头·悬念加强版"


def test_moving_the_base_drags_its_variants_along() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    settings = {
        **_stored(table),
        mode_meta.SETTINGS_KEY: json.dumps({"intro_narration": {"order": 9}}),
    }
    order = [card.mode for card in mode_meta.merged_cards(settings)]
    assert order[-2:] == ["intro_narration", variant.id]


def test_brief_defaults_follow_the_registry() -> None:
    defaults = mode_templates.brief_defaults("long_story")
    assert set(defaults) == set(mode_templates.BASE_BRIEF_KEYS["long_story"])
    expected = llm_prompts.SPEC_BY_KEY["brief.long_intro_first"].default
    assert defaults["brief.long_intro_first"] == expected


def test_builtin_modes_are_builtin_templates_with_policy() -> None:
    templates = mode_templates.all_templates({})
    for mode in mode_vocab.SUPPORTED_MODES:
        spec = templates[mode]
        assert (spec.id, spec.base, spec.source) == (mode, mode, "builtin")
        resolved = mode_templates.resolve(mode, {})
        assert resolved.template_id == mode
        assert resolved.source == "builtin"
        assert resolved.policy is mode_vocab.policy_of(mode)
        assert resolved.policy is not None and resolved.policy.name == mode
    card = mode_templates.resolve("t_a0000001", {})
    assert card.source == "builtin"
    assert card.policy is mode_vocab.policy_of("dialogue_narration")


def test_resolved_template_snapshot_and_resolve_plan() -> None:
    table, variant = mode_templates.create(
        {}, base="intro_narration", label="悬疑加强版", briefs={"brief.intro_hook": "x"}
    )
    settings = _stored(table)
    resolved = mode_templates.resolve(variant.id, settings)
    snapshot = resolved.snapshot()
    assert snapshot["template_id"] == variant.id
    assert snapshot["base"] == "intro_narration"
    assert snapshot["version"] == variant.version
    assert snapshot["prompts"] == {"brief.intro_hook": "x"}
    assert snapshot["policy"]["name"] == "intro_narration"
    restored = mode_templates.ResolvedTemplate.from_snapshot(snapshot)
    assert restored is not None
    assert restored.template_id == variant.id
    assert restored.base == "intro_narration"
    assert dict(restored.briefs) == {"brief.intro_hook": "x"}

    plan = PlanData(
        mode="intro_narration",
        template_id=variant.id,
        template_version=resolved.version,
        template_policy=snapshot,
    )
    reloaded = PlanData.model_validate(plan.model_dump())
    assert reloaded.template_id == variant.id and reloaded.template_policy == snapshot
    # 快照优先：即使 settings 里模板已删除，历史方案仍按冻结的 briefs 解析
    from_snapshot = mode_templates.resolve_plan(plan, {})
    assert from_snapshot.mode == variant.id
    assert dict(from_snapshot.briefs) == {"brief.intro_hook": "x"}
    # 旧方案缺省：用行内 narration_mode 回退，再退回 plan.mode
    old = PlanData(mode="intro_narration")
    assert mode_templates.resolve_plan(old, settings, fallback_id=variant.id).mode == variant.id
    assert mode_templates.resolve_plan(old, {}).base == "intro_narration"


def test_template_version_bumps_on_update() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    renamed = mode_templates.update(table, variant.id, label="新名")
    assert renamed[variant.id].version == variant.version + 1
    assert mode_templates.parse_templates(_stored(renamed))[variant.id].version == 2


def test_duplicate_builtin_card_and_user_template() -> None:
    builtin_copy, copy_spec = mode_templates.duplicate(
        {}, "t_a0000001", label="单冲突高密·我的"
    )
    assert copy_spec.base == "dialogue_narration"
    assert copy_spec.briefs["brief.dialogue_focus"]
    assert copy_spec.source == "user" and copy_spec.id in builtin_copy
    table, variant = mode_templates.create(
        {}, base="intro_narration", label="片头原版", briefs={_HOOK: "x"}
    )
    table, again = mode_templates.duplicate(table, variant.id, label="片头副本")
    assert again.base == "intro_narration" and again.briefs == variant.briefs
    with pytest.raises(ValueError, match="基础模板"):
        mode_templates.duplicate({}, "dialogue_narration", label="复制基础")


def test_create_with_explicit_id_and_export_payload() -> None:
    table, variant = mode_templates.create(
        {}, base="intro_narration", label="导入模板", briefs={_HOOK: "x"},
        template_id="t_12345678",
    )
    assert variant.id == "t_12345678"
    with pytest.raises(ValueError, match="已存在"):
        mode_templates.create(table, base="intro_narration", label="重复", briefs={_HOOK: "y"},
                              template_id="t_12345678")
    with pytest.raises(ValueError, match="形状"):
        mode_templates.create({}, base="intro_narration", label="坏 id", briefs={_HOOK: "x"},
                              template_id="bad")
    payload = mode_templates.export_payload(variant)
    assert payload["schema_version"] == mode_templates.EXPORT_SCHEMA_VERSION
    assert payload["template"]["id"] == "t_12345678"
    assert payload["template"]["briefs"] == {_HOOK: "x"}
    assert payload["template"]["source"] == "user"


def test_template_policy_quality_round_trip_and_layer() -> None:
    table, spec = mode_templates.create(
        {},
        base="long_story",
        label="长剧情·四集",
        policy={"narration.cost.long_max_episodes": "4"},
        quality={"hook_min_power": 7.5, "advisory_off": ["MODE_LONG_NO_CLOSING_HOOK"]},
    )
    assert spec.policy == {"narration.cost.long_max_episodes": "4"}
    assert spec.quality == {"hook_min_power": 7.5, "advisory_off": ["MODE_LONG_NO_CLOSING_HOOK"]}
    settings = _stored(table)
    parsed = mode_templates.parse_templates(settings)
    assert parsed[spec.id] == spec
    resolved = mode_templates.resolve(spec.id, settings)
    assert resolved.policy_overrides == spec.policy
    assert resolved.quality == spec.quality
    layered = resolved.layer({"llm.model": "x"})
    assert layered["narration.cost.long_max_episodes"] == "4"
    assert layered["llm.model"] == "x"
    snap = resolved.snapshot()
    assert snap["policy_overrides"] == spec.policy
    assert snap["quality"] == spec.quality
    restored = mode_templates.ResolvedTemplate.from_snapshot(snap)
    assert restored is not None and restored.policy_overrides == spec.policy
    assert mode_templates.export_payload(spec)["template"]["policy"] == spec.policy


def test_template_policy_quality_rejects_bad_values_and_guards_l0_l1() -> None:
    with pytest.raises(ValueError, match="不适用于该模式"):
        mode_templates.create({}, base="intro_narration", label="x",
                              policy={"narration.cost.long_max_episodes": "4"})
    with pytest.raises(ValueError, match="超出范围"):
        mode_templates.create({}, base="long_story", label="x",
                              policy={"narration.cost.long_max_episodes": "9"})
    with pytest.raises(ValueError, match="L0/L1"):
        mode_templates.create({}, base="long_story", label="x",
                              quality={"advisory_off": ["MODE_ORDER_INVERTED"]})
    with pytest.raises(ValueError, match="L2 劝告规则"):
        mode_templates.create({}, base="long_story", label="x",
                              quality={"advisory_off": ["MODE_RAW_DIALOGUE_GAP"]})

    global_advisory = mode_templates.validate_quality(
        "raw_clip", {"advisory_off": ["quality_score_low"]}
    )
    assert global_advisory == {"advisory_off": ["quality_score_low"]}

    with pytest.raises(ValueError, match="不可被模板覆盖"):
        mode_templates.create({}, base="long_story", label="x", quality={"retell": "off"})


def test_template_dry_run_reports_cleaned_template_and_problems() -> None:
    table, _spec = mode_templates.create(
        {}, base="long_story", label="已有", policy={"narration.cost.long_max_episodes": "4"}
    )
    bad = mode_templates.dry_run(
        table, {"base": "long_story", "label": "干跑",
                "policy": {"narration.cost.long_max_episodes": "9"}}
    )
    assert bad["ok"] is False and bad["problems"]
    assert "超出范围" in bad["problems"][0]
    good = mode_templates.dry_run(
        table,
        {"base": "long_story", "label": "干跑",
         "policy": {"narration.cost.long_max_episodes": "5"},
         "quality": {"hook_min_power": 8}},
    )
    assert good["ok"] is True and good["problems"] == []
    assert good["template"]["policy"] == {"narration.cost.long_max_episodes": "5"}
    assert good["template"]["quality"] == {"hook_min_power": 8.0}
    dup = mode_templates.dry_run(table, {"base": "long_story", "label": "已有",
                                         "policy": {"narration.cost.long_max_episodes": "5"}})
    assert dup["ok"] is False and any("同名" in p for p in dup["problems"])


def test_opinion_template_layers_with_project_pack_and_strong_constraints() -> None:
    pack = {
        "items": [
            {
                "id": "bg-001",
                "type": "industry",
                "title": "工程合同",
                "content": "违约金条款常见约定",
                "source": "用户资料",
                "rights": "user_supplied",
            }
        ]
    }
    settings = {
        "narration.increment_level": "advisory",
        "background_pack": pack,
    }
    resolved = mode_templates.resolve("t_a0000004", settings)
    layer = resolved.layer(settings)
    focus = layer["brief.dialogue_focus"]
    assert "主观点" in focus and "不要先复述剧情" in focus
    assert layer["background_pack"] is pack
    from dramaclip.engines.narration import increment

    ctx = increment.writing_context(layer, query="工地 违约金")
    assert "bg-001" in ctx and "有效增量写法" in ctx


def test_builtin_slow_burn_card_resolves_and_layers_focus() -> None:
    """先抑后扬情感版（女频品类卡）：受压铺垫不删、转折落动作句。"""
    builtin = mode_templates.BUILTIN_TEMPLATES["t_a0000006"]
    assert builtin.base == "dialogue_narration"
    resolved = mode_templates.resolve(builtin.id, {})
    assert (resolved.mode, resolved.base) == (builtin.id, "dialogue_narration")
    layered = resolved.layer({})
    assert layered["brief.dialogue_focus"] == builtin.briefs["brief.dialogue_focus"]
    focus = builtin.briefs["brief.dialogue_focus"]
    assert "先抑后扬" in focus and "不删受压过程" in focus
