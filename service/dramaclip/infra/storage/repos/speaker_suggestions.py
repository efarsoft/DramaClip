"""speaker_name_suggestions 仓储：待确认的集内角色命名建议。

只存候选与用户裁决状态；正式生效的名字仍写 ``speaker.mapping``（见
``speaker_rename_flow`` / ``speaker_identity_flow``），本表不被配音/规划直接消费。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from dramaclip.infra.clock import now_ms

PENDING = "pending"
ADOPTED = "adopted"
DISMISSED = "dismissed"
TERMINAL_STATUSES = (ADOPTED, DISMISSED)


def _row_to_dict(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    return {
        "episode_id": str(row[0]),
        "episode_number": int(row[1]),
        "speaker_key": str(row[2]),
        "label": str(row[3]),
        "name": str(row[4]),
        "confidence": str(row[5]),
        "score": int(row[6]),
        "self_reports": int(row[7]),
        "vocative_replies": int(row[8]),
        "evidence": _parse_evidence(row[9]),
        "source": str(row[10]),
        "status": str(row[11]),
        "updated_at": int(row[12]),
    }


def _parse_evidence(raw: Any) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(str(raw or "[]"))
    except (TypeError, ValueError):
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


_COLUMNS = (
    "episode_id, episode_number, speaker_key, label, name, confidence, score,"
    " self_reports, vocative_replies, evidence, source, status, updated_at"
)


def replace_pending(
    conn: sqlite3.Connection,
    project_id: str,
    rows: list[dict[str, Any]],
    *,
    source: str = "rule",
) -> int:
    """用新一轮解析结果替换所有未裁决建议；已采纳/忽略的行原样保留。

    先删本项目全部 pending（含旧来源），再插入；与终态行同主键的新建议用
    ``DO NOTHING`` 跳过——用户已经决定的标签不被重跑结果顶掉。
    """
    stamp = now_ms()
    conn.execute(
        "DELETE FROM speaker_name_suggestions WHERE project_id = ? AND status = ?",
        (project_id, PENDING),
    )
    conn.executemany(
        "INSERT INTO speaker_name_suggestions"
        " (project_id, episode_id, episode_number, speaker_key, label, name,"
        "  confidence, score, self_reports, vocative_replies, evidence, source,"
        "  status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(project_id, speaker_key) DO NOTHING",
        [
            (
                project_id,
                str(row["episode_id"]),
                int(row["episode_number"]),
                str(row["speaker_key"]),
                str(row["label"]),
                str(row["name"]),
                str(row["confidence"]),
                int(row.get("score", 0)),
                int(row.get("self_reports", 0)),
                int(row.get("vocative_replies", 0)),
                json.dumps(row.get("evidence") or [], ensure_ascii=False),
                str(row.get("source") or source),
                PENDING,
                stamp,
                stamp,
            )
            for row in rows
        ],
    )
    conn.commit()
    return len(rows)


def list_by_project(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """按集号、得分降序返回建议；status=None 返回全部（含已裁决）。"""
    if status is None:
        cursor = conn.execute(
            f"SELECT {_COLUMNS} FROM speaker_name_suggestions"
            " WHERE project_id = ? ORDER BY episode_number, score DESC, speaker_key",
            (project_id,),
        )
    else:
        cursor = conn.execute(
            f"SELECT {_COLUMNS} FROM speaker_name_suggestions"
            " WHERE project_id = ? AND status = ?"
            " ORDER BY episode_number, score DESC, speaker_key",
            (project_id, status),
        )
    return [_row_to_dict(row) for row in cursor.fetchall()]


def get(conn: sqlite3.Connection, project_id: str, speaker_key: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM speaker_name_suggestions"
        " WHERE project_id = ? AND speaker_key = ?",
        (project_id, speaker_key),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def set_status(
    conn: sqlite3.Connection,
    project_id: str,
    speaker_keys: list[str] | set[str],
    status: str,
) -> int:
    """批量置为 adopted/dismissed；返回更新行数。空键集不写库。"""
    keys = [str(key) for key in speaker_keys if str(key)]
    if not keys or status not in (ADOPTED, DISMISSED, PENDING):
        return 0
    stamp = now_ms()
    total = 0
    for key in keys:
        cursor = conn.execute(
            "UPDATE speaker_name_suggestions SET status = ?, updated_at = ?"
            " WHERE project_id = ? AND speaker_key = ?",
            (status, stamp, project_id, key),
        )
        total += cursor.rowcount
    conn.commit()
    return total
