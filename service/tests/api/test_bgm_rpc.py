"""bgm.* RPC：生成入库全链（mock 引擎 + 真 ffmpeg 转码）、重扫幂等、清单聚合。

生成任务的边界语义都在这里锁死：单首失败留痕继续、全失败才判任务失败、
产物命名 acestep_<emotion>_NN 自增、入库行带 MIT 生成来源标记。
"""

from __future__ import annotations

import sqlite3
import subprocess
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import bgm as bgm_api
from dramaclip.infra.storage.repos import bgm as bgm_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcRequest


class FakeJobStore:
    """bgm 域用到的最小作业账本（create/mark/complete/fail 四件）。"""

    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, str]] = {}
        self._n = 0

    def create(self, job_type: str, ref_id: str = "") -> str:
        self._n += 1
        job_id = f"job-{self._n}"
        self.jobs[job_id] = {"type": job_type, "status": "pending"}
        return job_id

    def mark_running(self, job_id: str) -> None:
        self.jobs[job_id]["status"] = "running"

    def mark_completed(self, job_id: str) -> None:
        self.jobs[job_id]["status"] = "completed"

    def mark_failed(self, job_id: str, message: str) -> None:
        self.jobs[job_id]["status"] = "failed"

    def mark_cancelled(self, job_id: str) -> None:
        self.jobs[job_id]["status"] = "cancelled"

    def list_recent(self, limit: int = 50, active_only: bool = False) -> list[dict[str, str]]:
        rows = [
            {"id": jid, **job, "active": job["status"] in ("pending", "running")}
            for jid, job in self.jobs.items()
        ]
        return [
            r for r in rows
            if not active_only or r["status"] in ("pending", "running")
        ][:limit]


class FakeEngine:
    """is_available/generate 的替身：generate 按 script 逐次出牌（异常或产 wav）。"""

    name = "acestep"
    is_cloud = False

    def __init__(self, available: bool = True, script: list[Any] | None = None) -> None:
        self.available = available
        self.script = list(script or [])
        self.calls: list[Path] = []

    def is_available(self) -> tuple[bool, str]:
        return self.available, "" if self.available else "未装配乐运行环境"

    def synthesize(self, request: Any, out_dir: Path) -> Path:
        self.calls.append(out_dir)
        step = self.script.pop(0) if self.script else None
        if isinstance(step, Exception):
            raise step
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"generated-{len(self.calls)}.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x00\x00" * 8000)
        return path


def _context(memory_db: sqlite3.Connection, tmp_path: Path, engine: FakeEngine) -> SimpleNamespace:
    sent: list[dict[str, Any]] = []
    return SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(sent.append),
        sent=sent,
        job_store=FakeJobStore(),
        cancel_events={},
        work_dir=tmp_path / "cache",
        data_dir=tmp_path,
        _engine=lambda: engine,
    )


@pytest.fixture()
def fake_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from dramaclip.infra import paths

    monkeypatch.setattr(paths, "resolve_data_dir", lambda: tmp_path)
    return tmp_path


def _register_engine(monkeypatch: pytest.MonkeyPatch, engine: FakeEngine) -> None:
    monkeypatch.setattr(
        bgm_api, "_engine", lambda _context, *_args, **_kwargs: engine
    )


def _router(memory_db: sqlite3.Connection) -> Any:
    from dramaclip.transport.rpc import Router

    return Router()


def test_generate_full_chain_lands_library_track(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine()
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)
    result = router.dispatch(RpcRequest(id=1, method="bgm.generate", params={
        "emotions": ["suspense"], "per_emotion": 1, "duration_s": 120,
    })).result
    job_id = str(result["job_id"])
    # 任务线程是 daemon：轮询到终态为止（真转码亚秒级）
    for _ in range(200):
        if context.job_store.jobs[job_id]["status"] in ("completed", "failed"):
            break
        import time

        time.sleep(0.05)
    assert context.job_store.jobs[job_id]["status"] == "completed"
    rows = bgm_repo.list_all(memory_db)
    assert len(rows) == 1
    row = rows[0]
    assert row["emotion"] == "suspense"
    assert row["license"] == "MIT·本地生成"
    assert row["attribution"] == "ACE-Step v1.5"
    landed = Path(str(row["file_path"]))
    assert landed.name == "acestep_suspense_01.ogg"
    assert landed.is_file()
    assert row["duration_s"] > 0
    # 产物 wav 已被转码清理
    assert not list((tmp_path / "cache" / "bgm-gen").glob("*.wav"))


def test_generate_cloud_prefix_and_source_metadata(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """云端分支复用入库链：文件名换 funmusic_ 前缀，来源标云端，不冒充本地 ACE-Step。"""
    engine = FakeEngine()
    engine.is_cloud = True
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)
    result = router.dispatch(RpcRequest(id=1, method="bgm.generate", params={
        "emotions": ["suspense"], "per_emotion": 1, "duration_s": 120,
    })).result
    job_id = str(result["job_id"])
    import time

    for _ in range(200):
        if context.job_store.jobs[job_id]["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert context.job_store.jobs[job_id]["status"] == "completed"
    row = bgm_repo.list_all(memory_db)[0]
    assert row["license"] == "Fun-Music·云端生成"
    assert row["attribution"] == "阿里百炼 Fun-Music"
    assert Path(str(row["file_path"])).name == "funmusic_suspense_01.ogg"


def test_generate_two_successes_land_two_files(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """per_emotion=2 双成功 → 两个不同文件两行入库（自增序号 bug 回归钉）。"""
    engine = FakeEngine()
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)
    result = router.dispatch(
        RpcRequest(id=1, method="bgm.generate",
                   params={"emotions": ["suspense"], "per_emotion": 2}),
    ).result
    job_id = str(result["job_id"])
    import time

    for _ in range(200):
        if context.job_store.jobs[job_id]["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert context.job_store.jobs[job_id]["status"] == "completed"
    rows = bgm_repo.list_all(memory_db)
    assert len(rows) == 2
    names = {Path(r["file_path"]).name for r in rows}
    assert names == {"acestep_suspense_01.ogg", "acestep_suspense_02.ogg"}


def test_generate_partial_failure_continues(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine(script=[RuntimeError("CUDA 崩了"), None])
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)
    result = router.dispatch(RpcRequest(id=1, method="bgm.generate", params={
        "emotions": ["anger"], "per_emotion": 2, "duration_s": 120,
    })).result
    job_id = str(result["job_id"])
    import time

    for _ in range(200):
        if context.job_store.jobs[job_id]["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert context.job_store.jobs[job_id]["status"] == "completed"
    assert len(bgm_repo.list_all(memory_db)) == 1
    assert any("生成失败" in str(m["params"]["message"]) for m in context.sent)


def test_generate_all_failed_marks_job_failed(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine(script=[RuntimeError("模型装载失败")])
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)
    result = router.dispatch(
        RpcRequest(id=1, method="bgm.generate", params={"emotions": ["sadness"]}),
    ).result
    job_id = str(result["job_id"])
    import time

    for _ in range(200):
        if context.job_store.jobs[job_id]["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert context.job_store.jobs[job_id]["status"] == "failed"
    assert bgm_repo.list_all(memory_db) == []


def test_generate_rejects_bad_params_and_unavailable_engine(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine(available=False)
    _register_engine(monkeypatch, engine)
    context = _context(memory_db, tmp_path, engine)
    router = _router(memory_db)
    bgm_api.register(router, context)

    def error_of(params: dict[str, Any]) -> str:
        response = router.dispatch(RpcRequest(id=1, method="bgm.generate", params=params))
        assert response.error is not None, "非法请求必须被拒"
        return response.error.message

    assert "emotions" in error_of({"emotions": ["happy"]})
    assert "duration_s" in error_of({"emotions": ["default"], "duration_s": 30})
    assert "precision" in error_of({"emotions": ["default"], "precision": "int4"})
    assert "运行环境" in error_of({"emotions": ["default"]})
    assert context.job_store.jobs == {}


def test_rescan_preserves_generated_source_metadata(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
) -> None:
    """重扫只补时长/BPM，不能把生成来源洗成空——本地 MIT 与云端 Fun-Music 都要留住。"""
    context = _context(memory_db, tmp_path, FakeEngine())
    router = _router(memory_db)
    bgm_api.register(router, context)
    folder = tmp_path / "bgm" / "default"
    folder.mkdir(parents=True)
    track = folder / "funmusic_default_01.ogg"
    with wave.open(str(track), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 8000)
    bgm_repo.upsert_track(
        memory_db,
        file_path=str(track),
        emotion="default",
        duration_s=1.0,
        bpm=None,
        license="Fun-Music·云端生成",
        attribution="阿里百炼 Fun-Music",
        source_url="https://help.aliyun.com/zh/model-studio/fun-music",
    )
    router.dispatch(RpcRequest(id=1, method="bgm.rescan", params={}))
    row = bgm_repo.list_all(memory_db)[0]
    assert row["license"] == "Fun-Music·云端生成"
    assert row["attribution"] == "阿里百炼 Fun-Music"
    assert row["source_url"].startswith("https://help.aliyun.com/")


def test_rescan_is_idempotent(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
) -> None:
    context = _context(memory_db, tmp_path, FakeEngine())
    router = _router(memory_db)
    bgm_api.register(router, context)
    import wave

    folder = tmp_path / "bgm" / "default"
    folder.mkdir(parents=True)
    with wave.open(str(folder / "default_01.wav"), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 8000)
    first = router.dispatch(RpcRequest(id=1, method="bgm.rescan", params={})).result
    assert first["tracks"] == 1
    second = router.dispatch(RpcRequest(id=1, method="bgm.rescan", params={})).result
    assert second["tracks"] == 1
    assert len(bgm_repo.list_all(memory_db)) == 1


def test_library_groups_cover_five_emotions(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_data_dir: Path,
) -> None:
    context = _context(memory_db, tmp_path, FakeEngine())
    router = _router(memory_db)
    bgm_api.register(router, context)
    bgm_repo.upsert_track(
        memory_db, file_path="x.ogg", emotion="triumph", duration_s=120.0, bpm=100.0,
    )
    result = router.dispatch(RpcRequest(id=1, method="bgm.library", params={})).result
    assert [g["emotion"] for g in result["groups"]] == [
        "default", "anger", "triumph", "suspense", "sadness",
    ]
    triumph = next(g for g in result["groups"] if g["emotion"] == "triumph")
    assert triumph["count"] == 1 and triumph["total_s"] == 120.0
    assert result["tracks"][0]["bpm"] == 100.0


def test_runtime_status_uses_context_data_dir(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.infra.model_manager import audio_assets

    seen: list[Path] = []

    def installed(data_dir: Path) -> bool:
        seen.append(data_dir)
        return False

    monkeypatch.setattr(audio_assets, "installed", installed)
    context = _context(memory_db, tmp_path, FakeEngine())
    context.data_dir = tmp_path / "custom-data"
    router = _router(memory_db)
    bgm_api.register(router, context)

    result = router.dispatch(RpcRequest(id=1, method="bgm.runtime_status", params={})).result

    assert seen == [context.data_dir]
    assert result == {
        "installed": False,
        "dir": str(audio_assets.tool_dir(context.data_dir)),
        "torch_variant": "audio.cpp",
    }


def test_local_engine_never_falls_back_to_music_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.engines.music import audiocpp_music
    from dramaclip.engines.music.audiocpp_music import AudiocppMusicEngine

    monkeypatch.setattr(audiocpp_music, "available", lambda _models: False)
    context = SimpleNamespace(settings={}, data_dir=tmp_path)

    engine = bgm_api._engine(context)

    assert isinstance(engine, AudiocppMusicEngine)


def test_engine_passes_precision_to_audio_cpp_backend(tmp_path: Path) -> None:
    from dramaclip.engines.music.audiocpp_music import AudiocppMusicEngine

    context = SimpleNamespace(settings={}, data_dir=tmp_path)
    engine = bgm_api._engine(context, "bf16")
    assert isinstance(engine, AudiocppMusicEngine)
    assert engine._precision == "bf16"  # noqa: SLF001


def test_bgm_dirs_are_context_scoped(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    first = _context(memory_db, tmp_path / "first", FakeEngine())
    second = _context(memory_db, tmp_path / "second", FakeEngine())

    assert bgm_api._bgm_dir(first) == tmp_path / "first" / "bgm"
    assert bgm_api._bgm_dir(second) == tmp_path / "second" / "bgm"


def test_rescan_does_not_cross_data_dirs(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    first = _context(memory_db, tmp_path / "first", FakeEngine())
    second = _context(memory_db, tmp_path / "second", FakeEngine())
    folder = first.data_dir / "bgm" / "default"
    folder.mkdir(parents=True)
    track = folder / "default_01.wav"
    with wave.open(str(track), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 8000)

    first_router = _router(memory_db)
    second_router = _router(memory_db)
    bgm_api.register(first_router, first)
    bgm_api.register(second_router, second)

    first_result = first_router.dispatch(
        RpcRequest(id=1, method="bgm.rescan", params={})
    ).result
    second_result = second_router.dispatch(
        RpcRequest(id=2, method="bgm.rescan", params={})
    ).result

    assert first_result["tracks"] == 1
    assert second_result["tracks"] == 0
    assert [row["file_path"] for row in bgm_repo.list_all(memory_db)] == [str(track)]


def test_cancel_during_synth_lands_cancelled_and_skips_library(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = threading.Event()

    class CancelDuringSynth(FakeEngine):
        def synthesize(self, request: Any, out_dir: Path) -> Path:
            cancel.set()
            return super().synthesize(request, out_dir)

    engine = CancelDuringSynth()
    monkeypatch.setattr(bgm_api, "_engine", lambda _ctx, *_args, **_kwargs: engine)
    context = _context(memory_db, tmp_path, engine)
    job_id = context.job_store.create("bgm_generate", ref_id="suspense")
    context.job_store.mark_running(job_id)
    context.cancel_events[job_id] = cancel

    bgm_api._generate_worker(context, job_id, {"emotions": ["suspense"]})

    assert context.job_store.jobs[job_id]["status"] == "cancelled"
    assert bgm_repo.list_all(memory_db) == []
    assert any("本曲结束后生效" in str(m["params"]["message"]) for m in context.sent)


def test_cancel_during_transcode_kills_process_and_cleans_partial(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = threading.Event()

    class HungFfmpeg:
        def __init__(self) -> None:
            self.killed = False
            self.calls = 0
            self.returncode = 0

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            self.calls += 1
            if self.calls == 1:
                cancel.set()
                raise subprocess.TimeoutExpired("ffmpeg", timeout or 0)
            return "", ""

        def poll(self) -> int | None:
            return 0 if self.killed else None

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def terminate(self) -> None:
            self.killed = True

        def kill(self) -> None:
            self.killed = True

    proc = HungFfmpeg()
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: proc)
    context = _context(memory_db, tmp_path, FakeEngine())
    wav = tmp_path / "source.wav"
    wav.write_bytes(b"wav")

    with pytest.raises(bgm_api.BgmCancelled, match="取消"):
        bgm_api._transcode_to_library(
            context, wav, "suspense", "acestep_suspense_", cancel
        )

    assert proc.killed
    assert not wav.exists()
    assert not list((tmp_path / "bgm" / "suspense").glob("*.ogg"))


def _write_wav(path: Path, seconds: float = 1.0, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def _import_router(memory_db: sqlite3.Connection, tmp_path: Path) -> Any:
    context = _context(memory_db, tmp_path, FakeEngine())
    router = _router(memory_db)
    bgm_api.register(router, context)
    return router


def test_import_copies_folder_recursively_and_registers(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dramaclip.engines.bgm.library._measure_bpm", lambda _p: None)
    incoming = tmp_path / "incoming"
    first = _write_wav(incoming / "a.wav")
    second = _write_wav(incoming / "sub" / "b.wav")

    router = _import_router(memory_db, tmp_path)
    result = router.dispatch(RpcRequest(id=1, method="bgm.import", params={
        "paths": [str(incoming)], "emotion": "suspense",
    })).result

    assert result["total"] == 2
    assert {item["name"] for item in result["imported"]} == {
        "suspense_01.wav", "suspense_02.wav",
    }
    target_dir = tmp_path / "bgm" / "suspense"
    assert sorted(p.name for p in target_dir.glob("*.wav")) == [
        "suspense_01.wav", "suspense_02.wav",
    ]
    # 复制不是移动：源文件保留
    assert first.is_file() and second.is_file()
    rows = bgm_repo.list_all(memory_db)
    assert len(rows) == 2
    assert {r["emotion"] for r in rows} == {"suspense"}
    assert all(float(r["duration_s"]) > 0 for r in rows)
    # 版权不虚构：本地导入与手工投放同口径，留空由前端显示「手工投放」
    assert all(r["license"] == "" for r in rows)


def test_import_continues_sequence_after_existing(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dramaclip.engines.bgm.library._measure_bpm", lambda _p: None)
    target_dir = tmp_path / "bgm" / "triumph"
    target_dir.mkdir(parents=True)
    (target_dir / "triumph_01.wav").write_bytes(b"placeholder")
    incoming = _write_wav(tmp_path / "dl" / "song.wav")

    router = _import_router(memory_db, tmp_path)
    result = router.dispatch(RpcRequest(id=1, method="bgm.import", params={
        "paths": [str(incoming)], "emotion": "triumph",
    })).result

    assert result["imported"][0]["name"] == "triumph_02.wav"
    assert (target_dir / "triumph_02.wav").is_file()


def test_import_reports_missing_unsupported_and_bad_audio(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dramaclip.engines.bgm.library._measure_bpm", lambda _p: None)
    text_file = tmp_path / "note.txt"
    text_file.write_text("not audio", encoding="utf-8")
    bad_audio = tmp_path / "broken.wav"
    bad_audio.write_bytes(b"this is not a wav")

    router = _import_router(memory_db, tmp_path)
    result = router.dispatch(RpcRequest(id=1, method="bgm.import", params={
        "paths": [str(tmp_path / "missing.wav"), str(text_file), str(bad_audio)],
        "emotion": "sadness",
    })).result

    assert result["total"] == 0
    reasons = " ".join(item["reason"] for item in result["skipped"])
    assert "不存在" in reasons
    assert "不支持" in reasons
    assert "测量失败" in reasons
    # 坏文件复制出的半成品副本必须清掉，不留静音文件
    assert not list((tmp_path / "bgm" / "sadness").glob("*.wav"))
    assert bgm_repo.list_all(memory_db) == []


def test_import_refuses_sources_already_inside_library(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dramaclip.engines.bgm.library._measure_bpm", lambda _p: None)
    inside = _write_wav(tmp_path / "bgm" / "default" / "default_01.wav")

    router = _import_router(memory_db, tmp_path)
    result = router.dispatch(RpcRequest(id=1, method="bgm.import", params={
        "paths": [str(inside)], "emotion": "default",
    })).result

    assert result["total"] == 0
    assert "已在曲库目录" in result["skipped"][0]["reason"]
    assert bgm_repo.list_all(memory_db) == []


def test_import_rejects_bad_params(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    router = _import_router(memory_db, tmp_path)

    def error_of(params: dict[str, Any]) -> str:
        response = router.dispatch(RpcRequest(id=1, method="bgm.import", params=params))
        assert response.error is not None
        return response.error.message

    assert "emotion" in error_of({"paths": ["x.wav"], "emotion": "nope"})
    assert "paths" in error_of({"paths": [], "emotion": "default"})
    assert "paths" in error_of({"paths": "x.wav", "emotion": "default"})
    assert "paths" in error_of({"paths": ["  "], "emotion": "default"})


def test_generate_cancelled_lands_cancelled_not_failed(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-5：取消落 cancelled 不落 failed——失败账留给真失败，终态语义与 jobs/analysis 域一致。"""
    import threading

    engine = FakeEngine()
    monkeypatch.setattr(bgm_api, "_engine", lambda _ctx, *_args, **_kwargs: engine)
    context = _context(memory_db, tmp_path, engine)
    job_id = context.job_store.create("bgm_generate", ref_id="开心")
    context.job_store.mark_running(job_id)
    cancel_event = threading.Event()
    cancel_event.set()  # 任务体在下个检查点看到取消
    context.cancel_events[job_id] = cancel_event

    bgm_api._generate_worker(context, job_id, {"emotions": ["开心"]})

    assert context.job_store.jobs[job_id]["status"] == "cancelled"
    assert job_id not in context.cancel_events, "取消事件随任务收尾回收"
