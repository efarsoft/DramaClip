"""启动续跑：只复活「服务中断」的导出，其余失败/完成一律不碰。"""

from __future__ import annotations

import sqlite3

import pytest

from dramaclip.flows import resume
from dramaclip.transport.rpc import RpcDomainError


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


def test_only_interrupt_failures_are_resumed(conn, monkeypatch) -> None:
    resumed_ids: list[str] = []

    def _retry(context, params):  # noqa: ARG001 - 假 retry 只记 id
        resumed_ids.append(params["export_id"])
        return {"job_id": f"job-{params['export_id']}", "export_id": params["export_id"]}

    monkeypatch.setattr("dramaclip.api.export.retry", _retry)
    context = _Context(conn)

    summary = resume.resume_interrupted_exports(context, limit=3)

    assert resumed_ids == ["e-old", "e-new"]  # 只这两条带「服务中断」
    assert [item["export_id"] for item in summary["resumed"]] == ["e-old", "e-new"]
    assert summary["skipped"] == []
    assert context.notifier.lines and "断点续跑" in context.notifier.lines[0][1]


def test_limit_caps_the_batch(conn, monkeypatch) -> None:
    monkeypatch.setattr(
        "dramaclip.api.export.retry",
        lambda context, params: {"job_id": "j", "export_id": params["export_id"]},
    )
    summary = resume.resume_interrupted_exports(_Context(conn), limit=1)
    assert [item["export_id"] for item in summary["resumed"]] == ["e-old"]


def test_unresumable_is_skipped_and_reason_is_persisted(conn, monkeypatch) -> None:
    def _retry(context, params):  # noqa: ARG001
        raise RpcDomainError("PLAN_NOT_RENDERABLE", "音色参考音频已失效")

    monkeypatch.setattr("dramaclip.api.export.retry", _retry)
    context = _Context(conn)

    summary = resume.resume_interrupted_exports(context, limit=3)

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


def test_no_candidates_no_noise(conn, monkeypatch) -> None:
    conn.execute("UPDATE export_jobs SET status = 'completed'")
    conn.commit()
    context = _Context(conn)
    summary = resume.resume_interrupted_exports(context, limit=3)
    assert summary == {"resumed": [], "skipped": []}
    assert context.notifier.lines == []
