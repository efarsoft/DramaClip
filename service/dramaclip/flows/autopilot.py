"""无人值守自动链的预算换算、用量计数与失败熔断纯策略。

本模块不发起 RPC、不提交导出、不轮询作业：自动编排器在每次对账时把设置、exports
历史行与上一批汇总传入，由这里给出可提交名额、累计用量与熔断结论。计数只认数据库
记录，进程重启后用同一批 exports 行重算，不依赖编排进程内存里的累加值。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from dramaclip.flows import job_errors
from dramaclip.infra import config

#: 单次自动批提交允许的最大名额（RPC 入参硬顶与自动链钳制共用）。
MAX_BATCH_EXPORTS_HARD = 20

#: 单项目累计导出帽允许设置的最大值，防止写入失控数字。
MAX_PROJECT_EXPORTS_HARD = 500

#: 连续失败阈值允许设置的最大值。
MAX_FAILURE_LIMIT_HARD = 20

#: 占用累计产出名额的导出状态。被守卫拒绝的方案不会创建导出行；cancelled 多为用户
#: 在主要渲染成本发生前主动撤回，因此不计入累计帽。failed 仍计入：提交与提交前合成
#: 已经发生，且失败重试不应被当成「没有花过成本」。
COUNTED_EXPORT_STATUSES: tuple[str, ...] = (
    "pending",
    "running",
    "completed",
    "failed",
)


def _clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


@dataclass(frozen=True)
class AutopilotPolicy:
    """一次自动链运行采用的预算快照（由全局设置解析，启动时可被显式入参覆盖）。"""

    enabled: bool
    batch_exports: int
    project_export_cap: int
    failure_limit: int


def load_policy(settings: Mapping[str, str]) -> AutopilotPolicy:
    """从设置快照解析自动档策略；脏值由 config 回退默认，越界值再钳到允许区间。"""
    return AutopilotPolicy(
        enabled=config.get_bool(settings, "autopilot.enabled_global"),
        batch_exports=_clamp_int(
            config.get_int(settings, "autopilot.batch_exports"),
            1,
            MAX_BATCH_EXPORTS_HARD,
        ),
        project_export_cap=_clamp_int(
            config.get_int(settings, "autopilot.max_exports_per_project"),
            1,
            MAX_PROJECT_EXPORTS_HARD,
        ),
        failure_limit=_clamp_int(
            config.get_int(settings, "autopilot.max_consecutive_failures"),
            1,
            MAX_FAILURE_LIMIT_HARD,
        ),
    )


def policy_for_chain(
    base: AutopilotPolicy, chain_settings: Mapping[str, Any] | None
) -> AutopilotPolicy:
    """用链创建时的预算覆盖快照派生本轮策略；非法覆盖一律回退全局基线。

    链 ``settings_json`` 是 RPC 可控的自由对象，不能直接信任：布尔、非数字、越界值
    都经同一硬顶钳制或忽略，避免绕过 ``load_policy`` 的范围约束。当前只开放每批
    提交上限；单剧总帽与连败阈值仍由全局设置决定。
    """
    if not isinstance(chain_settings, Mapping):
        return base
    raw = chain_settings.get("batch_exports")
    if raw is None or isinstance(raw, bool):
        return base
    try:
        requested = int(raw)
    except (TypeError, ValueError):
        return base
    return replace(
        base,
        batch_exports=_clamp_int(requested, 1, MAX_BATCH_EXPORTS_HARD),
    )


def count_export_usage(
    export_rows: Sequence[Mapping[str, Any]] | None,
    *,
    statuses: tuple[str, ...] = COUNTED_EXPORT_STATUSES,
) -> int:
    """按 exports 持久行统计已占用累计名额的条数（重启可重算的唯一口径）。"""
    allowed = set(statuses)
    used = 0
    for row in export_rows or []:
        if isinstance(row, Mapping) and row.get("status") in allowed:
            used += 1
    return used


def batch_limit_for_remaining(
    *, requested_batch: int, used: int, project_cap: int
) -> int:
    """本批名额 = min(每批请求名额, 单剧总帽剩余)；总帽用尽返回 0。"""
    remaining = max(0, int(project_cap) - max(0, int(used)))
    return max(0, min(max(0, int(requested_batch)), remaining))


@dataclass(frozen=True)
class FailureCircuit:
    """连败计数与是否熔断；``reason`` 为 None 表示继续，否则取 job_errors 稳定码。"""

    streak: int
    open: bool
    reason: str | None


def observe_export_batch(
    *,
    previous_streak: int,
    failure_limit: int,
    submitted: int,
    failed_transient: int = 0,
    stop_reason: str | None = None,
) -> FailureCircuit:
    """把一批自动导出结果归约成下一轮连败状态。

    - 致命停批（额度 / 鉴权 / 磁盘）立即熔断，不等连败阈值；
    - 本批有新提交成功即打断连败（在途复用的 deduped 不算新成功，调用方传 submitted）；
    - 只有 skipped / rejected（成本跳过或内容守卫）不推高系统失败计数；
    - 其余瞬时提交失败累加，达到阈值熔断，由编排层暂停并叫人。
    """
    if stop_reason == job_errors.STOP_FATAL:
        return FailureCircuit(
            max(0, int(previous_streak)), True, job_errors.STOP_FATAL
        )

    if int(submitted) > 0:
        streak = 0
    else:
        streak = max(0, int(previous_streak)) + max(0, int(failed_transient))

    if streak >= max(1, int(failure_limit)):
        return FailureCircuit(streak, True, job_errors.STOP_FAILURE_CIRCUIT)
    return FailureCircuit(streak, False, None)
