"""Agent 网关：本机 127.0.0.1 HTTP 工具面，供外部 agent 调用审查与出稿。

由 agent_gateway.* 设置键驱动（偏好设置页「Agent 网关」分区），随服务进程常驻：
sync() 按设置启停/重启监听，settings.update 后热生效。零转发——audit/draft 的
库函数就在本进程。外部调用契约见 skills/dramaclip-agent/references/api.md；
无桌面/源码直跑的 CLI 形态见 tools/agent_server.py。
"""

from __future__ import annotations

import contextlib
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from dramaclip.engines import llm_trace
from dramaclip.engines.narration import audit as A
from dramaclip.engines.narration import titles as titles_engine
from dramaclip.engines.narration.copy_audit import review_copy
from dramaclip.engines.narration.findings import ReviewReport
from dramaclip.engines.semantic.llm_client import LlmUnavailable
from dramaclip.flows import job_errors
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.dispatcher import RpcDispatchBusy, RpcDispatcher, RpcDispatchTimeout
from dramaclip.transport.result_models import ExportSubmitResult, NarrationPlanListResult
from dramaclip.transport.rpc import RpcDomainError, RpcRequest

_SETTINGS_PREFIX = "agent_gateway."

# 生产链端点允许透传进统一 dispatcher 的 RPC 方法白名单（分析/规划/出片/任务查询）。
# 不放任意方法：网关只开放自动化生产链需要的读/提交面，不代理 settings.update、
# system.shutdown 这类能改全局状态的方法——生产链自动化不等于把整个服务裸端出去。
_PRODUCTION_CHAIN_METHODS = frozenset(
    {
        "project.list",
        "project.get",
        "modes.meta.list",
        "analysis.start",
        "analysis.status",
        "analysis.results",
        "analysis.episodes",
        "analysis.episode_detail",
        "analysis.story_understanding",
        "narration.plan_variants",
        "narration.list_plans",
        "narration.get_plan",
        "narration.publish_pack",
        "export.submit",
        "export.get",
        "export.list",
        "jobs.get",
        "jobs.list",
        "system.ping",
    }
)


_CHAIN_POLL_S = 2.0  # 链等待轮询间隔（测试可调小）
_CHAIN_TERMINAL = frozenset({"completed", "failed", "cancelled"})

#: 网关无人值守自动导出的保守硬顶：外部 agent 一次 produce_chain 最多新提交条数。
#: 桌面端批量上限走自己的设置，不经此 HTTP 工具面；完整预算 / 速率熔断在后续版本。
_AUTO_EXPORT_MAX_CAP = 3

#: 自动导出执行器：按关键字传入 (project_id, batch_id, max_exports) → run_auto_export 汇总。
#: 由服务装配层注入（绑定 AppContext）；独立 CLI 不注入，开启自动导出时如实 501。
class AutoExporter(Protocol):
    def __call__(
        self, *, project_id: str, batch_id: str, max_exports: int
    ) -> dict[str, Any]: ...


class _ChainStageFailed(ValueError):
    """分析 / 规划作业走到失败或取消终态；携带终态名供部分成功裁决。"""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class _ListPlansBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    project_id: str
    batch_id: str | None = None


class _ExportSubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    plan_ids: list[str] = Field(min_length=1)


class _JobListBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int | None = Field(default=None, ge=1, le=200)
    active_only: bool = False


def _wait_job_terminal(
    dispatcher: RpcDispatcher,
    job_id: str,
    label: str,
    timeout_s: int,
) -> dict[str, Any]:
    """轮询 jobs.get 到终态（P1-4）：失败/取消/超时如实上抛，链不装作成功。

    只认 jobs.get 的账（与桌面端同一份状态机），不猜「大概跑完了」。
    """
    deadline = time.monotonic() + timeout_s
    while True:
        result = _dispatch(dispatcher, "jobs.get", {"job_id": job_id})
        job = result.get("job") or {}
        status = str(job.get("status") or "")
        if status in _CHAIN_TERMINAL:
            if status != "completed":
                detail = str(job.get("error") or "")[:200]
                raise _ChainStageFailed(
                    status,
                    f"{label}未完成（{status}）"
                    + (f"：{detail}" if detail else "")
                    + f"（job {job_id}）——请排查后重试 produce_chain",
                )
            return dict(job)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(
                f"{label}等待超时（{timeout_s}s，job {job_id} 仍在 {status or '未知'}）"
                "——可带更大的 timeout 参数重试或单独轮询 jobs.get"
            )
        time.sleep(min(_CHAIN_POLL_S, remaining))


def handle_produce_chain(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
    auto_exporter: AutoExporter | None = None,
) -> dict[str, Any]:
    """生产链一条龙：等待分析终态 → 等待规划终态 → 可选自动批量导出。

    复用统一 dispatcher 走与桌面端同一份库函数/执行池（契约零漂移），不重造业务逻辑。
    ``auto_export`` 默认 false，此时只到规划终态（旧行为）；显式开启时必须带较小的
    ``max_exports``，并由服务装配层注入批次导出器（在途去重、成本软闸与提交都在
    ``flows.auto_export``）。规划 job 失败但已有方案落库时按部分成功导出；只有零方案
    且错误属不可恢复类型时才整体抛错（HTTP 非 2xx）。
    缺 dispatcher / 导出器（独立 CLI）时如实回 501，不静默假绿。
    """
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError(
            "生产链端点需要服务内网关（带统一 dispatcher）；独立 CLI 不承载生产运行时"
        )
    auto_export = body.get("auto_export") is True
    cap = _auto_export_cap(body) if auto_export else None
    if auto_export and auto_exporter is None:
        raise NotImplementedError(
            "当前网关运行时未装配自动导出执行器；独立 CLI 不承载导出提交"
        )
    project_id = str(body.get("project_id") or "")
    if not project_id:
        raise ValueError("body.project_id 必须非空")
    modes = [str(m) for m in (body.get("modes") or [])]
    if not modes:
        raise ValueError("body.modes 必须非空数组")
    k = int(body.get("k") or 1)
    analysis_timeout_s = max(5, int(body.get("analysis_timeout_s") or 3600))
    plan_timeout_s = max(5, int(body.get("plan_timeout_s") or 3600))
    # 循环依赖（context→gateway→analysis→context）：码值函数内取
    from dramaclip.api.analysis import _ERR_NO_EPISODES  # noqa: PLC0415

    # 阶段① 分析。P1-4：无人值守链必须真等终态再规划——此前分析刚起跑就规划，
    # 新项目规划踩着半成品分析、旧项目静默用旧分析。三类项目语义：
    # - 新/半完成项目：analysis.start 受理 → 等待完成
    # - 已完成项目：analysis.start 抛 NO_EPISODES（没有待分析的集）→ 视为已就绪直接规划
    analysis_job = ""
    analysis_stage = "already_analyzed"
    try:
        analysis_result = _dispatch(dispatcher, "analysis.start", {"project_id": project_id})
    except RpcDomainError as exc:
        if exc.code != _ERR_NO_EPISODES:
            raise
    else:
        analysis_job = str(analysis_result.get("job_id") or "")
        analysis_stage = "started"
    if analysis_job:
        _wait_job_terminal(dispatcher, analysis_job, "分析阶段", analysis_timeout_s)

    # 阶段② 规划——同样等到终态：调用方拿到响应时方案已可 export.submit
    # （此前只回 job_id 让调用方自己碰运气）
    plan_result = _dispatch(
        dispatcher,
        "narration.plan_variants",
        {"project_id": project_id, "modes": modes, "k": k},
    )
    plan_job = str(plan_result.get("job_id") or "")
    plan_status, plan_error = _wait_plan_terminal(
        dispatcher,
        plan_job,
        plan_timeout_s,
        tolerate_failure=auto_export,
    )
    batch_id = str(plan_result.get("batch_id") or plan_job)

    base = {
        "project_id": project_id,
        "analysis_job_id": analysis_job,
        "analysis_stage": analysis_stage,
        "plan_job_id": plan_job,
        "batch_id": batch_id,
        "plan_status": plan_status,
        "modes": modes,
        "k": k,
    }
    if not auto_export:
        return {
            **base,
            "ok": True,
            "export_submitted": False,
            "hint": "分析与规划均已到终态；本端点未执行 export.submit。"
            "需要成片时，先用 narration.list_plans 取 plan_id，再单独调用 export.submit。",
        }

    assert auto_exporter is not None and cap is not None
    return _auto_export_tail(
        auto_exporter,
        project_id,
        batch_id,
        cap,
        base,
        plan_status=plan_status,
        plan_error=plan_error,
    )


def _auto_export_cap(body: dict[str, Any]) -> int:
    """网关自动导出必须显式带较小整数上限；缺省 / 越界 / 布尔都按参数错误拒绝。"""
    raw = body.get("max_exports")
    if raw is None or isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            f"auto_export=true 时必须显式提供 1..{_AUTO_EXPORT_MAX_CAP} 的整数 max_exports"
        )
    if not 1 <= raw <= _AUTO_EXPORT_MAX_CAP:
        raise ValueError(
            f"max_exports 必须在 1..{_AUTO_EXPORT_MAX_CAP} 之间（网关当前保守上限）"
        )
    return raw


def _wait_plan_terminal(
    dispatcher: RpcDispatcher,
    plan_job: str,
    timeout_s: int,
    *,
    tolerate_failure: bool,
) -> tuple[str, str]:
    """等规划终态；自动链容忍 failed/cancelled（可能已有部分落库方案），其余上抛。

    等待超时不是终态失败（作业可能仍在写库），任何模式下都不把它误判成可导出的
    部分成功，因此超时异常照常传播。
    """
    if not plan_job:
        return "completed", ""
    try:
        _wait_job_terminal(dispatcher, plan_job, "规划阶段", timeout_s)
    except _ChainStageFailed as exc:
        if not tolerate_failure:
            raise
        return exc.status, str(exc)
    return "completed", ""


def _auto_export_tail(
    exporter: AutoExporter,
    project_id: str,
    batch_id: str,
    cap: int,
    base: dict[str, Any],
    *,
    plan_status: str,
    plan_error: str,
) -> dict[str, Any]:
    """规划后调用批次导出器，并按「有无方案 + 是否致命」决定整体成败与汇总形状。"""
    result = exporter(project_id=project_id, batch_id=batch_id, max_exports=cap)
    if not isinstance(result, dict):
        result = {}
    summary = result.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    candidates = int(summary.get("candidates") or 0)

    if (
        plan_status != "completed"
        and candidates == 0
        and job_errors.is_fatal_message(plan_error)
    ):
        raise ValueError(
            f"规划{plan_status}且未产出任何方案，错误属不可恢复类型："
            f"{plan_error[:200]}"
        )

    submitted = int(summary.get("submitted") or 0)
    deduped = int(summary.get("deduped") or 0)
    failed_fatal = int(summary.get("failed_fatal") or 0)
    response: dict[str, Any] = {
        **base,
        "ok": (
            plan_status == "completed"
            and failed_fatal == 0
            and result.get("stop_reason") is None
        ),
        "export_submitted": submitted + deduped > 0,
        "summary": {
            "accepted": submitted + deduped,
            "submitted": submitted,
            "deduped": deduped,
            "skipped": int(summary.get("skipped") or 0),
            "rejected": int(summary.get("rejected") or 0),
            "failed_transient": int(summary.get("failed_transient") or 0),
            "failed_fatal": failed_fatal,
        },
        "exports": result.get("exports") or [],
        "skipped": result.get("skipped") or [],
        "rejected": result.get("rejected") or [],
        "failures": result.get("failures") or [],
        "stop_reason": result.get("stop_reason"),
    }
    if plan_status != "completed":
        response["plan_warning"] = (
            f"规划作业{plan_status}，以下为已落库方案的部分自动导出结果；"
            f"规划错误：{plan_error[:200]}"
        )
    return response


def handle_list_plans(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> list[dict[str, Any]]:
    """无人值守取方案列表；原样保留 narration.list_plans 的 RPC 数组形状。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    request = _ListPlansBody.model_validate(body)
    params: dict[str, Any] = {"project_id": request.project_id}
    if request.batch_id is not None:
        params["batch_id"] = request.batch_id
    result = _dispatch_any(dispatcher, "narration.list_plans", params)
    plans = NarrationPlanListResult.model_validate(result)
    return [item.model_dump(mode="json", exclude_unset=True) for item in plans.root]


def handle_list_projects(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> list[dict[str, Any]]:
    """列出本机项目，供外部 Agent 在不知道 project_id 时发现目标剧。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    if body:
        raise ValueError("list_projects 不接受参数")
    result = _dispatch_any(dispatcher, "project.list", {})
    if not isinstance(result, list):
        raise ValueError("RPC 方法 project.list 返回形状异常")
    return result


def handle_get_project(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取项目设置与剧集清单；不触发重新扫描或分析。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("body.project_id 必须非空")
    return _dispatch(dispatcher, "project.get", {"project_id": project_id})


def handle_list_modes(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取内置模式、模板卡与当前设置覆盖；只读，不暴露模式写接口。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    if body:
        raise ValueError("list_modes 不接受参数")
    return _dispatch(dispatcher, "modes.meta.list", {})


def handle_list_analysis_episodes(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取项目各集的分析状态与计数摘要，不拖回完整转写/画面轨。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("body.project_id 必须非空")
    return _dispatch(dispatcher, "analysis.episodes", {"project_id": project_id})


def handle_get_analysis_episode(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取单集分析详情（ASR、高光、冲突分、画面轨与人物表）。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    episode_id = str(body.get("episode_id") or "").strip()
    if not episode_id:
        raise ValueError("body.episode_id 必须非空")
    return _dispatch(dispatcher, "analysis.episode_detail", {"episode_id": episode_id})


def handle_get_story_understanding(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取已生成的故事理解证据层；未生成时返回 present=false。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("body.project_id 必须非空")
    return _dispatch(
        dispatcher, "analysis.story_understanding", {"project_id": project_id}
    )


def handle_list_jobs(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取最近任务列表；只开放查询，不开放取消/清理等任务写操作。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    request = _JobListBody.model_validate(body)
    params: dict[str, Any] = {"active_only": request.active_only}
    if request.limit is not None:
        params["limit"] = request.limit
    return _dispatch(dispatcher, "jobs.list", params)


def handle_get_plan(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取单条方案详情、文案槽位与成本账。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    plan_id = str(body.get("plan_id") or "").strip()
    if not plan_id:
        raise ValueError("body.plan_id 必须非空")
    return _dispatch(dispatcher, "narration.get_plan", {"plan_id": plan_id})


def handle_publish_pack(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """读取方案对应的标题、简介、标签、CTA 与发布自查清单。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    plan_id = str(body.get("plan_id") or "").strip()
    if not plan_id:
        raise ValueError("body.plan_id 必须非空")
    return _dispatch(dispatcher, "narration.publish_pack", {"plan_id": plan_id})


def handle_list_exports(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> list[dict[str, Any]]:
    """列出项目的导出记录与自检结果。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("body.project_id 必须非空")
    result = _dispatch_any(dispatcher, "export.list", {"project_id": project_id})
    if not isinstance(result, list):
        raise ValueError("RPC 方法 export.list 返回形状异常")
    return result


def handle_export_submit(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """无人值守提交出片；业务校验、去重与拒绝原因全部复用 export.submit。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    request = _ExportSubmitBody.model_validate(body)
    result = _dispatch(dispatcher, "export.submit", {"plan_ids": request.plan_ids})
    return ExportSubmitResult.model_validate(result).model_dump(mode="json", exclude_unset=True)


def handle_export_status(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """查某条出片 job 的状态（B3-14 轮询面）：终态返回结果与自检。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    export_id = str(body.get("export_id") or "")
    if not export_id:
        raise ValueError("body.export_id 必须非空")
    return _dispatch(dispatcher, "export.get", {"export_id": export_id})


def handle_job_status(
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """查某条 job（分析/规划/出片）的状态与进度（B3-14 轮询面）。"""
    dispatcher = dispatcher_provider() if dispatcher_provider is not None else None
    if dispatcher is None:
        raise NotImplementedError("独立 CLI 不承载生产运行时")
    job_id = str(body.get("job_id") or "")
    if not job_id:
        raise ValueError("body.job_id 必须非空")
    return _dispatch(dispatcher, "jobs.get", {"job_id": job_id})


def _dispatch_any(
    dispatcher: RpcDispatcher, method: str, params: dict[str, Any]
) -> Any:
    """白名单内方法经统一 dispatcher；保留 RPC 原始对象/数组结果形状。"""
    if method not in _PRODUCTION_CHAIN_METHODS:
        raise ValueError(f"方法 {method} 不在生产链白名单内")
    response = dispatcher.call(
        RpcRequest(id="agent", method=method, params=params),
        timeout_s=_AGENT_RPC_TIMEOUT_S,
    )
    if response.error is not None:
        raise RpcDomainError(response.error.code, response.error.message)
    return response.result


def _dispatch(dispatcher: RpcDispatcher, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """对象结果的便捷包装；数组结果走 _dispatch_any。"""
    result = _dispatch_any(dispatcher, method, params)
    if not isinstance(result, dict):
        raise ValueError(f"RPC 方法 {method} 返回形状异常")
    return result


def _report_json(report: ReviewReport) -> dict[str, Any]:
    return {
        "target": report.target,
        "passed": report.passed,
        "findings": [asdict(f) for f in report.findings],
        "meta": report.meta,
    }


def handle_audit_script(body: dict[str, Any]) -> dict[str, Any]:
    script = body.get("script")
    if not isinstance(script, dict):
        raise ValueError("body.script 必须是剧本 JSON 对象")
    transcript = body.get("transcript")
    if transcript is not None and not isinstance(transcript, list):
        raise ValueError("body.transcript 必须是台词数组或 null")
    return _report_json(A.review_script(script, transcript))


def handle_audit_copy(body: dict[str, Any]) -> dict[str, Any]:
    lines = body.get("lines")
    slots = body.get("slots")
    if not isinstance(lines, list) or not isinstance(slots, list):
        raise ValueError("body.lines 与 body.slots 必须是数组")
    return _report_json(review_copy(lines, slots, mode=str(body.get("mode", ""))))


def handle_retell_check(
    body: dict[str, Any], settings: dict[str, str]
) -> dict[str, Any]:
    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("body.text 必须是非空解说稿纯文本")
    from dramaclip.engines.narration.retell import retell_check
    from dramaclip.engines.semantic.llm_client import client_for

    report = retell_check(text, client_for(settings))
    return report.to_json()


def handle_draft_titles(
    body: dict[str, Any], settings: dict[str, str], trace_dir: Path | None = None
) -> dict[str, Any]:
    texts = body.get("narration_texts")
    if not isinstance(texts, list) or not any(isinstance(t, str) and t.strip() for t in texts):
        raise ValueError("body.narration_texts 必须是非空文案字符串数组")
    plan_data = {
        "narration_texts": [
            {"id": f"n{i}", "text": str(t)} for i, t in enumerate(texts) if str(t).strip()
        ]
    }
    stamp = time.strftime("%m%d_%H%M%S")
    return titles_engine.generate(
        plan_data,
        settings,
        # body.timeout_s 是协议字段名，进来后当下限用（工厂取 max），不改协议
        min_timeout_s=float(body.get("timeout_s") or titles_engine.TITLES_LLM_TIMEOUT_S),
        trace_path=llm_trace.trace_path(trace_dir, f"llm_titles_agent_{stamp}.json"),
    )


# P2-2：网关面向本机 127.0.0.1，但仍要有边界——失控客户端/脚本循环不该把
# 线程数与内存拖爆。并发闸在读 body 前取得，慢 body 同样占配额；请求体上限挡超大 JSON。
_GATEWAY_MAX_CONCURRENCY = 8
_MAX_BODY_BYTES = 2 * 1024 * 1024  # 审计/改写 body 都是文本量级，2MB 已是百倍冗余
_BODY_READ_TIMEOUT_S = 10.0
_MAX_REJECT_DRAIN_BYTES = _MAX_BODY_BYTES + 64 * 1024
_AGENT_RPC_TIMEOUT_S = 30.0


def _body_reader(handler: BaseHTTPRequestHandler) -> Callable[[int], bytes]:
    reader: Callable[[int], bytes] = getattr(handler.rfile, "read1", handler.rfile.read)
    return reader


def _read_exact(handler: BaseHTTPRequestHandler, length: int) -> bytes:
    deadline = time.monotonic() + _BODY_READ_TIMEOUT_S
    body = bytearray()
    reader = _body_reader(handler)
    try:
        while len(body) < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("请求体读取超时")
            handler.connection.settimeout(remaining)
            chunk = reader(min(length - len(body), 64 * 1024))
            if not chunk:
                raise ValueError("请求体不完整")
            body.extend(chunk)
        return bytes(body)
    finally:
        with contextlib.suppress(OSError):
            handler.connection.settimeout(_BODY_READ_TIMEOUT_S)


def _drain_limited(handler: BaseHTTPRequestHandler, length: int) -> None:
    """超限拒绝只有限排干，避免按恶意声明长度无限读。"""
    deadline = time.monotonic() + _BODY_READ_TIMEOUT_S
    remaining = min(length, _MAX_REJECT_DRAIN_BYTES)
    reader = _body_reader(handler)
    try:
        while remaining > 0:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            handler.connection.settimeout(left)
            chunk = reader(min(remaining, 64 * 1024))
            if not chunk:
                break
            remaining -= len(chunk)
    except (TimeoutError, OSError):
        pass
    finally:
        with contextlib.suppress(OSError):
            handler.connection.settimeout(_BODY_READ_TIMEOUT_S)


def _routes(
    settings_provider: Callable[[], dict[str, str]],
    trace_dir: Path | None,
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None,
    auto_exporter: AutoExporter | None = None,
) -> dict[str, Callable[[dict[str, Any]], Any]]:
    return {
        "/tools/audit_script": handle_audit_script,
        "/tools/audit_copy": handle_audit_copy,
        "/tools/draft_titles": lambda b: handle_draft_titles(b, settings_provider(), trace_dir),
        "/tools/retell_check": lambda b: handle_retell_check(b, settings_provider()),
        "/tools/list_projects": lambda b: handle_list_projects(dispatcher_provider, b),
        "/tools/get_project": lambda b: handle_get_project(dispatcher_provider, b),
        "/tools/list_modes": lambda b: handle_list_modes(dispatcher_provider, b),
        "/tools/list_analysis_episodes": lambda b: handle_list_analysis_episodes(
            dispatcher_provider, b
        ),
        "/tools/get_analysis_episode": lambda b: handle_get_analysis_episode(
            dispatcher_provider, b
        ),
        "/tools/get_story_understanding": lambda b: handle_get_story_understanding(
            dispatcher_provider, b
        ),
        "/tools/list_jobs": lambda b: handle_list_jobs(dispatcher_provider, b),
        "/tools/produce_chain": lambda b: handle_produce_chain(
            dispatcher_provider, b, auto_exporter
        ),
        "/tools/list_plans": lambda b: handle_list_plans(dispatcher_provider, b),
        "/tools/get_plan": lambda b: handle_get_plan(dispatcher_provider, b),
        "/tools/publish_pack": lambda b: handle_publish_pack(dispatcher_provider, b),
        "/tools/list_exports": lambda b: handle_list_exports(dispatcher_provider, b),
        "/tools/export_submit": lambda b: handle_export_submit(dispatcher_provider, b),
        "/tools/export_status": lambda b: handle_export_status(dispatcher_provider, b),
        "/tools/job_status": lambda b: handle_job_status(dispatcher_provider, b),
    }


def make_handler(
    token: str,
    settings_provider: Callable[[], dict[str, str]],
    trace_dir: Path | None = None,
    dispatcher_provider: Callable[[], RpcDispatcher | None] | None = None,
    auto_exporter: AutoExporter | None = None,
) -> type[BaseHTTPRequestHandler]:
    """构造带鉴权、有界 body 读取与统一 dispatcher 的 handler 类。"""
    concurrency = threading.BoundedSemaphore(_GATEWAY_MAX_CONCURRENCY)
    routes = _routes(settings_provider, trace_dir, dispatcher_provider, auto_exporter)

    class Handler(BaseHTTPRequestHandler):
        timeout = _BODY_READ_TIMEOUT_S

        def log_message(self, fmt: str, *args: Any) -> None:  # 安静：别刷服务日志
            pass

        def _send(self, status: int, payload: Any) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _send_not_implemented(self, detail: str) -> None:
            self._send(501, {"error": detail, "reason": "not_implemented_in_this_gateway"})

        def _dispatch(self, method: str) -> None:
            path = urlsplit(self.path).path
            if path == "/health":
                self._send(200, {"ok": True, "service": "dramaclip-agent"})
                return
            if self.headers.get("Authorization", "") != f"Bearer {token}":
                self._send(401, {"error": "缺少或错误的 Bearer token"})
                return
            handler = routes.get(path)
            if handler is None or method != "POST":
                self._send(404, {"error": f"未知端点: {method} {path}"})
                return
            if not concurrency.acquire(blocking=False):
                self.close_connection = True
                self._send(503, {"error": "网关并发已满，请稍后重试"})
                return
            try:
                if self.headers.get("Transfer-Encoding") is not None:
                    self.close_connection = True
                    self._send(411, {"error": "不支持 Transfer-Encoding，请使用 Content-Length"})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    self.close_connection = True
                    self._send(400, {"error": "Content-Length 非法"})
                    return
                if length < 0:
                    self.close_connection = True
                    self._send(400, {"error": "Content-Length 非法"})
                    return
                if length > _MAX_BODY_BYTES:
                    _drain_limited(self, length)
                    self.close_connection = True
                    self._send(413, {"error": f"请求体超限（>{_MAX_BODY_BYTES} 字节）"})
                    return
                try:
                    body = json.loads(_read_exact(self, length) or b"{}")
                except TimeoutError:
                    self.close_connection = True
                    self._send(408, {"error": "请求体读取超时"})
                    return
                except (json.JSONDecodeError, ValueError) as exc:
                    self.close_connection = True
                    self._send(400, {"error": f"请求体非法: {exc}"})
                    return
                if not isinstance(body, dict):
                    self.close_connection = True
                    self._send(400, {"error": "body 必须是 JSON 对象"})
                    return
                self._send(200, handler(body))
            except LlmUnavailable as exc:
                self._send(503, {"error": str(exc)})
            except RpcDispatchBusy as exc:
                self._send(503, {"error": str(exc)})
            except RpcDispatchTimeout as exc:
                self._send(504, {"error": str(exc)})
            except RpcDomainError as exc:
                self._send(422, {"error": exc.message, "code": exc.code})
            except NotImplementedError as exc:
                self._send_not_implemented(str(exc))
            except ValueError as exc:
                self._send(422, {"error": str(exc)})
            finally:
                concurrency.release()

        def do_GET(self) -> None:  # noqa: N802 - http.server 命名约定
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

    return Handler


class AgentGateway:
    """设置键驱动的网关生命周期：sync(settings) 热生效，stop() 随服务退出。"""

    def __init__(
        self,
        conn: sqlite3.Connection,
        trace_dir: Path | None = None,
        dispatcher_provider: Callable[[], RpcDispatcher | None] | None = None,
        auto_exporter: AutoExporter | None = None,
    ) -> None:
        self._conn = conn
        self._trace_dir = trace_dir
        self._dispatcher_provider = dispatcher_provider
        self._auto_exporter = auto_exporter
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._signature: tuple[int, str] | None = None

    @property
    def running(self) -> bool:
        return self._server is not None

    def sync(self, settings: dict[str, str]) -> str | None:
        """按设置对齐监听状态；返回人读状态变化（无变化返回 None）。写回自动生成的 token。"""
        with self._lock:
            enabled = settings.get(f"{_SETTINGS_PREFIX}enabled") == "true"
            if not enabled:
                self._stop_locked()
                return None
            port = int(settings.get(f"{_SETTINGS_PREFIX}port") or 8340)
            token = settings.get(f"{_SETTINGS_PREFIX}token") or ""
            if not token:
                token = secrets.token_urlsafe(24)
                settings_repo.set_value(self._conn, f"{_SETTINGS_PREFIX}token", token)
                settings[f"{_SETTINGS_PREFIX}token"] = token
            signature = (port, token)
            if self._server is not None and self._signature == signature:
                return None
            self._stop_locked()
            server = ThreadingHTTPServer(
                (
                    "127.0.0.1",
                    port,
                ),
                make_handler(
                    token,
                    lambda: settings,
                    self._trace_dir,
                    self._dispatcher_provider,
                    self._auto_exporter,
                ),
            )
            thread = threading.Thread(
                target=server.serve_forever, name="agent-gateway", daemon=True
            )
            self._server = server
            self._thread = thread
            self._signature = signature
            thread.start()
            return f"Agent 网关已启动: http://127.0.0.1:{port}"

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        if self._server is None:
            return
        server = self._server
        self._server = None
        self._thread = None
        self._signature = None
        server.shutdown()
        server.server_close()
