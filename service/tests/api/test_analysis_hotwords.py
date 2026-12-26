"""人工热词的剧级隔离（2026-11-12 业主裁决：全局键改项目级）。

一部剧点名的专名只喂这一部剧；全局残留（老库里删不净的手改行）不再被消费。
走 OCR 关闭分支直取热词合并结果，不起作业线程。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from dramaclip.flows import analysis_job
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _project(
    memory_db: sqlite3.Connection, tmp_path: Path, name: str
) -> tuple[str, list[dict[str, Any]]]:
    project = projects_repo.create(memory_db, name, str(tmp_path / name))
    project_id = str(project["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [
            {
                "episode_number": 1,
                "source_path": str(tmp_path / f"{name}-1.mp4"),
                "duration": 60.0,
            }
        ],
    )
    return project_id, episodes_repo.list_by_project(memory_db, project_id)


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        # 全局键残留：即使有人往库里手写回全局行，也不得再被消费（跨剧泄漏源）
        settings={"analysis.ocr_enabled": "0", "asr.hotwords_extra": "全局残留"},
    )


def test_hotwords_come_from_the_project_not_the_global_settings(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    drama_a, episodes_a = _project(memory_db, tmp_path, "历史剧")
    drama_b, episodes_b = _project(memory_db, tmp_path, "现代剧")
    projects_repo.update_settings(memory_db, drama_a, {"asr.hotwords_extra": "骆养性、崇祯"})

    context = _context(memory_db, tmp_path)
    hotwords_a = analysis_job._mine_hotwords(  # noqa: SLF001 - 直取阶段 A 的合并结果
        context, episodes_a, threading.Event(), project_id=drama_a
    )[3]
    hotwords_b = analysis_job._mine_hotwords(  # noqa: SLF001
        context, episodes_b, threading.Event(), project_id=drama_b
    )[3]

    assert "骆养性" in hotwords_a and "崇祯" in hotwords_a, "点名的专名要进本剧热词表"
    assert "全局残留" not in hotwords_a, "全局键不得再被消费"
    assert hotwords_b == "", "没点名热词的剧不吃别剧的热词"


def test_hotwords_accept_all_declared_separators(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """顿号/全角逗号/半角逗号/空格四种分隔皆收（与全局键时代同一合并器）。"""
    drama, episodes = _project(memory_db, tmp_path, "分隔剧")
    projects_repo.update_settings(
        memory_db, drama, {"asr.hotwords_extra": "甲、乙，丙, 丁"}
    )
    hotwords = analysis_job._mine_hotwords(  # noqa: SLF001
        _context(memory_db, tmp_path), episodes, threading.Event(), project_id=drama
    )[3]
    assert hotwords.split() == ["甲", "乙", "丙", "丁"]


def _noting_context(
    memory_db: sqlite3.Connection, tmp_path: Path, transcriber: Any
) -> tuple[SimpleNamespace, list[tuple[str, str]]]:
    lines: list[tuple[str, str]] = []
    context = _context(memory_db, tmp_path)
    context.notifier = SimpleNamespace(
        log=lambda level, message, **_kw: lines.append((level, message))
    )
    context.analysis_runtime = SimpleNamespace(transcriber=transcriber)
    return context, lines


def test_engine_that_cannot_take_hotwords_is_announced(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """SenseVoice / 百炼吃不下热词：任务日志说清楚是谁、丢了几个、该怎么办。"""
    context, lines = _noting_context(
        memory_db,
        tmp_path,
        lambda: SimpleNamespace(name="sensevoice", supports_hotwords=False),
    )

    analysis_job._note_hotword_support(context, "骆养性 崇祯", "job-1")

    assert len(lines) == 1
    level, message = lines[0]
    assert level == "warn"
    assert "sensevoice" in message and "2 个" in message and "Paraformer" in message


def test_hotword_notice_stays_quiet_when_nothing_is_lost(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    built: list[int] = []
    context, lines = _noting_context(
        memory_db,
        tmp_path,
        lambda: built.append(1) or SimpleNamespace(name="paraformer", supports_hotwords=True),
    )

    analysis_job._note_hotword_support(context, "骆养性", "job-1")  # 引擎吃得下
    analysis_job._note_hotword_support(context, "  ", "job-1")  # 本来就没有热词

    assert lines == []
    assert len(built) == 1, "没有热词时不该去碰引擎——引擎构建本身可能失败"


def test_hotword_notice_survives_an_engine_that_fails_to_build(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """引擎建不起来由逐集分析照旧报错；留痕这一步不许抢跑把作业带倒。"""

    def _boom() -> None:
        raise RuntimeError("模型加载失败")

    context, lines = _noting_context(memory_db, tmp_path, _boom)

    analysis_job._note_hotword_support(context, "骆养性", "job-1")

    assert lines == []


def _timing_context(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> SimpleNamespace:
    context = _context(memory_db, tmp_path)
    context.settings["analysis.ocr_enabled"] = "1"
    context.notifier = SimpleNamespace(
        log=lambda *_a, **_k: None, progress=lambda *_a, **_k: None
    )
    return context


def test_mining_times_real_extract_but_not_cache_hits(
    monkeypatch, memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    drama, episodes = _project(memory_db, tmp_path, "计时剧")
    context = _timing_context(memory_db, tmp_path)
    recorded: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        analysis_job.metrics,
        "record",
        lambda _data_dir, event, **fields: recorded.append((event, fields)),
    )
    extract = Mock()
    monkeypatch.setattr(analysis_job, "_extract_bars", extract)

    def _slow_extract(*_a, **_k):
        time.sleep(0.05)
        return [], None, None

    # 第一次：缓存未命中，真实抽取墙钟为正且不超过 mining 总墙钟。
    monkeypatch.setattr(analysis_job, "_cached_mining", lambda *_a, **_k: None)
    extract.side_effect = _slow_extract
    analysis_job._mine_hotwords(
        context, episodes, threading.Event(), project_id=drama
    )
    miss = next(fields for event, fields in recorded if event == "analysis_mining")
    assert extract.call_count == 1
    assert miss["extract_wall_s"] >= 0.03
    assert miss["wall_s"] >= miss["extract_wall_s"]

    # 第二次：跨轮缓存命中，不调用抽取，extract_wall_s 归零（读库不计抽取）。
    recorded.clear()
    extract.reset_mock()
    monkeypatch.setattr(
        analysis_job,
        "_cached_mining",
        lambda *_a, **_k: ([], (0.7, 0.9), None),
    )
    analysis_job._mine_hotwords(
        context, episodes, threading.Event(), project_id=drama
    )
    hit = next(fields for event, fields in recorded if event == "analysis_mining")
    extract.assert_not_called()
    assert hit["extract_wall_s"] == 0.0
    assert hit["cache_hits"] == 1
    assert "wall_s" in hit
