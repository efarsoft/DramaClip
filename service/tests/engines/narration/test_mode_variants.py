"""模式变体内核（0.2.9 C 批）：基数白名单、brief 白名单实测钉住、清洗、归档、合并视图。

三条判据：

1. **变体必须真的有别于基础卡**：只有会逐槽填词的七个模式能带变体，且至少覆盖一条
   brief；能覆盖的键 = 该模式「真的会读」的那几张卡（用覆盖差分实测钉住声明表——
   多一条是死覆盖，少一条是想改却改不到）。
2. **内置路径零行为变化**：内置卡的 ``resolve`` 是恒等映射，``layer`` 返回同一个
   settings 对象（不是相等，是同一个）。
3. **坏数据不掀桌**：一条手改坏的变体条目只丢它自己；归档是软下架，历史方案照常
   按名渲染。
"""

from __future__ import annotations

import json

import pytest

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_meta, mode_variants, mode_vocab
from tests.engines.narration import test_slot_briefs

_HOOK = "brief.intro_hook"


def _stored(table: dict[str, mode_variants.ModeVariant]) -> dict[str, str]:
    return {mode_variants.SETTINGS_KEY: mode_variants.dump(table)}


def _intro_variant(**overrides: str) -> dict[str, mode_variants.ModeVariant]:
    table, _variant = mode_variants.create(
        {}, base="intro_narration", label="片头·悬念加强版", briefs=overrides
    )
    return table


def test_variant_bases_are_exactly_the_slot_filling_modes() -> None:
    """能带变体的 = 要配音且不是剧本驱动的七个：没有旁白可写、或文案不逐槽填的模式，
    克隆出来只是换了名字的原卡。"""
    assert mode_variants.VARIANT_BASES == mode_vocab.SLOT_FILLED_MODES
    assert "raw_clip" not in mode_variants.VARIANT_BASES
    assert "dialogue_narration" not in mode_variants.VARIANT_BASES
    assert set(mode_variants.BASE_BRIEF_KEYS) == set(mode_variants.VARIANT_BASES)


def test_base_brief_keys_pinned_by_measured_readers() -> None:
    """声明表必须等于实测：改白名单里的一个键，该模式至少一条槽位变；不在表里的键，
    该模式一条槽位都不变。"""
    defaults = test_slot_briefs._defaults()
    measured: dict[str, set[str]] = {base: set() for base in mode_variants.VARIANT_BASES}
    for spec in test_slot_briefs._brief_specs():
        overridden = test_slot_briefs._all_briefs({spec.key: test_slot_briefs._TOKEN})
        for key, before in defaults.items():
            if overridden[key] != before:
                measured[key[0].split("/", 1)[1]].add(spec.key)
    for base, keys in mode_variants.BASE_BRIEF_KEYS.items():
        assert set(keys) == measured[base], base


def test_every_whitelisted_key_is_a_registered_card() -> None:
    """白名单里的键都必须是登记表里真有的卡（键名写错=向导里一张空卡）。"""
    for keys in mode_variants.BASE_BRIEF_KEYS.values():
        assert all(key in llm_prompts.SPEC_BY_KEY for key in keys)
        assert all(key.startswith("brief.") for key in keys)


def test_builtin_resolve_is_identity_and_layer_returns_the_same_object() -> None:
    settings = _stored(_intro_variant(**{_HOOK: "第一句必须是悬念问句"}))
    for mode in mode_vocab.SUPPORTED_MODES:
        resolved = mode_variants.resolve(mode, settings)
        assert (resolved.mode, resolved.base, dict(resolved.briefs)) == (mode, mode, {})
        assert resolved.layer(settings) is settings


def test_variant_resolves_to_base_and_layers_briefs_without_touching_settings() -> None:
    variant = next(iter(_intro_variant(**{_HOOK: "第一句必须是悬念问句"}).values()))
    settings = _stored({variant.id: variant})
    before = dict(settings)
    resolved = mode_variants.resolve(variant.id, settings)
    assert (resolved.mode, resolved.base) == (variant.id, "intro_narration")
    layered = resolved.layer(settings)
    assert layered[_HOOK] == "第一句必须是悬念问句"
    assert settings == before and _HOOK not in settings
    assert mode_variants.base_of(variant.id, settings) == "intro_narration"


def test_unknown_id_resolves_to_itself() -> None:
    """受理校验在 api 层拦未知；内核对未知 id 不抛，原样返回（调用方不会走到这）。"""
    resolved = mode_variants.resolve("nope", {})
    assert (resolved.mode, resolved.base) == ("nope", "nope")


def test_card_ids_are_builtins_plus_active_variants() -> None:
    table = _intro_variant(**{_HOOK: "第一句必须是悬念问句"})
    variant = next(iter(table.values()))
    settings = _stored(table)
    assert mode_variants.card_ids(settings) == (*mode_vocab.SUPPORTED_MODES, variant.id)
    archived = mode_variants.set_archived(table, variant.id, True)
    assert mode_variants.card_ids(_stored(archived)) == mode_vocab.SUPPORTED_MODES


@pytest.mark.parametrize(
    ("base", "briefs", "fragment"),
    [
        ("raw_clip", {_HOOK: "x"}, "不能带变体"),
        ("dialogue_narration", {_HOOK: "x"}, "不能带变体"),
        ("v_00000000", {_HOOK: "x"}, "不能带变体"),
        ("intro_narration", {}, "至少要改一条"),
        ("intro_narration", None, "至少要改一条"),
        ("intro_narration", {_HOOK: "  "}, "不能为空"),
        ("intro_narration", {"brief.role_deal": "x"}, "不读这张卡"),
        ("intro_narration", "钩子", "必须是对象"),
    ],
)
def test_create_rejects_variants_that_would_be_fake_cards(
    base: str, briefs: object, fragment: str
) -> None:
    with pytest.raises(ValueError, match=fragment):
        mode_variants.create({}, base=base, label="x", briefs=briefs)


def test_create_issues_an_id_and_keeps_the_input_table_untouched() -> None:
    empty: dict[str, mode_variants.ModeVariant] = {}
    first, variant = mode_variants.create(
        empty, base="intro_narration", label="甲", briefs={_HOOK: "x"}
    )
    assert empty == {} and variant.id.startswith("v_") and len(variant.id) == 10
    snapshot = dict(first)
    second, again = mode_variants.create(
        first, base="intro_narration", label="乙", briefs={_HOOK: "y"}
    )
    assert first == snapshot, "入参表不能被改"
    assert set(second) == {variant.id, again.id} and again.id != variant.id
    assert second[variant.id].label == "甲"


def test_update_changes_only_mentioned_fields_and_requires_a_brief() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    renamed = mode_variants.update(table, variant.id, label="新名", briefs={"brief.cta_intro": "y"})
    assert (renamed[variant.id].label, renamed[variant.id].desc) == ("新名", "")
    assert renamed[variant.id].briefs == {"brief.cta_intro": "y"}
    assert table[variant.id].label == "片头·悬念加强版", "入参表不能被改"
    with pytest.raises(ValueError, match="至少要改一条"):
        mode_variants.update(table, variant.id, briefs={})
    with pytest.raises(ValueError, match="未知变体"):
        mode_variants.update(table, "v_ffffffff", label="z")


def test_archive_is_soft_offline_and_restore_respects_the_cap() -> None:
    table: dict[str, mode_variants.ModeVariant] = {}
    for index in range(mode_variants.MAX_ACTIVE):
        table, _variant = mode_variants.create(
            table, base="intro_narration", label=f"变体{index}", briefs={_HOOK: "x"}
        )
    with pytest.raises(ValueError, match="最多"):
        mode_variants.create(table, base="intro_narration", label="超额", briefs={_HOOK: "x"})
    first = next(iter(table))
    archived = mode_variants.set_archived(table, first, True)
    assert archived[first].archived is True and len(archived) == len(table)
    _table, extra = mode_variants.create(
        archived, base="intro_narration", label="补位", briefs={_HOOK: "x"}
    )
    with pytest.raises(ValueError, match="最多"):
        mode_variants.set_archived({**_table, extra.id: extra}, first, False)


def test_dump_round_trips_through_parse() -> None:
    table = _intro_variant(**{_HOOK: "x"})
    variant = next(iter(table.values()))
    parsed = mode_variants.parse_variants(_stored(table))
    assert parsed == table
    assert parsed[variant.id].briefs == {_HOOK: "x"}


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("{oops", None),
        ("[]", None),
        (json.dumps({"intro_narration": {"label": "x"}}), {}),
        (json.dumps({"v_BAD": {"base": "intro_narration", "label": "x"}}), {}),
        (
            json.dumps({"v_00000001": {"base": "raw_clip", "label": "x"}}),
            {},
        ),
        (json.dumps({"v_00000002": {"base": "intro_narration", "label": "  "}}), {}),
    ],
)
def test_parse_tolerates_corrupt_blobs(raw: str, kept: dict[str, str] | None) -> None:
    """坏 JSON / 非对象 → 空表；单条坏 → 只丢那条（kept 列出应当留下的 id）。"""
    settings = {mode_variants.SETTINGS_KEY: raw}
    parsed = mode_variants.parse_variants(settings)
    assert set(parsed) == set(kept or {})


def test_parse_drops_out_of_whitelist_briefs_but_keeps_the_variant() -> None:
    raw = json.dumps(
        {
            "v_0000000a": {
                "base": "intro_narration",
                "label": "甲",
                "desc": "  说明  ",
                "briefs": {_HOOK: "x", "brief.role_deal": "读不到", "brief.cta_intro": "  "},
                "archived": "yes",
            }
        }
    )
    (variant,) = mode_variants.parse_variants({mode_variants.SETTINGS_KEY: raw}).values()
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
    assert card.variant_of == "intro_narration" and base.variant_of is None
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
    archived = _stored(mode_variants.set_archived(table, variant.id, True))
    (card, base) = (mode_meta.merged_cards(archived)[2], mode_meta.merged_cards(archived)[1])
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
    defaults = mode_variants.brief_defaults("long_story")
    assert set(defaults) == set(mode_variants.BASE_BRIEF_KEYS["long_story"])
    expected = llm_prompts.SPEC_BY_KEY["brief.long_intro_first"].default
    assert defaults["brief.long_intro_first"] == expected
