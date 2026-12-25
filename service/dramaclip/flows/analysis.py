"""analysis 投递体族：预筛/分析/语义重对齐三个作业体 + 并发闸。

runner 外溢第一刀自 api/analysis.py 下沉（2026-11-28，照 flows/plan_runner 同款
模式）：api 侧保留同名 re-import，RPC 调用点与 `monkeypatch.setattr(analysis_api,
...)` 形态的打桩读者不迁移；模块对象级补丁（setattr(analysis_job, ...)）随
模块本体迁 flows 后须打 flows 侧。

_run_prescreen 的 then_analyze 移交走 api 注入的闭包（start 本体在 api，flows
不反向 import）——作业体与 RPC 入口解耦，闸位校验照旧走同一条 start 路径。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines.analysis import prescreen as prescreen_engine
from dramaclip.engines.analysis.models import (
    AsrSegment,
    AudioFeatures,
    EpisodeRawAnalysis,
    SceneInfo,
)
from dramaclip.engines.semantic import pipeline as semantic_pipeline
from dramaclip.flows.analysis_job import _run_job
from dramaclip.flows.analysis_signatures import _current_signature
from dramaclip.infra import compute_budget, config
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import prescreen as prescreen_repo

# 全局分析并发闸：自动按核数定槽（8 核起 2 槽；每个作业内含转写/OCR/视觉多个线程组），
# 可由 hardware.analysis_parallel 在服务启动时覆盖。容量不在请求期热伸缩——换信号量会
# 与在途 release 错配；改设置后重启服务生效（与 hardware.max_parallel_jobs 同生命周期）。
ANALYSIS_CAPACITY = compute_budget.analysis_slots()


class _AnalysisGate:
    """acquire/release 稳定代理：api 与测试长期持有同一对象，启动配置只换内部信号量。"""

    def __init__(self, capacity: int) -> None:
        self._lock = threading.Lock()
        self._sem = threading.Semaphore(capacity)
        self._capacity = capacity

    @property
    def capacity(self) -> int:
        return self._capacity

    def configure(self, capacity: int) -> None:
        # 仅在启动阶段（无在途作业）调用；直接换新闸，旧闸此后不应再有 release。
        with self._lock:
            if capacity == self._capacity:
                return
            self._sem = threading.Semaphore(capacity)
            self._capacity = capacity

    def acquire(self, *args: Any, **kwargs: Any) -> bool:
        return self._sem.acquire(*args, **kwargs)

    def release(self) -> None:
        self._sem.release()


_analysis_gate = _AnalysisGate(ANALYSIS_CAPACITY)
# 兼容旧引用名（api start 与既有测试直接 acquire/release 这个对象）。
_analysis_semaphore = _analysis_gate


def configure_analysis_gate(setting: str | int | None) -> int:
    """按 hardware.analysis_parallel 解析并配置闸容量，返回生效容量（仅启动期调用）。"""
    global ANALYSIS_CAPACITY
    capacity = compute_budget.analysis_slots(setting)
    ANALYSIS_CAPACITY = capacity
    _analysis_gate.configure(capacity)
    return capacity


def _run_prescreen(
    context: AppContext,
    job_id: str,
    project_id: str,
    targets: list[dict[str, Any]],
    cancel_event: threading.Event,
    then_analyze: bool = False,
    handoff: Callable[[list[str]], None] | None = None,
    release: bool = True,
) -> None:
    context.job_store.mark_running(job_id)
    total = len(targets)
    try:
        for index, episode in enumerate(targets):
            if cancel_event.is_set():
                context.job_store.mark_cancelled(job_id)
                return
            episode_id = str(episode["id"])
            # 分母必须上屏：43 集的预筛要跑十几分钟，只说「第 N 集 预筛中」时界面
            # 0% + 全列表「待分析」，看起来就是「43 集全进了精转」（业主实测立案）。
            context.notifier.progress(
                job_id,
                round(index / total * 100, 1),
                f"预筛 {index}/{total} · 第{episode['episode_number']}集",
            )
            result = prescreen_engine.prescreen_episode(
                Path(str(episode["source_path"])),
                context.work_dir / "prescreen" / f"{episode_id}.wav",
            )
            prescreen_repo.upsert(
                context.conn,
                episode_id,
                audio_peak_density=result["audio_peak_density"],
                scene_cut_density=result["scene_cut_density"],
                voice_activity_ratio=result["voice_activity_ratio"],
                motion_intensity=result["motion_intensity"],
                prescreen_score=result["prescreen_score"],
                # 放行与否由结尾按集序统一裁定（见下）：这里先写「不放行」，
                # 不让中途出现「按分数放行」的假状态被别的读端看见。
                recommended=False,
            )
            if episode["status"] == "done":
                context.notifier.log(
                    "warn",
                    f"第{episode['episode_number']}集 源已变更，重新预筛",
                    job_id=job_id,
                )
            signature = _current_signature(context, episode)
            if signature is not None:
                episodes_repo.set_source_signature(context.conn, episode_id, signature)
            episodes_repo.set_status(context.conn, episode_id, "prescreened")
            # 每集完成都落库：进度列此前只在 100% 写一次，运行期间恒为 0——队列页、
            # 重开后的分析页、jobs.list 三处读的都是这一列，于是整场预筛显示「0% 不动」。
            done = index + 1
            context.job_store.set_progress(
                job_id, round(done / total * 100, 1), f"预筛 {done}/{total}"
            )
            context.notifier.progress(
                job_id,
                round(done / total * 100, 1),
                f"预筛 {done}/{total} · 第{episode['episode_number']}集完成",
            )
        # 放行集由集序裁定，不由分数裁定（业主裁定 2026-12-05）：按分数挑集会在
        # 43 集里放出第 2、7、19、31 集这种断档组合，剧情连续性直接崩。预筛仍然打分
        # （分数落库、界面标注「高分」），但「谁能进精转」= 按集序连续取前 N 集，
        # N 就是「自动全量分析集数上限」——同一个数管同一件事，不立第二个旋钮。
        #
        # 排序的底表是**全项目里还没分析完的集**，不是本次 targets：
        # - 用 targets 排，补筛那一轮会把第 N+1…2N 集标成「推荐精转」（与连续前 N 打架）；
        # - 用全项目排（含 done），续扫新增集的场景会把放行集算成早已分析完的前 N 集，
        #   新集永远拿不到推荐（43 集分批导入就这么死掉过一次）。
        # 补筛那一轮 release=False：放行结论在首轮已落库，补筛只补分数。
        if release:
            limit = max(1, min(config.get_int(context.settings, "analysis.full_threshold"), 80))
            ordered = sorted(
                (
                    episode
                    for episode in episodes_repo.list_by_project(context.conn, project_id)
                    if episode["status"] != "done"
                ),
                key=lambda ep: int(ep["episode_number"]),
            )
            allowed = {str(ep["id"]) for ep in ordered[:limit]}
            for episode in targets:
                prescreen_repo.set_recommended(
                    context.conn, str(episode["id"]), str(episode["id"]) in allowed
                )
            if len(ordered) > limit:
                context.notifier.log(
                    "info",
                    f"预筛 {len(targets)} 集完成；按集序连续放行前 {len(allowed)} 集进入精转，"
                    "其余集不自动精转（可用「全部精转」补齐）",
                    job_id=job_id,
                )
        context.job_store.set_progress(job_id, 100.0, "预筛完成")
        context.notifier.progress(job_id, 100.0, "预筛完成")
        context.job_store.mark_completed(job_id)
    except Exception as exc:
        context.job_store.mark_failed(job_id, str(exc))
        context.notifier.log("error", f"预筛失败: {exc}")
    finally:
        context.cancel_events.pop(job_id, None)
    # then_analyze 的移交必须在任务终态之后、且在 mark_failed 的 except 之外：
    # start() 的失败不该回写已完成的预筛任务（对终态二次迁移会抛错逃逸）。
    if then_analyze and handoff is not None:
        try:
            recommended_ids = [
                str(episode["id"])
                for episode in targets
                if _prescreen_recommended(context, str(episode["id"]))
            ]
            if recommended_ids:
                handoff(recommended_ids)
        except Exception as exc:  # noqa: BLE001 - 移交失败如实留痕，不连坐已完成的预筛
            context.notifier.log("error", f"预筛完成但自动分析未启动: {exc}")


def _prescreen_recommended(context: AppContext, episode_id: str) -> bool:
    row = prescreen_repo.get(context.conn, episode_id)
    return bool(row and row.get("recommended"))


def _run_analysis_gated(
    context: AppContext,
    job_id: str,
    project_id: str,
    targets: list[dict[str, Any]],
    cancel_event: threading.Event,
    resume_strict: bool = False,
    then_prescreen: Callable[[], None] | None = None,
) -> None:
    """semaphore 包装：分析完成后释放并发闸。

    第 6 个位置参数由 `start` 按「是否点名选集」给出（`tracked` 只收 fn + *args）。
    第 7 个位置参数是「剩余集预筛」的移交闭包（首扫超阈值时由 `start` 递进来）：
    先出片、后补预筛分，闭包本体在 api，flows 不反向 import。

    直接作为 `notifier.tracked` 的任务体（而非返回一个待调用的闭包）：
    `tracked` 的契约是 `fn(*args)` 一步执行完，经它投递的任务必须自己跑完，
    不能在返回值里再藏一层——76600ce 把 `tracked` 从「收无参 lambda」改成
    「收 fn + *args」后，旧写法 `lambda: _analysis_gate_wrap(...)` 会因多传
    一个 job_id 直接 TypeError，分析任务在启动瞬间就崩（40 条测试转红）。
    """
    try:
        _run_job(context, job_id, project_id, targets, cancel_event, resume_strict=resume_strict)
    finally:
        _analysis_semaphore.release()
        # 移交必须在闸位释放之后、且作业已终态之后（预筛的并发闸按「同项目无
        # 进行中任务」判）：取消的分析不补预筛，用户按了停就停。
        if then_prescreen is not None and not cancel_event.is_set():
            try:
                then_prescreen()
            except Exception as exc:  # noqa: BLE001 - 补筛失败不连坐已完成的精转
                context.notifier.log("error", f"精转完成但剩余集预筛未启动: {exc}")


def _run_resync(
    context: AppContext,
    job_id: str,
    episode_id: str,
    cancel_event: threading.Event,
) -> None:
    context.job_store.mark_running(job_id)
    try:
        record = analysis_repo.get(context.conn, episode_id)
        if record is None:
            raise ValueError("分析记录已被删除")
        context.notifier.progress(job_id, 10.0, "重建第一层结果")
        raw = EpisodeRawAnalysis(
            asr_segments=[
                AsrSegment.model_validate(item) for item in json.loads(record["asr_segments"])
            ],
            scenes=[
                SceneInfo.model_validate(item) for item in json.loads(record["scene_data"] or "[]")
            ],
            audio=AudioFeatures.model_validate(json.loads(record["audio_features"] or "{}")),
        )
        if cancel_event.is_set():
            context.job_store.mark_cancelled(job_id)
            return
        context.notifier.progress(job_id, 40.0, "语义分析中")
        semantic_result = semantic_pipeline.enhance(
            raw,
            context.settings,
            trace_dir=llm_trace_dir(context),
            trace_tag=episode_id,
        )
        analysis_repo.update_semantic(
            context.conn,
            episode_id,
            conflict_scores=json.dumps([s.model_dump() for s in semantic_result.conflict_scores]),
            highlights=json.dumps([h.model_dump() for h in semantic_result.highlights]),
            genre=semantic_result.genre or None,
        )
        context.job_store.set_progress(job_id, 100.0, "语义结果已刷新")
        context.notifier.progress(job_id, 100.0, "语义结果已刷新")
        context.job_store.mark_completed(job_id)
    except Exception as exc:
        context.job_store.mark_failed(job_id, str(exc))
        context.notifier.log("error", f"语义重算失败: {exc}")
    finally:
        context.cancel_events.pop(job_id, None)
