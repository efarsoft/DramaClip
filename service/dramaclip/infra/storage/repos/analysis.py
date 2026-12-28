"""episode_analysis 表仓储（upsert 语义：重分析覆盖旧结果）。"""

from __future__ import annotations

import sqlite3
import time
from typing import Any
from uuid import uuid4


def upsert(
    conn: sqlite3.Connection,
    episode_id: str,
    *,
    asr_segments: str,
    scene_data: str | None,
    audio_features: str | None,
    conflict_scores: str | None = None,
    highlights: str | None = None,
    genre: str | None = None,
    ocr_segments: str | None = None,
    subtitle_band: str | None = None,
    visual_track: str | None = None,
) -> None:
    now = int(time.time() * 1000)
    conn.execute(
        "INSERT INTO episode_analysis"
        " (id, episode_id, asr_segments, scene_data, audio_features,"
        "  conflict_scores, highlights, genre, ocr_segments, subtitle_band,"
        "  visual_track, analyzed_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(episode_id) DO UPDATE SET"
        " asr_segments = excluded.asr_segments, scene_data = excluded.scene_data,"
        " audio_features = excluded.audio_features, conflict_scores = excluded.conflict_scores,"
        " highlights = excluded.highlights, genre = excluded.genre,"
        " ocr_segments = COALESCE(excluded.ocr_segments, episode_analysis.ocr_segments),"
        " subtitle_band = COALESCE(excluded.subtitle_band, episode_analysis.subtitle_band),"
        " visual_track = COALESCE(excluded.visual_track, episode_analysis.visual_track),"
        " analyzed_at = excluded.analyzed_at",
        (
            uuid4().hex,
            episode_id,
            asr_segments,
            scene_data,
            audio_features,
            conflict_scores,
            highlights,
            genre,
            ocr_segments,
            subtitle_band,
            visual_track,
            now,
        ),
    )
    conn.commit()


def update_ocr_segments(conn: sqlite3.Connection, episode_id: str, segments_json: str) -> bool:
    """仅覆盖 ocr_segments（OCR 通道结果），其余列保留。"""
    cursor = conn.execute(
        "UPDATE episode_analysis SET ocr_segments = ?, analyzed_at = ? WHERE episode_id = ?",
        (segments_json, int(time.time() * 1000), episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def save_ocr_snapshot(conn: sqlite3.Connection, episode_id: str, segments_json: str) -> None:
    """挖掘阶段提前落 OCR 文本；此时可能还没有 ASR/语义行。

    ``asr_segments`` 列历史上为 NOT NULL，OCR-only 行用空数组占位，并由
    ``ocr_segments`` 非空 + 空 ASR 表达“字幕已就绪、转写未完成”。冲突更新只动
    OCR 列：已完成集的 ASR、语义结果与首次 analyzed_at 都不能被挖掘阶段覆盖。
    """
    now = int(time.time() * 1000)
    conn.execute(
        "INSERT INTO episode_analysis"
        " (id, episode_id, asr_segments, ocr_segments, analyzed_at)"
        " VALUES (?, ?, '[]', ?, ?)"
        " ON CONFLICT(episode_id) DO UPDATE SET"
        " ocr_segments = excluded.ocr_segments",
        (uuid4().hex, episode_id, segments_json, now),
    )
    conn.commit()


def update_visual_track(conn: sqlite3.Connection, episode_id: str, track_json: str | None) -> bool:
    """仅覆盖 visual_track（VL 画面轨 JSON，传 None 即清空），其余列保留。"""
    cursor = conn.execute(
        "UPDATE episode_analysis SET visual_track = ?, analyzed_at = ? WHERE episode_id = ?",
        (track_json, int(time.time() * 1000), episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def update_subtitle_band(conn: sqlite3.Connection, episode_id: str, band_json: str) -> bool:
    """仅覆盖 subtitle_band（A2 源硬字幕带，JSON [top, bottom]），其余列保留。"""
    cursor = conn.execute(
        "UPDATE episode_analysis SET subtitle_band = ?, analyzed_at = ? WHERE episode_id = ?",
        (band_json, int(time.time() * 1000), episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def set_characters(conn: sqlite3.Connection, episode_id: str, characters_json: str) -> bool:
    """仅覆盖 characters（人物识别结果落库），其余列保留。

    人物表是 speaker 重建作业的产物：分析 upsert 不写它（识别依赖全剧对齐，
    单集分析完成时还没有 mapping）；重建作业每次全量刷新。analyzed_at 不动——
    它是“分析完成时间”，人物表可以在分析完成很久之后因改名字而刷新。
    """
    cursor = conn.execute(
        "UPDATE episode_analysis SET characters = ? WHERE episode_id = ?",
        (characters_json, episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def update_asr_segments(conn: sqlite3.Connection, episode_id: str, segments_json: str) -> bool:
    """仅覆盖 asr_segments（用户修正转写），其余语义列保留。"""
    cursor = conn.execute(
        "UPDATE episode_analysis SET asr_segments = ?, analyzed_at = ? WHERE episode_id = ?",
        (segments_json, int(time.time() * 1000), episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def update_semantic(
    conn: sqlite3.Connection,
    episode_id: str,
    *,
    conflict_scores: str,
    highlights: str,
    genre: str | None,
) -> bool:
    """仅覆盖语义结果列（修正 ASR 后重跑语义），转写/场景/音频保留。"""
    cursor = conn.execute(
        "UPDATE episode_analysis SET conflict_scores = ?, highlights = ?, genre = ?,"
        " analyzed_at = ? WHERE episode_id = ?",
        (conflict_scores, highlights, genre, int(time.time() * 1000), episode_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def get(conn: sqlite3.Connection, episode_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, episode_id, asr_segments, scene_data, audio_features, conflict_scores,"
        " highlights, genre, characters, ocr_segments, subtitle_band, visual_track, analyzed_at"
        " FROM episode_analysis WHERE episode_id = ?",
        (episode_id,),
    ).fetchone()
    if row is None:
        return None
    keys = (
        "id",
        "episode_id",
        "asr_segments",
        "scene_data",
        "audio_features",
        "conflict_scores",
        "highlights",
        "genre",
        "characters",
        "ocr_segments",
        "subtitle_band",
        "visual_track",
        "analyzed_at",
    )
    return dict(zip(keys, row, strict=True))


def get_visual_track(conn: sqlite3.Connection, episode_id: str) -> str | None:
    """只取 visual_track 列（VL 画面轨 JSON）：配乐情绪校准只读这一列，不搬整行大 JSON。"""
    row = conn.execute(
        "SELECT visual_track FROM episode_analysis WHERE episode_id = ?", (episode_id,)
    ).fetchone()
    if row is None or row[0] is None:
        return None
    return str(row[0])


def exists(conn: sqlite3.Connection, episode_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM episode_analysis WHERE episode_id = ?", (episode_id,)
    ).fetchone()
    return row is not None
