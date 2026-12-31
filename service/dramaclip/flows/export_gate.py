"""导出受理的共享守卫与提交缝（flows 层单源，手动与自动链同用）。

层向纪律：flows 不 import api（``tests/test_layering.py``）。手动 ``export.submit``
与自动链（quick_cut / auto_export）需要同一套「可渲染守卫 + 音色判定 + 稳定原因码 +
提交动作」，守卫与原因码落在 flows 单源；真正建导出记录与投递渲染的实现仍在
api.export，由 ``api.export.register()`` 启动时经 :func:`wire_default_submitter`
注入——flows 侧只认这个缝，测试注入 submitter 的路径不经过它。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.narration import quality_gate
from dramaclip.engines.narration.conversion import blockers
from dramaclip.engines.narration.models import PlanData
from dramaclip.transport.rpc import RpcDomainError

#: 提交守卫的稳定机器原因码：前端据此判断能否一键回审查定位对应方案；
#: 面向用户的具体说明仍走中文 reason，原因码不直接展示。
REASON_PLAN_NOT_FOUND = "plan_not_found"
REASON_PLAN_NOT_READY = "plan_not_ready"
REASON_EMPTY_TIMELINE = "empty_timeline"
REASON_MISSING_COPY = "missing_copy"
REASON_PLAN_DEFECT = "plan_defect"
REASON_VOICE_UNAVAILABLE = "voice_unavailable"
REASON_QUALITY_HOLD = "quality_hold"

ERR_PLAN_NOT_RENDERABLE = -32407

#: 这些引擎没有参考音色发不了声（与 api/voice_prep 同一口径的单源）。
VOICE_NEEDED_ENGINES = frozenset({"audiocpp"})

#: 提交缝：api.export.register() 启动时注入；运行时取值，测试对 api.export.submit
#: 的 monkeypatch 在注入的转发闭包里仍然生效。
Submitter = Callable[[Any, dict[str, Any]], dict[str, Any]]
_DEFAULT_SUBMITTER: Submitter | None = None
_SUBMITTER_LOCK = threading.Lock()


def wire_default_submitter(submitter: Submitter) -> None:
    """装配层注入默认提交动作（幂等：重复注入以最后一次为准）。"""
    global _DEFAULT_SUBMITTER
    with _SUBMITTER_LOCK:
        _DEFAULT_SUBMITTER = submitter


def default_submitter() -> Submitter:
    """取装配层注入的提交动作；未注入说明调用方绕过了装配层，明确报错。"""
    submitter = _DEFAULT_SUBMITTER
    if submitter is None:
        raise RuntimeError(
            "默认导出提交动作未注入（api.export.register 未运行）："
            "自动链测试请显式传 submitter"
        )
    return submitter


class RenderGuardRejected(RpcDomainError):
    """渲染守卫拒绝：RPC 错误码沿用「方案不可渲染」，另带稳定 reason_code 供批量结果分类。"""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(ERR_PLAN_NOT_RENDERABLE, message)
        self.reason_code = reason_code


def _quality_rows(plan_row: dict[str, Any], plan_data: PlanData) -> Any:
    row_defects = plan_row.get("defects") if isinstance(plan_row, dict) else None
    return row_defects if row_defects else plan_data.defects


def _quality_reason_text(reasons: list[str]) -> str:
    return "、".join(reasons) if reasons else "未标注具体原因"


def assert_renderable(
    plan_row: dict[str, Any],
    plan_data: PlanData,
    *,
    force_quality_hold: bool = False,
    allow_untested_quality: bool = False,
) -> None:
    """提交/重试前的可渲染性守卫：方案行必须是拿去就能渲的成品输入。

    质量门三态：needs_review / 质量 fail 默认拦为 quality_hold；untested
    默认同样不放行，只有项目显式打开 allow_untested_quality 或人工强制放行才过。
    L0 硬伤（draft / 空时间轴 / 缺文案 / blockers）任何开关都不能绕过。
    """
    status = str(plan_row["status"])
    rows = _quality_rows(plan_row, plan_data)
    state = quality_gate.state_of_defects(rows)
    reasons = quality_gate.reasons_of(rows)
    untested_only = state == "untested" and all(
        reason in quality_gate.UNTESTED_REASONS for reason in reasons
    )
    allow_untested = untested_only and allow_untested_quality
    # 评分调用失败（限流/超时/网络）不是内容不合格——fail-open：
    # 只标「评分缺失，质量未验证」，不拦导出也不推 wait；never-scored 仍按原 untested 处理。
    score_unavailable_only = (
        state == "untested"
        and bool(reasons)
        and all(reason in quality_gate.SCORE_UNAVAILABLE_REASONS for reason in reasons)
    )
    if status == "needs_review" and not (
        force_quality_hold or allow_untested or score_unavailable_only
    ):
        label = "未测" if state == "untested" else "未达标"
        raise RenderGuardRejected(
            REASON_QUALITY_HOLD,
            f"方案质量{label}（{_quality_reason_text(reasons)}），"
            "需人工确认「强制导出」后放行",
        )
    if status not in ("ready", "needs_review"):
        raise RenderGuardRejected(
            REASON_PLAN_NOT_READY, f"方案状态为 {status}，不可渲染"
        )
    if state == "fail" and not force_quality_hold:
        raise RenderGuardRejected(
            REASON_QUALITY_HOLD,
            f"方案质量未达标（{_quality_reason_text(reasons)}），"
            "需人工确认「强制导出」后放行",
        )
    if state == "untested" and not (
        force_quality_hold or allow_untested_quality or score_unavailable_only
    ):
        raise RenderGuardRejected(
            REASON_QUALITY_HOLD,
            f"方案质检未测（{_quality_reason_text(reasons)}）——未测不等于通过，"
            "需人工确认或打开「允许未质检出片」",
        )
    if not plan_data.timeline:
        raise RenderGuardRejected(REASON_EMPTY_TIMELINE, "编排时间轴为空")
    voiced = {text.id: text for text in plan_data.narration_texts}
    for segment in plan_data.timeline:
        if segment.audio not in ("narration", "ducked"):
            continue
        slot = voiced.get(segment.narration_id or "")
        if slot is None or not str(slot.text or "").strip():
            raise RenderGuardRejected(
                REASON_MISSING_COPY,
                f"旁白段 {segment.episode_id}@{segment.start} 没有解说文案",
            )
    # T0-5：导出只拦渲不出来的硬 blocker；开场偏短/违禁 CTA/缺导语等软提醒
    # 不再阻止提交（方案卡 advisories 已打标），避免无人值守被吸引力问题卡死。
    for issue in blockers(plan_data):
        raise RenderGuardRejected(REASON_PLAN_DEFECT, str(issue))


def voice_issue_or_none(
    context: Any, plan_data: PlanData, project_id: str
) -> str | None:
    """出片受理的配音可行性判定：能自动提取就放行，真不行才拒并说清原因。

    克隆引擎 + 未配参考音色时，**自动从剧集提取**（渲染启动时执行）——
    自动化纪律：用户不看素材，音色从哪来不该问用户。只有自动提取也不可行
    （无带说话人的分析）才拒。
    """
    if not plan_data.narration_texts:
        return None  # 纯原片不需要配音
    from dramaclip.engines.tts import auto_voice, voice_capability, voice_chain
    from dramaclip.flows.plan_runner import _effective_settings
    from dramaclip.infra.storage.repos import voice_profiles as voice_profiles_repo

    settings = _effective_settings(context, project_id)
    data_dir = getattr(context, "data_dir", None)
    engine = str(settings.get("tts.engine") or "edge").strip()
    profile_id = voice_profiles_repo.project_voice_id(context.conn, project_id)
    profile = voice_profiles_repo.get(context.conn, profile_id) if profile_id else None
    try:
        choice = voice_chain.resolve(
            engine=engine,
            settings=settings,
            profile=profile,
            data_dir=data_dir,
        )
    except voice_chain.VoiceUnavailable as exc:
        return str(exc)
    if profile is not None:
        return None  # 绑定卡已通过能力/模型预检
    if choice.engine == "audiocpp":
        if choice.voice and Path(choice.voice).is_file():
            probe_kind = "reference"
        elif choice.voice:
            probe_kind = "preset.local"
        else:
            probe_kind = "reference"  # 空音色走自动提取，前提是已装克隆模型
        issue = voice_capability.profile_issue(
            {"kind": probe_kind}, engine=choice.engine, data_dir=data_dir
        )
        if issue:
            return issue
    engine = choice.engine
    if engine not in VOICE_NEEDED_ENGINES:
        return None  # edge 云端 / auto 链首不需要参考音色
    if str(settings.get(f"tts.voice.{engine}") or "").strip():
        return None  # 已有参考音色
    from dramaclip.infra.storage.repos import analysis as analysis_repo
    from dramaclip.infra.storage.repos import episodes as episodes_repo

    episode_rows = [
        {"id": row["id"], "source_path": row["source_path"]}
        for row in episodes_repo.list_by_project(context.conn, project_id)
    ]
    analysis_by_id = {
        str(row["id"]): analysis_repo.get(context.conn, str(row["id"])) for row in episode_rows
    }
    if auto_voice.pick_best_span(analysis_by_id, episode_rows) is not None:
        return None  # 可自动提取：渲染启动时补齐
    return (
        "无法自动提取参考音色：本剧已完成分析的剧集中没有主角 4 秒以上的连续台词段。"
        "请先完成剧集分析（含说话人），或把配音引擎切到 Edge（云端免费）/ 本地配音预置音色（离线）"
    )


def dual_voice_warning_or_none(
    context: Any,
    plan_data: PlanData,
    project_id: str,
    *,
    settings: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
) -> str | None:
    """双人模式 A/B 同源的非阻断警告；读不到配置时不影响导出主流程。"""
    if str(getattr(plan_data, "mode", "")) != "dual_host_chat":
        return None
    if not getattr(plan_data, "narration_texts", None):
        return None
    try:
        from dramaclip.engines.narration import synthesis
        from dramaclip.engines.tts import voice_chain
        from dramaclip.infra.storage.repos import voice_profiles as voice_profiles_repo

        effective = dict(settings or getattr(context, "settings", {}) or {})
        engine = str(effective.get("tts.engine") or "auto").strip()
        data_dir = getattr(context, "data_dir", None)
        if profile is None:
            profile_id = voice_profiles_repo.project_voice_id(context.conn, project_id)
            profile = (
                voice_profiles_repo.get(context.conn, profile_id)
                if profile_id
                else None
            )
        choice = voice_chain.resolve(
            engine=engine,
            settings=effective,
            profile=profile,
            data_dir=data_dir,
        )
        return synthesis.dual_voice_conflict_warning(
            plan_data.narration_texts,
            effective,
            engine=choice.engine,
            default_voice=choice.voice,
            data_dir=data_dir,
        )
    except Exception:  # noqa: BLE001 - 音色提醒是增强，不能反过来挡住渲染
        return None
