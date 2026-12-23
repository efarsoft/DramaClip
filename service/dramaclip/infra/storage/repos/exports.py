"""export_jobs 表仓储。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from dramaclip.infra.clock import now_ms
from dramaclip.infra.jobs import parse_object_list

_COLUMNS = (
    "id",
    "project_id",
    "narration_plan_id",
    "narration_mode",
    "output_path",
    "status",
    "progress",
    "error",
    "duration_s",
    "size_bytes",
    "created_at",
    "completed_at",
    "cover_path",
    "selfcheck",
    "selfcheck_state",
    "compute",
    "degraded_notes",
    "publish_data",
)


def _row(row: tuple[Any, ...]) -> dict[str, Any]:
    record = dict(zip(_COLUMNS, row, strict=True))
    record["compute"] = parse_object_list(record["compute"])
    record["degraded_notes"] = parse_object_list(record["degraded_notes"])
    record["publish_data"] = _parse_publish(record["publish_data"])
    return record


def _parse_publish(raw: object) -> dict[str, Any] | None:
    if raw is None or raw == "":
        return None
    try:
        value = json.loads(str(raw))
    except ValueError:
        return None  # 坏 JSON 按「未录入」处理，不演成可用证据
    return dict(value) if isinstance(value, dict) else None


def set_publish_data(conn: sqlite3.Connection, export_id: str, data: dict[str, Any] | None) -> None:
    """发布数据录入（W8）：dict → JSON 单列存；None = 清除录入。

    通话出口只有这一条：校验在 RPC 层（平台枚举/数值范围），这里不重复。
    """
    conn.execute(
        "UPDATE export_jobs SET publish_data = ? WHERE id = ?",
        (None if data is None else json.dumps(data, ensure_ascii=False), export_id),
    )
    conn.commit()


def set_publish_data_many(
    conn: sqlite3.Connection, updates: list[tuple[str, dict[str, Any]]]
) -> None:
    """批量回填发布数据（结算 CSV）：**单事务**——要么全部生效，要么一行都不动。

    CSV 导入中途失败留下半份账是回流出错最难查的一种形态（P2-3）；逐条 commit
    就是逐条暴露在半途失败之下。这里一把 commit，调用方先全量校验再进来。
    """
    try:
        for export_id, data in updates:
            conn.execute(
                "UPDATE export_jobs SET publish_data = ? WHERE id = ?",
                (json.dumps(data, ensure_ascii=False), export_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# export_jobs 状态词表的唯一拼写源（docs/04 §5.2）。此前同一谓词分写两处：
# api/export.py::retry 用 Python 比 status != "failed"，本模块 reset_for_retry 又用
# SQL 的 WHERE status = 'failed' 做 CAS——两边不一致时并发保护形同虚设，两个重试会
# 渲染进同一产物路径。写入侧一并命名，否则改了常量就是标记函数写进没人比较的孤立值。
# 注意这是 export_jobs 自己的词表，与 jobs 表（infra.jobs.is_terminal）不是同一概念。
STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_FAILED = "failed"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"

# 仍占用渲染/配音资源、自动路径不应重复提交的状态。
_ACTIVE_STATUSES = (STATUS_PENDING, STATUS_RUNNING)


def create(
    conn: sqlite3.Connection,
    project_id: str,
    plan_id: str,
    narration_mode: str,
) -> str:
    export_id = uuid4().hex
    conn.execute(
        "INSERT INTO export_jobs (id, project_id, narration_plan_id, narration_mode, status,"
        " progress, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
        (export_id, project_id, plan_id, narration_mode, STATUS_PENDING, now_ms()),
    )
    conn.commit()
    return export_id


def set_progress(conn: sqlite3.Connection, export_id: str, percent: float) -> None:
    conn.execute("UPDATE export_jobs SET progress = ? WHERE id = ?", (percent, export_id))
    conn.commit()


def mark_running(conn: sqlite3.Connection, export_id: str) -> None:
    conn.execute(
        "UPDATE export_jobs SET status = ? WHERE id = ?",
        (STATUS_RUNNING, export_id),
    )
    conn.commit()


def mark_completed(conn: sqlite3.Connection, export_id: str, output_path: str) -> None:
    conn.execute(
        "UPDATE export_jobs SET status = ?, progress = 100, output_path = ?,"
        " completed_at = ? WHERE id = ?",
        (STATUS_COMPLETED, output_path, now_ms(), export_id),
    )
    conn.commit()


def set_meta(
    conn: sqlite3.Connection,
    export_id: str,
    *,
    duration_s: float,
    size_bytes: int,
) -> None:
    conn.execute(
        "UPDATE export_jobs SET duration_s = ?, size_bytes = ? WHERE id = ?",
        (duration_s, size_bytes, export_id),
    )
    conn.commit()


def mark_failed(conn: sqlite3.Connection, export_id: str, error: str) -> None:
    conn.execute(
        "UPDATE export_jobs SET status = ?, error = ? WHERE id = ?",
        (STATUS_FAILED, error, export_id),
    )
    conn.commit()


def mark_cancelled(conn: sqlite3.Connection, export_id: str) -> None:
    """取消不是失败：作品库不收，队列不当出错。"""
    conn.execute(
        "UPDATE export_jobs SET status = ?, error = NULL WHERE id = ?",
        (STATUS_CANCELLED, export_id),
    )
    conn.commit()


def detach_output(conn: sqlite3.Connection, export_id: str) -> None:
    """产物已不在原位（最终取消后移入回收站）：清掉描述这份产物的字段。

    与 `reset_for_retry` 同一条理由——成绩单/完成时刻描述的是那份成片，成片已经
    不归这条记录了，留着就是指向不存在东西的假绿灯。路径清空后界面如实显示
    「成片文件还不在盘上」，不再去加载一个已经搬走的文件。
    """
    conn.execute(
        "UPDATE export_jobs SET output_path = NULL, cover_path = NULL, completed_at = NULL,"
        " selfcheck = NULL, selfcheck_state = NULL WHERE id = ?",
        (export_id,),
    )
    conn.commit()


def reset_stale_pending(conn: sqlite3.Connection) -> int:
    """启动清扫：崩溃残留的 pending 导出记为失败。
    """
    cursor = conn.execute(
        "UPDATE export_jobs SET status = ?, error = '服务中断' WHERE status = ?",
        (STATUS_FAILED, STATUS_PENDING),
    )
    running = conn.execute(
        "UPDATE export_jobs SET status = ?, error = ? WHERE status = ?",
        (STATUS_FAILED, "服务中断", STATUS_RUNNING),
    )
    conn.commit()
    return (cursor.rowcount or 0) + (running.rowcount or 0)


def reset_for_retry(conn: sqlite3.Connection, export_id: str) -> bool:
    """重试前复位（CAS）：仅当仍为 failed 才清 error/产物路径、进度归零、回 pending。

    自检成绩单随旧产物一并作废（selfcheck 清 NULL）：重渲染会产出新文件，
    旧成绩单描述的是不存在的东西，留着就是假绿灯。
    """
    cursor = conn.execute(
        "UPDATE export_jobs SET status = ?, error = NULL, output_path = NULL,"
        " progress = 0, completed_at = NULL, selfcheck = NULL, selfcheck_state = NULL,"
        " compute = NULL, degraded_notes = NULL"
        " WHERE id = ? AND status = ?",
        (STATUS_PENDING, export_id, STATUS_FAILED),
    )
    conn.commit()
    return (cursor.rowcount or 0) > 0


def append_degraded(conn: sqlite3.Connection, export_id: str, subject: str, outcome: str) -> None:
    """追加一条降级账（规格 §1.2「账在库」层；通知流只是实时面，重启即失）。

    读-改-写在同一导出作业线程内串行发生，无并发写者；库中坏 JSON 按「从零起账」
    处理——不演成有历史，也不让坏账挡新账。
    """
    row = conn.execute(
        "SELECT degraded_notes FROM export_jobs WHERE id = ?", (export_id,)
    ).fetchone()
    notes: list[dict[str, Any]] = []
    if row is not None and row[0]:
        try:
            parsed = json.loads(str(row[0]))
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            notes = [dict(item) for item in parsed]
    notes.append({"subject": subject, "outcome": outcome, "at": now_ms()})
    conn.execute(
        "UPDATE export_jobs SET degraded_notes = ? WHERE id = ?",
        (json.dumps(notes, ensure_ascii=False), export_id),
    )
    conn.commit()


def set_compute(conn: sqlite3.Connection, export_id: str, reports: list[dict[str, Any]]) -> None:
    conn.execute(
        "UPDATE export_jobs SET compute = ? WHERE id = ?",
        (json.dumps(reports, ensure_ascii=False), export_id),
    )
    conn.commit()


def list_by_project(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM export_jobs WHERE project_id = ?"
        " ORDER BY created_at DESC",
        (project_id,),
    ).fetchall()
    return [_row(row) for row in rows]


def find_active_by_plan(conn: sqlite3.Connection, plan_id: str) -> dict[str, Any] | None:
    """该方案最近一条仍在排队/渲染中的导出；没有则 None。

    一键自动路径据此对重复点击/重试去重，避免同一方案并发烧 TTS 与渲染；
    手动失败重试不受影响（失败/取消/完成都不算在途）。
    """
    placeholders = ",".join("?" for _ in _ACTIVE_STATUSES)
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM export_jobs"
        f" WHERE narration_plan_id = ? AND status IN ({placeholders})"
        " ORDER BY created_at DESC LIMIT 1",
        (plan_id, *_ACTIVE_STATUSES),
    ).fetchone()
    return _row(row) if row is not None else None


_WORKS_KEYS = (
    "id",
    "project_id",
    "project_name",
    "narration_mode",
    "output_path",
    "duration_s",
    "size_bytes",
    "completed_at",
    "cover_path",
    "narration_plan_id",
    "selfcheck",
    "selfcheck_state",
    "publish_data",
    "angle",
    "episode_ids",
)

# 「筛选·自检通过」（09-10 #30）的词表：三值等值匹配汇总列，unchecked 匹配
# 「从未自检」。词表外的值由 api 层挡掉（传 None 进来 = 不筛）。
WORKS_STATE_FILTERS = ("passed", "failed", "partial", "unchecked")


def list_completed_works(
    conn: sqlite3.Connection, limit: int = 60, *, state: str | None = None
) -> list[dict[str, Any]]:
    """跨项目已完成成片（作品库），按完成时间倒序，附项目名与方案角度/取材集。

    方案已删的成片仍要列出来（LEFT JOIN，angle/episode_ids 为 NULL）——片子
    还在盘上，不能因为追溯链断了就从作品库消失。
    """
    sql = (
        "SELECT e.id, e.project_id, p.name AS project_name, e.narration_mode, e.output_path,"
        " e.duration_s, e.size_bytes, e.completed_at, e.cover_path,"
        " e.narration_plan_id, e.selfcheck, e.selfcheck_state, e.publish_data,"
        " np.angle, np.episode_ids"
        " FROM export_jobs e JOIN projects p ON p.id = e.project_id"
        " LEFT JOIN narration_plans np ON np.id = e.narration_plan_id"
        " WHERE e.status = ? AND e.output_path IS NOT NULL"
    )
    args: list[Any] = [STATUS_COMPLETED]
    if state == "unchecked":
        sql += " AND e.selfcheck_state IS NULL"
    elif state is not None:
        sql += " AND e.selfcheck_state = ?"
        args.append(state)
    sql += " ORDER BY COALESCE(e.completed_at, e.created_at) DESC LIMIT ?"
    args.append(limit)
    rows = conn.execute(sql, args).fetchall()
    out = [dict(zip(_WORKS_KEYS, row, strict=True)) for row in rows]
    for record in out:
        record["publish_data"] = _parse_publish(record.get("publish_data"))
    return out


def set_selfcheck(conn: sqlite3.Connection, export_id: str, payload: str, state: str) -> None:
    """落一份自检成绩单（JSON 文本）+ 汇总态；state 词表 = WORKS_STATE_FILTERS 前三值。"""
    conn.execute(
        "UPDATE export_jobs SET selfcheck = ?, selfcheck_state = ? WHERE id = ?",
        (payload, state, export_id),
    )
    conn.commit()


def list_missing_selfcheck(conn: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    """已完成但从未自检的成片：export.selfcheck 的补测队列（形状仿 list_missing_covers）。"""
    rows = conn.execute(
        "SELECT id, output_path, narration_plan_id, narration_mode FROM export_jobs"
        " WHERE status = ? AND output_path IS NOT NULL AND selfcheck IS NULL"
        " ORDER BY COALESCE(completed_at, created_at) DESC LIMIT ?",
        (STATUS_COMPLETED, limit),
    ).fetchall()
    return [
        dict(zip(("id", "output_path", "narration_plan_id", "narration_mode"), row, strict=True))
        for row in rows
    ]


def delete(conn: sqlite3.Connection, export_id: str) -> int:
    """删除导出记录行（文件搬移在 api 层先做，后删行；见 export.delete）。"""
    cursor = conn.execute("DELETE FROM export_jobs WHERE id = ?", (export_id,))
    conn.commit()
    return cursor.rowcount or 0


def set_cover(conn: sqlite3.Connection, export_id: str, cover_path: str) -> None:
    conn.execute(
        "UPDATE export_jobs SET cover_path = ? WHERE id = ?", (cover_path, export_id)
    )
    conn.commit()


def list_missing_covers(conn: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    """已完成但封面缺失的成片：ensure_covers 的补拍队列。"""
    rows = conn.execute(
        "SELECT id, output_path, narration_plan_id FROM export_jobs"
        " WHERE status = ? AND output_path IS NOT NULL"
        " AND (cover_path IS NULL OR cover_path = '')"
        " ORDER BY COALESCE(completed_at, created_at) DESC LIMIT ?",
        (STATUS_COMPLETED, limit),
    ).fetchall()
    return [
        dict(zip(("id", "output_path", "narration_plan_id"), row, strict=True)) for row in rows
    ]


def get(conn: sqlite3.Connection, export_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM export_jobs WHERE id = ?", (export_id,)
    ).fetchone()
    return _row(row) if row else None


def find_video_id_conflict(
    conn: sqlite3.Connection, platform: str, video_id: str, *, exclude_id: str
) -> str | None:
    """对账保守（P-R6）：同平台同作品 ID 已绑别的成片 → 返回其 id；排除自身重录。"""
    row = conn.execute(
        "SELECT id FROM export_jobs WHERE id != ?"
        " AND json_extract(publish_data, '$.platform') = ?"
        " AND json_extract(publish_data, '$.video_id') = ? LIMIT 1",
        (exclude_id, platform, video_id),
    ).fetchone()
    return str(row[0]) if row is not None else None


def list_by_video_id(conn: sqlite3.Connection, video_id: str) -> list[dict[str, Any]]:
    """结算 CSV 导入（W14）：按 作品ID 反查全部成片行（含 id/publish_data）——
    供批量回填结算维度，宁拒录不错配的匹配源。"""
    rows = conn.execute(
        "SELECT id, publish_data FROM export_jobs"
        " WHERE json_extract(publish_data, '$.video_id') = ?",
        (video_id,),
    ).fetchall()
    return [{"id": str(r[0]), "publish_data": r[1]} for r in rows]


def list_publish_entries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """harness 聚合原料：有回流账的已完成成片 + 方案归因（LEFT JOIN 断链标不可考）。"""
    rows = conn.execute(
        "SELECT e.id, e.project_id, p.name, e.narration_mode, e.duration_s,"
        " e.publish_data, np.angle, np.plan_data"
        " FROM export_jobs e JOIN projects p ON p.id = e.project_id"
        " LEFT JOIN narration_plans np ON np.id = e.narration_plan_id"
        " WHERE e.status = ? AND e.publish_data IS NOT NULL",
        (STATUS_COMPLETED,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        data = _parse_publish(row[5])
        if data is None:
            continue
        try:
            plan = json.loads(row[7]) if row[7] else {}
        except json.JSONDecodeError:
            plan = {}  # 脏 plan_data 不挡只读报告：arc=None → 不可考，与 LEFT JOIN 断链同义
        out.append({
            "export_id": str(row[0]),
            "project_id": str(row[1]),
            "project_name": str(row[2]),
            "mode": row[3],
            "duration_s": row[4],
            "angle": row[6],
            "arc": plan.get("arc") if isinstance(plan, dict) else None,
            "platform": data.get("platform"),
            "plays": int(data.get("plays") or 0),
            "retention_pct": float(data.get("retention_pct") or 0),
            "likes": data.get("likes"),
            "shares": data.get("shares"),
            "retention_3s": data.get("retention_3s"),
            "published_at": data.get("published_at"),
            "video_id": data.get("video_id"),
        })
    return out
