"""分析两段写入：第一层（转写/场景/音频/OCR）先落库、语义层完成才标 done。

钉三件事：①语义层挂 → 转写结果已落库（语义列空）、集标 failed——最贵的转写
不被最易挂的 LLM 连坐；②同签名重入 → 转写器不再被调、只补语义并标 done；
③签名不同 / 第一层产物损坏 → 全量重算，绝不沿用不属于这份源的旧转写。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.engines.analysis import pipeline
from dramaclip.engines.analysis.models import AsrSegment, AudioFeatures, SceneInfo
from dramaclip.engines.analysis.pipeline import EpisodeRawAnalysis
from dramaclip.engines.semantic.models import SemanticResult
from dramaclip.flows import analysis_episode as analysis_episode
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier

_SIG = "sig-1"


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        settings={"analysis.ocr_enabled": "0"},
        analysis_runtime=SimpleNamespace(transcriber=lambda: SimpleNamespace(name="fake")),
        job_store=SimpleNamespace(
            set_progress=lambda *a, **k: None,
            append_detail=lambda *a, **k: None,
        ),
        notifier=Notifier(lambda _m: None),
    )


def _episode(memory_db: sqlite3.Connection, tmp_path: Path) -> dict:
    project = projects_repo.create(memory_db, "剧", str(tmp_path))
    episodes_repo.replace_all(
        memory_db,
        str(project["id"]),
        [{"episode_number": 1, "source_path": str(tmp_path / "ep1.mp4"), "duration": 60.0}],
    )
    return episodes_repo.list_by_project(memory_db, str(project["id"]))[0]


def _has_text(record: dict, text: str) -> bool:
    segments = json.loads(record["asr_segments"])
    return any(text in str(item.get("text", "")) for item in segments)


def _raw() -> EpisodeRawAnalysis:
    return EpisodeRawAnalysis(
        asr_segments=[AsrSegment(start=0.0, end=1.0, text="台词", words=[])],
        scenes=[SceneInfo(start=0.0, end=1.0)],
        audio=AudioFeatures(energy_curve=[[0.0, 0.1]]),
    )


def _run_analyze(
    monkeypatch: pytest.MonkeyPatch,
    context: SimpleNamespace,
    episode: dict,
    *,
    enhance_fails: bool,
) -> tuple[bool, dict[str, int]]:
    calls = {"pipeline": 0, "enhance": 0}

    def fake_pipeline(**_kwargs: object) -> EpisodeRawAnalysis:
        calls["pipeline"] += 1
        return _raw()

    def fake_enhance(_raw: EpisodeRawAnalysis, _settings: object, **_kw: object) -> SemanticResult:
        calls["enhance"] += 1
        if enhance_fails:
            raise RuntimeError("LLM 403")
        return SemanticResult()

    monkeypatch.setattr(pipeline, "analyze_episode", fake_pipeline)
    monkeypatch.setattr(analysis_api.semantic_pipeline, "enhance", fake_enhance)
    monkeypatch.setattr(analysis_episode, "_current_signature", lambda _ctx, _ep: _SIG)
    ok = analysis_api._analyze_one(
        context, "job1", episode, 0, 1, "zh", threading.Event()
    )
    return ok, calls


def test_semantic_failure_keeps_transcription(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)

    ok, _calls = _run_analyze(monkeypatch, context, episode, enhance_fails=True)

    assert ok is False
    record = analysis_repo.get(memory_db, str(episode["id"]))
    assert record is not None and _has_text(record, "台词"), "转写结果必须已落库"
    assert not record["conflict_scores"], "语义列必须为空（重入判据的依据）"
    assert episodes_repo.get(memory_db, str(episode["id"]))["status"] == "failed"


def test_retry_same_signature_skips_transcription(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)

    _run_analyze(monkeypatch, context, episode, enhance_fails=True)
    episode = episodes_repo.get(memory_db, str(episode["id"]))
    ok, calls = _run_analyze(monkeypatch, context, episode, enhance_fails=False)

    assert ok is True
    assert calls["pipeline"] == 0, "同签名重入不许重跑转写"
    assert calls["enhance"] == 1
    record = analysis_repo.get(memory_db, str(episode["id"]))
    assert record["conflict_scores"] is not None
    assert episodes_repo.get(memory_db, str(episode["id"]))["status"] == "done"


def test_signature_mismatch_redoes_everything(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    analysis_repo.upsert(
        context.conn,
        str(episode["id"]),
        asr_segments='[{"start":0,"end":1,"text":"旧源台词","words":[]}]',
        scene_data="[]",
        audio_features="{}",
        conflict_scores="[]",
        highlights="[]",
        genre="",
    )
    episodes_repo.set_source_signature(memory_db, str(episode["id"]), "old-source")

    ok, calls = _run_analyze(monkeypatch, context, episode, enhance_fails=False)

    assert ok is True
    assert calls["pipeline"] == 1, "签名失配必须全量重算"
    record = analysis_repo.get(memory_db, str(episode["id"]))
    assert _has_text(record, "台词"), "新转写必须盖掉旧源产物"


def test_corrupt_first_layer_redoes_everything(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    analysis_repo.upsert(
        context.conn,
        str(episode["id"]),
        asr_segments="not-json",
        scene_data=None,
        audio_features=None,
        conflict_scores=None,
    )

    ok, calls = _run_analyze(monkeypatch, context, episode, enhance_fails=False)

    assert ok is True
    assert calls["pipeline"] == 1, "第一层产物损坏按不可续走全量重算"


def test_ocr_only_placeholder_reruns_transcription(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OCR 挖掘预写的 ``asr_segments='[]'`` 不是可续跑的第一层转写产物。"""
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    analysis_repo.save_ocr_snapshot(
        memory_db,
        str(episode["id"]),
        json.dumps([{"start": 0.0, "end": 1.0, "text": "字幕草稿"}]),
    )
    episodes_repo.set_source_signature(memory_db, str(episode["id"]), _SIG)

    ok, calls = _run_analyze(monkeypatch, context, episode, enhance_fails=False)

    assert ok is True
    assert calls["pipeline"] == 1, "空 ASR 占位必须触发真实转写，不能直接补空语义"
    record = analysis_repo.get(memory_db, str(episode["id"]))
    assert record is not None and _has_text(record, "台词")
    assert json.loads(record["ocr_segments"])[0]["text"] == "字幕草稿"


def test_llm_stamp_change_resumes_first_layer(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """语义 stamp 失配（源段相同）→ 第一层照样复用，语义列有值也重跑覆盖。

    此前 `_resumable_raw` 要求组合签名完全相等：上轮死在语义层之后又换了 LLM
    配置，重入会整段全量重算——最贵的转写被最便宜的配置变更连坐。
    """
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    # 每轮 _analyze_one 只取一次签名（_reentry_signature，全程复用同一值）。
    stamps = iter(["src-1|stamp-a", "src-1|stamp-b"])

    def _signature(_ctx: object, _ep: object) -> str:
        return next(stamps)

    calls = {"pipeline": 0, "enhance": 0}

    def fake_pipeline(**_kwargs: object) -> EpisodeRawAnalysis:
        calls["pipeline"] += 1
        return _raw()

    def fake_enhance(_raw: EpisodeRawAnalysis, _settings: object, **_kw: object) -> SemanticResult:
        calls["enhance"] += 1
        return SemanticResult()

    monkeypatch.setattr(pipeline, "analyze_episode", fake_pipeline)
    monkeypatch.setattr(analysis_api.semantic_pipeline, "enhance", fake_enhance)
    monkeypatch.setattr(analysis_episode, "_current_signature", _signature)

    assert analysis_api._analyze_one(context, "job1", episode, 0, 1, "zh", threading.Event())
    assert calls["pipeline"] == 1 and calls["enhance"] == 1

    episode = episodes_repo.get(memory_db, str(episode["id"]))
    assert analysis_api._analyze_one(context, "job1", episode, 0, 1, "zh", threading.Event())

    assert calls["pipeline"] == 1, "源段相同：第一层保留（stamp 失配不再连坐）"
    assert calls["enhance"] == 2, "语义层按新 stamp 重跑"
    refreshed = episodes_repo.get(memory_db, str(episode["id"]))
    assert refreshed["source_signature"] == "src-1|stamp-b", "新 stamp 落库"
    assert refreshed["status"] == "done"


def test_strict_asr_rerun_reuses_unchanged_vision_and_media_features(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """点名重转写只强制 ASR：源与画面配置未变时，VL/场景/音频不陪跑。"""
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    sheet_path = tmp_path / "sheet.png"
    sheet_path.write_bytes(b"sheet")
    calls = {"pipeline": 0, "vision": 0}
    captured: dict[str, object] = {}

    def fake_pipeline(**kwargs: object) -> EpisodeRawAnalysis:
        calls["pipeline"] += 1
        captured.update(kwargs)
        return _raw()

    def fake_describe(*_args: object, **_kwargs: object):
        calls["vision"] += 1
        return [{"t": 1.0, "scene": "旧画面"}]

    def fake_enhance(_raw: EpisodeRawAnalysis, _settings: object, **_kw: object) -> SemanticResult:
        return SemanticResult()

    monkeypatch.setattr(pipeline, "analyze_episode", fake_pipeline)
    monkeypatch.setattr(analysis_api.semantic_pipeline, "enhance", fake_enhance)
    monkeypatch.setattr(analysis_episode, "_current_signature", lambda _ctx, _ep: "src|llm|vision")
    monkeypatch.setattr(analysis_episode, "_vision_stamp", lambda _settings: "vision")
    monkeypatch.setattr(analysis_episode, "_contact_sheet", lambda *_a, **_k: str(sheet_path))
    monkeypatch.setattr(analysis_episode, "_describe_frames", fake_describe)

    assert analysis_api._analyze_one(context, "job1", episode, 0, 1, "zh", threading.Event())
    done = episodes_repo.get(memory_db, str(episode["id"]))
    assert calls["pipeline"] == 1 and calls["vision"] == 1

    def forbidden_vision(*_args: object, **_kwargs: object):
        raise AssertionError("画面配置未变，strict ASR 重跑不应重新请求 VL")

    monkeypatch.setattr(analysis_episode, "_describe_frames", forbidden_vision)
    assert analysis_api._analyze_one(
        context, "job1", done, 0, 1, "zh", threading.Event(), resume_strict=True
    )

    assert calls["pipeline"] == 2
    assert calls["vision"] == 1
    assert len(captured["cached_scenes"]) == 1
    assert isinstance(captured["cached_audio"], AudioFeatures)
    track = json.loads(analysis_repo.get_visual_track(memory_db, str(episode["id"])))
    assert track["frames"] == [{"t": 1.0, "scene": "旧画面"}]
    assert track["contact_sheet"] == str(sheet_path)

    metrics_file = tmp_path / "logs" / "metrics.jsonl"
    rows = [json.loads(line) for line in metrics_file.read_text(encoding="utf-8").splitlines()]
    final = [row for row in rows if row["event"] == "analysis_episode"][-1]
    assert "画面理解" in final["reused_stages"]
    assert "场景检测" in final["reused_stages"]
    assert "音频特征" in final["reused_stages"]


def test_incomplete_media_features_are_not_cache_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR 预写行的 NULL/默认媒体列不能被误判成已完成的场景/音频缓存。"""
    context = SimpleNamespace(conn=object())
    episode = {"id": "ep1", "source_signature": "src|llm|vision"}

    invalid_records = [
        None,
        {"scene_data": None, "audio_features": None},
        {"scene_data": "[]", "audio_features": "{}"},
        {"scene_data": "[]", "audio_features": '{"energy_curve": []}'},
    ]
    for record in invalid_records:
        monkeypatch.setattr(
            analysis_episode.analysis_repo,
            "get",
            lambda *_a, value=record: value,
        )
        assert analysis_episode._cached_media_features(context, episode, "src") is None

    valid = {
        "scene_data": '[{"start": 0.0, "end": 1.0}]',
        "audio_features": '{"energy_curve": [[0.0, 0.1]]}',
    }
    monkeypatch.setattr(analysis_episode.analysis_repo, "get", lambda *_a: valid)
    cached = analysis_episode._cached_media_features(context, episode, "src")
    assert cached is not None
    assert cached[1].energy_curve == [[0.0, 0.1]]


def test_strict_reanalyze_reruns_first_layer(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """点名重析（resume_strict）：源没变、上轮已 done，第一层照样重跑。

    放宽判据只给隐式全量路径用——「重新分析本集（重转写）」必须名副其实。
    """
    context = _context(memory_db, tmp_path)
    episode = _episode(memory_db, tmp_path)
    calls = {"pipeline": 0, "enhance": 0}

    def fake_pipeline(**_kwargs: object) -> EpisodeRawAnalysis:
        calls["pipeline"] += 1
        return _raw()

    def fake_enhance(_raw: EpisodeRawAnalysis, _settings: object, **_kw: object) -> SemanticResult:
        calls["enhance"] += 1
        return SemanticResult()

    monkeypatch.setattr(pipeline, "analyze_episode", fake_pipeline)
    monkeypatch.setattr(analysis_api.semantic_pipeline, "enhance", fake_enhance)
    monkeypatch.setattr(analysis_episode, "_current_signature", lambda _ctx, _ep: "src-1|stamp-a")

    assert analysis_api._analyze_one(context, "job1", episode, 0, 1, "zh", threading.Event())
    done = episodes_repo.get(memory_db, str(episode["id"]))
    assert done["status"] == "done"

    assert analysis_api._analyze_one(context, "job1", done, 0, 1, "zh", threading.Event())
    assert calls["pipeline"] == 1, "隐式路径：源没变沿用第一层"
    assert calls["enhance"] == 2

    assert analysis_api._analyze_one(
        context, "job1", done, 0, 1, "zh", threading.Event(), resume_strict=True
    )
    assert calls["pipeline"] == 2, "点名重析：第一层必须重跑"
    assert calls["enhance"] == 3
