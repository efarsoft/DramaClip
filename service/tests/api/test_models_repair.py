"""修复动作 RPC：clean_residue / orphan_list / clean_orphan / download force。

清理残留只动该资产 placement 内的 *.incomplete；多余副本白名单制，只删名单中的
同 placement 名重复目录；force 重下先退位旧资产，体检失败/异常必须还原。
下载器全程打桩，本文件不触网。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import models as models_api
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

_MODEL_ID = "audiocpp-moss-asr"
_PLACEMENT = "asr/audiocpp/moss_transcribe_diarize"
_WEIGHTS = Path("MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf")


class _Recorder:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def __call__(self, payload: dict) -> None:
        params = payload.get("params", {})
        text = str(params.get("message") or params.get("status") or "")
        self.messages.append(text)


def _context(memory_db: sqlite3.Connection | None, tmp_path: Path) -> SimpleNamespace:
    recorder = _Recorder()
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        settings={},
        job_store=jobs_mod.JobStore(memory_db) if memory_db is not None else None,
        cancel_events={},
        notifier=Notifier(recorder),
        recorder=recorder,
    )


def _land_assets(base: Path) -> Path:
    weights = base / _WEIGHTS
    weights.parent.mkdir(parents=True, exist_ok=True)
    weights.write_bytes(b"g" * 64)
    return base


def _installed_moss(tmp_path: Path) -> Path:
    base = _land_assets(tmp_path / "models" / _PLACEMENT)
    spec = downloader.spec_by_id(_MODEL_ID)
    assert spec is not None
    for need in registry.required_specs(spec):
        folder = tmp_path / "models" / need.placement
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.gguf").write_bytes(b"x")
    return base


# ---------------------------------------------------------------- clean_residue


def test_clean_residue_removes_only_the_models_own_leftovers(tmp_path: Path) -> None:
    base = _installed_moss(tmp_path)
    (base / "part1.gguf.incomplete").write_bytes(bytes(2048))
    (base / "MOSS-Transcribe-Diarize-GGUF" / "part2.incomplete").write_bytes(bytes(1024))
    neighbor = _land_assets(tmp_path / "models" / "music/audiocpp/ace_step")
    (neighbor / "other.incomplete").write_bytes(bytes(512))

    context = _context(None, tmp_path)
    result = models_api.clean_residue(context, {"model_id": _MODEL_ID})

    assert result == {"removed": 2, "freed_bytes": 3072}
    assert not list(base.rglob("*.incomplete"))
    assert len(list(neighbor.rglob("*.incomplete"))) == 1, "别的资产残留不许被顺手删掉"
    assert (base / _WEIGHTS).read_bytes() == b"g" * 64
    report = registry.verify(tmp_path / "models", _spec(_MODEL_ID))
    assert next(c for c in report["checks"] if c["name"] == "中断残留")["status"] == "pass"


def test_clean_residue_nothing_to_do_is_honest_zero(tmp_path: Path) -> None:
    _installed_moss(tmp_path)
    result = models_api.clean_residue(_context(None, tmp_path), {"model_id": _MODEL_ID})
    assert result == {"removed": 0, "freed_bytes": 0}


def test_clean_residue_rejects_unknown_model(tmp_path: Path) -> None:
    with pytest.raises(RpcDomainError) as exc:
        models_api.clean_residue(_context(None, tmp_path), {"model_id": "no-such"})
    assert exc.value.code == -32010


# ---------------------------------------------------------------- 多余副本


def test_orphan_list_reports_size_and_clean_orphan_deletes(tmp_path: Path) -> None:
    kept = _installed_moss(tmp_path)
    orphan = _land_assets(tmp_path / "models" / "asr" / "moss_transcribe_diarize")
    context = _context(None, tmp_path)

    listing = models_api.orphan_list(context, {"model_id": _MODEL_ID})
    assert listing == [{"path": str(orphan), "size_bytes": 64}]

    result = models_api.clean_orphan(context, {"model_id": _MODEL_ID, "path": str(orphan)})
    assert result["ok"] is True
    assert result["freed_bytes"] == 64
    assert not orphan.exists()
    assert kept.is_dir()


def test_clean_orphan_refuses_paths_outside_the_whitelist(tmp_path: Path) -> None:
    _installed_moss(tmp_path)
    innocent = tmp_path / "my-own-dir"
    innocent.mkdir()
    context = _context(None, tmp_path)

    for bad in (str(innocent), str(tmp_path), "", "relative/path"):
        with pytest.raises(RpcDomainError, match="拒绝删除"):
            models_api.clean_orphan(context, {"model_id": _MODEL_ID, "path": bad})
    assert innocent.is_dir()


# ---------------------------------------------------------------- force 重下


class _StubDownload:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, spec, models_dir, notifier, cancel, on_done, **kwargs) -> None:  # noqa: ANN001, ANN204
        self.calls.append({"spec": spec, **kwargs})
        on_done.set()


@pytest.fixture
def stub_download(monkeypatch: pytest.MonkeyPatch) -> _StubDownload:
    stub = _StubDownload()
    monkeypatch.setattr(downloader, "download_in_background", stub)
    return stub


def _spec(model_id: str) -> registry.ModelSpec:
    return next(s for s in registry.builtin_specs() if s.model_id == model_id)


def _join_watchdog(model_id: str) -> None:
    for thread in threading.enumerate():
        if thread.name == f"dl-watch-{model_id}":
            thread.join(5.0)


def test_download_without_force_still_rejects_installed(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    _installed_moss(tmp_path)
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError, match="强制重新下载"):
        models_api.download(context, {"model_id": _MODEL_ID})
    assert stub_download.calls == []


def test_download_force_failed_landing_restores_previous_assets(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    base = _installed_moss(tmp_path)
    old_weights = (base / _WEIGHTS).read_bytes()
    context = _context(memory_db, tmp_path)

    result = models_api.download(context, {"model_id": _MODEL_ID, "force": True})
    _join_watchdog(_MODEL_ID)

    assert base.is_dir(), "体检失败必须把旧资产请回原位"
    assert (base / _WEIGHTS).read_bytes() == old_weights
    assert len(stub_download.calls) == 1
    job = context.job_store.get(str(result["job_id"]))
    assert job is not None and job["status"] == "failed"
    assert "资产体检未通过" in str(job["error"])
    assert any("自动体检未通过" in text for text in context.recorder.messages)
    assert any("强制重新下载" in text for text in context.recorder.messages)


def test_download_auto_verify_passes_for_a_healthy_landing(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_download(spec, models_dir, notifier, cancel, on_done, **kwargs) -> None:  # noqa: ANN001, ANN204
        _land_assets(Path(models_dir) / spec.placement)
        on_done.set()

    monkeypatch.setattr(downloader, "download_in_background", fake_download)
    monkeypatch.setattr(
        models_api.selftest_mod,
        "run_asr",
        lambda *a, **k: {"ok": True, "engine": "audiocpp", "chars": 1},
    )
    context = _context(memory_db, tmp_path)

    models_api.download(context, {"model_id": _MODEL_ID})
    _join_watchdog(_MODEL_ID)

    assert any("自动体检通过" in text for text in context.recorder.messages)


def test_auto_selftest_runs_and_records_after_healthy_landing(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_download(spec, models_dir, notifier, cancel, on_done, **kwargs) -> None:  # noqa: ANN001, ANN204
        _land_assets(Path(models_dir) / spec.placement)
        on_done.set()

    monkeypatch.setattr(downloader, "download_in_background", fake_download)
    seen: dict[str, str] = {}

    def fake_run_asr(models_dir, spec, *, device="auto", data_dir=None):  # noqa: ANN001, ANN003
        seen["model_id"] = spec.model_id
        return {"ok": True, "engine": "audiocpp", "chars": 8, "elapsed_s": 0.4}

    monkeypatch.setattr(models_api.selftest_mod, "run_asr", fake_run_asr)
    context = _context(memory_db, tmp_path)

    models_api.download(context, {"model_id": _MODEL_ID})
    _join_watchdog(_MODEL_ID)

    assert seen["model_id"] == _MODEL_ID
    assert any("自动自检通过" in text for text in context.recorder.messages)
    saved = models_api.selftest_mod.load_results(context.data_dir / "models")
    assert saved[_MODEL_ID]["ok"] is True


def test_auto_selftest_failure_surfaces_error_and_keeps_download_completed(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_download(spec, models_dir, notifier, cancel, on_done, **kwargs) -> None:  # noqa: ANN001, ANN204
        _land_assets(Path(models_dir) / spec.placement)
        on_done.set()

    monkeypatch.setattr(downloader, "download_in_background", fake_download)
    monkeypatch.setattr(
        models_api.selftest_mod,
        "run_asr",
        lambda *a, **k: {"ok": False, "error": "加载/推理失败：RuntimeError: audio.cpp 不可用"},
    )
    context = _context(memory_db, tmp_path)

    result = models_api.download(context, {"model_id": _MODEL_ID})
    _join_watchdog(_MODEL_ID)

    assert any("自动自检未通过" in text for text in context.recorder.messages)
    assert any("audio.cpp 不可用" in text for text in context.recorder.messages)
    job = context.job_store.get(str(result["job_id"]))
    assert job is not None and job["status"] == "completed"
