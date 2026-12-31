"""自动链单轮对账执行器：把纯决策意图落到 CAS 状态推进与真实规划入口。

分工：``flows.chain_reconcile`` 只根据快照决定下一步，本模块负责读写库、复用既有
分析资产预检与规划服务，并安排副作用与状态提交的先后。周期调度、作业终态唤醒和
进程内并发锁由装配层（service_app）负责；``advance_chain`` 可被调度器、手动对账或
集成测试直接复用。

规划发起的崩溃窗口与提交顺序：

1. 调用规划服务（会创建计费 LLM 作业）**之前**，先用版本 CAS 把链推进到
   running/planning。CAS 失败说明用户已暂停/取消或被另一轮推进，本轮不发起规划。
2. 规划服务返回批次 id 后再 CAS 回写 ``plan_batch_id``。若回写时版本已被用户操作
   改变，用最新版本仅补写批次游标（不改状态）：作业已经创建且可能正在消耗，游标
   必须留下，用户继续后才能认领，而不是再建一个规划批。
3. 规划服务同步抛错（参数非法、投递失败）与非致命规划批失败在预算内自动重试一次，
   预算耗尽或遇到额度/鉴权/磁盘等致命错误时才转 waiting_human 并写稳定原因码；用户
   已暂停/取消导致不能迁移时尊重人工状态，不强行叫人。

导出提交与渲染守望不在本模块：规划批次产出候选后这里只把阶段推进到 exporting，
由导出执行循环结合预算与熔断消费该阶段。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dramaclip.flows import chain_reconcile as decide_mod
from dramaclip.flows import job_errors
from dramaclip.flows import production_chain as lifecycle
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo

INGEST_JOB_TYPES = ("analysis",)
PLAN_JOB_TYPES = ("narration",)

#: 执行器内部表示「该字段本次不更新」，区别于显式写成 NULL/空列表。
_OMIT: Any = object()

#: CAS 失败（版本被并发写入改变），本轮副作用已主动放弃或需调用方重读。
OUTCOME_CONFLICT = "version_conflict"
#: 规划服务同步失败并已尝试转人工；若用户已介入则停在人工状态。
OUTCOME_PLAN_ERROR = "plan_start_error"


@dataclass(frozen=True)
class AdvanceResult:
    """单链推进结果；``chain`` 为推进后（或冲突后重读的）最新链快照。"""

    action: str
    chain: dict[str, Any]
    batch_id: str | None = None
    detail: str | None = None


def _default_asr_blocker(context: Any) -> str | None:
    # 复用分析侧唯一的资产/运行时预检，避免自动链与手动分析各判一套。
    from dramaclip.api import analysis as analysis_api

    return analysis_api._asr_blocker(context)


def _default_plan_starter(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    # 规划入参校验、last_plan_batch 持久化、作业线程投递全部沿用 RPC 入口，
    # 不在编排层复制一份，避免两条路径的默认值与校验漂移。
    from dramaclip.api import narration as narration_api

    return narration_api.plan_variants(context, params)


def _settle_character_names_before_plan(context: Any, project_id: str) -> None:
    """自动规划前幂等落库 high 人物候选；命名是增强项，失败不阻断规划。"""
    settings = dict(getattr(context, "settings", {}) or {})
    settings.update(projects_repo.get_settings(context.conn, project_id))
    if str(settings.get("analysis.auto_naming", "1")) == "0":
        return
    try:
        from dramaclip.flows.character_resolve_flow import adopt_auto_candidates

        adopt_auto_candidates(context, project_id)
    except Exception:  # noqa: BLE001 - 人物映射失败不应阻止已有分析资产进入规划
        pass


def _scope_episode_ids(
    scope: dict[str, Any] | None, done_ids: list[str]
) -> list[str] | None:
    """解析自动链取材范围。

    显式 ``episode_ids`` 优先（None/缺省=全部已完成集）；否则 ``episode_limit`` 取
    集序最前的 N 个已完成集。不沿用 ``last_plan_batch.episode_ids``：那可能是用户上一
    次的一次性勾选，自动链的「不限集」语义应跟随新完成的集。
    """
    if not isinstance(scope, dict):
        return None

    if "episode_ids" in scope:
        raw = scope.get("episode_ids")
        if raw is None:
            return None
        if not isinstance(raw, list):
            raise ValueError("scope.episode_ids 必须是数组")
        return [str(item) for item in raw if isinstance(item, str) and item.strip()]

    limit = scope.get("episode_limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return None
    return list(done_ids)[:limit]


def resolve_plan_params(
    context: Any, chain: dict[str, Any], done_ids: list[str]
) -> dict[str, Any] | None:
    """组装自动规划入参；缺少可用模式依据时返回 None（不替用户猜模式、不烧 LLM）。

    创作偏好（模式、K、推广任务、纯原片选项）沿用最近一次规划批次或建链时的
    ``settings.plan`` 覆盖；取材范围只由本次链的 scope 决定。
    """
    project_id = str(chain["project_id"])
    settings = projects_repo.get_settings(context.conn, project_id)
    last_batch = settings.get("last_plan_batch")
    if not isinstance(last_batch, dict):
        last_batch = {}

    override = chain.get("settings", {}).get("plan")
    if not isinstance(override, dict):
        override = {}

    raw_modes = override.get("modes") or last_batch.get("modes")
    if not isinstance(raw_modes, list):
        return None
    modes = [str(mode) for mode in raw_modes if isinstance(mode, str) and mode.strip()]
    if not modes:
        return None

    params: dict[str, Any] = {"project_id": project_id, "modes": modes}

    k = override.get("k", last_batch.get("k"))
    if k is not None:
        params["k"] = k

    promo_tasks = override.get("promo_tasks", last_batch.get("promo_tasks"))
    if isinstance(promo_tasks, list) and promo_tasks:
        params["promo_tasks"] = list(promo_tasks)
    elif last_batch.get("promo_task"):
        params["promo_tasks"] = [last_batch["promo_task"]]

    raw_options = override.get("raw_options", last_batch.get("raw_options"))
    if isinstance(raw_options, dict) and raw_options:
        params["raw_options"] = raw_options

    episode_ids = _scope_episode_ids(chain.get("scope"), done_ids)
    if episode_ids is not None:
        params["episode_ids"] = episode_ids

    pending_excludes = (chain.get("totals") or {}).get(decide_mod.PENDING_EXCLUDE_PLAN_IDS_KEY)
    if isinstance(pending_excludes, list):
        exclude_ids = [str(item).strip() for item in pending_excludes if str(item).strip()]
        if exclude_ids:
            params["exclude_plan_ids"] = exclude_ids[:20]

    return params


def build_snapshot(
    context: Any,
    chain: dict[str, Any],
    *,
    asr_blocker: Callable[[Any], str | None] | None = None,
) -> tuple[decide_mod.ChainSnapshot, list[str]]:
    """从库内现状装配决策快照，同时返回按集序排列的已完成集 id（供取材范围解析）。"""
    project_id = str(chain["project_id"])
    job_store = getattr(context, "job_store", None)

    episodes = episodes_repo.list_by_project(context.conn, project_id)
    done_ids = [
        str(episode["id"])
        for episode in episodes
        if episode.get("status") == "done" and episode.get("id")
    ]

    active_ingest = False
    active_plan_id: str | None = None
    if job_store is not None:
        active_ingest = (
            job_store.find_active(project_id, INGEST_JOB_TYPES) is not None
        )
        if not chain.get("plan_batch_id"):
            active_plan = job_store.find_active(project_id, PLAN_JOB_TYPES)
            active_plan_id = str(active_plan["id"]) if active_plan else None

    blocker_fn = asr_blocker or _default_asr_blocker
    try:
        blocker = blocker_fn(context)
    except Exception:
        # 资产预检自身异常不应让对账线程崩溃；按「无法判定」放行，与手动自动开分析一致。
        blocker = None

    batch_id = chain.get("plan_batch_id") or None
    plan_job_status: str | None = None
    plan_job_error: str | None = None
    candidate_count = 0
    if batch_id:
        if job_store is not None:
            plan_job = job_store.get(batch_id)
            plan_job_status = plan_job.get("status") if plan_job else None
            if plan_job:
                plan_job_error = str(plan_job.get("error") or "") or None
        candidate_count = len(
            plans_repo.list_by_batch(context.conn, project_id, batch_id)
        )

    snapshot = decide_mod.ChainSnapshot(
        status=chain["status"],
        stage=chain.get("stage") or chains.STAGE_ANALYZING,
        plan_batch_id=batch_id,
        active_ingest=active_ingest,
        asr_blocker=blocker,
        done_episodes=len(done_ids),
        active_plan_id=active_plan_id,
        plan_job_status=plan_job_status,
        plan_candidate_count=candidate_count,
        plan_job_error=plan_job_error,
        plan_retry_rounds=int(
            (chain.get("totals") or {}).get(decide_mod.PLAN_RETRY_ROUNDS_KEY) or 0
        ),
    )
    return snapshot, done_ids


def _cas(
    context: Any,
    chain: dict[str, Any],
    *,
    new_status: str | None = None,
    new_stage: str | None = None,
    batch_id: Any = _OMIT,
    waiting: Any = _OMIT,
    stop_reason: Any = _OMIT,
    totals: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """按 chain.version 提交一次状态/字段更新；版本冲突返回 None（不抛 CAS 异常）。

    只在 ``new_status`` 与当前不同时过生命周期白名单；仅回写字段（如批次游标）时
    不传状态，因此用户暂停后仍能补记已创建的作业 id。
    """
    if new_status is not None and new_status != chain["status"]:
        lifecycle.ensure_transition(chain["status"], new_status)

    changes: dict[str, Any] = {"expected_version": chain["version"]}
    if new_status is not None:
        changes["status"] = new_status
    if new_stage is not None:
        changes["stage"] = new_stage
    if batch_id is not _OMIT:
        changes["plan_batch_id"] = batch_id
    if waiting is not _OMIT:
        changes["waiting"] = waiting
    if stop_reason is not _OMIT:
        changes["stop_reason"] = stop_reason
    if totals is not None:
        changes["totals"] = totals

    try:
        return chains.update_state(context.conn, chain["id"], **changes)
    except chains.ChainVersionConflict:
        return None


def _reload(context: Any, chain_id: str) -> dict[str, Any]:
    latest = chains.get(context.conn, chain_id)
    if latest is None:  # 链无删除 RPC，理论不可达；保留显式失败而非返回旧快照。
        raise chains.ChainNotFound(chain_id)
    return latest


def _running_status_if_enrolled(chain: dict[str, Any]) -> str | None:
    return chains.STATUS_RUNNING if chain["status"] == chains.STATUS_ENROLLED else None


def _enter_waiting(
    context: Any,
    chain: dict[str, Any],
    code: str,
    message: str | None,
    fallback_stage: str,
) -> dict[str, Any]:
    """迁移到待人工并 upsert 阻断项；用户已暂停/取消或 CAS 冲突时返回最新链。"""
    stage = chain.get("stage") or fallback_stage
    waiting = lifecycle.upsert_waiting(chain.get("waiting"), code, message)
    try:
        updated = _cas(
            context,
            chain,
            new_status=chains.STATUS_WAITING_HUMAN,
            new_stage=stage,
            waiting=waiting,
            stop_reason=code,
        )
    except lifecycle.InvalidTransition:
        # 人工刚暂停/取消：尊重该状态，不把链强行改成 waiting_human。
        return _reload(context, chain["id"])
    return updated if updated is not None else _reload(context, chain["id"])


def _ensure_stage(
    context: Any, chain: dict[str, Any], stage: str
) -> dict[str, Any] | None:
    """enrolled 首次被接管时一并转 running；阶段未变化时不制造版本递增。"""
    if chain["status"] != chains.STATUS_ENROLLED and chain.get("stage") == stage:
        return chain
    return _cas(
        context,
        chain,
        new_status=_running_status_if_enrolled(chain),
        new_stage=stage,
    )


def _bump_plan_retry(
    context: Any, chain: dict[str, Any], detail: str | None
) -> AdvanceResult:
    """消耗一轮规划重试预算并清掉失败批游标，下一轮由决策层重新发起规划。"""
    totals = dict(chain.get("totals") or {})
    rounds = int(totals.get(decide_mod.PLAN_RETRY_ROUNDS_KEY) or 0) + 1
    totals[decide_mod.PLAN_RETRY_ROUNDS_KEY] = rounds
    occupied = _ensure_stage(context, chain, chains.STAGE_PLANNING)
    if occupied is None:
        return AdvanceResult(
            OUTCOME_CONFLICT, _reload(context, chain["id"]), detail="重试规划前版本冲突"
        )
    saved = _cas(context, occupied, batch_id=None, totals=totals)
    latest = saved if saved is not None else _reload(context, chain["id"])
    return AdvanceResult(
        decide_mod.RETRY_PLAN, latest, None, detail or f"规划自动重试第 {rounds} 轮"
    )


def _start_planning(
    context: Any,
    chain: dict[str, Any],
    done_ids: list[str],
    plan_starter: Callable[[Any, dict[str, Any]], dict[str, Any]] | None,
) -> AdvanceResult:
    params = resolve_plan_params(context, chain, done_ids)
    if params is None:
        updated = _enter_waiting(
            context,
            chain,
            decide_mod.REASON_PLAN_DEFAULTS_MISSING,
            "缺少可用的解说模式：请先选择一次模式，或在自动档设置中指定默认模式",
            chains.STAGE_PLANNING,
        )
        return AdvanceResult(decide_mod.WAIT_HUMAN, updated, detail="missing modes")

    occupied = _ensure_stage(context, chain, chains.STAGE_PLANNING)
    if occupied is None:
        latest = _reload(context, chain["id"])
        return AdvanceResult(OUTCOME_CONFLICT, latest, detail="发起规划前版本冲突")
    chain = occupied

    _settle_character_names_before_plan(context, str(chain["project_id"]))

    starter = plan_starter or _default_plan_starter
    try:
        result = starter(context, params) or {}
    except Exception as exc:  # 投递失败先在预算内重试；致命错误或预算耗尽才叫人。
        rounds = int(
            (chain.get("totals") or {}).get(decide_mod.PLAN_RETRY_ROUNDS_KEY) or 0
        )
        if (
            not job_errors.is_fatal_job_error(exc)
            and rounds < decide_mod.PLAN_RETRY_BUDGET
        ):
            return _bump_plan_retry(context, chain, str(exc)[:500])
        updated = _enter_waiting(
            context,
            chain,
            decide_mod.REASON_PLAN_START_FAILED,
            str(exc)[:500],
            chains.STAGE_PLANNING,
        )
        return AdvanceResult(OUTCOME_PLAN_ERROR, updated, detail=str(exc))

    batch_id = str(result.get("batch_id") or result.get("job_id") or "") or None
    if batch_id is None:
        # 入口未回 id：不写游标；若作业实际已建，下轮靠 find_active 认领，否则叫人。
        return AdvanceResult(decide_mod.START_PLAN, chain, detail="starter 未返回批次")

    saved = _cas(context, chain, batch_id=batch_id)
    if saved is None:
        # 规划已提交但回写期间用户介入：用新版本仅补游标，保留可认领的批次。
        latest = _reload(context, chain["id"])
        saved = _cas(context, latest, batch_id=batch_id)
        if saved is None:
            saved = latest

    if (chain.get("totals") or {}).get(decide_mod.PENDING_EXCLUDE_PLAN_IDS_KEY):
        totals = dict(saved.get("totals") or {})
        totals.pop(decide_mod.PENDING_EXCLUDE_PLAN_IDS_KEY, None)
        cleared = _cas(context, saved, totals=totals)
        if cleared is not None:
            saved = cleared

    return AdvanceResult(decide_mod.START_PLAN, saved, batch_id=batch_id)


def advance_chain(
    context: Any,
    chain_id: str,
    *,
    plan_starter: Callable[[Any, dict[str, Any]], dict[str, Any]] | None = None,
    asr_blocker: Callable[[Any], str | None] | None = None,
) -> AdvanceResult:
    """对一条链执行单轮对账；暂停/待人工/终态链直接 NOOP，不被自动复活。"""
    chain = chains.get(context.conn, chain_id)
    if chain is None:
        raise chains.ChainNotFound(chain_id)

    snapshot, done_ids = build_snapshot(context, chain, asr_blocker=asr_blocker)
    decision = decide_mod.decide(snapshot)
    action = decision.action

    if action == decide_mod.NOOP:
        return AdvanceResult(action, chain, chain.get("plan_batch_id"))

    if action == decide_mod.WAIT_HUMAN:
        updated = _enter_waiting(
            context,
            chain,
            decision.reason_code or "needs_human",
            decision.message,
            decision.stage or chains.STAGE_ANALYZING,
        )
        return AdvanceResult(
            action, updated, updated.get("plan_batch_id"), decision.message
        )

    if action == decide_mod.RETRY_PLAN:
        return _bump_plan_retry(context, chain, decision.message)

    if action in (decide_mod.STAY, decide_mod.CLAIM_PLAN, decide_mod.ENTER_EXPORTING):
        target_stage = decision.stage
        if action == decide_mod.CLAIM_PLAN:
            occupied = _ensure_stage(context, chain, target_stage or chains.STAGE_PLANNING)
            if occupied is None:
                return AdvanceResult(OUTCOME_CONFLICT, _reload(context, chain_id))
            saved = _cas(context, occupied, batch_id=decision.batch_id)
            latest = saved if saved is not None else _reload(context, chain_id)
            return AdvanceResult(action, latest, decision.batch_id)

        if action == decide_mod.ENTER_EXPORTING:
            occupied = _ensure_stage(
                context, chain, target_stage or chains.STAGE_EXPORTING
            )
            if occupied is None:
                return AdvanceResult(OUTCOME_CONFLICT, _reload(context, chain_id))
            return AdvanceResult(action, occupied, decision.batch_id)

        # STAY：活动作业等待中。enrolled 首次被接管时落 running/对应阶段，其余不写。
        if target_stage and (
            chain["status"] == chains.STATUS_ENROLLED
            or chain.get("stage") != target_stage
        ):
            moved = _ensure_stage(context, chain, target_stage)
            if moved is not None:
                chain = moved
        return AdvanceResult(action, chain, chain.get("plan_batch_id"))

    if action == decide_mod.START_PLAN:
        return _start_planning(context, chain, done_ids, plan_starter)

    # 决策层未来新增动作而执行器尚未支持时，不做任何写，等待显式接线。
    return AdvanceResult(decide_mod.NOOP, chain, chain.get("plan_batch_id"))
