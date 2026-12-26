"""analysis 投递体族：分析/语义重对齐作业体 + 并发闸。

runner 外溢第一刀自 api/analysis.py 下沉（2026-11-28，照 flows/plan_runner 同款
模式）：api 侧保留同名 re-import，RPC 调用点与 `monkeypatch.setattr(analysis_api,
...)` 形态的打桩读者不迁移；模块对象级补丁（setattr(analysis_job, ...)）随
模块本体迁 flows 后须打 flows 侧。

"""

from __future__ import annotations

import json
import threading
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines.analysis.models import (
    AsrSegment,
    AudioFeatures,
    EpisodeRawAnalysis,
    SceneInfo,
)
from dramaclip.engines.semantic import pipeline as semantic_pipeline
from dramaclip.flows.analysis_job import _run_job
from dramaclip.infra import compute_budget
from dramaclip.infra.storage.repos import analysis as analysis_repo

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


def _run_analysis_gated(
    context: AppContext,
    job_id: str,
    project_id: str,
    targets: list[dict[str, Any]],
    cancel_event: threading.Event,
    resume_strict: bool = False,
) -> None:
    """semaphore 包装：分析完成后释放并发闸。

    第 6 个位置参数由 `start` 按「是否点名选集」给出（`tracked` 只收 fn + *args）。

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
