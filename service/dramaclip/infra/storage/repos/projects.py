"""projects 表仓储。"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Any
from uuid import uuid4

from dramaclip.infra.clock import now_ms

_COLUMNS = ("id", "name", "source_path", "status", "created_at", "updated_at", "cover_path",
            "settings")

_SETTINGS_LOCKS: dict[str, threading.Lock] = {}
_SETTINGS_LOCKS_GUARD = threading.Lock()


def _settings_lock(project_id: str) -> threading.Lock:
    with _SETTINGS_LOCKS_GUARD:
        return _SETTINGS_LOCKS.setdefault(project_id, threading.Lock())


def _parse_settings(raw: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(str(raw if raw is not None else "{}"))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _decoded(data: dict[str, Any]) -> dict[str, Any]:
    """settings 列在库内是 JSON 文本，对外统一返回对象（同 plans.plan_data 套路）。"""
    data["settings"] = _parse_settings(data["settings"])
    return data


def _row_to_dict(
    row: tuple,  # type: ignore[type-arg]
    episode_count: int = 0,
    analyzed_count: int = 0,
    plan_count: int = 0,
    analyzed_at: int | None = None,
    last_episode_at: int | None = None,
    latest_plan_at: int | None = None,
) -> dict[str, Any]:
    return _decoded(dict(zip(_COLUMNS, row, strict=True))) | {
        "episode_count": episode_count,
        "analyzed_count": analyzed_count,
        "plan_count": plan_count,
        "analyzed_at": analyzed_at,
        "last_episode_at": last_episode_at,
        "latest_plan_at": latest_plan_at,
    }


def find_by_source_path(conn: sqlite3.Connection, source_path: str) -> dict[str, Any] | None:
    """按源目录找已建的项目（路径忽略大小写与分隔符差异）。

    `projects.source_path` 是 UNIQUE：同一个目录第二次建项目会撞约束，落在 RPC 边界
    上变成「内部错误（详见服务端日志 xxxx）」——用户完全不知道为什么建不了。这里
    先给出人话再拦。Windows 盘符/大小写天然不敏感，用 normcase 归一化后比对。
    """
    key = os.path.normcase(os.path.normpath(source_path))
    for row in conn.execute("SELECT id, name, source_path FROM projects").fetchall():
        if os.path.normcase(os.path.normpath(str(row[2]))) == key:
            return {"id": str(row[0]), "name": str(row[1]), "source_path": str(row[2])}
    return None


def create(conn: sqlite3.Connection, name: str, source_path: str) -> dict[str, Any]:
    project_id = uuid4().hex
    now = now_ms()
    conn.execute(
        "INSERT INTO projects (id, name, source_path, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'created', ?, ?)",
        (project_id, name, source_path, now, now),
    )
    conn.commit()
    return {
        "id": project_id,
        "name": name,
        "source_path": source_path,
        "status": "created",
        "created_at": now,
        "episode_count": 0,
        "analyzed_count": 0,
        "plan_count": 0,
        "analyzed_at": None,
        "last_episode_at": None,
        "latest_plan_at": None,
        "settings": {},
    }


def list_all(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    # 阶段聚合（09-10 §6 核心层）：analyzed_count=status'done' 集数、plan_count=方案行数。
    # 前端 deriveStages 据此把 ②③ 灯从「宁灰勿假绿」的降级两极升级为真值（卷三意见 03）。
    # 对账三戳（09-10 §3.1 过期金灯）：analyzed_at=最近一次分析落库、last_episode_at=
    # 最近一次喂料、latest_plan_at=最近一份方案快照；NULL=无从对账，前端金灯不点。
    rows = conn.execute(
        "SELECT p.id, p.name, p.source_path, p.status, p.created_at, p.updated_at,"
        " p.cover_path, p.settings, COUNT(e.id) AS episode_count,"
        " COALESCE(SUM(CASE WHEN e.status = 'done' THEN 1 ELSE 0 END), 0) AS analyzed_count,"
        " (SELECT COUNT(*) FROM narration_plans np WHERE np.project_id = p.id) AS plan_count,"
        " MAX(e.analyzed_at) AS analyzed_at,"
        " MAX(e.created_at) AS last_episode_at,"
        " (SELECT MAX(np2.created_at) FROM narration_plans np2"
        " WHERE np2.project_id = p.id) AS latest_plan_at"
        " FROM projects p LEFT JOIN episodes e ON e.project_id = p.id"
        " GROUP BY p.id ORDER BY p.created_at DESC"
    ).fetchall()
    keys = (
        *_COLUMNS,
        "episode_count",
        "analyzed_count",
        "plan_count",
        "analyzed_at",
        "last_episode_at",
        "latest_plan_at",
    )
    return [_decoded(dict(zip(keys, row, strict=True))) for row in rows]


def get(conn: sqlite3.Connection, project_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    if row is None:
        return None
    counts = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0),"
        " MAX(analyzed_at), MAX(created_at)"
        " FROM episodes WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    plan_row = conn.execute(
        "SELECT COUNT(*), MAX(created_at) FROM narration_plans WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    return _row_to_dict(
        row,
        int(counts[0]),
        int(counts[1]),
        int(plan_row[0]),
        analyzed_at=counts[2],
        last_episode_at=counts[3],
        latest_plan_at=plan_row[1],
    )


def get_settings(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    """项目级覆盖参数；项目不存在或值损坏时回退空字典（空=全部用全局默认）。"""
    row = conn.execute("SELECT settings FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        return {}
    return _parse_settings(row[0])


def update_settings(
    conn: sqlite3.Connection, project_id: str, changes: dict[str, Any]
) -> dict[str, Any] | None:
    """合并写入；值为 None 表示清除该键（恢复默认）。项目不存在返回 None。

    SELECT→合并→UPDATE 整段由进程级 per-project 锁覆盖：连接写归属从 UPDATE 起
    算，读在临界区外；两线程各写不同键（分析收尾写 speaker.mapping、界面存热词）
    不串行化就会后提交者覆盖前者。
    """
    with _settings_lock(project_id):
        row = conn.execute("SELECT settings FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            return None
        merged = _parse_settings(row[0])
        for key, value in changes.items():
            if value is None:
                merged.pop(str(key), None)
            else:
                merged[str(key)] = value
        conn.execute(
            "UPDATE projects SET settings = ?, updated_at = ? WHERE id = ?",
            (json.dumps(merged, ensure_ascii=False), now_ms(), project_id),
        )
        conn.commit()
        return merged


def set_status(conn: sqlite3.Connection, project_id: str, status: str) -> None:
    conn.execute(
        "UPDATE projects SET status = ?, updated_at = ? WHERE id = ?",
        (status, now_ms(), project_id),
    )
    conn.commit()


def reset_stale_analyzing(conn: sqlite3.Connection) -> int:
    """启动清扫：硬杀/崩溃残留的 analyzing 项目行复位为 ready。

    任务的 finally 与集状态清扫各管各的，唯独 project 行没有兜底——崩溃后
    UI 会永远显示一个 phantom「分析中」项目。能活到下次启动就说明没有任何
    分析还在跑，analyzing 必为残留。返回复位行数。
    """
    cursor = conn.execute(
        "UPDATE projects SET status = 'ready', updated_at = ? WHERE status = 'analyzing'",
        (now_ms(),),
    )
    conn.commit()
    return cursor.rowcount


def rename(conn: sqlite3.Connection, project_id: str, name: str) -> bool:
    cursor = conn.execute(
        "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
        (name, now_ms(), project_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def duplicate(conn: sqlite3.Connection, project_id: str, new_name: str) -> dict[str, Any] | None:
    """复制项目元数据与集列表（分析结果不复制，副本需重新分析）。
    """
    source = get(conn, project_id)
    if source is None:
        return None
    created = create(conn, new_name, f"{source['source_path']}#copy-{now_ms()}")
    if source["settings"]:
        conn.execute(
            "UPDATE projects SET settings = ? WHERE id = ?",
            (json.dumps(source["settings"], ensure_ascii=False), created["id"]),
        )
    conn.execute(
        "INSERT INTO episodes"
        " (id, project_id, episode_number, source_path, duration, status, created_at)"
        " SELECT hex(randomblob(16)), ?, episode_number, source_path, duration, 'pending', ?"
        " FROM episodes WHERE project_id = ?",
        (created["id"], now_ms(), project_id),
    )
    conn.commit()
    return get(conn, str(created["id"]))


def summary(conn: sqlite3.Connection) -> dict[str, int]:
    """工作台统计卡数据。"""
    project_count = int(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0])
    episode_count = int(conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])
    analyzed = int(
        conn.execute("SELECT COUNT(*) FROM episodes WHERE status = 'done'").fetchone()[0]
    )
    exports = int(conn.execute("SELECT COUNT(*) FROM export_jobs").fetchone()[0])
    return {
        "project_count": project_count,
        "episode_count": episode_count,
        "analyzed_episodes": analyzed,
        "export_count": exports,
    }


def delete(conn: sqlite3.Connection, project_id: str) -> bool:
    # speaker_clusters / story_bibles 没有外键（PRAGMA foreign_keys 的级联罩不到它们），
    # 不显式删就会在项目删除后留下孤儿行。
    conn.execute("DELETE FROM speaker_clusters WHERE project_id = ?", (project_id,))
    conn.execute("DELETE FROM story_bibles WHERE project_id = ?", (project_id,))
    conn.execute("DELETE FROM story_understandings WHERE project_id = ?", (project_id,))
    cursor = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    conn.commit()
    return cursor.rowcount > 0


def set_cover(conn: sqlite3.Connection, project_id: str, cover_path: str) -> None:
    conn.execute("UPDATE projects SET cover_path = ? WHERE id = ?", (cover_path, project_id))
    conn.commit()
