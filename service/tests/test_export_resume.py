"""启动续跑：只复活「服务中断」的导出，其余失败/完成一律不碰。

重试动作（守卫 / CAS 复位 / 投递失败回滚）住在 api/export.retry，由装配层以回调
注入本流程（2026-12-09 审查 §4-P1-2：flows 不得反向 import api）。所以这里断言
的是「哪些该续、续几次就停、原因怎么写回」，不假装自己会渲染。
"""

from __future__ import annotations

import sqlite3

import pytest

from dramaclip.flows import resume


class _DomainRefusal(Exception):
    """业务域拒绝的最小替身：带 ``message`` 就是给用户看的原因。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _Notifier:
    def __init__(self) -> None:
        self.lines: list[tuple[str, str]] = []

    def log(self, level: str, message: str) -> None:
        self.lines.append((level, message))


class _Context:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.notifier = _Notifier()


@pytest.fixture()
def conn() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE export_jobs (id TEXT PRIMARY KEY, status TEXT, error TEXT,"
        " created_at INTEGER)"
    )
    # 「被打断过几次」的账本：每次运行一条任务记录（列取自 infra/jobs 的真实表）
    db.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, type TEXT, ref_id TEXT, status TEXT,"
        " error TEXT)"
    )
    rows = [
        ("e-old", "failed", "服务中断", 1),
        ("e-new", "failed", "服务中断", 2),
        ("e-user", "failed", "配音引擎不可用", 3),
        ("e-done", "completed", None, 4),
        ("e-cancel", "cancelled", None, 5),
    ]
    db.executemany("INSERT INTO export_jobs VALUES (?, ?, ?, ?)", rows)
    db.commit()
    return db


def _interrupted(conn: sqlite3.Connection, export_id: str, times: int) -> None:
    """在任务账本里记下这条导出被打断过 times 次（启动清扫写下的形态）。"""
    conn.executemany(
        "INSERT INTO jobs VALUES (?, 'export', ?, 'failed', '服务中断')",
        [(f"job-{export_id}-{n}", export_id) for n in range(times)],
    )
    conn.commit()


def _recording_retry(
    resumed_ids: list[str],
) -> resume.ExportRetry:
    def _retry(export_id: str) -> dict[str, str]:
        resumed_ids.append(export_id)
        return {"job_id": f"job-{export_id}", "export_id": export_id}

    return _retry


def test_only_interrupt_failures_are_resumed(conn) -> None:
    resumed_ids: list[str] = []
    context = _Context(conn)

    summary = resume.resume_interrupted_exports(
        context, retry_export=_recording_retry(resumed_ids), limit=3
    )

    assert resumed_ids == ["e-old", "e-new"]  # 只这两条带「服务中断」
    assert [item["export_id"] for item in summary["resumed"]] == ["e-old", "e-new"]
    assert summary["skipped"] == []
    assert context.notifier.lines and "断点续跑" in context.notifier.lines[0][1]


def test_limit_caps_the_batch(conn) -> None:
    summary = resume.resume_interrupted_exports(
        _Context(conn), retry_export=_recording_retry([]), limit=1
    )
    assert [item["export_id"] for item in summary["resumed"]] == ["e-old"]


def test_domain_refusal_is_skipped_and_reason_is_persisted(conn) -> None:
    def _retry(_export_id: str) -> dict[str, str]:
        raise _DomainRefusal("PLAN_NOT_RENDERABLE", "音色参考音频已失效")

    context = _Context(conn)

    summary = resume.resume_interrupted_exports(context, retry_export=_retry, limit=3)

    assert summary["resumed"] == []
    assert len(summary["skipped"]) == 2
    errors = {
        row[0]: row[1]
        for row in conn.execute("SELECT id, error FROM export_jobs").fetchall()
    }
    # 原因写回记录：下次启动不再命中「服务中断」判据，不会天天偷偷重试
    assert errors["e-old"] == "自动续跑未开始：音色参考音频已失效"
    assert errors["e-new"] == "自动续跑未开始：音色参考音频已失效"
    assert errors["e-user"] == "配音引擎不可用"  # 既有失败文案原样保留


def test_technical_failure_reason_carries_type(conn) -> None:
    """没有 message 的是技术异常：连类型一起写进 skipped，便于事后排查。"""

    def _retry(_export_id: str) -> dict[str, str]:
        raise RuntimeError("磁盘满")

    summary = resume.resume_interrupted_exports(_Context(conn), retry_export=_retry, limit=1)

    assert summary["skipped"][0]["reason"] == "RuntimeError: 磁盘满"


def test_no_candidates_no_noise(conn) -> None:
    conn.execute("UPDATE export_jobs SET status = 'completed'")
    conn.commit()
    context = _Context(conn)
    summary = resume.resume_interrupted_exports(
        context, retry_export=_recording_retry([]), limit=3
    )
    assert summary == {"resumed": [], "skipped": []}
    assert context.notifier.lines == []


def test_interrupted_twice_is_still_resumed(conn) -> None:
    """前两次中断照常续：一次重启、一次更新补丁重启，都是正常使用，不该被当成崩溃循环。"""
    resumed_ids: list[str] = []
    _interrupted(conn, "e-old", 2)
    # 同一条导出跑完过的、以及别的原因失败的，都不算「被中断」
    conn.executemany(
        "INSERT INTO jobs VALUES (?, 'export', 'e-old', ?, ?)",
        [("job-done", "completed", None), ("job-other", "failed", "渲染失败")],
    )
    conn.commit()

    resume.resume_interrupted_exports(
        _Context(conn), retry_export=_recording_retry(resumed_ids), limit=3
    )

    assert "e-old" in resumed_ids
    assert resume.interruption_count(conn, "e-old") == 2


def test_interrupted_three_times_stops_and_says_why(conn) -> None:
    """每次启动都续、每次都又被中断 = 崩溃循环。第三次起停手：不续、原因写回记录、
    下次启动不再命中续跑判据——而不是每次开机把同一条活再点着一次。"""
    resumed_ids: list[str] = []
    _interrupted(conn, "e-old", 3)
    context = _Context(conn)

    summary = resume.resume_interrupted_exports(
        context, retry_export=_recording_retry(resumed_ids), limit=3
    )

    assert resumed_ids == ["e-new"], "同批里只被打断过一次的照常续"
    assert summary["skipped"] == [
        {"export_id": "e-old", "reason": "已 3 次被服务中断打断，不再自动续跑"}
    ]
    error = conn.execute("SELECT error FROM export_jobs WHERE id = 'e-old'").fetchone()[0]
    assert "不再自动续跑" in error and "手动重试" in error
    assert "e-old" not in resume.interrupted_export_ids(conn), "原因已换掉，下次启动不再命中"
    assert any("不再自动续跑" in line for _level, line in context.notifier.lines)


def test_clearing_finished_jobs_lets_the_count_start_over(conn) -> None:
    """账本清了（任务中心「清除已完成」）就重新计数：用户的显式动作，不是漏洞。"""
    resumed_ids: list[str] = []
    _interrupted(conn, "e-old", 3)
    resume.resume_interrupted_exports(
        _Context(conn), retry_export=_recording_retry(resumed_ids), limit=3
    )
    conn.execute("DELETE FROM jobs")  # JobStore.clear_finished 的效果
    conn.execute(
        "UPDATE export_jobs SET status = 'failed', error = '服务中断' WHERE id = 'e-old'"
    )
    conn.commit()  # 用户手动重试后又被中断一次
    _interrupted(conn, "e-old", 1)

    summary = resume.resume_interrupted_exports(
        _Context(conn), retry_export=_recording_retry(resumed_ids), limit=3
    )

    assert "e-old" in [item["export_id"] for item in summary["resumed"]]
