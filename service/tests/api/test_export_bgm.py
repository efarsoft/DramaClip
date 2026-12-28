"""BGM 床选曲门禁（export._pick_bgm_track）：设置/曲库/文件三层关，任一层不过＝现状出片。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dramaclip.api import export as export_api
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.infra.storage.repos import bgm as bgm_repo
from dramaclip.transport.notify import Notifier


def _context(memory_db: sqlite3.Connection, tmp_path: Path, **settings: str) -> SimpleNamespace:
    sent: list[dict[str, Any]] = []
    return SimpleNamespace(
        conn=memory_db,
        settings={"export.bgm": "1", **settings},
        notifier=Notifier(sent.append),
        sent=sent,
    )


def _plan(mode: str = "full_narration") -> PlanData:
    return PlanData(
        mode=mode,
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=8.0, audio="narration",
                subtitle_text="她攥紧了指节", emotion_label="suspense",  # type: ignore[arg-type]
            )
        ],
    )


def _seed_track(memory_db: sqlite3.Connection, tmp_path: Path, *, present: bool = True) -> Path:
    track = tmp_path / "bgm" / "suspense_a.mp3"
    if present:
        track.parent.mkdir(parents=True, exist_ok=True)
        track.write_bytes(b"fake-audio")
    bgm_repo.upsert_track(
        memory_db, file_path=str(track), emotion="suspense",
        duration_s=120.0, bpm=110.0,
    )
    return track


def test_pick_returns_track_and_emits_notice(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    track = _seed_track(memory_db, tmp_path)
    assert export_api._pick_bgm_track(context, _plan()) == track
    assert any("BGM 床" in str(m["params"]["message"]) for m in context.sent)


def test_pick_none_when_setting_off(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    context = _context(memory_db, tmp_path, **{"export.bgm": "0"})
    _seed_track(memory_db, tmp_path)
    assert export_api._pick_bgm_track(context, _plan()) is None


def test_pick_none_when_mode_excluded(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """raw_clip/dialogue_narration 源片自带 BGM：selector 的模式门禁说了算。"""
    context = _context(memory_db, tmp_path)
    _seed_track(memory_db, tmp_path)
    assert export_api._pick_bgm_track(context, _plan(mode="raw_clip")) is None


def test_pick_none_when_library_empty(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    context = _context(memory_db, tmp_path)
    assert export_api._pick_bgm_track(context, _plan()) is None


def test_pick_none_and_degraded_when_file_missing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """曲目登记还在、文件被删：不猜，留痕跳过（提示重扫素材库）。"""
    context = _context(memory_db, tmp_path)
    _seed_track(memory_db, tmp_path, present=False)
    assert export_api._pick_bgm_track(context, _plan()) is None
    assert any("BGM 曲目文件缺失" in str(m["params"]["message"]) for m in context.sent)


# ---- E1 按情绪分段（`_plan_bgm`）：cue 与单曲二选一 ---------------------------------


def _two_emotion_plan() -> PlanData:
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=12.0, audio="narration",
                subtitle_text="她攥紧了指节", emotion_label="suspense",  # type: ignore[arg-type]
            ),
            TimelineSegment(
                episode_id="ep1", start=12.0, end=24.0, audio="narration",
                subtitle_text="雨停了", emotion_label="sadness",  # type: ignore[arg-type]
            ),
        ],
    )


def _seed_two_emotions(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    for emotion in ("suspense", "sadness"):
        track = tmp_path / "bgm" / f"{emotion}_a.mp3"
        track.parent.mkdir(parents=True, exist_ok=True)
        track.write_bytes(b"fake-audio")
        bgm_repo.upsert_track(
            memory_db, file_path=str(track), emotion=emotion, duration_s=120.0, bpm=110.0
        )


def test_cue_mode_splits_by_emotion(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """默认 cue：两种情绪 → 两条 cue，各带自己的曲子；单曲槽位留空。"""
    context = _context(memory_db, tmp_path)
    _seed_two_emotions(memory_db, tmp_path)
    track, cues = export_api._plan_bgm(context, _two_emotion_plan())
    assert track is None and cues is not None
    assert [cue.emotion for cue in cues] == ["suspense", "sadness"]
    assert all(cue.track is not None for cue in cues)
    assert any("按情绪分 2 段" in str(m["params"]["message"]) for m in context.sent)


def test_single_mode_keeps_one_bed(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """audio.bgm_mode=single：整片一床（旧行为，A/B 与回退都用它）。"""
    context = _context(memory_db, tmp_path, **{"audio.bgm_mode": "single"})
    _seed_two_emotions(memory_db, tmp_path)
    track, cues = export_api._plan_bgm(context, _two_emotion_plan())
    assert track is not None and cues is None


def test_one_emotion_plan_stays_single(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """单一情绪的计划不走 cue：那一条 cue 等于旧「一片一床」，走单曲可保证逐字节不变。"""
    context = _context(memory_db, tmp_path)
    _seed_two_emotions(memory_db, tmp_path)
    track, cues = export_api._plan_bgm(context, _plan())
    assert track is not None and cues is None


def test_cue_mode_without_any_track_stays_silent(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """一条可播的曲都没有：整条床都是静音——那就干脆不铺，成片逐字节不变。"""
    context = _context(memory_db, tmp_path)
    for emotion in ("suspense", "sadness"):
        track = tmp_path / "bgm" / f"{emotion}.mp3"
        track.parent.mkdir(parents=True, exist_ok=True)
        track.write_bytes(b"fake-audio")
        bgm_repo.upsert_track(
            memory_db, file_path=str(track), emotion=emotion, duration_s=120.0, bpm=110.0
        )
    # 曲目登记在盘但文件删掉 → 选曲拿到 track、拼床时才缺；这里直接清盘
    for path in (tmp_path / "bgm").iterdir():
        path.unlink()
    track, cues = export_api._plan_bgm(context, _two_emotion_plan())
    assert cues is None, "全静音的床不许铺（会白多一代转码）"


# ---- M1b 出片模板卡显式允许 BGM（raw_clip 高光混剪卡） -----------------------------


def test_raw_clip_allowed_by_template_card_gets_bgm_track(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """出片模板卡显式带了 BGM 参数：越过 raw_clip 模式门禁，设置/曲库门禁不变。"""
    context = _context(memory_db, tmp_path)
    track = _seed_track(memory_db, tmp_path)
    raw_plan = _plan(mode="raw_clip")
    assert export_api._pick_bgm_track(context, raw_plan, allow_mode_off=True) == track
    bed, cues = export_api._plan_bgm(context, raw_plan, allow_mode_off=True)
    assert bed == track and cues is None


def test_raw_clip_allowed_still_respects_bgm_setting_off(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """allow_mode_off 只越过模式门禁；export.bgm=0 时照旧不铺床。"""
    context = _context(memory_db, tmp_path, **{"export.bgm": "0"})
    _seed_track(memory_db, tmp_path)
    raw_plan = _plan(mode="raw_clip")
    assert export_api._pick_bgm_track(context, raw_plan, allow_mode_off=True) is None
    assert export_api._plan_bgm(context, raw_plan, allow_mode_off=True) == (None, None)
