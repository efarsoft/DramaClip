"""api.modes + mode_meta：模式卡元数据的查看/覆盖/重置（0.2.9 A 批）。

判据对齐规格 §5.2：改名四处一致（这里钉合并视图与 prompt 标签同源）、隐藏是
软下架、恢复默认逐字回旧名、派生字段（needs/task_scoped）不可配置、坏 JSON
不掀桌。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api import modes as modes_api
from dramaclip.engines.narration import mode_meta, mode_templates, mode_vocab
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.pipeline import MODE_LABELS
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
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


def test_list_returns_eight_builtin_cards_plus_builtin_template_in_default_order(memory_db) -> None:
    cards = Harness(memory_db).rpc("modes.meta.list")["modes"]
    assert [card["mode"] for card in cards] == [
        "raw_clip",
        "t_a0000002",
        "t_a0000003",
        "intro_narration",
        "cross_narration",
        "dialogue_narration",
        "t_a0000001",
        "t_a0000004",
        "t_a0000005",
        "t_a0000006",
        "full_narration",
        "long_story",
        "dual_host_chat",
        "inner_monologue",
    ]
    builtin = [card for card in cards if card["template_of"] is None]
    assert all(card["overridden"] is False and card["hidden"] is False for card in builtin)
    dense = next(card for card in cards if card["mode"] == "t_a0000001")
    assert (dense["template_of"], dense["label"], dense["needs"]) == (
        "dialogue_narration",
        "单冲突高密版",
        ["copy", "voice"],
    )


def test_default_labels_match_pipeline_and_vocab_derivation(memory_db) -> None:
    """三处默认必须逐字一致：卡片视图、pipeline.MODE_LABELS（prompt/日志）、
    前端静态表（后者由前端契约测试钉）。needs/task_scoped 从能力位派生。"""
    harness = Harness(memory_db)
    for card in harness.rpc("modes.meta.list")["modes"]:
        if card["template_of"] is not None:
            continue  # 出片模板卡按基础模式继承派生位，不在内置默认表里
        assert card["label"] == MODE_LABELS[card["mode"]]
        spec = mode_vocab.spec_of(card["mode"])
        assert card["needs"] == (["copy", "voice"] if spec.tts else [])
        assert card["task_scoped"] == mode_vocab.task_scoped(card["mode"])
    raw_clip = harness.card("raw_clip")
    # 2026-12-23：纯原片剪辑接回形态轴（三形态对同一条故事线是三种不同剪法）。
    assert raw_clip["needs"] == [] and raw_clip["task_scoped"] is True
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
    assert ordered[0] == "cross_narration"
    assert ordered.index("raw_clip") >= len(ordered) - 3, (
        "纯原片剪辑沉到末格（出片模板卡跟随基础卡）"
    )

    harness.rpc("modes.meta.reset", {"mode": "cross_narration"})
    card = harness.card("cross_narration")
    assert card["desc"] == "纯解说闷、纯原声看不懂，交替能兼顾"
    assert card["hidden"] is False and card["overridden"] is False


def test_hidden_is_soft_offline_not_deletion(memory_db) -> None:
    """软下架语义：hidden=True 只是一面旗，卡仍在合并视图里（历史方案要靠它渲染）。"""
    harness = Harness(memory_db)
    harness.rpc("modes.meta.update", {"mode": "inner_monologue", "hidden": True})
    modes_by_id = {
        card["mode"]: card for card in harness.rpc("modes.meta.list")["modes"]
    }
    assert modes_by_id["inner_monologue"]["hidden"] is True
    assert len(modes_by_id) == 14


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
    """模式卡不能因为一条手改坏的 JSON 全灭：坏块当没有，默认视图照常出。"""
    harness = Harness(memory_db)
    harness.context.settings[mode_meta.SETTINGS_KEY] = "{oops"
    cards = harness.rpc("modes.meta.list")["modes"]
    assert len(cards) == 14  # 八张内置卡 + 六张内置出片模板卡
    assert all(card["overridden"] is False for card in cards if card["template_of"] is None)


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


# ---- 变体（C 批）：modes.template.create / update / archive ----

_INTRO_HOOK = "brief.intro_hook"
_OVERRIDE = "第一句必须是悬念问句"


def _create_template(harness: Harness, **overrides: Any) -> str:
    params: dict[str, Any] = {
        "base": "intro_narration",
        "label": "片头·悬念加强版",
        "briefs": {_INTRO_HOOK: _OVERRIDE},
    }
    params.update(overrides)
    return str(harness.rpc("modes.template.create", params)["mode"])


def test_variant_create_lands_in_cards_views_and_both_stores(memory_db) -> None:
    harness = Harness(memory_db)
    mode = _create_template(harness, desc="钩子更狠")
    assert mode.startswith("t_") and len(mode) == 10
    result = harness.rpc("modes.meta.list")
    order = [item["mode"] for item in result["modes"]]
    assert order[order.index("intro_narration") + 1] == mode, "变体卡紧跟基础卡"
    card = harness.card(mode)
    assert (card["label"], card["desc"], card["template_of"]) == (
        "片头·悬念加强版",
        "钩子更狠",
        "intro_narration",
    )
    assert card["hidden"] is False and card["needs"] == ["copy", "voice"]
    assert card["task_scoped"] is True, "形态轴跟基础模式走"
    assert harness.card("intro_narration")["template_of"] is None
    (view,) = result["templates"]
    assert (view["mode"], view["base"], view["archived"]) == (mode, "intro_narration", False)
    assert view["briefs"] == {_INTRO_HOOK: _OVERRIDE}
    assert set(view["brief_defaults"]) == {_INTRO_HOOK, "brief.cta_intro"}
    bases = {item["mode"]: item["brief_keys"] for item in result["template_bases"]}
    assert [item["mode"] for item in result["template_bases"]] == [
        base for base in mode_vocab.SUPPORTED_MODES if base in bases
    ]
    assert "brief.role_deal" not in bases["intro_narration"], "片头解说不读角色档"
    # 库改了就等于生效是假话：库与运行时快照两张卡都动
    stored = json.loads(settings_repo.get_all(memory_db)[mode_templates.SETTINGS_KEY])
    assert stored[mode]["briefs"] == {_INTRO_HOOK: _OVERRIDE}
    assert json.loads(harness.context.settings[mode_templates.SETTINGS_KEY]) == stored


def test_variant_update_and_archive(memory_db) -> None:
    harness = Harness(memory_db)
    mode = _create_template(harness)
    harness.rpc(
        "modes.template.update",
        {"mode": mode, "label": "改名了", "briefs": {"brief.cta_intro": "收尾只留缺口"}},
    )
    view = harness.rpc("modes.meta.list")["templates"][0]
    assert (view["label"], view["briefs"]) == ("改名了", {"brief.cta_intro": "收尾只留缺口"})

    harness.rpc("modes.template.archive", {"mode": mode})
    card = harness.card(mode)
    assert card["hidden"] is True and card["label"] == "改名了", (
        "归档是软下架：不可选，历史方案照常按名渲染"
    )
    assert mode not in mode_templates.card_ids(harness.context.settings)
    harness.rpc("modes.template.archive", {"mode": mode, "archived": False})
    assert harness.card(mode)["hidden"] is False
    assert mode in mode_templates.card_ids(harness.context.settings)


def test_rpc_rejects_type_drift_before_business_coercion(memory_db) -> None:
    """边界模型先于业务强转：字符串 \"false\" 不许变成 True，数字不许变成文案。"""
    harness = Harness(memory_db)
    for method, params in (
        ("modes.meta.update", {"mode": "intro_narration", "hidden": "false"}),
        ("modes.meta.update", {"mode": "intro_narration", "label": 123}),
        (
            "modes.template.create",
            {"base": "intro_narration", "label": "x", "briefs": {_INTRO_HOOK: 123}},
        ),
        ("modes.template.archive", {"mode": "t_00000000", "archived": "false"}),
    ):
        response = harness.router.dispatch(RpcRequest(id=1, method=method, params=params))
        assert response.error is not None and response.error.code == -32602, (method, params)
    assert mode_templates.SETTINGS_KEY not in harness.context.settings
    assert mode_meta.SETTINGS_KEY not in harness.context.settings


def test_variant_write_rejections(memory_db) -> None:
    harness = Harness(memory_db)
    empty = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.template.create",
            params={"base": "intro_narration", "label": "x", "briefs": {}},
        )
    )
    # 空 briefs 且无 params：合并后属业务判据（至少要改一项），不再被边界形状拦
    assert empty.error is not None and empty.error.code == -33002
    for params in (
        {"base": "raw_clip", "label": "x", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "片头解说", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "  ", "briefs": {_INTRO_HOOK: "y"}},
        {"base": "intro_narration", "label": "x", "briefs": {"brief.role_deal": "y"}},
    ):
        response = harness.router.dispatch(
            RpcRequest(id=1, method="modes.template.create", params=params)
        )
        assert response.error is not None and response.error.code == -33002, params
    assert mode_templates.SETTINGS_KEY not in harness.context.settings

    mode = _create_template(harness)
    for method, params in (
        ("modes.template.update", {"mode": "intro_narration", "label": "x"}),
        ("modes.meta.update", {"mode": mode, "label": "x"}),
        ("modes.template.archive", {"mode": "nope"}),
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
        RpcRequest(id=1, method="modes.template.update", params={"mode": mode, "label": "片头解说"})
    )
    assert response.error is not None and response.error.code == -33002


def test_variant_survives_a_restart_from_the_database(memory_db) -> None:
    """变体住 settings：重启后新进程从库重读，卡还在、覆盖还生效（不靠内存态）。"""
    harness = Harness(memory_db)
    mode = _create_template(harness)
    stored = settings_repo.get_all(memory_db)[mode_templates.SETTINGS_KEY]
    reloaded = {mode_templates.SETTINGS_KEY: stored}
    assert mode_meta.merged_labels(reloaded)[mode] == "片头·悬念加强版"
    resolved = mode_templates.resolve(mode, reloaded)
    assert resolved.layer(reloaded)[_INTRO_HOOK] == _OVERRIDE


# ---- 出片模板（合并后）：params-only 卡 + 套用切全局 + 工厂基线重置（Path①） ----

_PARAMS = {"narration.variants_per_mode": "3", "export.bgm": "0"}


def _create_params_template(harness: Harness, **extra: Any) -> str:
    params: dict[str, Any] = {"base": "raw_clip", "label": "快节奏三切", "params": dict(_PARAMS)}
    params.update(extra)
    return str(harness.rpc("modes.template.create", params)["mode"])


def test_template_params_only_lands_and_lists(memory_db) -> None:
    """raw_clip 一条提示词都不改、只配出片参数，也是合法模板（合并的红利）。"""
    harness = Harness(memory_db)
    mode = _create_params_template(harness)
    assert mode.startswith("t_")
    (view,) = harness.rpc("modes.meta.list")["templates"]
    assert view["params"] == _PARAMS and view["briefs"] == {}
    assert harness.card(mode)["template_of"] == "raw_clip"
    # 引擎身份仍是基础模式：params 对出片链路隐形
    assert mode_templates.base_of(mode, harness.context.settings) == "raw_clip"


def test_apply_writes_global_and_reset_restores_baseline(memory_db) -> None:
    """Path①：套用写全局、reset_global 按工厂基线回出厂（原本没有的键删除）。"""
    harness = Harness(memory_db)
    settings_repo.set_value(memory_db, "export.bgm", "1")
    harness.context.settings["export.bgm"] = "1"  # 出厂值=开，模板要关
    mode = _create_params_template(harness)

    applied = harness.rpc("modes.template.apply", {"mode": mode})
    assert sorted(applied["applied"]) == sorted(_PARAMS)
    assert harness.context.settings["export.bgm"] == "0"
    assert harness.context.settings["narration.variants_per_mode"] == "3"  # 原本没有
    assert modes_api.GLOBAL_BASELINE_KEY in harness.context.settings

    reset = harness.rpc("modes.template.reset_global", {})
    assert reset["restored"] == sorted(_PARAMS)
    assert harness.context.settings["export.bgm"] == "1", "回出厂值"
    assert "narration.variants_per_mode" not in harness.context.settings, "原本没有 → 删回"
    assert modes_api.GLOBAL_BASELINE_KEY not in harness.context.settings, "基线用完即清"
    assert settings_repo.get_all(memory_db).get("narration.variants_per_mode") is None


def test_apply_baseline_keeps_the_original_not_the_previous_template(memory_db) -> None:
    """连套两张模板后 reset 仍回真正的出厂值：已有基线的键不被第二张模板覆盖。"""
    harness = Harness(memory_db)
    settings_repo.set_value(memory_db, "export.bgm", "1")
    harness.context.settings["export.bgm"] = "1"
    first = _create_params_template(harness, label="甲", params={"export.bgm": "0"})
    harness.rpc("modes.template.apply", {"mode": first})
    second = _create_params_template(harness, label="乙", params={"export.bgm": "off2"})
    harness.rpc("modes.template.apply", {"mode": second})
    harness.rpc("modes.template.reset_global", {})
    assert harness.context.settings["export.bgm"] == "1", "回的是出厂值，不是甲的 0"


def test_apply_rejects_template_without_params(memory_db) -> None:
    harness = Harness(memory_db)
    mode = str(
        harness.rpc(
            "modes.template.create",
            {"base": "intro_narration", "label": "只改文案", "briefs": {_INTRO_HOOK: "x"}},
        )["mode"]
    )
    response = harness.router.dispatch(
        RpcRequest(id=1, method="modes.template.apply", params={"mode": mode})
    )
    assert response.error is not None and response.error.code == -33002


def test_apply_unknown_template_rejected(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(id=1, method="modes.template.apply", params={"mode": "t_ffffffff"})
    )
    assert response.error is not None and response.error.code == -33001


def test_template_rejects_non_whitelisted_param(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.template.create",
            params={"base": "raw_clip", "label": "x", "params": {"asr.api_key": "sk-secret"}},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert mode_templates.SETTINGS_KEY not in harness.context.settings


def test_dangling_subtitle_preset_rejected(memory_db) -> None:
    """引用值存在性校验：字幕预设 id 不存在直接拒，不静默存个悬空引用。"""
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.template.create",
            params={
                "base": "raw_clip",
                "label": "x",
                "params": {"subtitle.default_preset": "no-such-preset"},
            },
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert mode_templates.SETTINGS_KEY not in harness.context.settings


def test_dangling_style_rejected(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.template.create",
            params={
                "base": "raw_clip",
                "label": "x",
                "params": {"narration.style_id": "no-such-style"},
            },
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert mode_templates.SETTINGS_KEY not in harness.context.settings


# ---- 行为对称：内置卡也挂可编辑、可重置、可套用的出片参数 ----


def test_builtin_card_holds_resettable_params_and_applies(memory_db) -> None:
    harness = Harness(memory_db)
    harness.rpc(
        "modes.meta.update",
        {"mode": "raw_clip", "params": {"narration.variants_per_mode": "5", "export.bgm": "false"}},
    )
    card = harness.card("raw_clip")
    assert card["params"] == {"narration.variants_per_mode": "5", "export.bgm": "false"}
    assert card["overridden"] is True
    # 套用内置预设：和自定义一样写全局、取工厂基线
    applied = harness.rpc("modes.template.apply", {"mode": "raw_clip"})
    assert sorted(applied["applied"]) == ["export.bgm", "narration.variants_per_mode"]
    assert harness.context.settings["narration.variants_per_mode"] == "5"
    # 恢复出厂：整卡覆盖清空，参数包随之归零
    harness.rpc("modes.meta.reset", {"mode": "raw_clip"})
    assert harness.card("raw_clip")["params"] == {}


def test_builtin_params_reject_dangling_ref(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.meta.update",
            params={"mode": "raw_clip", "params": {"subtitle.default_preset": "no-such-preset"}},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert "raw_clip" not in mode_meta.parse_overrides(harness.context.settings)


# ---- 交付形态默认（非 settings 键，落预设记录） ----


def test_template_promo_tasks_lands_in_view(memory_db) -> None:
    harness = Harness(memory_db)
    harness.rpc(
        "modes.template.create",
        {"base": "intro_narration", "label": "形态预设", "promo_tasks": ["pull_new", "retain"]},
    )
    (view,) = harness.rpc("modes.meta.list")["templates"]
    assert view["promo_tasks"] == ["pull_new", "retain"]


def test_template_rejects_bad_promo_task(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.template.create",
            params={"base": "intro_narration", "label": "x", "promo_tasks": ["bogus"]},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert mode_templates.SETTINGS_KEY not in harness.context.settings


def test_template_promo_only_is_valid_card(memory_db) -> None:
    """只设交付形态、提示词与参数都不改，raw_clip 也是合法预设。"""
    harness = Harness(memory_db)
    mode = str(
        harness.rpc(
            "modes.template.create",
            {
                "base": "raw_clip",
                "label": "三形态",
                "promo_tasks": ["pull_new", "follow_next", "retain"],
            },
        )["mode"]
    )
    assert mode.startswith("t_")


def test_builtin_card_holds_resettable_promo_tasks(memory_db) -> None:
    """对称：内置预设也能挂交付形态默认，且随恢复默认清空。"""
    harness = Harness(memory_db)
    harness.rpc("modes.meta.update", {"mode": "raw_clip", "promo_tasks": ["pull_new", "retain"]})
    assert harness.card("raw_clip")["promo_tasks"] == ["pull_new", "retain"]
    harness.rpc("modes.meta.reset", {"mode": "raw_clip"})
    assert harness.card("raw_clip")["promo_tasks"] == []


def test_builtin_bad_promo_task_rejected(memory_db) -> None:
    harness = Harness(memory_db)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="modes.meta.update",
            params={"mode": "raw_clip", "promo_tasks": ["bogus"]},
        )
    )
    assert response.error is not None and response.error.code == -33002
    assert "raw_clip" not in mode_meta.parse_overrides(harness.context.settings)


def test_template_duplicate_export_import_and_from_plan(memory_db, tmp_path) -> None:
    harness = Harness(memory_db)
    # 复制内置模板卡 → 新用户模板
    copied = harness.rpc(
        "modes.template.duplicate",
        {"mode": "t_a0000001", "label": "单冲突高密·副本"},
    )["mode"]
    view = next(v for v in harness.rpc("modes.meta.list")["templates"] if v["mode"] == copied)
    assert view["source"] == "user" and view["version"] == 1
    assert view["briefs"]["brief.dialogue_focus"]

    # 导出 → 导入（保留 id 与内容往返）
    exported = harness.rpc("modes.template.export", {"mode": copied})
    assert exported["schema_version"] == mode_templates.EXPORT_SCHEMA_VERSION
    payload = dict(exported["template"])
    payload["id"] = "t_abcdef01"
    payload["label"] = "导入回来的高密版"
    imported = harness.rpc("modes.template.import", {"template": payload})["mode"]
    assert imported == "t_abcdef01"
    view2 = next(v for v in harness.rpc("modes.meta.list")["templates"] if v["mode"] == imported)
    assert view2["briefs"] == view["briefs"] and view2["label"] == "导入回来的高密版"
    # 内置模板 id 不可被导入覆盖
    bad = {**payload, "id": "t_a0000001", "label": "覆盖内置"}
    response = harness.router.dispatch(
        RpcRequest(id=1, method="modes.template.import", params={"template": bad})
    )
    assert response.error is not None and response.error.code == -33002

    # 从方案快照另存为模板
    project_id = str(projects_repo.create(memory_db, "模板剧", str(tmp_path))["id"])
    resolved = mode_templates.resolve("t_a0000001", {})
    plan = PlanData(
        mode="dialogue_narration",
        template_id="t_a0000001",
        template_version=resolved.version,
        template_policy=resolved.snapshot(),
    )
    plans_repo.create(memory_db, project_id, "t_a0000001", ["ep1"], plan.model_dump())
    plan_id = str(plans_repo.list_by_project(memory_db, project_id)[0]["id"])
    from_plan = harness.rpc(
        "modes.template.from_plan",
        {"plan_id": plan_id, "label": "从方案另存"},
    )["mode"]
    saved = next(v for v in harness.rpc("modes.meta.list")["templates"] if v["mode"] == from_plan)
    assert saved["base"] == "dialogue_narration"
    assert saved["briefs"] == resolved.briefs


def test_template_policy_quality_validate_and_lossless_roundtrip(memory_db) -> None:
    harness = Harness(memory_db)
    created = harness.rpc(
        "modes.template.create",
        {
            "base": "long_story",
            "label": "长剧情·四集",
            "policy": {"narration.cost.long_max_episodes": "4"},
            "quality": {"hook_min_power": 7.5},
        },
    )["mode"]
    view = next(v for v in harness.rpc("modes.meta.list")["templates"] if v["mode"] == created)
    assert view["policy"] == {"narration.cost.long_max_episodes": "4"}
    assert view["quality"] == {"hook_min_power": 7.5}
    harness.rpc("modes.template.update", {"mode": created, "desc": "二版"})
    exported = harness.rpc("modes.template.export", {"mode": created})
    assert exported["template"]["version"] == 2
    assert exported["template"]["policy"] == {"narration.cost.long_max_episodes": "4"}
    # 导出 → 导入无损（id 可改，version/source/policy/quality/content 保留）
    payload = dict(exported["template"])
    payload["id"] = "t_12345678"
    payload["label"] = "导入的长剧情"
    imported = harness.rpc("modes.template.import", {"template": payload})["mode"]
    got = next(v for v in harness.rpc("modes.meta.list")["templates"] if v["mode"] == imported)
    fields = (
        "base", "desc", "briefs", "params", "promo_tasks",
        "policy", "quality", "version", "source",
    )
    for field in fields:
        assert got[field] == exported["template"][field], field

    # 干跑：坏策略报问题但不落库；好模板返回清洗结果
    bad = harness.rpc(
        "modes.template.validate",
        {"template": {"base": "long_story", "label": "干跑坏",
                      "policy": {"narration.cost.long_max_episodes": "9"}}},
    )
    assert bad["ok"] is False and bad["problems"]
    good = harness.rpc(
        "modes.template.validate",
        {"template": {"base": "long_story", "label": "干跑好",
                      "quality": {"hook_min_power": 8}}},
    )
    assert good["ok"] is True and good["template"]["quality"] == {"hook_min_power": 8.0}
    assert "干跑好" not in {v["label"] for v in harness.rpc("modes.meta.list")["templates"]}
