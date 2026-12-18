"""narration.pending_review：工作台「待审查方案」计数的判则。

口径（与 plans_repo.pending_review_count 顶注一致）：
- 只认各剧最新一批方案；历史批次里没被采用的旧方案是沉淀，不算待审查；
- 提交过渲染（export_jobs 存在引用行，含失败/排队）= 审查已发生，出局；
- 最新方案没有 batch_id（老库行）退化为只看这一条。
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

from dramaclip.api import narration as narration_api
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcRequest


class Harness:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.context = SimpleNamespace(conn=conn)
        self.router = Router()
        narration_api.register(self.router, self.context)  # type: ignore[arg-type]

    def pending_review(self) -> int:
        result: Any = self.router.dispatch(
            RpcRequest(id=1, method="narration.pending_review", params={})
        ).result
        return int(result["count"])


def _insert_plan(
    conn: sqlite3.Connection,
    project_id: str,
    plan_id: str,
    created_at: int,
    batch_id: str | None = None,
) -> None:
    """直接落库（绕过 create() 的 now_ms()）：计数判则依赖 created_at 先后，测试必须可控。"""
    conn.execute(
        "INSERT INTO narration_plans (id, project_id, narration_mode, episode_ids, plan_data,"
        " status, created_at, angle, angle_reason, variant_index, overlap_max, batch_id,"
        " defects_json)"
        " VALUES (?, ?, 'raw_clip', '[]', '{}', 'ready', ?, '', '', 1, NULL, ?, NULL)",
        (plan_id, project_id, created_at, batch_id),
    )
    conn.commit()


def _project(conn: sqlite3.Connection, name: str) -> str:
    return str(projects_repo.create(conn, name, f"D:/somewhere/{name}")["id"])


def test_empty_library_counts_zero(memory_db: sqlite3.Connection) -> None:
    assert Harness(memory_db).pending_review() == 0


def test_counts_only_latest_batch(memory_db: sqlite3.Connection) -> None:
    conn = memory_db
    project = _project(conn, "剧一")
    # 老批次两条（未被采用的历史沉淀）+ 新批次三条（待审查）
    for i in range(2):
        _insert_plan(conn, project, f"old-{i}", 100 + i, batch_id="batch-old")
    for i in range(3):
        _insert_plan(conn, project, f"new-{i}", 200 + i, batch_id="batch-new")
    assert Harness(conn).pending_review() == 3


def test_submitted_plans_leave_the_queue(memory_db: sqlite3.Connection) -> None:
    conn = memory_db
    project = _project(conn, "剧一")
    _insert_plan(conn, project, "p-kept", 200, batch_id="b1")
    _insert_plan(conn, project, "p-sent", 201, batch_id="b1")
    exports_repo.create(conn, project, "p-sent", "raw_clip")
    assert Harness(conn).pending_review() == 1


def test_failed_submission_still_counts_as_reviewed(memory_db: sqlite3.Connection) -> None:
    conn = memory_db
    project = _project(conn, "剧一")
    _insert_plan(conn, project, "p-1", 200, batch_id="b1")
    export_id = exports_repo.create(conn, project, "p-1", "raw_clip")
    conn.execute("UPDATE export_jobs SET status = 'failed' WHERE id = ?", (export_id,))
    conn.commit()
    assert Harness(conn).pending_review() == 0


def test_legacy_rows_without_batch_fall_back_to_newest(memory_db: sqlite3.Connection) -> None:
    conn = memory_db
    project = _project(conn, "剧一")
    # 老库行：没有 batch_id，最新的那条没提交过 → 算 1；更老的同样没提交，不重复算
    _insert_plan(conn, project, "legacy-old", 100)
    _insert_plan(conn, project, "legacy-new", 300)
    assert Harness(conn).pending_review() == 1


def test_counts_across_projects(memory_db: sqlite3.Connection) -> None:
    conn = memory_db
    drama_a = _project(conn, "剧甲")
    drama_b = _project(conn, "剧乙")
    _insert_plan(conn, drama_a, "a-1", 200, batch_id="ba")
    _insert_plan(conn, drama_a, "a-2", 201, batch_id="ba")
    _insert_plan(conn, drama_b, "b-1", 300, batch_id="bb")
    exports_repo.create(conn, drama_b, "b-1", "raw_clip")
    assert Harness(conn).pending_review() == 2
