"""narration_plans 表仓储。"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any
from uuid import uuid4

from dramaclip.infra.clock import now_ms

_LOGGER = logging.getLogger(__name__)

_COLUMNS = (
    "id", "project_id", "narration_mode", "episode_ids", "plan_data", "status", "created_at",
    "angle", "angle_reason", "variant_index", "overlap_max", "batch_id", "titles",
    "score_total", "score_dims", "suggestion", "publish_meta", "defects_json",
    "increment_json",
)


def _loads_or(raw: str, fallback: Any, *, column: str, plan_id: str) -> Any:
    """坏 JSON 降级读法（P2-7）：返回 fallback 并留痕，不演成可用证据。

    exports 仓储同款纪律——历史脏数据（手工改库/中断写/版本迁移残留）不许
    让整个方案列表/详情炸掉。留痕走 logging 而非抛出：调用方（列表/详情）
    拿到的行仍可用，坏列按 fallback 语义呈现。
    """
    try:
        return json.loads(raw)
    except ValueError as exc:
        _LOGGER.warning(
            "方案 %s 的 %s 列不是合法 JSON（%s），按缺省呈现", plan_id, column, str(exc)[:120]
        )
        return fallback


def _row_to_dict(row: tuple) -> dict[str, Any]:  # type: ignore[type-arg]
    data = dict(zip(_COLUMNS, row, strict=True))
    plan_id = str(data.get("id", "?"))
    data["episode_ids"] = _loads_or(
        data["episode_ids"], [], column="episode_ids", plan_id=plan_id
    )
    data["plan_data"] = _loads_or(
        data["plan_data"], {}, column="plan_data", plan_id=plan_id
    )
    data["titles"] = (
        _loads_or(data["titles"], [], column="titles", plan_id=plan_id) if data["titles"] else []
    )
    # B10 评分三列：NULL=未评分（score_dims 学 titles 列的解析形状）
    data["score_dims"] = (
        _loads_or(data["score_dims"], None, column="score_dims", plan_id=plan_id)
        if data["score_dims"]
        else None
    )
    # 发布物料：{"caption": str|null, "tags": [str]}（NULL=尚未随标题生成过）
    data["publish_meta"] = (
        _loads_or(data["publish_meta"], None, column="publish_meta", plan_id=plan_id)
        if data["publish_meta"]
        else None
    )
    # 规则审查未通过项（A1）：NULL=生成时未跑审查（老库行/桩环境）
    raw_defects = data.pop("defects_json", None)
    data["defects"] = (
        _loads_or(raw_defects, [], column="defects_json", plan_id=plan_id) if raw_defects else []
    )
    raw_increment = data.pop("increment_json", None)
    data["increment"] = (
        _loads_or(raw_increment, None, column="increment_json", plan_id=plan_id)
        if raw_increment
        else None
    )
    return data


def set_titles(conn: sqlite3.Connection, plan_id: str, titles: str) -> None:
    conn.execute("UPDATE narration_plans SET titles = ? WHERE id = ?", (titles, plan_id))
    conn.commit()


def set_publish_meta(conn: sqlite3.Connection, plan_id: str, publish_meta: str) -> None:
    """发布物料（caption/tags JSON）落库：与 titles 同源生成、独立存取，互不覆盖。"""
    conn.execute(
        "UPDATE narration_plans SET publish_meta = ? WHERE id = ?", (publish_meta, plan_id)
    )
    conn.commit()


def set_scores(
    conn: sqlite3.Connection,
    plan_id: str,
    score_total: float,
    score_dims: dict[str, Any],
    suggestion: str,
) -> None:
    """B10 评分三列落库；只写软信号，绝不触碰 status（grade 是硬门禁的地盘）。"""
    conn.execute(
        "UPDATE narration_plans SET score_total = ?, score_dims = ?, suggestion = ?"
        " WHERE id = ?",
        (score_total, json.dumps(score_dims, ensure_ascii=False), suggestion, plan_id),
    )
    conn.commit()


def set_gate(
    conn: sqlite3.Connection, plan_id: str, *, status: str, defects_json: str | None
) -> None:
    """质量门复评后更新状态与缺陷快照（评分尾部补 hook_power 时用）。"""
    conn.execute(
        "UPDATE narration_plans SET status = ?, defects_json = ? WHERE id = ?",
        (status, defects_json, plan_id),
    )
    conn.commit()


def _narration_body(plan_data: Any) -> str:
    """解说正文拼接（指纹比较用）：只看 narration_texts 的 text，不看音频/时间轴。"""
    if not isinstance(plan_data, dict):
        return ""
    items = plan_data.get("narration_texts") or []
    texts = [
        str(item.get("text") or "").strip()
        for item in items
        if isinstance(item, dict)
    ]
    return "\n".join(texts)


def update_plan_data(conn: sqlite3.Connection, plan_id: str, plan_data: dict[str, Any]) -> None:
    """配音回填后把 plan_data 写回（audio_path / duration）。

    若回写把文案本身改了（narration_texts 正文与库里旧稿不一致），
    旧的三列评分立刻清空——分数是给旧稿的，留着就是过期分数误导排序与质量门。
    """
    row = conn.execute(
        "SELECT plan_data FROM narration_plans WHERE id = ?", (plan_id,)
    ).fetchone()
    text_changed = False
    if row is not None and row[0]:
        try:
            text_changed = _narration_body(json.loads(row[0])) != _narration_body(plan_data)
        except (TypeError, ValueError):
            text_changed = False
    if text_changed:
        conn.execute(
            "UPDATE narration_plans SET plan_data = ?, score_total = NULL, score_dims = NULL,"
            " suggestion = NULL WHERE id = ?",
            (json.dumps(plan_data, ensure_ascii=False), plan_id),
        )
    else:
        conn.execute(
            "UPDATE narration_plans SET plan_data = ? WHERE id = ?",
            (json.dumps(plan_data, ensure_ascii=False), plan_id),
        )
    conn.commit()


def create(
    conn: sqlite3.Connection,
    project_id: str,
    narration_mode: str,
    episode_ids: list[str],
    plan_data: dict[str, Any],
    *,
    status: str = "ready",
    angle: str = "",
    angle_reason: str = "",
    variant_index: int = 1,
    overlap_max: float | None = None,
    batch_id: str | None = None,
    defects_json: str | None = None,
    increment_json: str | None = None,
) -> dict[str, Any]:
    """建一条方案行并原样返回（含五个角度字段）。
    """
    plan_id = uuid4().hex
    created_at = now_ms()
    conn.execute(
        "INSERT INTO narration_plans (id, project_id, narration_mode, episode_ids, plan_data,"
        " status, created_at, angle, angle_reason, variant_index, overlap_max, batch_id,"
        " defects_json, increment_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            plan_id,
            project_id,
            narration_mode,
            json.dumps(episode_ids),
            json.dumps(plan_data, ensure_ascii=False),
            status,
            created_at,
            angle,
            angle_reason,
            variant_index,
            overlap_max,
            batch_id,
            defects_json,
            increment_json,
        ),
    )
    conn.commit()
    return {
        "id": plan_id,
        "project_id": project_id,
        "narration_mode": narration_mode,
        "episode_ids": episode_ids,
        "plan_data": plan_data,
        "status": status,
        "created_at": created_at,
        "angle": angle,
        "angle_reason": angle_reason,
        "variant_index": variant_index,
        "overlap_max": overlap_max,
        "batch_id": batch_id,
        # B10 评分三列：新建行恒未评分（与迁移的 NULL 默认一致）
        "score_total": None,
        "score_dims": None,
        "suggestion": None,
        "defects": json.loads(defects_json) if defects_json else [],
        "increment": json.loads(increment_json) if increment_json else None,
    }


def list_by_project(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    """项目全部方案，最近优先。
    """
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM narration_plans WHERE project_id = ?"
        " ORDER BY created_at DESC, id",
        (project_id,),
    ).fetchall()
    return [_row_to_dict(row) for row in rows]


def list_by_batch(
    conn: sqlite3.Connection, project_id: str, batch_id: str
) -> list[dict[str, Any]]:
    """一次 plan_variants 调用产出的整组方案，按 (模式, 变体号) 升序。
    """
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM narration_plans"
        " WHERE project_id = ? AND batch_id = ?"
        " ORDER BY narration_mode, variant_index",
        (project_id, batch_id),
    ).fetchall()
    return [_row_to_dict(row) for row in rows]


def get(conn: sqlite3.Connection, plan_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM narration_plans WHERE id = ?", (plan_id,)
    ).fetchone()
    return _row_to_dict(row) if row else None


def pending_review_count(conn: sqlite3.Connection) -> int:
    """各剧「最新一批」方案中还没提交过渲染的条数——工作台「待审查方案」的唯一真相源。

    语义与审查工作区的实际用法对齐：
    - 只看每剧最近一次规划批次（最新方案所在 batch）；历史批次里没被采用的
      旧方案是正常沉淀，不算「待审查」，否则计数只增不减。
    - 提交过渲染 = export_jobs 里存在引用该方案的行（任意状态——失败的
      提交同样说明它已被审查过，不该回头再催）。
    - 最新方案没有 batch_id（老库行）：退化为只看这一条是否提交过。
    """
    latest_rows = conn.execute(
        "SELECT p.project_id, p.batch_id FROM narration_plans p"
        " WHERE p.id = (SELECT p2.id FROM narration_plans p2"
        "  WHERE p2.project_id = p.project_id"
        "  ORDER BY p2.created_at DESC, p2.id LIMIT 1)"
    ).fetchall()
    total = 0
    for project_id, batch_id in latest_rows:
        if batch_id:
            plan_ids = [
                str(row[0])
                for row in conn.execute(
                    "SELECT id FROM narration_plans WHERE project_id = ? AND batch_id = ?",
                    (project_id, batch_id),
                ).fetchall()
            ]
        else:
            newest = conn.execute(
                "SELECT id FROM narration_plans WHERE project_id = ?"
                " ORDER BY created_at DESC, id LIMIT 1",
                (project_id,),
            ).fetchone()
            plan_ids = [str(newest[0])] if newest else []
        if not plan_ids:
            continue
        marks = ",".join("?" for _ in plan_ids)
        submitted = conn.execute(
            f"SELECT COUNT(DISTINCT narration_plan_id) FROM export_jobs"
            f" WHERE narration_plan_id IN ({marks})",
            plan_ids,
        ).fetchone()[0]
        total += len(plan_ids) - int(submitted)
    return total
