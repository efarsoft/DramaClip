"""api.analysis：job 模式全生命周期（fake 引擎，真实落库与进度）。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.api import project as project_api
from dramaclip.engines.analysis import pipeline, subtitle_ocr
from dramaclip.engines.analysis.models import AsrSegment, AudioFeatures, OcrSegment
from dramaclip.flows import analysis_signatures
from dramaclip.infra import jobs
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest
from tests.conftest import register_job_executor


class FakeTranscriber:
    def __init__(self, delay_s: float = 0.0) -> None:
        self.delay_s = delay_s
        self.calls = 0

    @property
    def name(self) -> str:
        return "fake"

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        self.calls += 1
        if self.delay_s:
            time.sleep(self.delay_s)
        return [AsrSegment(start=0.2, end=1.0, text="测试台词")]


class Harness:
    def __init__(
        self,
        conn: sqlite3.Connection,
        work_dir: Path,
        transcriber: FakeTranscriber,
        *,
        data_dir: Path,
    ) -> None:
        self.sent: list[dict[str, Any]] = []
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.transcriber = transcriber
        register_job_executor(self.executor)
        self._futures: list[Any] = []
        # 捕获型 submit：future 完成即留存，wait_done 超时能拿到作业线程里被吞的异常
        inner_submit = self.executor.submit

        def capturing_submit(fn: Any, *args: Any, **kwargs: Any) -> Any:
            future = inner_submit(fn, *args, **kwargs)
            self._futures.append(future)
            return future

        self.executor.submit = capturing_submit  # type: ignore[method-assign]
        from types import SimpleNamespace

        prescreen_repo_stub = SimpleNamespace(get=lambda _episode_id: None)
        self.context = SimpleNamespace(
            conn=conn,
            prescreen_repo=prescreen_repo_stub,
            settings={"asr.language": "zh"},
            notifier=Notifier(self.sent.append),
            executor=self.executor,
            job_store=jobs.JobStore(conn),
            analysis_runtime=SimpleNamespace(transcriber=lambda: transcriber),
            work_dir=work_dir,
            data_dir=data_dir,
            cancel_events={},
        )
        self.router = Router()
        analysis_api.register(self.router, self.context)  # type: ignore[arg-type]
        project_api.register(self.router, self.context)  # type: ignore[arg-type]

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        response = self.router.dispatch(RpcRequest(id=method, method=method, params=params))
        if response.error is not None:
            raise AssertionError(
                f"{method} RPC 错误: [{response.error.code}] {response.error.message}"
            )
        return response.result

    def wait_done(self, job_id: str, timeout_s: float | None = None) -> dict[str, Any]:
        # 覆盖率插桩会把 jieba 首次冷导入拉长到 30s 量级（正常 <1s），任务线程还没
        # 进入落库就被诊断超时误杀。只放宽“带插桩的诊断跑”，普通门禁仍用 30s。
        if timeout_s is None:
            timeout_s = float(os.environ.get("DRAMACLIP_TEST_JOB_TIMEOUT", "30"))
        deadline = time.time() + timeout_s
        status: dict[str, Any] | None = None
        while time.time() < deadline:
            status = self.rpc("analysis.status", {"job_id": job_id})
            if status["status"] in ("completed", "failed", "cancelled"):
                return status
            time.sleep(0.05)
        import io
        import sys
        import threading
        import traceback

        dump = io.StringIO()
        dump.write(f"任务超时未完成：最后状态 {status}\n")
        dump.write(f"队列积压 {self.executor._work_queue.qsize()} 项\n")  # noqa: SLF001 - 诊断
        for future in self._futures:
            if future.done() and future.exception() is not None:
                dump.write("--- 作业线程未落库的异常 ---\n")
                dump.write("".join(traceback.format_exception(future.exception())))
        for thread_id, frame in sys._current_frames().items():  # noqa: SLF001 - 诊断
            name = next(
                (t.name for t in threading.enumerate() if t.ident == thread_id), str(thread_id)
            )
            if name == "MainThread":
                continue
            dump.write(f"--- {name} ---\n")
            traceback.print_stack(frame, file=dump)
        raise AssertionError(dump.getvalue())

    def close(self) -> None:
        self.executor.shutdown(wait=True)


@pytest.fixture
def harness(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Harness]:
    # OCR 全局桩：analysis 单元测试只验落库与进度语义，不跑真识别
    # （v6 引擎模型加载+推理把任务拖过 wait_done 窗口；OCR 语义有自己的测试文件）。
    monkeypatch.setattr(subtitle_ocr, "extract_subtitles", _no_ocr_extract)
    instance = Harness(memory_db, tmp_path / "work", FakeTranscriber(), data_dir=tmp_path)
    yield instance
    instance.close()


def _no_ocr_extract(*_a: Any, **_k: Any) -> Any:
    """OCR 桩：单元测试不跑真识别（v6 模型加载+推理超出任务等待窗口）。"""
    return ([], None, None)


def _make_project(harness: Harness, tmp_path: Path, sample_video: Path, copies: int = 2) -> str:
    for number in range(1, copies + 1):
        shutil.copy(sample_video, tmp_path / f"ep{number}.mp4")
    project = harness.rpc("project.create", {"name": "p", "source_path": str(tmp_path)})
    harness.rpc("project.scan_episodes", {"project_id": project["id"]})
    return str(project["id"])


def test_start_completes_and_persists(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    project_id = _make_project(harness, tmp_path, sample_video)
    result = harness.rpc("analysis.start", {"project_id": project_id})
    status = harness.wait_done(str(result["job_id"]))

    assert status["status"] == "completed"
    assert status["progress"] == 100.0
    results = harness.rpc("analysis.results", {"project_id": project_id})
    assert [ep["status"] for ep in results["episodes"]] == ["done", "done"]
    assert all(ep["asr_segment_count"] == 1 for ep in results["episodes"])
    episode_id = results["episodes"][0]["episode_id"]
    assert results["asr_segments"][episode_id][0]["text"] == "测试台词"
    progresses = [m for m in harness.sent if m["method"] == "progress.update"]
    # 终态满进度以 status.progress == 100 与 completed 状态为准（上面已断言）；
    # 过程通知在收尾增强阶段（人物识别/故事线候选）结束，非终态不保证报满，且经
    # 节流合并，因此这里只要求确有进度通知，不再把最后一条过程帧钉成 100。
    assert progresses

    # P5-2 接线：单集指标必须真的落盘，且只带阶段/时长，不带台词正文
    metrics_file = tmp_path / "logs" / "metrics.jsonl"
    rows = [json.loads(line) for line in metrics_file.read_text(encoding="utf-8").splitlines()]
    episodes = [row for row in rows if row["event"] == "analysis_episode"]
    assert len(episodes) == 2
    assert set(episodes[0]["stages"]) == {
        "转写/场景/音频",
        "抽音频",
        "人声分离",
        "ASR转写",
        "场景检测",
        "音频特征",
        "字幕OCR融合",
        "拼图",
        "画面理解",
        "转写精炼",
        "语义层",
    }
    refine_rows = [row for row in rows if row["event"] == "llm_refine"]
    assert len(refine_rows) == 2, "每集精炼阶段（含未配置回退）都应落一条指标"
    refine_keys = {
        "outcome", "wall_s", "segments", "attempts", "guard_repairs", "error_class"
    }
    for row in refine_rows:
        assert refine_keys <= set(row)
        assert row["outcome"] in {
            "applied", "failed", "disabled", "empty", "bad_alignment", "circuit_open"
        }

    semantic_rows = [row for row in rows if row["event"] == "semantic_batch"]
    assert len(semantic_rows) == 2, "每集语义层都应落一条批次指标"
    semantic_keys = {
        "wall_s",
        "llm_calls",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "usage_estimated",
        "conflicts",
        "highlights",
        "genre_present",
        "conflict_error",
        "genre_error",
    }
    for row in semantic_rows:
        assert semantic_keys <= set(row)
        assert row["wall_s"] >= 0
        assert isinstance(row["conflict_error"], str)
        assert isinstance(row["genre_error"], str)

    assert "测试台词" not in metrics_file.read_text(encoding="utf-8")


def test_failed_engine_marks_episode_only(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """引擎级配置错（每集同因倒下）：集逐个标 failed，任务判 failed 且明细入任务行。

    全败不再是 completed——绿色「完成」配两集 failed 是把错误配置伪装成成功
    （2026-10-24 客户「分析失败没细节」审计裁决）。逐集失败不中断其余集的
    语义保持不变（部分失败场景见 test_analysis_resilience）。
    """
    project_id = _make_project(harness, tmp_path, sample_video)

    def exploding_transcriber() -> FakeTranscriber:
        raise RuntimeError("引擎炸了")

    harness.context.analysis_runtime.transcriber = exploding_transcriber
    result = harness.rpc("analysis.start", {"project_id": project_id})
    status = harness.wait_done(str(result["job_id"]))

    assert status["status"] == "failed"
    assert "全部 2 集分析失败" in str(status["error"])
    assert "引擎炸了" in str(status["error"])
    results = harness.rpc("analysis.results", {"project_id": project_id})
    assert [ep["status"] for ep in results["episodes"]] == ["failed", "failed"]
    assert all(ep["asr_segment_count"] == 0 for ep in results["episodes"])


def test_cancel_between_episodes(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    instance = Harness(
        memory_db, tmp_path / "work", FakeTranscriber(delay_s=0.8), data_dir=tmp_path
    )
    try:
        project_id = _make_project(instance, tmp_path, sample_video, copies=3)
        result = instance.rpc("analysis.start", {"project_id": project_id})
        time.sleep(0.2)
        instance.rpc("analysis.cancel", {"job_id": result["job_id"]})
        status = instance.wait_done(str(result["job_id"]))
        assert status["status"] == "cancelled"
    finally:
        instance.close()


def test_start_marks_targets_analyzing_immediately(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """受理即标 analyzing：前置挖掘阶段集状态不得冻结旧值（用户可见「点了没反应」）。"""
    monkeypatch.setattr(subtitle_ocr, "extract_subtitles", _no_ocr_extract)
    instance = Harness(
        memory_db, tmp_path / "work", FakeTranscriber(delay_s=1.0), data_dir=tmp_path
    )
    try:
        project_id = _make_project(instance, tmp_path, sample_video)
        result = instance.rpc("analysis.start", {"project_id": project_id})
        # 不等完成：start 返回时（任务受理瞬间）目标集必须已全部 analyzing
        episodes = episodes_repo.list_by_project(memory_db, project_id)
        assert [ep["status"] for ep in episodes] == ["analyzing", "analyzing"]
        status = instance.wait_done(str(result["job_id"]))
        assert status["status"] == "completed"
    finally:
        instance.close()


def test_cancel_restores_unprocessed_episodes(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """取消后没轮到的集回滚入队前状态，不滞留 analyzing（否则界面永久「分析中」）。"""
    instance = Harness(
        memory_db, tmp_path / "work", FakeTranscriber(delay_s=0.8), data_dir=tmp_path
    )
    try:
        project_id = _make_project(instance, tmp_path, sample_video, copies=3)
        episodes = episodes_repo.list_by_project(memory_db, project_id)
        third_id = str(episodes[2]["id"])
        # 制造失败残留：第 3 集曾是 failed，重新入队后被取消 → 应回滚 failed 而非 pending
        episodes_repo.set_status(memory_db, third_id, "failed")
        result = instance.rpc("analysis.start", {"project_id": project_id})
        time.sleep(0.2)
        instance.rpc("analysis.cancel", {"job_id": result["job_id"]})
        status = instance.wait_done(str(result["job_id"]))
        assert status["status"] == "cancelled"
        # 回滚落库与 cancelled 状态写库不同步（flaky 三轮两现）：短轮询等回滚到位，
        # 超时仍不到位才是真失败——固定 sleep 抢跑会在 Windows 调度下随机失败
        deadline = time.monotonic() + 2.0
        by_id: dict[str, str] = {}
        while time.monotonic() < deadline:
            after = episodes_repo.list_by_project(memory_db, project_id)
            by_id = {str(ep["id"]): ep["status"] for ep in after}
            if by_id[third_id] == "failed" and "analyzing" not in by_id.values():
                break
            time.sleep(0.05)
        assert by_id[third_id] == "failed", "未处理集应回滚为入队前状态"
        assert "analyzing" not in by_id.values(), "取消后不得有集滞留 analyzing"
    finally:
        instance.close()


def test_mining_phase_reports_progress(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """全剧热词挖掘阶段必须有进度播报——此前该阶段数分钟任务标签纹丝不动。"""
    project_id = _make_project(harness, tmp_path, sample_video)
    result = harness.rpc("analysis.start", {"project_id": project_id})
    status = harness.wait_done(str(result["job_id"]))
    assert status["status"] == "completed"
    mining = [
        m
        for m in harness.sent
        if m["method"] == "progress.update" and "热词挖掘" in str(m["params"]["message"])
    ]
    assert mining, "挖掘阶段应逐集播报 progress.update"


def test_start_rejects_unknown_project(harness: Harness) -> None:
    response = harness.router.dispatch(
        RpcRequest(id=1, method="analysis.start", params={"project_id": "nope"})
    )
    assert response.error is not None and response.error.code == -32101


def _analyzed_project(harness: Harness, tmp_path: Path, sample_video: Path) -> tuple[str, str]:
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    result = harness.rpc("analysis.start", {"project_id": project_id})
    status = harness.wait_done(str(result["job_id"]))
    assert status["status"] == "completed"
    results = harness.rpc("analysis.results", {"project_id": project_id})
    episode_id = str(results["episodes"][0]["episode_id"])
    return project_id, episode_id


def test_update_asr_replaces_and_keeps_semantics(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id, episode_id = _analyzed_project(harness, tmp_path, sample_video)
    before = analysis_repo.get(memory_db, episode_id)
    assert before is not None

    result = harness.rpc(
        "analysis.update_asr",
        {
            "project_id": project_id,
            "episode_id": episode_id,
            "segments": [
                {"start": 0.5, "end": 2.5, "text": " 修正后的台词 ", "speaker": "主角"},
                {"start": 5.0, "end": 3.0, "text": "时间倒置应被过滤"},
                {"start": 6.0, "end": 7.0, "text": "   "},
            ],
        },
    )
    assert result == {"ok": True, "count": 1}

    after = analysis_repo.get(memory_db, episode_id)
    assert after is not None
    segments = json.loads(after["asr_segments"])
    assert [(seg["start"], seg["text"], seg["speaker"]) for seg in segments] == [
        (0.5, "修正后的台词", "主角")
    ]
    assert after["scene_data"] == before["scene_data"], "语义/场景结果必须保留"
    assert after["highlights"] == before["highlights"]


def test_update_asr_rejects_missing_analysis(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="analysis.update_asr",
            params={
                "project_id": project_id,
                "episode_id": episode_id,
                "segments": [],
            },
        )
    )
    assert response.error is not None and response.error.code == -32203


def test_update_asr_rejects_foreign_episode(
    harness: Harness, tmp_path: Path, sample_video: Path
) -> None:
    project_id, episode_id = _analyzed_project(harness, tmp_path, sample_video)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="analysis.update_asr",
            params={"project_id": project_id, "episode_id": "nope", "segments": []},
        )
    )
    assert response.error is not None and response.error.code == -32101
    assert project_id and episode_id


def test_resync_semantic_refreshes_without_touching_asr(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id, episode_id = _analyzed_project(harness, tmp_path, sample_video)
    harness.rpc(
        "analysis.update_asr",
        {
            "project_id": project_id,
            "episode_id": episode_id,
            "segments": [{"start": 0.2, "end": 1.0, "text": "修正后的台词"}],
        },
    )
    result = harness.rpc(
        "analysis.resync_semantic", {"project_id": project_id, "episode_id": episode_id}
    )
    status = harness.wait_done(str(result["job_id"]))
    assert status["status"] == "completed"

    record = analysis_repo.get(memory_db, episode_id)
    assert record is not None
    assert json.loads(record["asr_segments"])[0]["text"] == "修正后的台词"
    assert isinstance(json.loads(record["conflict_scores"]), list)
    progresses = [m for m in harness.sent if m["method"] == "progress.update"]
    assert progresses[-1]["params"]["percent"] == 100.0


def test_resync_semantic_rejects_missing_analysis(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="analysis.resync_semantic",
            params={"project_id": project_id, "episode_id": episode_id},
        )
    )
    assert response.error is not None and response.error.code == -32203


def test_start_reanalyzes_stale_analyzing_episode(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """崩溃残留的 analyzing 集（无分析数据）必须被下次分析重跑，而不是被跳过。"""
    project_id = _make_project(harness, tmp_path, sample_video)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    harness.wait_done(str(first["job_id"]))
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    stale = episodes[0]
    memory_db.execute("DELETE FROM episode_analysis WHERE episode_id = ?", (stale["id"],))
    memory_db.execute("UPDATE episodes SET status = 'analyzing' WHERE id = ?", (stale["id"],))
    memory_db.commit()

    second = harness.rpc("analysis.start", {"project_id": project_id})
    status = harness.wait_done(str(second["job_id"]))

    assert status["status"] == "completed"
    refreshed = episodes_repo.list_by_project(memory_db, project_id)
    assert all(ep["status"] == "done" for ep in refreshed)


def test_scan_at_or_below_threshold_autostarts_analysis(
    harness: Harness,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """≤N 集导入扫完即交全量分析，不用人点「批量分析」。"""
    harness.context.settings["analysis.full_threshold"] = "15"
    project_id = _make_project(harness, tmp_path, sample_video, copies=2)
    jobs = [
        job
        for job in harness.context.job_store.list_recent()
        if job["type"] == "analysis" and job["ref_id"] == project_id
    ]
    assert len(jobs) == 1, "扫集后应自动提交 analysis 任务"
    status = harness.wait_done(str(jobs[0]["id"]))
    assert status["status"] == "completed"
    results = harness.rpc("analysis.results", {"project_id": project_id})
    assert [ep["status"] for ep in results["episodes"]] == ["done", "done"]


def test_scan_above_threshold_prescreens_then_analyzes_recommended(
    harness: Harness, tmp_path: Path, sample_video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """>N 集先预筛，入选的再全量分析。"""
    harness.context.settings["analysis.full_threshold"] = "1"

    def fake_prescreen(video_path: Path, wav_path: Path) -> dict[str, float]:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(b"")
        return {
            "audio_peak_density": 1.0,
            "scene_cut_density": 1.0,
            "voice_activity_ratio": 1.0,
            "motion_intensity": 1.0,
            "prescreen_score": 90.0,
        }

    monkeypatch.setattr(analysis_api.prescreen_engine, "prescreen_episode", fake_prescreen)
    project_id = _make_project(harness, tmp_path, sample_video, copies=2)
    prescreen_jobs = [
        job
        for job in harness.context.job_store.list_recent()
        if job["type"] == "prescreen" and job["ref_id"] == project_id
    ]
    assert len(prescreen_jobs) == 1, "超阈值应先预筛而不是直接全量"
    harness.wait_done(str(prescreen_jobs[0]["id"]))
    deadline = time.time() + 30.0
    analysis_jobs: list[dict[str, Any]] = []
    while time.time() < deadline:
        analysis_jobs = [
            job
            for job in harness.context.job_store.list_recent()
            if job["type"] == "analysis" and job["ref_id"] == project_id
        ]
        if analysis_jobs:
            break
        time.sleep(0.05)
    assert analysis_jobs, "预筛入选后应自动开全量分析"
    status = harness.wait_done(str(analysis_jobs[0]["id"]))
    assert status["status"] == "completed"


def test_prescreen_releases_contiguous_prefix_not_top_scores(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """先精转「按集序连续前 N」，剩余集等这批转完再补筛。

    两条一起守：
    1) 放行集由集序裁定，不按分数跳集（业主裁定 2026-12-05：断档集剧情会崩）。
       这里造「后面几集分更高」的局面，若按分数放行就会放出第 4/5 集。
    2) 全量预筛不再挡在精转前面：首轮只筛前 N 集，筛完立刻开转，剩下的分数
       排在这批分析之后补——43 集时为这一项省十几分钟空等。
    """
    harness.context.settings["analysis.full_threshold"] = "2"
    scores = {1: 40.0, 2: 41.0, 3: 42.0, 4: 99.0, 5: 99.5}

    def fake_prescreen(video_path: Path, wav_path: Path) -> dict[str, float]:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(b"")
        stem = video_path.name.split(".")[0]
        number = int("".join(ch for ch in stem if ch.isdigit()) or "0")
        return {
            "audio_peak_density": 1.0,
            "scene_cut_density": 1.0,
            "voice_activity_ratio": 1.0,
            "motion_intensity": 1.0,
            "prescreen_score": scores.get(number, 50.0),
        }

    monkeypatch.setattr(analysis_api.prescreen_engine, "prescreen_episode", fake_prescreen)

    def _jobs(kind: str) -> list[dict[str, Any]]:
        return [
            job
            for job in harness.context.job_store.list_recent()
            if job["type"] == kind and job["ref_id"] == project_id
        ]

    def _wait_for(kind: str, *, skip: int = 0) -> dict[str, Any]:
        deadline = time.time() + 30.0
        while time.time() < deadline:
            jobs = _jobs(kind)
            if len(jobs) > skip:
                return jobs[skip]
            time.sleep(0.05)
        raise AssertionError(f"{kind} 任务未在 30s 内出现")

    from dramaclip.infra.storage.repos import prescreen as prescreen_repo

    project_id = _make_project(harness, tmp_path, sample_video, copies=5)
    first = _wait_for("prescreen")
    harness.wait_done(str(first["id"]))

    rows = {
        int(episode["episode_number"]): str(episode["id"])
        for episode in episodes_repo.list_by_project(memory_db, project_id)
    }
    assert prescreen_repo.get(memory_db, rows[3]) is None, "首轮只筛前 N 集：第 3 集不该有预筛记录"
    flags_head = {
        number: prescreen_repo.get(memory_db, rows[number])["recommended"] for number in (1, 2)
    }
    assert flags_head == {1: 1, 2: 1}, "首轮筛的就是放行集"

    analysis_job = _wait_for("analysis")
    assert harness.wait_done(str(analysis_job["id"]))["status"] == "completed"

    # 补筛在分析完成后的移交里入队，可能按集拆成多个作业并受同项目预筛闸排队；
    # 只等“第二个 prescreen 作业”完成时，后几集可能尚未 upsert（高负载偶发 None）。
    # 轮询等待最终业务状态收敛再精确断言；若真有集始终没补筛，超时后下面照样失败。
    final: dict[int, str] = {}
    deadline = time.time() + 30.0
    while time.time() < deadline:
        ready = all(
            prescreen_repo.get(memory_db, episode_id) is not None
            for episode_id in rows.values()
        )
        final = {
            int(ep["episode_number"]): ep["status"]
            for ep in episodes_repo.list_by_project(memory_db, project_id)
        }
        if ready and final == {
            1: "done",
            2: "done",
            3: "prescreened",
            4: "prescreened",
            5: "prescreened",
        }:
            break
        time.sleep(0.1)

    flags = {
        number: prescreen_repo.get(memory_db, episode_id)["recommended"]
        for number, episode_id in rows.items()
    }
    assert flags == {1: 1, 2: 1, 3: 0, 4: 0, 5: 0}, "补筛不能让后几集变成「推荐精转」"

    assert final == {
        1: "done",
        2: "done",
        3: "prescreened",
        4: "prescreened",
        5: "prescreened",
    }


def test_prescreen_release_settles_on_first_unanalyzed_episodes_and_stays_put(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """续扫新增集：放行集从「第一个没分析完的集」数起，补筛不许改写放行结论。

    两处曾经的坑，一起钉住：
    1) 放行集若按「全项目含 done 的前 N 集」算，43 集分批导入时前 N 集早已分析完，
       新导入的集永远拿不到推荐 → 预筛跑完却不开转。所以底表是「还没分析完的集」。
    2) 补筛那一轮若再算一次放行集，会把第 N+1…2N 集标成「推荐精转」，与「按集序
       连续前 N」打架。所以补筛 release=False，只补分数。
    """
    def fake_prescreen(video_path: Path, wav_path: Path) -> dict[str, float]:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(b"")
        return {
            "audio_peak_density": 1.0,
            "scene_cut_density": 1.0,
            "voice_activity_ratio": 1.0,
            "motion_intensity": 1.0,
            "prescreen_score": 90.0,
        }

    monkeypatch.setattr(analysis_api.prescreen_engine, "prescreen_episode", fake_prescreen)
    # 先建项目再改阈值：阈值带上去的话扫集当场就会自己开一轮预筛，挡住手动这一轮
    project_id = _make_project(harness, tmp_path, sample_video, copies=5)
    harness.context.settings["analysis.full_threshold"] = "2"
    rows = {
        int(episode["episode_number"]): str(episode["id"])
        for episode in episodes_repo.list_by_project(memory_db, project_id)
    }
    # 第 1、2 集是上一批导入的、已经分析完的集
    for number in (1, 2):
        episodes_repo.set_status(memory_db, rows[number], "done")

    from dramaclip.infra.storage.repos import prescreen as prescreen_repo

    first = harness.rpc(
        "analysis.prescreen",
        {"project_id": project_id, "episode_ids": [rows[3], rows[4]]},
    )
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    assert prescreen_repo.get(memory_db, rows[3])["recommended"] == 1
    assert prescreen_repo.get(memory_db, rows[4])["recommended"] == 1

    rest = harness.rpc(
        "analysis.prescreen",
        {"project_id": project_id, "episode_ids": [rows[5]], "release": False},
    )
    assert harness.wait_done(str(rest["job_id"]))["status"] == "completed"
    flags = {
        number: prescreen_repo.get(memory_db, episode_id)["recommended"]
        for number, episode_id in rows.items()
        if prescreen_repo.get(memory_db, episode_id) is not None
    }
    assert flags == {3: 1, 4: 1, 5: 0}, "补筛只补分数，不改放行结论"


def test_scan_without_threshold_setting_does_not_autostart(
    harness: Harness, tmp_path: Path, sample_video: Path
) -> None:
    """测试夹具不带 analysis.full_threshold 时保持原行为：扫集不等于分析。"""
    assert "analysis.full_threshold" not in harness.context.settings
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    jobs = [job for job in harness.context.job_store.list_recent() if job["ref_id"] == project_id]
    assert jobs == []


def test_start_blocks_before_queueing_when_asr_model_missing(
    harness: Harness, tmp_path: Path, sample_video: Path
) -> None:
    """识别模型没下载：投递前挡住（-32209），不建 job、不把集标成 analyzing。

    新用户第一次扫集就是这个形态：默认档位的权重还在引擎中心没下载。规则是
    「一条可执行的指引」，不是「8 集排队跑完再刷 8 条失败」。
    """
    harness.context.settings["asr.engine"] = "audiocpp"
    project_id = _make_project(harness, tmp_path, sample_video, copies=2)

    response = harness.router.dispatch(
        RpcRequest(
            id=1, method="analysis.start", params={"project_id": project_id}
        )
    )

    assert response.error is not None
    assert response.error.code == -32209
    assert "引擎中心" in response.error.message
    assert "MOSS" in response.error.message
    assert [
        job for job in harness.context.job_store.list_recent() if job["type"] == "analysis"
    ] == []
    statuses = {
        ep["status"] for ep in episodes_repo.list_by_project(harness.context.conn, project_id)
    }
    assert statuses == {"pending"}, "被挡住时集状态不该被改成 analyzing"


def test_scan_without_asr_model_logs_one_guidance_instead_of_autostarting(
    harness: Harness, tmp_path: Path, sample_video: Path
) -> None:
    """扫集后缺模型：不投作业，只留一条指向引擎中心的 warn（不是静默跳过）。"""
    harness.context.settings["analysis.full_threshold"] = "15"
    harness.context.settings["asr.engine"] = "audiocpp"
    project_id = _make_project(harness, tmp_path, sample_video, copies=2)

    assert [
        job for job in harness.context.job_store.list_recent() if job["ref_id"] == project_id
    ] == [], "缺模型时不该投任何作业"
    warnings = [
        msg["params"]["message"]
        for msg in harness.sent
        if msg["method"] == "log.append" and msg["params"]["level"] == "warn"
    ]
    assert any("引擎中心" in message and "没有自动开始分析" in message for message in warnings), (
        f"必须留下一条可执行指引，实得 {warnings}"
    )


def test_results_sets_clipping_when_audio_features_clip(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """源音频削顶：results 透出 clipping + peak_dbfs，不跑 ASR。"""
    from types import SimpleNamespace

    project_id = str(projects_repo.create(memory_db, "削顶剧", str(tmp_path))["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [
            {
                "episode_number": 1,
                "source_path": str(tmp_path / "ep1.mp4"),
                "duration": 3.0,
                "name": "ep1",
            }
        ],
    )
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments="[]",
        scene_data="[]",
        audio_features=AudioFeatures(clipping=True, peak_dbfs=0.0).model_dump_json(),
    )
    payload = analysis_api.results(SimpleNamespace(conn=memory_db), {"project_id": project_id})
    entry = payload["episodes"][0]
    assert entry["clipping"] is True
    assert entry["peak_dbfs"] == 0.0


# ── B8：源签名失效判定（防「源换了还静默用旧 ASR」）───────────────────────────


def _force_mtime(path: Path, seconds: int = 1_800_000_000) -> None:
    os.utime(path, ns=(seconds * 10**9, seconds * 10**9))


def _expected_signature(harness: Harness, source: Path) -> str | None:
    base = pipeline.source_signature(
        source, ocr_channel=analysis_signatures._ocr_channel_available(harness.context)
    )
    if base is None:
        return None
    # 语义 stamp 与画面 stamp 拼尾：LLM 模型/提示词失配重跑语义；画面档位失配补跑画面理解
    return (
        f"{base}|{analysis_signatures._llm_stamp(harness.context.settings)}"
        f"|{analysis_signatures._vision_stamp(harness.context.settings)}"
    )


def test_changed_source_forces_reanalysis_of_done_episode(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """done 集源被换（同路径不同 mtime/size）→ 强制重分析 + 新签名落库 + 留痕。"""
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert episode["status"] == "done"
    source = Path(str(episode["source_path"]))
    stored = episode["source_signature"]
    assert stored == _expected_signature(harness, source), "分析成功后应落库源签名"
    calls_before = harness.transcriber.calls

    _force_mtime(source)  # 源被替换：同路径，mtime 变
    second = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"

    refreshed = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert refreshed["status"] == "done"
    assert harness.transcriber.calls > calls_before, "源变更后必须真实重转写，不得静默用旧结果"
    assert refreshed["source_signature"] != stored
    assert refreshed["source_signature"] == _expected_signature(harness, source), "新签名落库"
    logs = [m["params"]["message"] for m in harness.sent if m["method"] == "log.append"]
    assert any("源已变更" in message for message in logs), "源变更重分析必须留痕"


def test_unchanged_source_keeps_done_episode_skipped(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """源不变 → 签名一致 → done 集照旧跳过（现有行为不变）。"""
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    harness.wait_done(str(first["job_id"]))
    calls_before = harness.transcriber.calls

    response = harness.router.dispatch(
        RpcRequest(id=1, method="analysis.start", params={"project_id": project_id})
    )
    assert response.error is not None and response.error.code == -32202, "源不变的 done 集应被跳过"
    response = harness.router.dispatch(
        RpcRequest(id=1, method="analysis.prescreen", params={"project_id": project_id})
    )
    assert response.error is not None and response.error.code == -32202
    assert harness.transcriber.calls == calls_before


def test_null_signature_done_episode_is_reanalyzed(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """旧库升级：done 集签名为 NULL → 首次判定视为需分析，重跑后签名补齐。"""
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    harness.wait_done(str(first["job_id"]))
    memory_db.execute("UPDATE episodes SET source_signature = NULL")
    memory_db.commit()
    calls_before = harness.transcriber.calls

    second = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"
    assert harness.transcriber.calls > calls_before, "空签名（旧库首次）必须视为需分析"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert episode["status"] == "done"
    assert episode["source_signature"] == _expected_signature(
        harness, Path(str(episode["source_path"]))
    )


def test_ocr_capability_change_invalidates_done_episode(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """降级路径：OCR 通道不可用 → 纯 ASR 产物打降级留痕；依赖就绪后签名失配强制重算。"""
    monkeypatch.setattr(analysis_signatures, "_ocr_channel_available", lambda _context: False)
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    source = Path(str(episode["source_path"]))
    _base = pipeline.source_signature(source, ocr_channel=False)
    _stamp = analysis_signatures._llm_stamp(harness.context.settings)
    _vision = analysis_signatures._vision_stamp(harness.context.settings)
    assert episode["source_signature"] == f"{_base}|{_stamp}|{_vision}"
    logs = [m["params"]["message"] for m in harness.sent if m["method"] == "log.append"]
    assert any("降级" in message for message in logs), "降级产物必须打标留痕"
    calls_before = harness.transcriber.calls

    monkeypatch.setattr(analysis_signatures, "_ocr_channel_available", lambda _context: True)
    second = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"
    assert harness.transcriber.calls > calls_before, "OCR 就绪后纯 ASR 降级产物必须重算"
    refreshed = episodes_repo.list_by_project(memory_db, project_id)[0]
    _base2 = pipeline.source_signature(source, ocr_channel=True)
    assert refreshed["source_signature"] == f"{_base2}|{_stamp}|{_vision}"


def test_prescreen_repcreens_done_episode_with_changed_source(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """done 集源被换 → prescreen 也纳入重筛（预筛产物同样由源派生）。"""
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    harness.wait_done(str(first["job_id"]))
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    source = Path(str(episode["source_path"]))
    _force_mtime(source)

    def fake_prescreen(video_path: Path, wav_path: Path) -> dict[str, float]:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(b"")
        return {
            "audio_peak_density": 1.0,
            "scene_cut_density": 1.0,
            "voice_activity_ratio": 1.0,
            "motion_intensity": 1.0,
            "prescreen_score": 90.0,
        }

    monkeypatch.setattr(analysis_api.prescreen_engine, "prescreen_episode", fake_prescreen)
    result = harness.rpc("analysis.prescreen", {"project_id": project_id})
    assert harness.wait_done(str(result["job_id"]))["status"] == "completed"
    refreshed = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert refreshed["status"] == "prescreened", "源变更的 done 集应被重新预筛"
    assert refreshed["source_signature"] == _expected_signature(harness, source)


def test_prescreen_persists_per_episode_progress_and_status_reports_job_type(
    harness: Harness,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """预筛进度必须逐集落库，且 status 要能回作业类型。

    此前 `_run_prescreen` 只在 100% 写一次进度：43 集的预筛跑十几分钟，队列页与
    分析页读的都是 jobs.progress，于是整场停在 0%，配上全列表「待分析」被业主读成
    「自动全量分析集数上限失效、43 集全进了精转」。分母（x/43）也必须进 label。
    """

    def fake_prescreen(video_path: Path, wav_path: Path) -> dict[str, float]:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(b"")
        return {
            "audio_peak_density": 1.0,
            "scene_cut_density": 1.0,
            "voice_activity_ratio": 1.0,
            "motion_intensity": 1.0,
            "prescreen_score": 90.0,
        }

    project_id = _make_project(harness, tmp_path, sample_video)
    monkeypatch.setattr(analysis_api.prescreen_engine, "prescreen_episode", fake_prescreen)
    store = harness.context.job_store
    seen: list[tuple[float, str | None]] = []
    original = store.set_progress

    def spy(job_id: str, percent: float, label: str | None = None) -> None:
        seen.append((percent, label))
        original(job_id, percent, label)

    monkeypatch.setattr(store, "set_progress", spy)
    result = harness.rpc("analysis.prescreen", {"project_id": project_id})
    status = harness.wait_done(str(result["job_id"]))

    assert status["job_type"] == "prescreen"
    assert (50.0, "预筛 1/2") in seen, "逐集落库：第 1 集完成时进度就该动"
    assert (100.0, "预筛完成") in seen


# ── A2：源硬字幕带落库（避让数据链：探测 → episode_analysis.subtitle_band）──────


def test_detected_subtitle_band_is_persisted(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """extract_subtitles 回传的 band 必须落库，不能用完即弃。"""

    def fake_extract(*_a: Any, **_k: Any) -> Any:
        return ([], (0.76, 0.9), [(0.76, 0.82)])

    monkeypatch.setattr(subtitle_ocr, "extract_subtitles", fake_extract)
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    record = analysis_repo.get(memory_db, episode_id)
    assert record is not None
    stored = json.loads(str(record["subtitle_band"]))
    assert stored["band"] == [0.76, 0.9], "band 落库"
    assert stored["lines"] == [[0.76, 0.82]], "行框落库（逐行擦除用）"


def test_ocr_import_error_leaves_band_null_and_does_not_crash(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """降级不可见：rapidocr 未装（ImportError）→ 分析照常完成，band 落 NULL。"""

    def fake_extract(*_a: Any, **_k: Any) -> Any:
        raise ImportError("rapidocr")

    monkeypatch.setattr(subtitle_ocr, "extract_subtitles", fake_extract)
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    record = analysis_repo.get(memory_db, episode_id)
    assert record is not None and record["subtitle_band"] is None


# ── 跨轮缓存按引擎代际判新旧（换代即失效，新引擎读数不被缓存吞掉）──────────────


def _fake_extract(engine_tag: str | None, calls: list[int]) -> Any:
    def fake(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        return (
            [OcrSegment(start=1.0, end=2.0, text="测试字幕", conf=0.9, engine=engine_tag)],
            (0.76, 0.9),
            [(0.76, 0.82)],
        )

    return fake


def test_ocr_cache_invalidated_when_engine_generation_changes(
    harness: Harness,
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """存量条目缺 engine 标记（旧代际产物）→ 跨轮缓存不复用，重挖打上新代际。"""
    calls: list[int] = []
    monkeypatch.setattr(subtitle_ocr, "extract_subtitles", _fake_extract(None, calls))
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    stored = json.loads(str(analysis_repo.get(memory_db, episode_id)["ocr_segments"]))
    assert all("engine" not in bar or bar["engine"] is None for bar in stored)

    monkeypatch.setattr(
        subtitle_ocr,
        "extract_subtitles",
        _fake_extract(subtitle_ocr.ENGINE_TAG, calls),
    )
    second = harness.rpc("analysis.start", {"project_id": project_id, "episode_ids": [episode_id]})
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"
    assert len(calls) == 2, "旧代际缓存必须失效重挖"
    stored = json.loads(str(analysis_repo.get(memory_db, episode_id)["ocr_segments"]))
    assert all(bar["engine"] == subtitle_ocr.ENGINE_TAG for bar in stored)

    third = harness.rpc("analysis.start", {"project_id": project_id, "episode_ids": [episode_id]})
    assert harness.wait_done(str(third["job_id"]))["status"] == "completed"
    assert len(calls) == 2, "同代际产物命中缓存，不重挖"


def test_llm_model_change_keeps_raw_and_reruns_semantic(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """换 LLM 模型（源不变）→ done 集只重跑语义层：转写/OCR/场景/拼图保留。

    B8 签名拆分（2026-11-26）：语义 stamp 失配此前连坐第一层——换模型会把
    ASR/OCR/场景/拼图/视觉全部陪跑一遍（注释承诺保留，代码没兑现）。
    """
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    source = Path(str(episode["source_path"]))
    stored = episode["source_signature"]
    assert stored == _expected_signature(harness, source)
    calls_before = harness.transcriber.calls

    harness.context.settings["llm.model"] = "changed-model"
    second = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"

    refreshed = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert refreshed["status"] == "done"
    assert harness.transcriber.calls == calls_before, "换 LLM 不许重跑转写：贵步骤跟着源走"
    assert refreshed["source_signature"] != stored, "语义 stamp 翻新落库"
    assert refreshed["source_signature"] == _expected_signature(harness, source)
    logs = [m["params"]["message"] for m in harness.sent if m["method"] == "log.append"]
    assert any("语义配置已变更" in message for message in logs), "语义重跑必须知情留痕"
    assert not any("源已变更" in message for message in logs), "源没变不得误报源变更"


def test_signature_predicates_split_raw_and_semantic(
    harness: Harness, tmp_path: Path, sample_video: Path
) -> None:
    """三判据分家：源段失配=源失效（重算第一层）；仅 stamp 失配=语义重跑。"""
    episode = {"source_path": str(sample_video), "status": "done", "source_signature": None}
    base = analysis_signatures._raw_signature(harness.context, episode)
    assert base is not None, "sample_video 可读，源签名必须取得到"
    stamp = analysis_signatures._llm_stamp(harness.context.settings)

    episode["source_signature"] = None
    assert analysis_signatures._source_stale(harness.context, episode), "旧库 NULL：源失效"
    assert not analysis_signatures._semantic_stale(harness.context, episode)
    episode["source_signature"] = "other-source|whatever"
    assert analysis_signatures._source_stale(harness.context, episode), "源变了：失效"
    assert not analysis_signatures._semantic_stale(
        harness.context, episode
    ), "源都变了，语义跟新源重算"
    episode["source_signature"] = f"{base}|otherstamp"
    assert not analysis_signatures._source_stale(harness.context, episode), "源段相同：第一层保留"
    assert analysis_signatures._semantic_stale(harness.context, episode), "仅 stamp 失配：语义重跑"
    episode["source_signature"] = f"{base}|{stamp}"
    assert not analysis_signatures._source_stale(harness.context, episode)
    assert not analysis_signatures._semantic_stale(harness.context, episode)


def test_explicit_reanalyze_reruns_transcription(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """「重新分析本集（重转写）」= 显式选集：源没变也必须重转写。

    改热词/换 ASR 模型都不进源签名，用户让新配置生效靠的就是这个入口——
    隐式全量路径的「源段相同就沿用第一层」不许蔓延到点名重析。
    """
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    calls_before = harness.transcriber.calls

    second = harness.rpc(
        "analysis.start", {"project_id": project_id, "episode_ids": [str(episode["id"])]}
    )
    assert harness.wait_done(str(second["job_id"]))["status"] == "completed"

    assert harness.transcriber.calls == calls_before + 1, "点名重析必须重转写"
    assert episodes_repo.list_by_project(memory_db, project_id)[0]["status"] == "done"


def test_explicit_select_skip_fresh_skips_done_episodes(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """「分析选中集」轻路径（force_retranscribe=False）：已 done 且源/语义都最新的集
    直接剔除不重跑——项目补新集时不再连坐重算老集（survey 效率 7 的另一半）。

    全部选中集都是最新 → -32210 拒绝并说清去路；混入选中时只跑 stale 的那部分。
    """
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    first = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(first["job_id"]))["status"] == "completed"
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    assert episode["status"] == "done"
    calls_before = harness.transcriber.calls

    import pytest

    with pytest.raises(AssertionError, match="最新") as exc_info:
        harness.rpc(
            "analysis.start",
            {
                "project_id": project_id,
                "episode_ids": [str(episode["id"])],
                "force_retranscribe": False,
            },
        )
    assert "-32202" in str(exc_info.value), "拒绝码用 _ERR_NO_EPISODES 并指路「重转写选中」"
    assert harness.transcriber.calls == calls_before, "拒绝路径零转写调用"


def test_stage_timings_reach_the_log_panel(
    harness: Harness, memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """每集收尾出「阶段耗时」一行账：归因不到转写/OCR/视觉/语义的优化无从下手。"""
    project_id = _make_project(harness, tmp_path, sample_video, copies=1)
    result = harness.rpc("analysis.start", {"project_id": project_id})
    assert harness.wait_done(str(result["job_id"]))["status"] == "completed"

    logs = [str(m["params"]["message"]) for m in harness.sent if m["method"] == "log.append"]
    timing = [line for line in logs if "阶段耗时" in line]
    assert timing, f"日志面板没有阶段耗时行：{logs[-6:]}"
    assert any("语义层" in line for line in timing), "六段里语义层必须在账"


def test_cancel_receipt_is_honest(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """P2-5：analysis.cancel 回执诚实——已终态/不可中断如实说，不谎报已取消。"""
    # 回执测试只需要 job_store + cancel_events：不建项目、不触分析链
    harness = Harness(memory_db, tmp_path / "work", FakeTranscriber(), data_dir=tmp_path)
    context = harness.context

    # 任务不存在 → RPC 错误（-32201）
    response = harness.router.dispatch(
        RpcRequest(id="c1", method="analysis.cancel", params={"job_id": "nope"})
    )
    assert response.error is not None
    assert response.error.code == -32201

    # 已终态 → cancelling=False
    done_job = context.job_store.create("analysis")
    context.job_store.mark_completed(done_job)
    receipt = harness.rpc("analysis.cancel", {"job_id": done_job})
    assert receipt["cancelling"] is False

    # 在跑但无取消事件（不可中断）→ cancelling=False + 原因
    bare_job = context.job_store.create("analysis")
    context.job_store.mark_running(bare_job)
    receipt = harness.rpc("analysis.cancel", {"job_id": bare_job})
    assert receipt["cancelling"] is False
    assert "不可中断" in receipt["reason"]

    # 有取消事件 → cancelling=True，事件被置位
    import threading

    live_job = context.job_store.create("analysis")
    event = threading.Event()
    context.cancel_events[live_job] = event
    receipt = harness.rpc("analysis.cancel", {"job_id": live_job})
    assert receipt["cancelling"] is True
    assert event.is_set()
