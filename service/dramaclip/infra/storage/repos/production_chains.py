"""production_chains 仓储：无人值守自动链的持久状态、项目唯一占用与版本 CAS。

状态词表与导出作业一样集中在本模块；跨阶段「能不能从 A 迁到 B」的业务规则在
``flows.production_chain``，仓储只负责存取、唯一约束和乐观锁，不判断迁移合法性。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from dramaclip.infra.clock import now_ms

STATUS_ENROLLED = "enrolled"
STATUS_RUNNING = "running"
STATUS_WAITING_HUMAN = "waiting_human"
STATUS_PAUSED = "paused"
STATUS_DONE = "done"
STATUS_FAILED_FATAL = "failed_fatal"
STATUS_CANCELLED = "cancelled"

#: 终态：不再被对账器推进，也释放项目唯一占用（部分唯一索引的 WHERE 同一份词表）。
TERMINAL_STATUSES: tuple[str, ...] = (
    STATUS_DONE,
    STATUS_FAILED_FATAL,
    STATUS_CANCELLED,
)

#: 可被后台对账器自动推进的状态；paused / waiting_human 需人工显式继续，不在扫描内。
RUNNABLE_STATUSES: tuple[str, ...] = (STATUS_ENROLLED, STATUS_RUNNING)

STAGE_ANALYZING = "analyzing"
STAGE_PLANNING = "planning"
STAGE_EXPORTING = "exporting"
STAGE_RENDERING = "rendering"

TRIGGER_IMPORT = "import"
TRIGGER_MANUAL = "manual"
TRIGGER_GATEWAY = "gateway"

_COLUMNS = (
    "id",
    "project_id",
    "trigger_source",
    "status",
    "stage",
    "settings_json",
    "scope_json",
    "plan_batch_id",
    "export_batch_id",
    "totals_json",
    "waiting_json",
    "stop_reason",
    "version",
    "created_at",
    "updated_at",
    "finished_at",
)

#: 更新时区分「调用方没传」与「显式写成 NULL」。
_UNSET: Any = object()


class ChainNotFound(LookupError):
    """chain_id 在库中不存在。"""


class ActiveChainExists(Exception):
    """同项目已有未终结链；``active_chain_id`` 指向占用者。"""

    def __init__(self, active_chain_id: str) -> None:
        super().__init__(f"项目已有进行中的自动链: {active_chain_id}")
        self.active_chain_id = active_chain_id


class ChainVersionConflict(Exception):
    """CAS 版本不匹配：调用方持有的快照已被其他写入（对账器 / 用户操作）推进。"""


def _parse_dict(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(str(raw or "{}"))
    except (TypeError, ValueError):
        return {}
    return dict(value) if isinstance(value, dict) else {}


def _parse_list(raw: Any) -> list[dict[str, Any]]:
    try:
        value = json.loads(str(raw or "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _row(row: tuple[Any, ...]) -> dict[str, Any]:
    record = dict(zip(_COLUMNS, row, strict=True))
    record["settings"] = _parse_dict(record.pop("settings_json"))
    record["scope"] = _parse_dict(record.pop("scope_json"))
    record["totals"] = _parse_dict(record.pop("totals_json"))
    record["waiting"] = _parse_list(record.pop("waiting_json"))
    for key in ("plan_batch_id", "export_batch_id", "stop_reason", "stage", "finished_at"):
        if record[key] is None:
            record[key] = "" if key in ("stage", "stop_reason") else None
    return record


def _get(conn: sqlite3.Connection, chain_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM production_chains WHERE id = ?",
        (chain_id,),
    ).fetchone()
    return _row(row) if row is not None else None


def get(conn: sqlite3.Connection, chain_id: str) -> dict[str, Any] | None:
    return _get(conn, chain_id)


def find_active_by_project(
    conn: sqlite3.Connection, project_id: str
) -> dict[str, Any] | None:
    """取项目最近一条未终结链（含暂停 / 待人工）；没有则 None。"""
    placeholders = ", ".join("?" for _ in TERMINAL_STATUSES)
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM production_chains"
        f" WHERE project_id = ? AND status NOT IN ({placeholders})"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (project_id, *TERMINAL_STATUSES),
    ).fetchone()
    return _row(row) if row is not None else None


def list_by_project(
    conn: sqlite3.Connection, project_id: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM production_chains"
        " WHERE project_id = ? ORDER BY created_at DESC, rowid DESC",
        (project_id,),
    ).fetchall()
    return [_row(row) for row in rows]


def list_runnable(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    """跨项目取最早创建的一批 enrolled/running 链供后台对账。

    按创建时间正序（同毫秒用 rowid 兜底），让先导入的剧先被推进；暂停与待人工链
    不占用对账批次，用户 resume 把状态改回 running 后下一轮自然重新进入扫描。
    """
    placeholders = ", ".join("?" for _ in RUNNABLE_STATUSES)
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM production_chains"
        f" WHERE status IN ({placeholders})"
        " ORDER BY created_at ASC, rowid ASC LIMIT ?",
        (*RUNNABLE_STATUSES, safe_limit),
    ).fetchall()
    return [_row(row) for row in rows]


def create(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    trigger_source: str = TRIGGER_MANUAL,
    settings: dict[str, Any] | None = None,
    scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """创建 enrolled 链；同项目已有活跃链时抛 :class:`ActiveChainExists`。

    应用层先查给友好的占用 id，部分唯一索引是并发下的最终保证（捕获
    IntegrityError 后转同一异常），避免两个对账线程 / 双击各建一条。
    """
    existing = find_active_by_project(conn, project_id)
    if existing is not None:
        raise ActiveChainExists(existing["id"])

    chain_id = uuid4().hex
    stamp = now_ms()
    try:
        conn.execute(
            "INSERT INTO production_chains"
            " (id, project_id, trigger_source, status, stage, settings_json, scope_json,"
            "  totals_json, waiting_json, version, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, '', ?, ?, '{}', '[]', 0, ?, ?)",
            (
                chain_id,
                project_id,
                trigger_source,
                STATUS_ENROLLED,
                json.dumps(settings or {}, ensure_ascii=False),
                json.dumps(scope or {}, ensure_ascii=False),
                stamp,
                stamp,
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        winner = find_active_by_project(conn, project_id)
        raise ActiveChainExists(winner["id"] if winner else "") from None
    created = _get(conn, chain_id)
    assert created is not None
    return created


def update_state(
    conn: sqlite3.Connection,
    chain_id: str,
    expected_version: int,
    *,
    status: str | None = None,
    stage: Any = _UNSET,
    stop_reason: Any = _UNSET,
    plan_batch_id: Any = _UNSET,
    export_batch_id: Any = _UNSET,
    totals: dict[str, Any] | None = None,
    waiting: list[dict[str, Any]] | None = None,
    reset_stop_reason: bool = False,
) -> dict[str, Any]:
    """按版本 CAS 更新链状态 / 游标 / 计数；版本不符或链不存在时抛错，不静默覆盖。

    ``status=None`` 表示只更新阶段或计数而不迁移状态；终态由调用方经状态机校验后
    传入，进入终态时补 ``finished_at``。JSON 列整体覆盖（调用方持有最新快照合并）。
    """
    current = _get(conn, chain_id)
    if current is None:
        raise ChainNotFound(chain_id)

    assignments = ["version = version + 1", "updated_at = ?"]
    params: list[Any] = [now_ms()]

    if status is not None:
        assignments.append("status = ?")
        params.append(status)
        if status in TERMINAL_STATUSES:
            assignments.append("finished_at = ?")
            params.append(now_ms())
    if stage is not _UNSET:
        assignments.append("stage = ?")
        params.append(str(stage or ""))
    if reset_stop_reason:
        assignments.append("stop_reason = NULL")
    elif stop_reason is not _UNSET:
        assignments.append("stop_reason = ?")
        params.append(None if stop_reason in (None, "") else str(stop_reason))
    if plan_batch_id is not _UNSET:
        assignments.append("plan_batch_id = ?")
        params.append(plan_batch_id or None)
    if export_batch_id is not _UNSET:
        assignments.append("export_batch_id = ?")
        params.append(export_batch_id or None)
    if totals is not None:
        assignments.append("totals_json = ?")
        params.append(json.dumps(totals, ensure_ascii=False))
    if waiting is not None:
        assignments.append("waiting_json = ?")
        params.append(json.dumps(waiting, ensure_ascii=False))

    params.extend((chain_id, int(expected_version)))
    cursor = conn.execute(
        f"UPDATE production_chains SET {', '.join(assignments)}"
        " WHERE id = ? AND version = ?",
        tuple(params),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ChainVersionConflict(chain_id, int(expected_version))

    updated = _get(conn, chain_id)
    assert updated is not None
    return updated
