"""扫集后的自动链登记（导入即走的入口开关）。

只有无人值守总开关 ``autopilot.enabled_global`` 打开时才在导入扫描完成后建链；默认
关闭，保持既有「扫集 → 按阈值自动分析」行为不变。同项目已有未终结链时静默复用，
重复扫集 / 多段扫描不会撞唯一索引报错，也不会建第二条链。

建链只代表编排意图落库；真正的分析/规划/导出推进由后台对账器依据链状态与既有作业
完成，因此本函数不直接起分析或规划任务。
"""

from __future__ import annotations

from typing import Any

from dramaclip.flows.autopilot import load_policy
from dramaclip.infra.storage.repos import production_chains as chains


def enroll_for_import(
    conn: Any,
    project_id: str,
    settings: Any,
    *,
    scope: dict[str, Any] | None = None,
    chain_settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """开关开启且无活跃链时登记一条 import 触发的链；其余情况返回 None。"""
    policy = load_policy(settings if isinstance(settings, dict) else {})
    if not policy.enabled:
        return None

    try:
        return chains.create(
            conn,
            project_id,
            trigger_source=chains.TRIGGER_IMPORT,
            settings=chain_settings,
            scope=scope,
        )
    except chains.ActiveChainExists:
        # 重复导入 / 扫描期间已有链（含暂停、待人工）：不抢占、不重建。
        return None
