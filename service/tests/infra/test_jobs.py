"""infra.jobs：状态机全迁移路径与启动清扫。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from dramaclip.infra.jobs import JobStore


def test_full_lifecycle(memory_db: sqlite3.Connection) -> None:
    store = JobStore(memory_db)
    job_id = store.create("analysis", ref_id="p1")
    store.mark_running(job_id)
    store.set_progress(job_id, 45.5)
    store.mark_completed(job_id)
    job = store.get(job_id)
    assert job is not None
    assert job["status"] == "completed"
    # 终态的 100 由 mark_completed 迁移写入，不再保留中断时的 45.5——
    # 与 set_progress 的 99 cap 成对（见 test_set_progress_caps_at_99_until_completed）。
    assert job["progress"] == 100.0


def test_set_progress_caps_at_99_until_completed(memory_db: sqlite3.Connection) -> None:
    """非终态 cap：没到 DONE 就不许写 100——防「进度 100% 但任务没完成」的假状态。

    cap 必须做在 set_progress 写入层、且 mark_completed 必须补写 100，两处成对：
    只做 cap 会让完成任务永远停在 99；只补 100 则运行中的任务照样能自报 100。
    """
    store = JobStore(memory_db)
    job_id = store.create("export")
    store.mark_running(job_id)
    store.set_progress(job_id, 100.0, "渲染完成")
    row = store.get(job_id)
    assert row is not None
    assert row["progress"] == 99.0, "非终态写 100 必须被钳到 99"
    assert row["label"] == "渲染完成", "cap 只钳数值，label 照常写"
    store.set_progress(job_id, 137.0)
    assert store.get(job_id)["progress"] == 99.0  # type: ignore[index]
    store.mark_completed(job_id)
    assert store.get(job_id)["progress"] == 100.0  # type: ignore[index]


def test_set_progress_keeps_intermediate_values(memory_db: sqlite3.Connection) -> None:
    """cap 只碰 >=100 的写入，中间值（含 99.x）原样落库。"""
    store = JobStore(memory_db)
    job_id = store.create("export")
    store.set_progress(job_id, 99.4)
    assert store.get(job_id)["progress"] == 99.4  # type: ignore[index]
    store.set_progress(job_id, 42.0)
    assert store.get(job_id)["progress"] == 42.0  # type: ignore[index]


def test_mark_failed_keeps_interrupted_progress(memory_db: sqlite3.Connection) -> None:
    """只有 completed 迁移补写 100：失败任务保留中断时的进度（事后诊断用）。"""
    store = JobStore(memory_db)
    job_id = store.create("export")
    store.set_progress(job_id, 55.0)
    store.mark_failed(job_id, "boom")
    job = store.get(job_id)
    assert job is not None
    assert job["progress"] == 55.0


def test_terminal_state_rejects_transition(memory_db: sqlite3.Connection) -> None:
    store = JobStore(memory_db)
    job_id = store.create("export")
    store.mark_failed(job_id, "boom")
    with pytest.raises(ValueError, match="已终态"):
        store.mark_running(job_id)


def test_on_change_receives_committed_job_rows(memory_db: sqlite3.Connection) -> None:
    """任务变更只在落库后推完整行：pending → running → 失败明细 → failed。"""
    store = JobStore(memory_db)
    seen: list[dict[str, object]] = []
    store.set_on_change(seen.append)

    job_id = store.create("analysis", ref_id="p1")
    store.mark_running(job_id)
    store.append_detail(job_id, "第 1 集失败")
    store.set_compute(job_id, [{"component": "asr", "actual": "cpu"}])
    store.mark_failed(job_id, "第 1 集失败")

    assert [row["status"] for row in seen] == ["pending", "running", "running", "running", "failed"]
    assert seen[3]["compute"] == [{"component": "asr", "actual": "cpu"}]
    assert seen[2]["error"] == "第 1 集失败"
    assert seen[-1]["error"] == "第 1 集失败"


def test_on_change_failure_does_not_break_job_writes(memory_db: sqlite3.Connection) -> None:
    """推送失败不能反咬任务：账已落库，订阅者异常只留日志。"""
    store = JobStore(memory_db)
    calls: list[str] = []

    def broken(job: dict[str, object]) -> None:
        calls.append(str(job["id"]))
        raise RuntimeError("pipe gone")

    store.set_on_change(broken)
    job_id = store.create("export")
    store.mark_running(job_id)
    assert len(calls) == 2
    assert store.get(job_id)["status"] == "running"  # type: ignore[index]


def test_on_change_can_be_detached(memory_db: sqlite3.Connection) -> None:
    store = JobStore(memory_db)
    seen: list[dict[str, object]] = []
    store.set_on_change(seen.append)
    store.set_on_change(None)
    job_id = store.create("export")
    store.mark_running(job_id)
    assert seen == []


def test_sweep_interrupted_marks_running_and_pending_failed(
    memory_db: sqlite3.Connection,
) -> None:
    """启动清扫：`running` 与 `pending` 同为崩溃残留，一并记失败；终态行不动。

    `executor.submit` 不挂 done-callback（`api/narration.py` 两处），任务入队而 worker
    始终没跑起来时，行会永远停在 `pending`——队列页挂着一只永不推进的任务。清扫只在
    启动时跑，那一刻没有服务在跑，即没有任何任务真的在飞，所以"复位 running"的那条
    理由原样适用于 pending（与 `exports.reset_stale_pending` 同构，两表不得互相矛盾）。
    """
    store = JobStore(memory_db)
    running_id = store.create("analysis")
    store.mark_running(running_id)
    pending_id = store.create("produce")  # 入队未开跑，就是崩溃残留的形状
    done_id = store.create("export")
    store.mark_running(done_id)
    store.mark_completed(done_id)

    assert store.sweep_interrupted() == 2

    running = store.get(running_id)
    pending = store.get(pending_id)
    done = store.get(done_id)
    assert running is not None and running["status"] == "failed"
    assert running["error"] == "服务中断"
    assert pending is not None and pending["status"] == "failed", "入队未开跑的行清不掉"
    assert pending["error"] == "服务中断"
    assert done is not None and done["status"] == "completed", "终态行不该被清扫改写"
    assert store.sweep_interrupted() == 0  # 幂等


def test_get_missing_returns_none(memory_db: sqlite3.Connection) -> None:
    assert JobStore(memory_db).get("nope") is None


def test_job_timing_metrics_record_queue_and_total(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """P5-2：running 记队列等待、终态记总耗时；指标不落 ref_id 等业务字段。"""
    path = tmp_path / "logs" / "metrics.jsonl"
    store = JobStore(memory_db, metrics_path=path)
    job_id = store.create("analysis", ref_id="secret-project")
    store.mark_running(job_id)
    store.mark_completed(job_id)

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in rows] == ["job_started", "job_finished"]
    assert rows[0]["job_type"] == "analysis"
    assert rows[0]["queue_ms"] >= 0
    assert rows[1]["status"] == "completed"
    assert rows[1]["total_ms"] >= 0
    assert "secret-project" not in path.read_text(encoding="utf-8")


def test_set_ref_id_points_row_at_the_artifact(memory_db: sqlite3.Connection) -> None:
    """建行时还不知道产物路径（自动提取的音色名带时间戳），洗完补写。"""
    store = JobStore(memory_db)
    job_id = store.create("voice_clean")
    store.set_ref_id(job_id, "C:/data/voices/auto-ref-1020.wav")
    row = store.get(job_id)
    assert row is not None
    assert row["ref_id"] == "C:/data/voices/auto-ref-1020.wav"


def test_sweep_download_jobs_carry_resume_hint(
    memory_db: sqlite3.Connection,
) -> None:
    """装测实锤（2026-11-17）：「服务中断」没说断点已保留，用户不敢点重试
    以为要白下几个 GB——下载类话术附续传提示，其余任务维持原话术。"""
    store = JobStore(memory_db)
    download_id = store.create("model_download", ref_id="kokoro")
    analysis_id = store.create("analysis")
    store.mark_running(download_id)
    store.mark_running(analysis_id)

    store.sweep_interrupted()

    download = store.get(download_id)
    analysis = store.get(analysis_id)
    assert download is not None and "断点已保留" in (download["error"] or "")
    assert analysis is not None and analysis["error"] == "服务中断"


def test_sweep_resume_hints_follow_each_kinds_real_retry_semantics(
    memory_db: sqlite3.Connection,
) -> None:
    """运行时与模型下载走同一条可续传下载（fetch.download_file）：提示「断点已保留」。"""
    store = JobStore(memory_db)
    kinds = ("llama_runtime", "audiocpp_runtime", "analysis")
    ids = {kind: store.create(kind) for kind in kinds}
    for job_id in ids.values():
        store.mark_running(job_id)

    assert store.sweep_interrupted() == 3

    errors = {kind: store.get(job_id)["error"] for kind, job_id in ids.items()}
    for kind in ("llama_runtime", "audiocpp_runtime"):
        assert "断点已保留" in errors[kind], f"{kind}: {errors[kind]}"
    assert errors["analysis"] == "服务中断"


def test_terminal_transition_flushes_cached_progress_tail(memory_db: sqlite3.Connection) -> None:
    """P1-6：终态迁移必须先落节流缓存的真实尾值再迁移。

    修复前 _transition 直接 pop 丢弃——失败/取消（无显式 progress）的终态行
    带着几秒前的旧读数（缓存 77 被丢，终态行 10），回放任务详情进度倒退。
    """
    store = JobStore(memory_db)
    job_id = store.create("analysis")
    store.mark_running(job_id)
    store.set_progress(job_id, 10.0, "语义分析中")  # 立即落盘的第一拍
    store.set_progress(job_id, 77.0, "语义分析中")  # 同标签节流窗内：只进缓存
    store.mark_failed(job_id, "炸了")
    row = store.get(job_id)
    assert row is not None
    assert row["progress"] == 77.0, "失败终态必须带上缓存里的真实尾值，不得倒退回 10"
    assert row["label"] == "语义分析中"


def test_stage_label_change_flushes_immediately_inside_throttle_window(
    memory_db: sqlite3.Connection,
) -> None:
    """阶段切换不受百分比节流影响，必须立刻落库。

    真机 EP2：ASR 前的「提取音频→ASR 转写」两拍间隔不足 2s，旧实现把新标签只放进
    内存缓存，随后 ASR 阻塞数分钟无回调；list_recent 不合并缓存，队列页/重启回放
    一直显示「提取音频」，像任务卡死。
    """
    store = JobStore(memory_db)
    job_id = store.create("analysis")
    store.mark_running(job_id)
    store.set_progress(job_id, 10.0, "提取音频")
    # 同一节流窗内立刻切阶段：标签变化必须绕过时间窗直接写库。
    store.set_progress(job_id, 12.0, "ASR 转写（audiocpp）")

    raw = memory_db.execute(
        "SELECT progress, label FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert raw == (12.0, "ASR 转写（audiocpp）")
    # 队列页走 list_recent（不合并内存缓存），必须直接读到新阶段。
    listed = store.list_recent()[0]
    assert listed["label"] == "ASR 转写（audiocpp）"
    assert listed["progress"] == 12.0


def test_same_label_progress_still_throttled(memory_db: sqlite3.Connection) -> None:
    """标签未变时高频百分比仍走 2s 节流，避免回到每拍写库的查询卡顿。"""
    store = JobStore(memory_db)
    job_id = store.create("analysis")
    store.mark_running(job_id)
    store.set_progress(job_id, 10.0, "ASR 转写")
    store.set_progress(job_id, 11.0, "ASR 转写")  # 同标签且在节流窗内：只进缓存

    raw_progress = memory_db.execute(
        "SELECT progress FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()[0]
    assert raw_progress == 10.0, "节流窗内同标签百分比不应写库"
    # 单任务读取合并缓存，调用方仍能看到最新值。
    assert store.get(job_id)["progress"] == 11.0  # type: ignore[index]
    store.mark_completed(job_id)
    assert store.get(job_id)["progress"] == 100.0  # type: ignore[index]
