"""episode_prescreen 表仓储（预筛结果，每集一条）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from dramaclip.infra.clock import now_ms


def upsert(
    conn: sqlite3.Connection,
    episode_id: str,
    *,
    audio_peak_density: float,
    scene_cut_density: float,
    voice_activity_ratio: float,
    motion_intensity: float,
    prescreen_score: float,
    recommended: bool,
) -> None:
    conn.execute(
        "INSERT INTO episode_prescreen"
        " (episode_id, audio_peak_density, scene_cut_density, voice_activity_ratio,"
        "  motion_intensity, prescreen_score, recommended, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(episode_id) DO UPDATE SET"
        " audio_peak_density = excluded.audio_peak_density,"
        " scene_cut_density = excluded.scene_cut_density,"
        " voice_activity_ratio = excluded.voice_activity_ratio,"
        " motion_intensity = excluded.motion_intensity,"
        " prescreen_score = excluded.prescreen_score,"
        " recommended = excluded.recommended,"
        " created_at = excluded.created_at",
        (
            episode_id,
            audio_peak_density,
            scene_cut_density,
            voice_activity_ratio,
            motion_intensity,
            prescreen_score,
            int(recommended),
            now_ms(),
        ),
    )
    conn.commit()


def set_recommended(conn: sqlite3.Connection, episode_id: str, recommended: bool) -> None:
    """改「是否放行进精转」：放行集由作业体按集序统一裁定（不是引擎按分数自断）。"""
    conn.execute(
        "UPDATE episode_prescreen SET recommended = ? WHERE episode_id = ?",
        (int(recommended), episode_id),
    )
    conn.commit()


def get(conn: sqlite3.Connection, episode_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT episode_id, audio_peak_density, scene_cut_density, voice_activity_ratio,"
        " motion_intensity, prescreen_score, recommended, created_at"
        " FROM episode_prescreen WHERE episode_id = ?",
        (episode_id,),
    ).fetchone()
    if row is None:
        return None
    keys = (
        "episode_id",
        "audio_peak_density",
        "scene_cut_density",
        "voice_activity_ratio",
        "motion_intensity",
        "prescreen_score",
        "recommended",
        "created_at",
    )
    return dict(zip(keys, row, strict=True))
