"""自动链单轮对账的纯决策层：把持久现状归约成一个下一步意图。

不提交规划/导出、不起线程、不写库：执行器（reconciler）拿到 :class:`Decision`
后在短事务内完成 CAS 状态推进与真实服务调用。这样「多段分析何时算完」「规划响应
丢失后认领哪个作业」「规划部分失败能否继续导出」等分支可以脱离 LLM 与 ffmpeg 被
穷举测试；进程重启后喂入同一批库内状态会得到同一结论。

导出阶段的预算/熔断归 ``flows.autopilot`` 与 ``flows.auto_export``，本模块只负责
分析与规划两个阶段的推进/叫人判定；导出执行循环在对账执行器中接入。
"""

from __future__ import annotations

from dataclasses import dataclass

from dramaclip.flows import job_errors
from dramaclip.infra.storage.repos import production_chains as chain_repo

#: 作业非终态口径，与 infra.jobs 的终态集互补（pending/running 即活跃）。
ACTIVE_JOB_STATUSES = frozenset({"pending", "running"})

# 决策动作。执行器据此选择 IO；STAY/NOOP 不产生外部调用，避免重复烧 LLM。
STAY = "stay"
START_PLAN = "start_plan"
RETRY_PLAN = "retry_plan"
CLAIM_PLAN = "claim_plan"
ENTER_EXPORTING = "enter_exporting"
WAIT_HUMAN = "wait_human"
NOOP = "noop"

# 稳定的待人工原因码：桌面收件箱与失败定位按码分组，不匹配中文文案。
REASON_ASR_UNAVAILABLE = "asr_unavailable"
REASON_NO_ANALYZED_EPISODE = "no_analyzed_episode"
REASON_PLAN_FAILED = "plan_failed"
REASON_PLAN_CANCELLED = "plan_cancelled"
REASON_PLAN_EMPTY = "plan_empty"
REASON_PLAN_STATE_UNKNOWN = "plan_state_unknown"
REASON_ANALYSIS_FAILED = "analysis_failed"
#: 执行器在发起规划前发现缺少可用模式依据 / 真实规划入口同步报错时使用。
REASON_PLAN_DEFAULTS_MISSING = "plan_defaults_missing"
REASON_PLAN_START_FAILED = "plan_start_failed"
#: 成片自检判红（切句中/字幕被盖/音画不同步等）：默认不自动交付，人工点「继续」放行。
REASON_SELFCHECK_FAILED = "selfcheck_failed"
#: 人工放行标记（链 totals 的键）：重跑渲染守望时见到它即按已完成结算。
SELFCHECK_ACK_KEY = "selfcheck_ack"

#: 质量自愈：导出阶段回到规划时要求避开的旧方案 ID，以及已自动重规划轮数。
PENDING_EXCLUDE_PLAN_IDS_KEY = "pending_exclude_plan_ids"
REPLAN_ROUNDS_KEY = "replan_rounds"

#: 规划异常自愈：非致命失败允许自动重试的轮数（固定预算，最多重发一次规划）。
PLAN_RETRY_BUDGET = 1
PLAN_RETRY_ROUNDS_KEY = "plan_retry_rounds"

#: 已暂停 / 待人工 / 终态的链不由周期对账自动推进，需用户显式继续。
HUMAN_OR_TERMINAL_STATUSES = frozenset(
    {
        chain_repo.STATUS_PAUSED,
        chain_repo.STATUS_WAITING_HUMAN,
        chain_repo.STATUS_DONE,
        chain_repo.STATUS_FAILED_FATAL,
        chain_repo.STATUS_CANCELLED,
    }
)


@dataclass(frozen=True)
class ChainSnapshot:
    """决策所需的单项目持久现状，全部由执行器在一轮开始时从库内读出。"""

    status: str
    stage: str
    plan_batch_id: str | None
    #: 同项目是否有活动 analysis 作业。
    active_ingest: bool
    #: 缺 ASR 资产/运行时时的可操作说明；None 表示预检通过或无法判定。
    asr_blocker: str | None
    #: 已完成分析、可作为规划取材的集数（_select_plan_episodes 的 done 口径）。
    done_episodes: int
    #: 无 chain 批次游标时，项目级最近活动 narration 作业 id（崩溃窗口认领）。
    active_plan_id: str | None = None
    #: chain.plan_batch_id 对应作业的当前状态；作业记录被清理时为 None。
    plan_job_status: str | None = None
    #: 该规划批已落库、可进入导出候选的方案数（含软化保留的非致命失败批）。
    plan_candidate_count: int = 0
    #: 规划批作业终态里的错误文本，用于区分可重试与致命失败。
    plan_job_error: str | None = None
    #: totals 里已记录的规划失败自动重试轮数。
    plan_retry_rounds: int = 0


@dataclass(frozen=True)
class Decision:
    action: str
    #: 建议写入的阶段；None 表示不改 stage。
    stage: str | None = None
    #: CLAIM_PLAN 时要认领的批次 id。
    batch_id: str | None = None
    #: WAIT_HUMAN 的稳定原因码与可展示说明。
    reason_code: str | None = None
    message: str | None = None


def _analyzing_decision(snap: ChainSnapshot) -> Decision:
    # 多集分析在作业层串行续跑，只要还有活动 ingest 就等待，
    # 不能只等第一个 job；活动优先于资产提示，避免对正在跑的分析误报缺模型。
    if snap.active_ingest:
        return Decision(STAY, stage=chain_repo.STAGE_ANALYZING)

    if snap.done_episodes > 0:
        # 已有可用集即进入规划；剩余未完成集不阻塞首批，首批范围即自动分析窗口。
        return Decision(START_PLAN, stage=chain_repo.STAGE_PLANNING)

    if snap.asr_blocker:
        return Decision(
            WAIT_HUMAN,
            reason_code=REASON_ASR_UNAVAILABLE,
            message=f"识别资产未就绪：{snap.asr_blocker}",
        )

    # 无活动作业、无可用集、也不是缺模型：通常是分析被取消或整批失败。不自动重投，
    # 避免在源文件损坏/配置错误时无限重试；交给用户在分析页处理后继续链。
    return Decision(
        WAIT_HUMAN,
        reason_code=REASON_ANALYSIS_FAILED,
        message="没有完成分析的集，且当前没有进行中的分析任务",
    )


def _planning_decision(snap: ChainSnapshot) -> Decision:
    batch_id = snap.plan_batch_id

    if batch_id:
        status = snap.plan_job_status
        if status in ACTIVE_JOB_STATUSES:
            return Decision(STAY, stage=chain_repo.STAGE_PLANNING, batch_id=batch_id)

        if snap.plan_candidate_count > 0:
            # completed 正常；failed/cancelled 也可能已有部分落库方案（规划批对非致命
            # 失败软化），只要有候选就进入导出，不因作业终态非 completed 丢弃成果。
            return Decision(
                ENTER_EXPORTING,
                stage=chain_repo.STAGE_EXPORTING,
                batch_id=batch_id,
            )

        if status is None:
            # 作业行可能被「清空已结束任务」删除；无候选时无法判断规划是否发生过，
            # 保守叫人而不是静默重跑一遍 LLM 烧钱。
            return Decision(
                WAIT_HUMAN,
                batch_id=batch_id,
                reason_code=REASON_PLAN_STATE_UNKNOWN,
                message="规划任务记录已不存在且没有可导出方案，请确认后重新规划",
            )

        if status == "failed":
            fatal = job_errors.is_fatal_message(snap.plan_job_error or "")
            if not fatal and snap.plan_retry_rounds < PLAN_RETRY_BUDGET:
                return Decision(
                    RETRY_PLAN,
                    stage=chain_repo.STAGE_PLANNING,
                    batch_id=batch_id,
                    message="规划失败且未产生可导出方案，自动重试一次",
                )
            return Decision(
                WAIT_HUMAN,
                batch_id=batch_id,
                reason_code=REASON_PLAN_FAILED,
                message="规划失败且未产生可导出方案",
            )

        if status == "cancelled":
            return Decision(
                WAIT_HUMAN,
                batch_id=batch_id,
                reason_code=REASON_PLAN_CANCELLED,
                message="规划被取消且未产生可导出方案",
            )

        return Decision(
            WAIT_HUMAN,
            batch_id=batch_id,
            reason_code=REASON_PLAN_EMPTY,
            message="规划结束但没有产生可导出方案",
        )

    # chain 未记批次（发起响应丢失 / 写游标前崩溃）：先认领项目内活动规划作业，
    # 认领不到才新发，杜绝重复 tick 创建第二个 narration 批。
    if snap.active_plan_id:
        return Decision(
            CLAIM_PLAN,
            stage=chain_repo.STAGE_PLANNING,
            batch_id=snap.active_plan_id,
        )

    if snap.done_episodes > 0:
        return Decision(START_PLAN, stage=chain_repo.STAGE_PLANNING)

    return Decision(
        WAIT_HUMAN,
        reason_code=REASON_NO_ANALYZED_EPISODE,
        message="进入规划时已没有完成分析的集",
    )


def decide(snap: ChainSnapshot) -> Decision:
    """把一轮链现状归约为单个意图。暂停/待人工/终态链一律 NOOP，不被 tick 自动复活。"""
    if snap.status in HUMAN_OR_TERMINAL_STATUSES:
        return Decision(NOOP)

    stage = snap.stage or chain_repo.STAGE_ANALYZING
    if stage == chain_repo.STAGE_ANALYZING:
        return _analyzing_decision(snap)
    if stage == chain_repo.STAGE_PLANNING:
        return _planning_decision(snap)

    # exporting/rendering 的提交与渲染守望由对账执行器结合导出仓储与熔断策略处理；
    # 决策层对这些阶段不产生分析/规划动作，避免重复发起上游作业。
    return Decision(STAY, stage=stage or None)
