"""story_understandings 表仓储：一份故事理解一行，`source_hash` 判断是否还追得上分析快照。"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any


def save(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    payload: dict[str, Any],
    source_hash: str,
    model: str | None,
) -> None:
    conn.execute(
        "INSERT INTO story_understandings (project_id, payload, source_hash, model, created_at)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(project_id) DO UPDATE SET payload = excluded.payload,"
        " source_hash = excluded.source_hash, model = excluded.model,"
        " created_at = excluded.created_at",
        (
            project_id,
            json.dumps(payload, ensure_ascii=False),
            source_hash,
            model,
            int(time.time() * 1000),
        ),
    )
    conn.commit()


def get(conn: sqlite3.Connection, project_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload, source_hash, model, created_at FROM story_understandings"
        " WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    return {
        "payload": payload,
        "source_hash": row[1],
        "model": row[2],
        "created_at": row[3],
    }
