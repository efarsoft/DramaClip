"""api.modes + mode_meta：模式卡元数据的查看/覆盖/重置（0.2.9 A 批）。

判据对齐规格 §5.2：改名四处一致（这里钉合并视图与 prompt 标签同源）、隐藏是
软下架、恢复默认逐字回旧名、派生字段（needs/task_scoped）不可配置、坏 JSON
不掀桌。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api import modes as modes_api
from dramaclip.engines.narration import mode_meta, mode_variants, mode_vocab
from dramaclip.engines.narration.pipeline import MODE_LABELS
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcRequest


class Harness:
    def __init__(self, conn) -> None:
        from types import SimpleNamespace

        # settings 是运行时快照：出片链路读它，不读库
        self.context = SimpleNamespace(conn=conn, settings={})
        self.router = Router()
        modes_api.register(self.router, self.context)  # type: ignore[arg-type]

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        request = RpcRequest(id=method, method=method, params=params or {})
        return self.router.dispatch(request).result

    def card(self, mode: str) -> dict[str, Any]:
        cards = self.rpc("modes.meta.list")["modes"]
        return next(item for item in cards if item["mode"] == mode)


def test_list_returns_nine_builtin_cards_in_default_order(memory_db) -> None:
    cards = Harness(memory_db).rpc("modes.meta.list")["modes"]
    assert [card["mode"] for card in cards] == [
        "raw_clip",
        "intro_narration",
        "cross_narration",
        "ultra_short_hook",
        "dialogue_narration",
        "full_narration",
        "long_story",
        "dual_host_chat",
        "inner_monologue",
    ]
    assert all(card["overridden"] is False and card["hidden"] is False for card in cards)


def test_default_labels_match_pipeline_and_vocab_derivation(memory_db) -> None:
    """三处默认必须逐字一致：卡片视图、pipeline.MODE_LABELS（prompt/日志）、
    前端静态表（后者由前端契约测试钉）。needs/task_scoped 从能力位派生。"""
    harness = Harness(memory_db)
    for card in harness.rpc("modes.meta.list")["modes"]:
        assert card["label"] == MODE_LABELS[card["mode"]]
        spec = mode_vocab.spec_of(card["mode"])
        assert card["needs"] == (["copy", "voice"] if spec.tts else [])
        assert card["task_scoped"] == mode_vocab.task_scoped(card["mode"])
    raw_clip = harness.card("raw_clip")
    assert raw_clip["needs"] == [] and raw_clip["task_scoped"] is False
    long_story = harness.card("long_story")
    assert long_story["task_scoped"] is False and long_story["needs"] == ["copy", "voice"]


def test_update_renames_and_runtime_snapshot_follows(memory_db) -> None:
    """库改了就等于生效是假话：合并视图读快照，两张卡（库 + context.settings）都动。"""
    harness = Harness(memory_db)
    harness.rpc("modes.meta.update", {"mode": "intro_narration", "label": "开场炸点"})
    assert harness.card("intro_narration")["label"] == "开场炸点"
    assert harness.context.settings[mode_meta.SETTINGS_KEY]
    stored = json.loads(harness.context.settings[mode_meta.SETTINGS_KEY])
    assert stored["intro_narration"]["label"] == "开场炸点"
    # 与默认同值的覆盖不落库：写回旧名等于没改过——削平后整卡键删除，快照键随之消失
    harness.rpc("modes.meta.update", {"mode": "intro_narration", "label": "片头解说"})
    assert mode_meta.SETTINGS_KEY not in harness.context.settings
    assert mode_meta.SETTINGS_KEY not in settings_repo.get_all(memory_db)


def test_desc_hidden_order_all_land_and_reset_restores(memory_db) -> None:
    harness = Harness(memory_db)
    harness.rpc(
        "modes.meta.update",
        {"mode": "cross_narration", "desc": "两条线讲一件事", "hidden": True, "order": 0},
    )
    harness.rpc("modes.meta.update", {"mode": "raw_clip", "order": 9})
    card = harness.card("cross_narration")
    assert card["desc"] == "两条线讲一件事"
    assert card["hidden"] is True and card["order"] == 0 and card["overridden"] is True
    # 排序生效：交叉解说顶到第一格，纯原片剪辑沉到末格
    ordered = [item["mode"] for item in harness.rpc("modes.meta.list")["modes"]]
    assert ordered[0] == "cross_narration" and ordered[-1] == "raw_clip"

    harness.rpc("modes.meta.reset", {"mode": "cross_narration"})
    card = harness.card("cross_narration")
    assert card["desc"] == "纯解说闷、纯原声看不懂，交替能兼顾"
    assert card["hidden"] is False and card["overridden"] is False


def test_hidden_is_soft_offline_not_deletion(memory_db) -> None:
    """软下架语义：hidden=True 只是一面旗，卡仍在合并视图里（历史方案要靠它渲染）。"""
    harness = Harness(memory_db)
    harness.rpc("modes.meta.update", {"mode": "ultra_short_hook", "hidden": True})
    modes_by_id = {
        card["mode"]: card for card in harness.rpc("modes.meta.list")["modes"]
    }
    assert modes_by_id["ultra_short_hook"]["hidden"] is True
    assert len(modes_by_id) == 9


def test_empty_label_rejected_but_empty_desc_allowed(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.meta.update",
            params={"mode": "full_narration", "label": "  "},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert "full_narration" not in mode_meta.parse_overrides(harness.context.settings)
    harness.rpc("modes.meta.update", {"mode": "full_narration", "desc": ""})
    assert harness.card("full_narration")["desc"] == ""


def test_unknown_mode_rejected(memory_db) -> None:
    harness = Harness(memory_db)
    for method, params in (
        ("modes.meta.update", {"mode": "subtitle_flow", "label": "诈尸"}),
        ("modes.meta.reset", {"mode": "nope"}),
    ):
        response = harness.router.dispatch(RpcRequest(id=1, method=method, params=params))
        assert response.error is not None and response.error.code == -33001, (method, params)


def test_corrupt_override_json_falls_back_to_defaults(memory_db) -> None:
    """九张卡不能因为一条手改坏的 JSON 全灭：坏块当没有，默认视图照常出。"""
    harness = Harness(memory_db)
    harness.context.settings[mode_meta.SETTINGS_KEY] = "{oops"
    cards = harness.rpc("modes.meta.list")["modes"]
    assert len(cards) == 9
    assert all(card["overridden"] is False for card in cards)


def test_parse_overrides_drops_unknown_modes_and_fields() -> None:
    settings = {
        mode_meta.SETTINGS_KEY: json.dumps(
            {
                "subtitle_flow": {"label": "已下线"},
                "raw_clip": {"label": "原片", "bogus": 1, "hidden": "yes"},
            }
        )
    }
    overrides = mode_meta.parse_overrides(settings)
    assert set(overrides) == {"raw_clip"}
    assert overrides["raw_clip"] == {"label": "原片"}


def test_merged_labels_follow_rename_for_prompts_and_logs(memory_db) -> None:
    """改名后 prompt 与日志里的自称跟着改：文案提示词（plan_runner）、推荐菜单同源取标签。"""
    harness = Harness(memory_db)
    harness.rpc("modes.meta.update", {"mode": "dialogue_narration", "label": "复仇专线"})
    labels = mode_meta.merged_labels(harness.context.settings)
    assert labels["dialogue_narration"] == "复仇专线"
    assert labels["raw_clip"] == "纯原片剪辑"  # 没改的卡仍是默认名


def test_default_cards_and_vocab_stay_in_sync() -> None:
    """默认表每个 mode 都必须是注册过的活模式——改名/下线忘了同步默认表就在这里红。"""
    assert {card.mode for card in mode_meta.default_cards()} == set(
        mode_vocab.SUPPORTED_MODES
    )


# ---- 变体（C 批）：modes.variant.create / update / archive ----

_INTRO_HOOK = "brief.intro_hook"
_OVERRIDE = "第一句必须是悬念问句"


def _create_variant(harness: Harness, **overrides: Any) -> str:
    params: dict[str, Any] = {
        "base": "intro_narration",
        "label": "片头·悬念加强版",
        "briefs": {_INTRO_HOOK: _OVERRIDE},
    }
    params.update(overrides)
    return str(harness.rpc("modes.variant.create", params)["mode"])


def test_variant_create_lands_in_cards_views_and_both_stores(memory_db) -> None:
    harness = Harness(memory_db)
    mode = _create_variant(harness, desc="钩子更狠")
    assert mode.startswith("v_") and len(mode) == 10
    result = harness.rpc("modes.meta.list")
    order = [item["mode"] for item in result["modes"]]
    assert order[order.index("intro_narration") + 1] == mode, "变体卡紧跟基础卡"
    card = harness.card(mode)
    assert (card["label"], card["desc"], card["variant_of"]) == (
        "片头·悬念加强版",
        "钩子更狠",
        "intro_narration",
    )
    assert card["hidden"] is False and card["needs"] == ["copy", "voice"]
    assert card["task_scoped"] is True, "形态轴跟基础模式走"
    assert harness.card("intro_narration")["variant_of"] is None
    (view,) = result["variants"]
    assert (view["mode"], view["base"], view["archived"]) == (mode, "intro_narration", False)
    assert view["briefs"] == {_INTRO_HOOK: _OVERRIDE}
    assert set(view["brief_defaults"]) == {_INTRO_HOOK, "brief.cta_intro"}
    bases = {item["mode"]: item["brief_keys"] for item in result["variant_bases"]}
    assert [item["mode"] for item in result["variant_bases"]] == [
        base for base in mode_vocab.SUPPORTED_MODES if base in bases
    ]
    assert "brief.role_deal" not in bases["intro_narration"], "片头解说不读角色档"
    # 库改了就等于生效是假话：库与运行时快照两张卡都动
    stored = json.loads(settings_repo.get_all(memory_db)[mode_variants.SETTINGS_KEY])
    assert stored[mode]["briefs"] == {_INTRO_HOOK: _OVERRIDE}
    assert json.loads(harness.context.settings[mode_variants.SETTINGS_KEY]) == stored


def test_variant_update_and_archive(memory_db) -> None:
    harness = Harness(memory_db)
    mode = _create_variant(harness)
    harness.rpc(
        "modes.variant.update",
        {"mode": mode, "label": "改名了", "briefs": {"brief.cta_intro": "收尾只留缺口"}},
    )
    view = harness.rpc("modes.meta.list")["variants"][0]
    assert (view["label"], view["briefs"]) == ("改名了", {"brief.cta_intro": "收尾只留缺口"})

    harness.rpc("modes.variant.archive", {"mode": mode})
    card = harness.card(mode)
    assert card["hidden"] is True and card["label"] == "改名了", (
        "归档是软下架：不可选，历史方案照常按名渲染"
    )
    assert mode not in mode_variants.card_ids(harness.context.settings)
    harness.rpc("modes.variant.archive", {"mode": mode, "archived": False})
    assert harness.card(mode)["hidden"] is False
    assert mode in mode_variants.card_ids(harness.context.settings)


def test_rpc_rejects_type_drift_before_business_coercion(memory_db) -> None:
    """边界模型先于业务强转：字符串 \"false\" 不许变成 True，数字不许变成文案。"""
    harness = Harness(memory_db)
    for method, params in (
        ("modes.meta.update", {"mode": "intro_narration", "hidden": "false"}),
        ("modes.meta.update", {"mode": "intro_narration", "label": 123}),
        (
            "modes.variant.create",
            {"base": "intro_narration", "label": "x", "briefs": {_INTRO_HOOK: 123}},
        ),
        ("modes.variant.archive", {"mode": "v_00000000", "archived": "false"}),
    ):
        response = harness.router.dispatch(RpcRequest(id=1, method=method, params=params))
        assert response.error is not None and response.error.code == -32602, (method, params)
    assert mode_variants.SETTINGS_KEY not in harness.context.settings
    assert mode_meta.SETTINGS_KEY not in harness.context.settings


def test_variant_write_rejections(memory_db) -> None:
    harness = Harness(memory_db)
    empty = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.variant.create",
            params={"base": "intro_narration", "label": "x", "briefs": {}},
        )
    )
    assert empty.error is not None and empty.error.code == -32602
    for params in (
        {"base": "raw_clip", "label": "x", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "片头解说", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "  ", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "x", "briefs": {"brief.role_deal": "y"}},
    ):
        response = harness.router.dispatch(
            RpcRequest(id=1, method="modes.variant.create", params=params)
        )
        assert response.error is not None and response.error.code == -33002, params
    assert mode_variants.SETTINGS_KEY not in harness.context.settings

    mode = _create_variant(harness)
    for method, params in (
        ("modes.variant.update", {"mode": "intro_narration", "label": "x"}),
        ("modes.meta.update", {"mode": mode, "label": "x"}),
        ("modes.variant.archive", {"mode": "nope"}),
    ):
        response = harness.router.dispatch(RpcRequest(id=1, method=method, params=params))
        assert response.error is not None and response.error.code == -33001, (method, params)
    # 内置卡改名撞上变体名同样拦：进度行是按名字对回卡片的，重名会串
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.meta.update",
            params={"mode": "cross_narration", "label": "片头·悬念加强版"},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert harness.card("cross_narration")["label"] == "交叉解说"
    # 变体改名撞上内置卡名：同一道闸
    response = harness.router.dispatch(
        RpcRequest(id=1, method="modes.variant.update", params={"mode": mode, "label": "片头解说"})
    )
    assert response.error is not None and response.error.code == -33002


def test_variant_survives_a_restart_from_the_database(memory_db) -> None:
    """变体住 settings：重启后新进程从库重读，卡还在、覆盖还生效（不靠内存态）。"""
    harness = Harness(memory_db)
    mode = _create_variant(harness)
    stored = settings_repo.get_all(memory_db)[mode_variants.SETTINGS_KEY]
    reloaded = {mode_variants.SETTINGS_KEY: stored}
    assert mode_meta.merged_labels(reloaded)[mode] == "片头·悬念加强版"
    resolved = mode_variants.resolve(mode, reloaded)
    assert resolved.layer(reloaded)[_INTRO_HOOK] == _OVERRIDE
