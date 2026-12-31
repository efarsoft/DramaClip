"""扫集后的自动链登记（导入即走的入口开关）。

无人值守总开关 ``autopilot.enabled_global`` 默认开启，导入扫描完成后即建链；显式
关闭后保持「扫集 → 按阈值自动分析」行为。同项目已有未终结链时静默复用，
重复扫集 / 多段扫描不会撞唯一索引报错，也不会建第二条链。

建链只代表编排意图落库；真正的分析/规划/导出推进由后台对账器依据链状态与既有作业
完成，因此本函数不直接起分析或规划任务。

全局默认规划规模（``autopilot.default_plan_*``）默认启用剧情解说与每模式一条候选，
在该开关打开且模式非空时快照进链 ``settings.plan``，使无历史批次的全新剧也能越过
规划默认值缺失；显式关闭或模式留空时不臆造模式，链会在规划前转人工，由首次授权或
规划页补齐。
"""

from __future__ import annotations

from typing import Any

from dramaclip.flows.autopilot import load_policy
from dramaclip.infra import config
from dramaclip.infra.storage.repos import production_chains as chains

#: 与 narration.plan_variants 的方案数上限对齐；越界默认值在建链时收敛而非等到规划被拒。
_PLAN_K_HARD_MAX = 8


def _default_plan_snapshot(settings: dict[str, str]) -> dict[str, Any] | None:
    """从全局设置解析默认规划快照；未启用或无可用模式时返回 None。"""
    if not config.get_bool(settings, "autopilot.default_plan_enabled"):
        return None

    raw_modes = settings.get(
        "autopilot.default_plan_modes",
        config.DEFAULTS.get("autopilot.default_plan_modes", ""),
    )
    modes: list[str] = []
    for item in str(raw_modes).replace("，", ",").split(","):
        mode = item.strip()
        if mode and mode not in modes:
            modes.append(mode)
    if not modes:
        return None

    k = config.get_int(settings, "autopilot.default_plan_k")
    k = max(1, min(_PLAN_K_HARD_MAX, k))
    return {"plan": {"modes": modes, "k": k}}


def _merge_chain_settings(
    explicit: dict[str, Any] | None,
    settings: dict[str, str],
) -> dict[str, Any] | None:
    """显式链设置优先；其未自带 plan 时用全局默认规划快照补齐。"""
    if isinstance(explicit, dict) and isinstance(explicit.get("plan"), dict):
        return explicit

    snapshot = _default_plan_snapshot(settings)
    if snapshot is None:
        return explicit

    merged: dict[str, Any] = dict(explicit) if isinstance(explicit, dict) else {}
    merged["plan"] = snapshot["plan"]
    return merged


def enroll_for_import(
    conn: Any,
    project_id: str,
    settings: Any,
    *,
    scope: dict[str, Any] | None = None,
    chain_settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """开关开启且无活跃链时登记一条 import 触发的链；其余情况返回 None。"""
    normalized = settings if isinstance(settings, dict) else {}
    policy = load_policy(normalized)
    if not policy.enabled:
        return None

    effective_settings = _merge_chain_settings(chain_settings, normalized)

    try:
        return chains.create(
            conn,
            project_id,
            trigger_source=chains.TRIGGER_IMPORT,
            settings=effective_settings,
            scope=scope,
        )
    except chains.ActiveChainExists:
        # 重复导入 / 扫描期间已有链（含暂停、待人工）：不抢占、不重建。
        return None
