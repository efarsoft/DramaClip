"""出片受理的配音可行性判定：能自动提取就放行，真不行才拒并说清原因。

新语义（2026-09-30）：克隆引擎 + 未配参考音色时，**自动从剧集提取**——
分析数据里「谁在什么时候说了什么」都有，音色从哪来不该问用户。只有
自动提取也不可行（无带说话人的分析、主角无 4 秒以上连续台词）才拒。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.flows import export_gate
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _settings(engine: str, voice: str = "") -> dict[str, str]:
    return {
        "tts.engine": engine,
        f"tts.voice.{engine}": voice,
        "export.encoder": "libx264",
    }


def _seed(memory_db: sqlite3.Connection, tmp_path: Path) -> tuple[str, str]:
    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    project_id = str(projects_repo.create(memory_db, "剧", str(tmp_path))["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [{"episode_number": 1, "source_path": str(source), "duration": 120.0}],
    )
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    plan_data = PlanData(
        mode="dialogue_narration",
        timeline=[
            TimelineSegment(
                episode_id=episode_id,
                start=0.0,
                end=5.0,
                audio="narration",
                narration_id="n1",
            )
        ],
        narration_texts=[
            {"id": "n1", "text": "他花几百万两杀妻——点击左下角，免费观看全集。"}
        ],
    )
    plans_repo.create(
        memory_db,
        project_id,
        "dialogue_narration",
        [episode_id],
        plan_data.model_dump(),
        status="ready",
    )
    plan_id = str(plans_repo.list_by_project(memory_db, project_id)[0]["id"])
    return project_id, plan_id


def _context(memory_db: sqlite3.Connection, settings: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(conn=memory_db, settings=settings)


def test_clone_engine_with_usable_span_passes_preflight(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """有带说话人的分析 → 自动提取可行 → 受理放行（渲染时补音色）。"""
    project_id, plan_id = _seed(memory_db, tmp_path)

    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments='[{"start": 0, "end": 8, "text": "主角长台词", "speaker": "角色A"}]',
        scene_data="[]",
        audio_features="{}",
    )
    context = _context(memory_db, _settings("audiocpp"))
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments='[{"start": 0, "end": 8, "text": "主角长台词", "speaker": "角色A"}]',
        scene_data="[]",
        audio_features="{}",
    )
    plan_data = PlanData.model_validate(plans_repo.get(memory_db, plan_id)["plan_data"])
    assert export_api._voice_issue_or_none(context, plan_data, project_id) is None, (
        "有带说话人的分析时自动提取可行，不应拦截"
    )


def test_clone_engine_without_speaker_analysis_is_rejected(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """无带说话人的分析（自动提取不可行）→ 拒绝并指引。"""
    project_id, plan_id = _seed(memory_db, tmp_path)
    context = _context(memory_db, _settings("audiocpp"))
    plan_data = PlanData.model_validate(plans_repo.get(memory_db, plan_id)["plan_data"])
    issue = export_api._voice_issue_or_none(context, plan_data, project_id)
    assert issue is not None and "自动提取" in issue


def test_clone_engine_without_kokoro_still_allows_auto_extract(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """空音色 + 只装了克隆模型：不能因为缺 Kokoro 误拦自动提取。"""
    project_id, plan_id = _seed(memory_db, tmp_path)
    _seed_done_analysis(memory_db, project_id)
    data_dir = tmp_path / "data"
    model_dir = data_dir / "models" / "tts" / "audiocpp" / "index_tts2"
    model_dir.mkdir(parents=True)
    (model_dir / "model.gguf").write_bytes(b"gguf")
    context = SimpleNamespace(
        conn=memory_db, settings=_settings("audiocpp"), data_dir=data_dir
    )
    plan_data = PlanData.model_validate(plans_repo.get(memory_db, plan_id)["plan_data"])
    assert export_api._voice_issue_or_none(context, plan_data, project_id) is None


def test_bound_reference_voice_rejected_on_edge_before_enqueue(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """绑了参考音色卡但当前引擎不支持克隆：出片受理前就拒绝，不创建 0 秒失败任务。"""
    from dramaclip.infra.storage.repos import voice_profiles as profiles_repo

    project_id, plan_id = _seed(memory_db, tmp_path)
    profile = profiles_repo.create(
        memory_db,
        name="误标到 Edge 的参考音",
        engine="edge",
        kind="reference",
        payload="voices/vp_x/seed.wav",
        source="upload",
        qc={"usable": True, "grade": "good"},
    )
    profiles_repo.set_project_voice(memory_db, project_id, str(profile["id"]))
    context = SimpleNamespace(
        conn=memory_db, settings=_settings("edge"), data_dir=tmp_path
    )
    plan_data = PlanData.model_validate(plans_repo.get(memory_db, plan_id)["plan_data"])
    issue = export_api._voice_issue_or_none(context, plan_data, project_id)
    assert issue is not None and "可克隆" in issue


def test_ensure_voiced_warns_before_render_when_dual_ab_share_voice(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """双人方案没有独立 A/B 参考音时，渲染前要在任务通知里明确留痕。"""
    project_id, _ = _seed(memory_db, tmp_path)
    main_ref = tmp_path / "main.wav"
    main_ref.write_bytes(b"riff")
    settings = _settings("audiocpp", str(main_ref))
    logs: list[tuple[str, str]] = []
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings=settings,
        notifier=SimpleNamespace(log=lambda level, message: logs.append((level, message))),
    )
    plan = PlanData(
        mode="dual_host_chat",
        timeline=[],
        narration_texts=[
            {"id": "a1", "text": "她图什么？", "voice": "zh-CN-YunxiNeural"},
            {"id": "b1", "text": "她图的是一个说法。", "voice": "zh-CN-XiaoyiNeural"},
        ],
    )

    result = export_api._ensure_voiced(
        context, {"id": "export-test", "project_id": project_id}, plan
    )

    assert result is plan
    assert any(
        level == "warn" and "同一个人自问自答" in message
        for level, message in logs
    ), logs


def test_cloud_dual_warning_gate_uses_ab_resolver(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """云端双人模式同样过 A/B 同源检查；已知模型默认男女声不报警。"""
    project_id, _ = _seed(memory_db, tmp_path)
    plan = PlanData(
        mode="dual_host_chat",
        timeline=[],
        narration_texts=[
            {"id": "a1", "text": "她图什么？", "voice": "zh-CN-YunxiNeural"},
            {"id": "b1", "text": "她图一个说法。", "voice": "zh-CN-XiaoyiNeural"},
        ],
    )

    shared_context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings={
            "tts.engine": "cosyvoice_cloud",
            "tts.model": "my-custom-tts",
            "tts.voice.cosyvoice_cloud": "same-clone",
        },
    )
    warning = export_gate.dual_voice_warning_or_none(
        shared_context, plan, project_id
    )
    assert warning is not None and "自问自答" in warning

    distinct_context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings={
            "tts.engine": "cosyvoice_cloud",
            "tts.model": "cosyvoice-v3-flash",
            "tts.voice.cosyvoice_cloud": "longanyang",
        },
    )
    assert (
        export_gate.dual_voice_warning_or_none(
            distinct_context, plan, project_id
        )
        is None
    )


def _seed_done_analysis(memory_db: sqlite3.Connection, project_id: str) -> None:
    episode = episodes_repo.list_by_project(memory_db, project_id)[0]
    episodes_repo.set_status(memory_db, str(episode["id"]), "done")
    analysis_repo.upsert(
        memory_db,
        str(episode["id"]),
        asr_segments='[{"start": 0, "end": 8, "text": "主角长台词", "speaker": "角色A"}]',
        scene_data="[]",
        audio_features="{}",
    )


def _log_only_notifier() -> SimpleNamespace:
    return SimpleNamespace(log=lambda *_args, **_kw: None)


def test_ensure_clone_voice_reuses_sibling_result(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """并发批次防互踩：兄弟任务刚写入 DB 的音色直接复用，不再重复提取。

    2026-10-06 真实事故：一批 4 条出片并发跑自动提取，同秒同名 raw 互踩
    （先洗完先删），后到的清洗报「Error opening input」整条失败。
    """
    project_id, _ = _seed(memory_db, tmp_path)
    from dramaclip.engines.tts import auto_voice
    from dramaclip.infra.storage.repos import settings as settings_repo

    _seed_done_analysis(memory_db, project_id)
    calls: list[int] = []

    def fake_extract(
        _analysis_by_id: Any, data_dir: Path, episodes: list[dict[str, Any]], **_kwargs: Any
    ) -> dict[str, Any]:
        calls.append(1)
        voice_path = str(data_dir / "voices" / "ref.wav")
        settings_repo.set_value(memory_db, "tts.voice.audiocpp", voice_path)
        return {"path": voice_path, "speaker": "角色A", "start": 0.0, "end": 8.0, "seconds": 8.0}

    monkeypatch.setattr(auto_voice, "extract_auto_voice", fake_extract)
    context = SimpleNamespace(conn=memory_db, data_dir=tmp_path, notifier=_log_only_notifier())

    settings_first = _settings("audiocpp")
    export_api._ensure_clone_voice(
        context, {}, project_id, episodes_repo, settings_first  # type: ignore[arg-type]
    )
    settings_second = _settings("audiocpp")
    export_api._ensure_clone_voice(
        context, {}, project_id, episodes_repo, settings_second  # type: ignore[arg-type]
    )

    assert len(calls) == 1, "第二次调用应复用兄弟任务刚落库的音色，不重复提取"
    assert settings_second["tts.voice.audiocpp"].endswith("ref.wav")


def test_ensure_clone_voice_writes_audiocpp_voice_key(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """audiocpp 提取的音色写 tts.voice.audiocpp，并持久化到设置。"""
    project_id, _ = _seed(memory_db, tmp_path)
    from dramaclip.engines.tts import auto_voice
    from dramaclip.infra.storage.repos import settings as settings_repo

    _seed_done_analysis(memory_db, project_id)

    def fake_extract(
        _analysis_by_id: Any, data_dir: Path, episodes: list[dict[str, Any]], **_kwargs: Any
    ) -> dict[str, Any]:
        return {"path": str(data_dir / "ref.wav"), "speaker": "角色A", "seconds": 8.0}

    monkeypatch.setattr(auto_voice, "extract_auto_voice", fake_extract)
    context = SimpleNamespace(conn=memory_db, data_dir=tmp_path, notifier=_log_only_notifier())
    settings = _settings("audiocpp")
    export_api._ensure_clone_voice(
        context, {}, project_id, episodes_repo, settings  # type: ignore[arg-type]
    )

    assert settings["tts.voice.audiocpp"].endswith("ref.wav")
    assert str(settings_repo.get_all(memory_db).get("tts.voice.audiocpp") or "").endswith("ref.wav")


def _separation_report() -> dict[str, Any]:
    return {
        "component": "tts.separation",
        "requested": "auto",
        "resolved": "cpu",
        "actual": "cpu",
        "fallback": False,
        "reason": "",
        "device": "cpu",
    }


def _stub_extract(monkeypatch: pytest.MonkeyPatch, captured: dict[str, Any]) -> None:
    """替身只记录调用方传来的关键字：分离用哪条算力路由，由提取自己按 auto 决定。"""
    from dramaclip.engines.tts import auto_voice

    def fake_extract(
        conn: Any, data_dir: Path, episodes: list[dict[str, Any]], **kwargs: Any
    ) -> dict[str, Any]:
        captured.update(kwargs)
        return {
            "path": str(data_dir / "voices" / "auto-ref.wav"),
            "speaker": "角色A",
            "seconds": 8.0,
            "cleaned_with": "separation",
            "compute": _separation_report(),
        }

    monkeypatch.setattr(auto_voice, "extract_auto_voice", fake_extract)


def _clone_setup(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[SimpleNamespace, str, dict[str, str], dict[str, Any]]:
    project_id, _ = _seed(memory_db, tmp_path)
    _seed_done_analysis(memory_db, project_id)
    captured: dict[str, Any] = {}
    _stub_extract(monkeypatch, captured)
    context = SimpleNamespace(conn=memory_db, data_dir=tmp_path, notifier=_log_only_notifier())
    settings = {**_settings("audiocpp"), "tts.device": "cuda"}
    return context, project_id, settings, captured


def test_clone_voice_preflight_does_not_inherit_tts_device(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tts.device=cuda 是配音引擎的设备，不许顺手替人声分离许愿 CUDA。"""
    context, project_id, settings, captured = _clone_setup(memory_db, tmp_path, monkeypatch)

    export_api._ensure_clone_voice(
        context, {}, project_id, episodes_repo, settings, []  # type: ignore[arg-type]
    )
    assert "device" not in captured, "分离用哪条算力由提取按 auto 决定，不接受调用方设备"


def test_clone_voice_receipt_lands_in_export_ledger(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """渲染前提取音色的算力回执要进导出账（voice_reports 是 export_jobs.compute 的首位）。"""
    context, project_id, settings, _ = _clone_setup(memory_db, tmp_path, monkeypatch)
    reports: list[dict[str, Any]] = []

    export_api._ensure_clone_voice(
        context, {}, project_id, episodes_repo, settings, reports  # type: ignore[arg-type]
    )

    assert reports == [_separation_report()]
