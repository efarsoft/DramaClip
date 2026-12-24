"""出参形状门禁：schema 声明与服务端 pydantic 模型之间，字段级不许静默漂移。

背景（2026-12-09 审查 §4-P1-1）：既有契约测试只比**方法名集合**——方法有模型、
模型能构造，就算过。`analysis.episode_detail.characters` 因此在三处手写对齐里
漂移过一次：schema 与 TS 都声明了，服务端模型完全不知道这个字段，靠
``extra="allow"`` 静默放行。方法名门禁挡不住这种，字段形状门禁才行。

两条断言：

1. **已登记模型的方法**：schema 里声明的每个 result property 都必须出现在
   pydantic 模型字段里。这是危险方向——服务端回了未校验字段，前端按 TS 类型
   去读，漂移就静默发生。
2. **无模型的对象出参方法**：冻结清单，只许减不许增。新增带对象出参的方法若
   不登记模型，会当场红；清掉一条就把对应键删掉（与行数棘轮同一哲学）。

不反向断言「模型字段 ⊆ schema」：模型多出的字段是「实现比协议更详细」，
不产生静默错误，且会让初级阶段（覆盖不足一半）每天红一次。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dramaclip.transport.result_models import RESULT_MODELS

_SCHEMAS = Path(__file__).resolve().parents[3] / "protocol" / "schemas"

# 冻结清单：有对象出参、但没有出参模型的方法。当前 47 条（2026-12-09 实测）。
# 新增方法必须登记模型；若确属「低风险读」而暂不登记，在此显式加键并写理由。
_UNMODELLED_FROZEN: frozenset[str] = frozenset(
    {
        "analysis.prescreen",
        "analysis.update_asr",
        "bgm.generate",
        "engine_configs.delete",
        "engine_configs.list",
        "engine_configs.test",
        "engines.selftest_results",
        "export.ab_report",
        "export.delete",
        "export.ensure_covers",
        "export.platform_covers",
        "export.publish_report",
        "export.selfcheck",
        "export.set_publish_data",
        "models.audiocpp_status",
        "models.clean_orphan",
        "models.clean_residue",
        "models.delete",
        "models.import_commit",
        "models.import_forget",
        "models.import_records",
        "models.llama_status",
        "narration.draft_audio",
        "project.dashboard_summary",
        "project.ensure_covers",
        "project.reorder_episodes",
        "project.update_settings",
        "prompts.list",
        "prompts.reset",
        "prompts.save",
        "settings.get",
        "subtitle.safe_zone",
        "system.ping",
        "system.recheck",
        "system.shutdown",
        "tools.get_result",
        "tools.rewrite",
        "tools.tts",
        "tts.auto_voice",
        "tts.clean_reference",
        "tts.preview",
    }
)


def _object_results() -> dict[str, dict[str, Any]]:
    """schema 里所有「result 是内联 object」的方法 → 其 result 块。

    ``$ref`` 形式的结果不在此展开：那些走 x-models 单一形状，已有独立测试。
    """
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(_SCHEMAS.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for method in doc.get("x-methods", []) or []:
            name = method.get("name")
            result = method.get("result") or {}
            if not name or result.get("type") != "object":
                continue
            found[str(name)] = result
    return found


def test_schema_result_properties_are_all_modelled() -> None:
    """schema 声明的 result 属性必须全部落在 pydantic 模型字段里（危险方向）。"""
    drift: list[str] = []
    for name, result in _object_results().items():
        model = RESULT_MODELS.get(name)
        if model is None:
            continue
        declared = set(result.get("properties", {}))
        modelled = set(model.model_fields)
        missing = declared - modelled
        if missing:
            drift.append(f"{name}: schema 有而模型缺 {sorted(missing)}")
    assert not drift, "出参字段漂移（服务端会静默返回未校验字段）：\n" + "\n".join(drift)


def test_unmodelled_object_results_are_frozen() -> None:
    """无出参模型的对象出参方法只能是冻结清单本身：新增不带模型会当场红。"""
    actual = {name for name in _object_results() if name not in RESULT_MODELS}
    added = actual - _UNMODELLED_FROZEN
    removed = _UNMODELLED_FROZEN - actual
    assert not added, f"新增对象出参方法没有登记出参模型：{sorted(added)}"
    assert not removed, (
        f"冻结清单里有方法已不再是无模型（补了模型或改成了非 object 结果）："
        f"{sorted(removed)}——从 _UNMODELLED_FROZEN 删掉这些键"
    )


# ── 冻结面第二批：$ref 出参与入参对象（此前只有内联 object 出参有冻结） ─────

#: 有 `$ref` 出参但没有出参模型的方法（只许减不许增）。
_REF_RESULT_FROZEN: frozenset[str] = frozenset({
    "analysis.speaker_alias_table",
    "analysis.speaker_rename_apply",
    "analysis.speaker_rename_preview",
    "bgm.import",
    "bgm.library",
    "bgm.rescan",
    "bgm.runtime_status",
    "engine_configs.create",
    "engine_configs.enable",
    "engine_configs.update",
    "engines.selftest",
    "models.import_inspect",
    "project.create",
    "project.duplicate",
    "project.overview",
    "project.overview_narrative",
    "project.overview_storylines",
    "project.rename",
    "project.set_voice",
    "voice.archive",
    "voice.create",
    "voice.extract_from_project",
    "voice.import",
    "voice.project_state",
    "voice.update",
})

#: 入参带对象结构、但没有请求模型的 RPC 方法（只许减不许增）。
_INPUT_OBJECT_FROZEN: frozenset[str] = frozenset({
    "analysis.cancel",
    # 跨集角色命名五法：入参在 api/analysis_characters.py 手写校验（必填键/枚举/
    # keys 形状），与同域 speaker_rename_* 一致暂不建 pydantic 请求模型。
    "analysis.character_adopt",
    "analysis.character_dismiss",
    "analysis.character_resolve",
    "analysis.character_resolve_ai",
    "analysis.character_suggestions",
    "analysis.episode_detail",
    "analysis.episodes",
    "analysis.export_transcripts",
    "analysis.prescreen",
    "analysis.rebuild_speakers",
    "analysis.rebuild_story_bible",
    "analysis.results",
    "analysis.resync_semantic",
    "analysis.speaker_alias_table",
    "analysis.speaker_mapping",
    "analysis.speaker_rename_apply",
    "analysis.speaker_rename_preview",
    "analysis.start",
    "analysis.status",
    "analysis.story_bible",
    "analysis.update_asr",
    "bgm.library",
    "bgm.rescan",
    "bgm.runtime_status",
    "engine_configs.create",
    "engine_configs.delete",
    "engine_configs.enable",
    "engine_configs.list",
    "engine_configs.test",
    "engine_configs.update",
    "engines.selftest",
    "export.ab_report",
    "export.delete",
    "export.ensure_covers",
    "export.get",
    "export.import_settlement_csv",
    "export.list",
    "export.list_works",
    "export.platform_covers",
    "export.publish_report",
    # 一键选片入参在 api.export_quick_cut 手写校验（必填 project_id/plan_ids）。
    "export.quick_cut",
    # 自动批量入参在 api.export_auto_batch 手写校验（batch_id/plan_ids 二选一、上限范围）。
    "export.auto_batch",
    "export.retry",
    "export.selfcheck",
    "export.set_publish_data",
    "export.submit",
    "models.audiocpp_install",
    "models.audiocpp_status",
    "models.clean_orphan",
    "models.clean_residue",
    "models.delete",
    "models.download",
    "models.import_commit",
    "models.import_forget",
    "models.import_inspect",
    "models.import_records",
    "models.llama_install",
    "models.llama_status",
    "models.orphan_list",
    "models.runtime_import_local",
    "models.verify",
    "narration.draft_audio",
    "narration.generate_titles",
    "narration.get_plan",
    "narration.list_plans",
    "narration.llm_traces",
    "narration.plan_trace",
    "narration.plan_variants",
    "narration.publish_pack",
    "narration.recommend_modes",
    "narration.update_titles",
    # 自动链六法入参在 api/production_chain.py 手写校验（项目归属、trigger 枚举、
    # CAS 版本与 settings/scope 对象形状），与同族 export.auto_batch 一致暂不建请求模型。
    "production_chain.start",
    "production_chain.get",
    "production_chain.list",
    "production_chain.pause",
    "production_chain.resume",
    "production_chain.cancel",
    "project.overview",
    "project.overview_narrative",
    "project.overview_storylines",
    "project.set_voice",
    "prompts.list",
    "prompts.reset",
    "prompts.save",
    "settings.update",
    "system.health",
    "system.recheck",
    "tools.asr_start",
    "tools.extract_start",
    "tools.get_result",
    "tools.rewrite",
    "tools.tts",
    "tts.auto_voice",
    "tts.clean_reference",
    "tts.preview",
    "voice.archive",
    "voice.create",
    "voice.extract_from_project",
    "voice.import",
    "voice.list",
    "voice.project_state",
    "voice.update",
})


def _methods() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for path in sorted(_SCHEMAS.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        found.extend(doc.get("x-methods", []) or [])
    return found


def _has_object(value: Any) -> bool:
    if isinstance(value, dict):
        if value.get("type") == "object" or "properties" in value:
            return True
        combined = (
            "oneOf",
            "anyOf",
            "allOf",
        )
        return (
            any(_has_object(item) for item in (value.get("properties") or {}).values())
            or _has_object(value.get("items"))
            or any(
                _has_object(item)
                for key in combined
                for item in value.get(key) or []
            )
        )
    if isinstance(value, list):
        return any(_has_object(item) for item in value)
    return False


def test_ref_results_without_models_are_frozen() -> None:
    """`$ref` 出参同样要有模型或显式冻结：新增无模型 $ref 出参会当场红。"""
    actual = {
        str(m.get("name"))
        for m in _methods()
        if isinstance(m.get("result"), dict)
        and m["result"].get("$ref")
        and str(m.get("name")) not in RESULT_MODELS
    }
    added = actual - _REF_RESULT_FROZEN
    removed = _REF_RESULT_FROZEN - actual
    assert not added, f"新增 $ref 出参没有登记出参模型：{sorted(added)}"
    assert not removed, f"冻结清单里已补模型或改了形态，请删键：{sorted(removed)}"


def test_unmodelled_input_objects_are_frozen() -> None:
    """入参带对象结构的 RPC 方法同样只许减不许增（此前补了 24 个请求模型，无冻结）。"""
    from dramaclip.transport.request_models import REQUEST_MODELS

    actual = {
        str(m.get("name"))
        for m in _methods()
        if _has_object(m.get("params") or {}) and str(m.get("name")) not in REQUEST_MODELS
    }
    added = actual - _INPUT_OBJECT_FROZEN
    removed = _INPUT_OBJECT_FROZEN - actual
    assert not added, f"新增对象入参方法没有登记请求模型：{sorted(added)}"
    assert not removed, f"冻结清单里已补请求模型或改了形态，请删键：{sorted(removed)}"
