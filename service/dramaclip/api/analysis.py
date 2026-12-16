"""analysis 命名空间：start / status / cancel / results（长任务 job 模式）。"""

from __future__ import annotations

import contextlib
import json
import re
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from dramaclip.api import analysis_speakers
from dramaclip.api.analysis_refine_job import run_refine as _run_refine
from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import launch_threaded_job
from dramaclip.api.model_errors import _ERR_MODEL_NOT_FOUND
from dramaclip.engines.analysis import (
    prescreen as prescreen_engine,  # noqa: F401 - 测试经 analysis_api.prescreen_engine 打桩，引用面保留
)
from dramaclip.engines.analysis.models import AsrSegment, AudioFeatures
from dramaclip.engines.analysis.runtime import missing_assets, missing_runtime
from dramaclip.engines.semantic import (
    pipeline as semantic_pipeline,  # noqa: F401 - 测试经 analysis_api.semantic_pipeline 打桩，引用面保留
)
from dramaclip.flows import speaker_identity_flow, story_bible_flow
from dramaclip.flows.analysis import (
    _analysis_semaphore,
    _run_analysis_gated,
    _run_prescreen,
    _run_resync,
)
from dramaclip.flows.analysis_episode import (
    _analyze_one,  # noqa: F401 - 测试经 analysis_api._analyze_one 直调，引用面保留
)
from dramaclip.flows.analysis_signatures import (
    _semantic_stale,
    _source_stale,
)
from dramaclip.flows.narration import SPEAKER_MAPPING_SETTINGS_KEY
from dramaclip.infra import config
from dramaclip.infra.jobs import is_terminal
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import prescreen as prescreen_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_JOB_NOT_FOUND = -32201
_ERR_NO_EPISODES = -32202
_ERR_NO_ANALYSIS = -32203
_ERR_SEGMENT_INVALID = -32204
_ERR_ANALYSIS_BUSY = -32205
_ERR_MAPPING_INVALID = -32207
# 精修通道资产未就绪：不是错误而是「还没下载」，前端据此弹下载确认而不是报错弹窗。
_ERR_REFINE_NOT_READY = -32208
# 识别模型未下载：投分析前就挡住，别让整场按集逐条失败（新用户第一次扫集的默认形态）。
_ERR_ASR_NOT_READY = -32209
_REFINE_MODEL_ID = "fun-asr-nano-gguf"

# 自动识别按「集号|标签」逐集落键：43 集 × 3 个角色就是 129 条，60 条的上限会把
# 长剧的保存直接拒掉。给足百集规模，仍留个防炸护栏。
_MAX_SPEAKER_MAPPING_KEYS = 1000


def register(router: Router, context: AppContext) -> None:
    router.register("analysis.prescreen", lambda params: prescreen(context, params))
    router.register("analysis.update_asr", lambda params: update_asr(context, params))
    router.register(
        "analysis.speaker_mapping", lambda params: speaker_mapping(context, params)
    )
    router.register("analysis.resync_semantic", lambda params: resync_semantic(context, params))
    router.register("analysis.start", lambda params: start(context, params))
    router.register("analysis.status", lambda params: status(context, params))
    router.register("analysis.cancel", lambda params: cancel(context, params))
    router.register("analysis.results", lambda params: results(context, params))
    router.register("analysis.episodes", lambda params: episodes(context, params))
    router.register("analysis.episode_detail", lambda p: episode_detail(context, p))
    router.register("analysis.export_transcripts", lambda p: export_transcripts(context, p))
    router.register(
        "analysis.rebuild_speakers", lambda params: rebuild_speakers(context, params)
    )
    router.register("analysis.story_bible", lambda params: story_bible(context, params))
    router.register(
        "analysis.rebuild_story_bible", lambda params: rebuild_story_bible(context, params)
    )
    router.register("analysis.refine_episode", lambda params: refine_episode(context, params))
    analysis_speakers.register(router, context)



def autostart_after_scan(
    context: AppContext, project_id: str, episode_count: int
) -> dict[str, Any] | None:
    """扫集成功后按 analysis.full_threshold 调度。

    - ≤N：全量分析。
    - >N：只预筛「按集序连续的前 N 集」，随即精转这 N 集；剩余集的预筛排在这批
      分析结束之后（`then_prescreen_rest`）。先前是「先预筛全量再精转」，但放行
      集早就由集序裁定、分数只用于展示（infra/config.py:23），全量预筛不再 gate
      精转——把它挡在前面，等于让用户为一张没人看的分数表多等十几分钟。

    设置里没有该键（测试夹具）或没有 job 运行时：什么都不做。
    生产 load() 必带默认 15。

    识别模型没下载时不投任何作业，只留一条 warn 指到引擎中心：让 8 集排队跑完
    再刷 8 条红字，比一开始就说「去下载」差得多。
    """
    settings = getattr(context, "settings", None)
    if not isinstance(settings, dict) or "analysis.full_threshold" not in settings:
        return None
    if getattr(context, "job_store", None) is None or getattr(context, "executor", None) is None:
        return None
    if _active_ingest_job(context, project_id) is not None:
        return None
    blocked = _asr_blocker(context)
    if blocked is not None:
        context.notifier.log("warn", f"{blocked}（本次没有自动开始分析）")
        return None
    threshold = max(1, min(config.get_int(settings, "analysis.full_threshold"), 80))
    if episode_count <= threshold:
        return start(context, {"project_id": project_id})
    pending = [
        episode
        for episode in episodes_repo.list_by_project(context.conn, project_id)
        if episode["status"] in ("pending", "prescreened")
    ]
    ordered = sorted(pending, key=lambda ep: int(ep["episode_number"]))
    head = [str(episode["id"]) for episode in ordered[:threshold]]
    if not head:
        # 没有待分析集（例如只剩 done）：交给预筛挑剩下的 stale 集，保持旧路径
        return prescreen(context, {"project_id": project_id, "then_analyze": True})
    return prescreen(
        context,
        {
            "project_id": project_id,
            "episode_ids": head,
            "then_analyze": True,
            "then_prescreen_rest": len(ordered) > len(head),
        },
    )


def _asr_blocker(context: AppContext) -> str | None:
    """识别资产预检；判据缺输入（夹具上下文没有 asr.engine）时放行，不造假红。"""
    settings = getattr(context, "settings", None)
    data_dir = getattr(context, "data_dir", None)
    if not isinstance(settings, dict) or "asr.engine" not in settings or data_dir is None:
        return None
    root = Path(str(data_dir))
    return missing_assets(settings, root / "models") or missing_runtime(settings, root)


def _active_ingest_job(context: AppContext, project_id: str) -> dict[str, Any] | None:
    for job in context.job_store.list_recent(limit=50, active_only=True):
        if job.get("ref_id") == project_id and job.get("type") in ("analysis", "prescreen"):
            return job
    return None


def _assert_no_active_ingest(context: AppContext, project_id: str) -> None:
    """并发守卫：同项目同时只允许一个分析/预筛任务。

    双跑不是无害的并行：两条管线会向同一个 work_dir 写同名中间 wav（两个
    ffmpeg 同时写一个文件），还会互相覆盖集状态——「能开新任务即说明无并发」
    是假设不是约束，这里把它变成约束。
    """
    active = _active_ingest_job(context, project_id)
    if active is not None:
        raise RpcDomainError(
            _ERR_ANALYSIS_BUSY,
            f"该项目已有进行中的任务（{active.get('type')} {active.get('id')}），"
            "请等待完成或取消后再开始",
        )


def prescreen(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """阶段一：批量轻量预筛（原案 3附），结果落 episode_prescreen 并推荐。

    `episode_ids` 可只筛一批（首扫超阈值时先筛前 N 集，好让精转立刻开始）；
    不传就是全量待筛集，与旧行为一致。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    _assert_no_active_ingest(context, project_id)
    targets = [
        episode
        for episode in episodes_repo.list_by_project(context.conn, project_id)
        if episode["status"] in ("pending", "prescreened")
        # done 集源被换 → 预筛产物同样由源派生，纳入重筛（B8）
        or (episode["status"] == "done" and _source_stale(context, episode))
    ]
    only = params.get("episode_ids")
    if only is not None:
        wanted = {str(item) for item in only}
        targets = [episode for episode in targets if str(episode["id"]) in wanted]
    if not targets:
        raise RpcDomainError(_ERR_NO_EPISODES, "没有待预筛的集")
    job_id = context.job_store.create("prescreen", ref_id=project_id)
    cancel_event = threading.Event()
    context.cancel_events[job_id] = cancel_event
    then_analyze = bool(params.get("then_analyze", False))
    then_prescreen_rest = bool(params.get("then_prescreen_rest", False))
    # 放行结论只在首轮预筛裁定；补筛（release=False）只补分数，不改「推荐精转」
    release = bool(params.get("release", True))
    try:
        context.executor.submit(
            context.notifier.tracked(
                job_id,
                _run_prescreen,
                context,
                job_id,
                project_id,
                targets,
                cancel_event,
                then_analyze,
                # then_analyze 移交闭包：start 本体在 api（含闸位/无效项校验），
                # flows 作业体不反向 import，由这里把入口递进去
                lambda ids: start(
                    context,
                    {
                        "project_id": project_id,
                        "episode_ids": ids,
                        # 剩余集预筛挂在精转之后：先出片，再补分数
                        "then_prescreen_rest": then_prescreen_rest,
                    },
                ),
                release,
            )
        )
    except BaseException:
        context.cancel_events.pop(job_id, None)
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, "预筛任务投递失败")
        raise
    return {"job_id": job_id}


def start(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    _assert_no_active_ingest(context, project_id)
    episode_ids = params.get("episode_ids")
    if episode_ids is None:
        # analyzing 一并纳入：能开新任务即说明无并发分析，该状态必为崩溃/中断残留
        # done 但源签名失配（B8）：源被换过，旧 ASR/场景结果不可信，强制重分析；
        # done 但语义 stamp 失配（换 LLM 模型/语义提示词）：第一层保留，只重跑语义层
        targets = [
            ep
            for ep in episodes_repo.list_by_project(context.conn, project_id)
            if ep["status"] in ("pending", "prescreened", "failed", "analyzing")
            or (
                ep["status"] == "done"
                and (_source_stale(context, ep) or _semantic_stale(context, ep))
            )
        ]
    else:
        wanted = [str(item) for item in episode_ids]
        targets = episodes_repo.list_by_ids(context.conn, wanted)
        if len(targets) != len(wanted):
            raise RpcDomainError(_ERR_JOB_NOT_FOUND, "episode_ids 含无效项")
        # B2 显式选集拆分：force 缺省=真（旧前端/「重转写选中」沿用强制重转写语义，
        # 热词/ASR 配置变更靠它生效）；force=False=轻路径「分析选中集」——已 done 且
        # 源与语义都最新的集直接剔除（补新集场景不再连坐重算老集），剩 stale 的照常续跑。
        force_retranscribe = params.get("force_retranscribe")
        if force_retranscribe is False:
            targets = [
                ep
                for ep in targets
                if ep["status"] != "done"
                or (_source_stale(context, ep) or _semantic_stale(context, ep))
            ]
            if not targets:
                raise RpcDomainError(
                    _ERR_NO_EPISODES,
                    "选中集都已是最新分析，无需重跑（改了热词/ASR 配置请用「重转写选中」）",
                )
    if not targets:
        raise RpcDomainError(_ERR_NO_EPISODES, "没有待分析的集")
    # 资产预检放在建单之前：缺模型时整批会以同一种方式倒下，先挡住只留一句
    # 可执行的指引（去引擎中心下载），不占闸位、不留僵尸 job。
    blocked = _asr_blocker(context)
    if blocked is not None:
        raise RpcDomainError(_ERR_ASR_NOT_READY, blocked)
    original_statuses = {
        str(episode["id"]): (
            "prescreened"
            if episode["status"] == "analyzing"
            and prescreen_repo.get(context.conn, str(episode["id"])) is not None
            else "pending"
            if episode["status"] == "analyzing"
            else str(episode["status"])
        )
        for episode in targets
    }

    # 4.2 闸位预占（v0.2.5）：acquire 提到全部副作用之前——饱和拒绝零副作用
    # （不建 job、不标集、不占 cancel_events）。旧时序（先建单标集再 acquire）在
    # 拒绝路径留下僵尸 pending job，被 _assert_no_active_ingest 匹配后该项目后续
    # start/prescreen 永久 -32205 直到重启清扫——「池饱和两槽全灭」的第二形态。
    if not _analysis_semaphore.acquire(blocking=False):
        raise RpcDomainError(-32206, "已有分析任务在跑（并发上限 2），请等待完成后再发起")
    job_id: str | None = None
    try:
        job_id = context.job_store.create("analysis", ref_id=project_id)
        # 建单即整批标 analyzing：前置的全剧 OCR/热词挖掘要逐集跑数分钟，期间集状态
        # 不能滞留旧值（否则界面整批显示 failed/pending 一动不动，用户无从判断是否受理）。
        # 未真正处理到的集由 _run_job finally 回滚；崩溃残留下次启动被 reset_stale_analyzing 清扫。
        for episode in targets:
            episodes_repo.set_status(context.conn, str(episode["id"]), "analyzing")
        cancel_event = threading.Event()
        context.cancel_events[job_id] = cancel_event
        context.executor.submit(
            context.notifier.tracked(
                job_id,
                _run_analysis_gated,
                context,
                job_id,
                project_id,
                targets,
                cancel_event,
                # 点名选集缺省=强制重转写（改热词/换 ASR 后靠它生效）；
                # 「分析选中集」轻路径（force_retranscribe=False）剩的是 stale 集，
                # 第一层可续，照常走续跑判据
                episode_ids is not None and force_retranscribe is not False,
                # 首扫超阈值时：这批精转结束后再把剩余集补筛（闭包在 api，flows 不自引）
                (
                    lambda: prescreen(context, {"project_id": project_id, "release": False})
                    if params.get("then_prescreen_rest")
                    else None
                ),
            )
        )
    except BaseException:
        # acquire→submit 之间任何失败都要把闸位还回去（否则 2 槽永久少一）；
        # 已建的 job 行终态化，不给 -32205 单飞守卫留僵尸活口；集状态显式回 pending。
        # 回滚自身失败（DB 已坏）只能吞掉——原始异常优先如实上抛。
        _analysis_semaphore.release()
        if job_id is not None:
            context.cancel_events.pop(job_id, None)
            with contextlib.suppress(Exception):
                context.job_store.mark_failed(job_id, "分析任务投递失败")
        for episode in targets:
            with contextlib.suppress(Exception):
                episodes_repo.set_status(
                    context.conn,
                    str(episode["id"]),
                    original_statuses[str(episode["id"])],
                )
        raise
    return {"job_id": job_id}


def status(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    job_id = str(params.get("job_id", ""))
    job = context.job_store.get(job_id)
    if job is None:
        raise RpcDomainError(_ERR_JOB_NOT_FOUND, f"任务不存在: {job_id}")
    episodes = [
        {"episode_id": ep["id"], "status": ep["status"]}
        for ep in episodes_repo.list_by_project(context.conn, str(job["ref_id"]))
    ]
    return {
        "job_id": job_id,
        "job_type": str(job["type"]),
        "status": job["status"],
        "progress": job["progress"],
        # 阶段文案（「预筛 7/43」）：重开页面/换端后要从库里读回来，不能只靠
        # 这期间收到的 progress.update 通知——那批通知早发过去了。
        "message": str(job["label"] or ""),
        "error": job["error"],
        "episodes": episodes,
    }


def cancel(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """按 job_id 请求取消；回执诚实（P2-5）：已终态/不可中断如实说，不谎报已取消。"""
    job_id = str(params.get("job_id", ""))
    job = context.job_store.get(job_id)
    if job is None:
        raise RpcDomainError(_ERR_JOB_NOT_FOUND, f"任务不存在: {job_id}")
    if is_terminal(str(job["status"])):
        return {"job_id": job_id, "cancelling": False, "reason": "任务已终态"}
    event = context.cancel_events.get(job_id)
    if event is None:
        return {"job_id": job_id, "cancelling": False, "reason": "任务不可中断"}
    event.set()
    return {"job_id": job_id, "cancelling": True}


def _srt_ts(seconds: float) -> str:
    """SRT 时间轴：00:00:01,500（逗号毫秒）。"""
    total_ms = max(0, round(float(seconds) * 1000))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _safe_filename(name: str) -> str:
    """Windows 文件名非法字符替换为下划线。"""
    return re.sub(r'[\/:*?"<>|]', "_", name).strip() or "未命名"


def export_transcripts(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """全部已分析集 → 逐集 SRT + 合并全剧台词 TXT，一次导出（2026-10-09 业主追加）。

    产物落 data/exports/transcripts/<剧名>/，前端 revealInFolder 直达。
    SRT 用融合转写结果（台词保护区的同源数据），放回视频旁即可被「同名 .srt
    优先」机制在下次分析时当金标准。未分析的集跳过并计数，不挡其他集。
    """
    project_id = str(params.get("project_id", ""))
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    safe_name = _safe_filename(str(project["name"]))
    out_dir = context.data_dir / "exports" / "transcripts" / safe_name
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    combined: list[str] = [f"《{project['name']}》全剧台词", ""]
    exported = 0
    skipped = 0
    for episode in episodes:
        if episode["status"] != "done":
            skipped += 1
            continue
        record = analysis_repo.get(context.conn, str(episode["id"]))
        raw = record.get("asr_segments") if record is not None else None
        try:
            segs = [AsrSegment.model_validate(item) for item in json.loads(str(raw or "[]"))]
        except (TypeError, json.JSONDecodeError, ValidationError):
            segs = []
        if not segs:
            skipped += 1
            continue
        number = int(episode["episode_number"])
        srt_lines: list[str] = []
        txt_lines: list[str] = [f"【第{number}集】"]
        for index, seg in enumerate(segs, start=1):
            srt_lines.append(str(index))
            srt_lines.append(f"{_srt_ts(seg.start)} --> {_srt_ts(seg.end)}")
            srt_lines.append(seg.text.strip())
            srt_lines.append("")
            txt_lines.append(seg.text.strip())
        srt_name = f"{_safe_filename(str(episode['name']))}.srt"
        (out_dir / srt_name).write_text("\n".join(srt_lines) + "\n", encoding="utf-8")
        files.append(srt_name)
        combined.extend(txt_lines)
        combined.append("")
        exported += 1
    txt_path = out_dir / f"{safe_name}_全剧台词.txt"
    txt_path.write_text("\n".join(combined) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "dir": str(out_dir),
        "txt_path": str(txt_path),
        "files": files,
        "exported": exported,
        "skipped": skipped,
    }


def update_asr(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """整列表替换 ASR 段（用户修正转写错误/删幻觉段）；保留下游已生成的语义结果。"""
    project_id = str(params.get("project_id", ""))
    episode_id = str(params.get("episode_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episode = episodes_repo.get(context.conn, episode_id)
    if episode is None or str(episode["project_id"]) != project_id:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"集不存在: {episode_id}")
    if episode["status"] == "analyzing":
        # 与进行中的分析并发改写会被任务随后的 update_asr_segments 覆盖——拒掉而不是让用户白改。
        raise RpcDomainError(_ERR_SEGMENT_INVALID, "该集正在分析中，请等分析完成后再修改转写")
    record = analysis_repo.get(context.conn, episode_id)
    if record is None:
        raise RpcDomainError(_ERR_NO_ANALYSIS, "该集尚无分析结果")

    raw_segments = params.get("segments")
    if not isinstance(raw_segments, list):
        raise RpcDomainError(_ERR_SEGMENT_INVALID, "segments 必须为数组")
    cleaned: list[dict[str, Any]] = []
    for item in raw_segments:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        try:
            start = float(item.get("start", 0))
            end = float(item.get("end", 0))
        except (TypeError, ValueError):
            continue
        if end <= start or not text:
            continue
        cleaned.append(
            {
                "start": start,
                "end": end,
                "text": text,
                "speaker": item.get("speaker"),
                "emotion": item.get("emotion"),
            }
        )
    analysis_repo.update_asr_segments(
        context.conn, episode_id, json.dumps(cleaned, ensure_ascii=False)
    )
    return {"ok": True, "count": len(cleaned)}


def speaker_mapping(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """角色真名映射读写（v0.2.5 2.2）：无 mapping 参数=读，带=校验后写。

    存放裁决：强项目归属数据挂 projects.settings 单键（migration 028 热词同款
    先例——全局表是跨剧泄漏源；随 project.duplicate 自动复制）。文案链消费点
    在原料装配（narration_plans 两处），audit 的残留标签判定由此变确定性。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    mapping = params.get("mapping")
    if mapping is None:
        raw = projects_repo.get_settings(context.conn, project_id).get(
            SPEAKER_MAPPING_SETTINGS_KEY
        )
        try:
            current = json.loads(str(raw)) if raw else {}
        except (TypeError, ValueError):
            current = {}
        return {"mapping": current if isinstance(current, dict) else {}}
    if not isinstance(mapping, dict):
        raise RpcDomainError(_ERR_MAPPING_INVALID, "mapping 必须是对象（角色标签 → 真名）")
    cleaned: dict[str, str] = {}
    for key, value in mapping.items():
        label = str(key).strip()
        name = str(value).strip()
        if label and name:
            cleaned[label] = name
    if len(cleaned) > _MAX_SPEAKER_MAPPING_KEYS:
        raise RpcDomainError(
            _ERR_MAPPING_INVALID,
            f"映射条目过多（上限 {_MAX_SPEAKER_MAPPING_KEYS}，约百集×多角色）",
        )
    projects_repo.update_settings(
        context.conn,
        project_id,
        {
            SPEAKER_MAPPING_SETTINGS_KEY: json.dumps(
                cleaned, ensure_ascii=False
            )
        },
    )
    return {"mapping": cleaned}


def story_bible(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """读剧集档案（无则 `present=false`），并现场判过期。

    过期由哈希现算，不由写入方声明：任何一集重分析或改人工映射，`stale` 立刻为真，
    下游据此决定「还用不用这份人设」，而不是等出片后才发现称呼对不上。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return story_bible_flow.render_for_api(story_bible_flow.status(context, project_id))


def rebuild_story_bible(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """按当前分析快照重算档案并落库（骨架层，零 LLM：名字只来自映射或标签）。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    try:
        record = story_bible_flow.rebuild(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_NO_ANALYSIS, str(exc)) from exc
    return story_bible_flow.render_for_api({**record, "present": True})


def rebuild_speakers(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """自动识别人物（业主裁定 2026-12-05：不让人工确认）。

    给已完成的集补算声纹质心 → 跨集对齐成「人」→ 自动起名写回 `speaker.mapping`。
    名字自动生效，改是可选；没证据的角色给跨集统一编号（角色1/角色2），不硬猜。

    与分析/预筛互斥：人物识别要读各集转写，转写正在被写时会认错人。已算过的集
    直接复用质心，所以这个接口可以随时重跑，代价只在新集。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    if _active_ingest_job(context, project_id) is not None:
        raise RpcDomainError(
            _ERR_ANALYSIS_BUSY, "分析与预筛在跑，等它结束后再识别人物"
        )
    done = [
        episode
        for episode in episodes_repo.list_by_project(context.conn, project_id)
        if episode["status"] == "done"
    ]
    if not done:
        raise RpcDomainError(_ERR_NO_ANALYSIS, "还没有转写完的集，识别人物无从谈起")
    job_id = context.job_store.create("speakers", ref_id=project_id)
    cancel_event = threading.Event()
    context.cancel_events[job_id] = cancel_event
    try:
        # tracked 只收 fn + *args（无 kwargs）：用零参闭包把关键字参数带进去
        context.executor.submit(
            context.notifier.tracked(
                job_id,
                lambda: speaker_identity_flow.rebuild(
                    context, project_id, job_id=job_id, cancel=cancel_event, only_missing=True
                ),
            )
        )
    except BaseException:
        context.cancel_events.pop(job_id, None)
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, "人物识别任务投递失败")
        raise
    return {"job_id": job_id}


def refine_episode(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """精修本集转写：第二通道（Fun-ASR-Nano）只清理疑似串字符/幻听的段。

    默认链路不跑第二模型——资产按需下载，只有业主手动点「精修本集」才走到这里。
    替换面由 ``refine.align_replace`` 的门禁收窄：干净段一律保留原文（实测第二
    通道会丢儿化音、抹逗号），只动含拉丁字母/杂散数字的可疑段。
    """
    project_id = str(params.get("project_id", ""))
    episode_id = str(params.get("episode_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episode = episodes_repo.get(context.conn, episode_id)
    if episode is None or str(episode["project_id"]) != project_id:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"集不存在: {episode_id}")
    if episode["status"] == "analyzing":
        raise RpcDomainError(_ERR_SEGMENT_INVALID, "该集正在分析中，等分析完成再精修")
    record = analysis_repo.get(context.conn, episode_id)
    if record is None:
        raise RpcDomainError(_ERR_NO_ANALYSIS, "该集尚无转写结果，先做分析")

    from dramaclip.infra.model_manager import downloader, nano_assets, registry

    spec = downloader.spec_by_id(_REFINE_MODEL_ID)
    if spec is None:
        raise RpcDomainError(_ERR_MODEL_NOT_FOUND, "精修模型未登记")
    models_dir = context.data_dir / "models"
    if registry.find(spec, models_dir) is None:
        raise RpcDomainError(
            _ERR_REFINE_NOT_READY,
            f"精修需要先下载 {spec.name}（{spec.size_label}）",
        )
    runtime = nano_assets.runtime_dir(context.data_dir)
    if runtime is None:
        raise RpcDomainError(
            _ERR_REFINE_NOT_READY, "精修运行时未安装（约 10MB，随模型一起下载）"
        )

    source = Path(str(episode["source_path"]))
    if not source.is_file():
        raise RpcDomainError(
            _ERR_SEGMENT_INVALID, f"源视频不在了，无法重新取音频：{source.name}"
        )

    job_id = launch_threaded_job(
        context,
        job_type="asr_refine",
        ref_id=episode_id,
        thread_prefix="asr-refine",
        work=lambda job_id, cancel: _run_refine(
            context,
            job_id,
            episode_id,
            source,
            runtime,
            models_dir / spec.placement,
            cancel,
        ),
    )
    return {"job_id": job_id}


def resync_semantic(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """仅重跑语义层（修正 ASR 后刷新冲突/高光/题材），不重转写。"""
    project_id = str(params.get("project_id", ""))
    episode_id = str(params.get("episode_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episode = episodes_repo.get(context.conn, episode_id)
    if episode is None or str(episode["project_id"]) != project_id:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"集不存在: {episode_id}")
    if analysis_repo.get(context.conn, episode_id) is None:
        raise RpcDomainError(_ERR_NO_ANALYSIS, "该集尚无分析结果")
    job_id = context.job_store.create("semantic", ref_id=episode_id)
    cancel_event = threading.Event()
    context.cancel_events[job_id] = cancel_event
    try:
        context.executor.submit(
            context.notifier.tracked(
                job_id, _run_resync, context, job_id, episode_id, cancel_event
            )
        )
    except BaseException:
        context.cancel_events.pop(job_id, None)
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, "语义重算任务投递失败")
        raise
    return {"job_id": job_id}


def results(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    summary: list[dict[str, Any]] = []
    asr_map: dict[str, list[dict[str, Any]]] = {}
    highlights_map: dict[str, list[dict[str, Any]]] = {}
    conflict_map: dict[str, list[dict[str, Any]]] = {}
    prescreen_map: dict[str, dict[str, Any]] = {}
    visual_map: dict[str, dict[str, Any]] = {}
    for episode in episodes:
        episode_id = str(episode["id"])
        prescreen = prescreen_repo.get(context.conn, episode_id)
        record = analysis_repo.get(context.conn, episode_id)
        segments = _loads_list(record["asr_segments"]) if record else []
        highlights = _loads_list(record["highlights"]) if record else []
        conflict_scores = _loads_list(record["conflict_scores"]) if record else []
        if segments:
            asr_map[episode_id] = segments
        if highlights:
            highlights_map[episode_id] = highlights
        if conflict_scores:
            conflict_map[episode_id] = conflict_scores
        if prescreen is not None:
            prescreen_map[episode_id] = prescreen
        visual = None
        if record and record["visual_track"]:
            try:
                visual = json.loads(record["visual_track"])
            except (TypeError, json.JSONDecodeError, ValueError):
                visual = None
        if isinstance(visual, dict) and visual.get("frames"):
            visual_map[episode_id] = visual
        entry: dict[str, Any] = {
            "episode_id": episode_id,
            "episode_number": episode["episode_number"],
            "status": episode["status"],
            "asr_segment_count": len(segments),
            "scene_count": _scene_count(record),
            "highlight_count": len(highlights),
            "prescreen_score": prescreen["prescreen_score"] if prescreen else None,
            "recommended": bool(prescreen["recommended"]) if prescreen else None,
        }
        genre = record["genre"] if record else None
        if genre:
            entry["genre"] = str(genre)
        peak_dbfs, clipping = _audio_peak(record)
        if clipping:
            entry["clipping"] = True
            if peak_dbfs is not None:
                entry["peak_dbfs"] = peak_dbfs
        summary.append(entry)
    return {
        "episodes": summary,
        "asr_segments": asr_map,
        "visual_tracks": visual_map,
        "highlights": highlights_map,
        "conflict_scores": conflict_map,
        "prescreen": prescreen_map,
    }


def episodes(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """集列表摘要（按集分拆批）：只回集号/状态/计数——页面首屏毫秒级。

    全量 `results` 一次性拖回全剧 ASR/高光/冲突/画面轨，50 集动辄几 MB——
    首屏只需要知道每集的基本面（多少段/多少高光/推荐与否），点开某集
    才走 `episode_detail` 拉该集详情。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    rows = episodes_repo.list_by_project(context.conn, project_id)
    summary: list[dict[str, Any]] = []
    for episode in rows:
        episode_id = str(episode["id"])
        record = analysis_repo.get(context.conn, episode_id)
        segments = _loads_list(record["asr_segments"]) if record else []
        highlights = _loads_list(record["highlights"]) if record else []
        prescreen = prescreen_repo.get(context.conn, episode_id)
        entry: dict[str, Any] = {
            "episode_id": episode_id,
            "episode_number": episode["episode_number"],
            "status": episode["status"],
            "asr_segment_count": len(segments),
            "scene_count": _scene_count(record),
            "highlight_count": len(highlights),
            "prescreen_score": prescreen["prescreen_score"] if prescreen else None,
            "recommended": bool(prescreen["recommended"]) if prescreen else None,
        }
        genre = record["genre"] if record else None
        if genre:
            entry["genre"] = str(genre)
        peak_dbfs, clipping = _audio_peak(record)
        if clipping:
            entry["clipping"] = True
            if peak_dbfs is not None:
                entry["peak_dbfs"] = peak_dbfs
        summary.append(entry)
    return {"episodes": summary}


def episode_detail(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """单集详情（按集分拆批）：ASR 台词/高光/冲突分/画面轨——点开才拉。

    只要一个集的数据，KB 级——16MB 传输上限和「全量 results 卡首屏」
    两个问题都从根上消掉。
    """
    episode_id = str(params.get("episode_id", ""))
    episode = episodes_repo.get(context.conn, episode_id)
    if episode is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"集不存在: {episode_id}")
    record = analysis_repo.get(context.conn, episode_id)
    prescreen = prescreen_repo.get(context.conn, episode_id)
    visual = None
    if record and record["visual_track"]:
        try:
            visual = json.loads(record["visual_track"])
        except (TypeError, json.JSONDecodeError, ValueError):
            visual = None
    return {
        "episode_id": episode_id,
        "asr_segments": _loads_list(record["asr_segments"]) if record else [],
        "highlights": _loads_list(record["highlights"]) if record else [],
        "conflict_scores": _loads_list(record["conflict_scores"]) if record else [],
        "prescreen": prescreen,
        "visual_track": visual if isinstance(visual, dict) and visual.get("frames") else None,
        # 本集人物表（speaker_identity_flow 落库）：没分析过为空表；坏 JSON
        # 与其它列同口径降级空表——丢的是这张卡的展示，不是整个接口。
        "characters": _loads_list(record["characters"]) if record else [],
    }


def _loads_list(raw: Any) -> list[Any]:
    """JSON 列宽容解析：一行坏数据不能炸掉整个 results RPC（与 export_transcripts
    的守卫同口径）。坏行降级为空列表——丢的是那一列的展示，不是整个接口。"""
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _scene_count(record: dict[str, Any] | None) -> int:
    if record is None or not record["scene_data"]:
        return 0
    return len(_loads_list(record["scene_data"]))


def _audio_peak(record: dict[str, Any] | None) -> tuple[float | None, bool]:
    """源音频削顶：成片限幅只能压电平，不能把平顶长回来。"""
    if record is None or not record["audio_features"]:
        return None, False
    try:
        audio = AudioFeatures.model_validate(json.loads(record["audio_features"]))
    except (json.JSONDecodeError, ValueError):
        return None, False
    return audio.peak_dbfs, audio.clipping
