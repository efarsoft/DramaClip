"""speaker_clusters 表仓储（跨集说话人声纹质心，每集每个角色标签一条）。

为什么单独存：角色A/B 是**集内**按说话时长排的簇编号，同一部剧里第 1 集的
角色A 与第 9 集的角色A 不是同一个人（《莞城那条街》实据）。要把角色A 这类
编号换成跨集固定的人，就得留下声纹质心做跨集匹配——声纹只在分析进程里
算过一次，不落库就永远只能靠重新转写。
"""

from __future__ import annotations

import sqlite3
from typing import Any

import numpy as np

from dramaclip.infra.clock import now_ms


def replace_for_episode(
    conn: sqlite3.Connection,
    episode_id: str,
    project_id: str,
    rows: list[dict[str, Any]],
) -> None:
    """整集覆盖写（重跑分析时旧质心必须作废，避免新旧混在一张表里比大小）。"""
    conn.execute("DELETE FROM speaker_clusters WHERE episode_id = ?", (episode_id,))
    stamp = now_ms()
    conn.executemany(
        "INSERT INTO speaker_clusters"
        " (episode_id, project_id, label, centroid, seconds, seg_count, purity, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                episode_id,
                project_id,
                str(row["label"]),
                np.asarray(row["centroid"], dtype="float32").tobytes(),
                float(row["seconds"]),
                int(row["seg_count"]),
                float(row.get("purity", 0.0)),
                stamp,
            )
            for row in rows
        ],
    )
    conn.commit()


def list_by_project(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    """项目全部集全部标签的质心；episode_number 一并取出（对齐按集序推进）。"""
    rows = conn.execute(
        "SELECT c.episode_id, c.label, c.centroid, c.seconds, c.seg_count,"
        "       c.purity, e.episode_number"
        " FROM speaker_clusters c JOIN episodes e ON e.id = c.episode_id"
        " WHERE c.project_id = ?"
        " ORDER BY e.episode_number, c.label",
        (project_id,),
    ).fetchall()
    return [
        {
            "episode_id": str(row[0]),
            "label": str(row[1]),
            "centroid": np.frombuffer(row[2], dtype="float32").tolist(),
            "seconds": float(row[3]),
            "seg_count": int(row[4]),
            "purity": float(row[5]),
            "episode_number": int(row[6]),
        }
        for row in rows
    ]


def delete_by_project(conn: sqlite3.Connection, project_id: str) -> None:
    conn.execute("DELETE FROM speaker_clusters WHERE project_id = ?", (project_id,))
    conn.commit()
