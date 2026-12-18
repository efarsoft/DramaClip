"""api/models 的导入面：inspect（只读体检）/ commit（作业化落位）/ records / forget / delete。

判据只有一份（importer）；落位是长活、作业建在 running；清单外目录只进登记本。
复制/移动/冲突细节由 tests/infra/model_manager 覆盖，这里钉 RPC 形状，下载器与网络不触网。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import models as models_api
from dramaclip.infra import config
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.model_manager import importer, registry
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

MODEL_ID = "audiocpp-moss-asr"
PLACEMENT = "asr/audiocpp/moss_transcribe_diarize"
WEIGHTS = Path("MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf")


def _write(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _source(base: Path, name: str = "MOSS-Transcribe-Diarize-GGUF") -> Path:
    _write(base / WEIGHTS, b"m" * 512)
    return base


def _install_companions(models_dir: Path) -> None:
    spec = next(s for s in registry.builtin_specs() if s.model_id == MODEL_ID)
    for need in registry.required_specs(spec):
        folder = models_dir / need.placement
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.gguf").write_bytes(b"x")


@pytest.fixture(autouse=True)
def nominal_512(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importer, "_nominal_bytes", lambda _label: 512)


@pytest.fixture(autouse=True)
def drain_import_threads(memory_db: sqlite3.Connection) -> Iterator[None]:
    yield
    for thread in threading.enumerate():
        if thread.name.startswith(("import-", "import-watch-")):
            thread.join(timeout=5.0)


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings=dict(config.DEFAULTS),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
        notifier=Notifier(lambda _m: None),
    )


def _settle(context: SimpleNamespace, job_id: str, timeout: float = 15.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = context.job_store.get(job_id)
        assert job is not None
        if jobs_mod.is_terminal(str(job["status"])):
            return job
        time.sleep(0.02)
    raise AssertionError(f"作业 {job_id} 超时未收尾")


def _commit(context: SimpleNamespace, params: dict[str, object]) -> dict[str, object]:
    return _settle(context, str(models_api.import_commit(context, params)["job_id"]))


def test_import_inspect_reports_the_second_step_without_writing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")

    report = models_api.import_inspect(context, {"path": str(source)})

    assert report["model_id"] == MODEL_ID
    assert report["ok"] is True, report["checks"]
    assert [check["name"] for check in report["checks"]][:2] == ["目录内容", "必需文件"]
    assert not (context.data_dir / "models" / "asr").exists(), "第 ② 步是只读的"


def test_import_inspect_rejects_a_blank_or_missing_path(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError, match="path"):
        models_api.import_inspect(context, {})
    with pytest.raises(RpcDomainError, match="不存在"):
        models_api.import_inspect(context, {"path": str(tmp_path / "没这个东西")})


def test_import_commit_lands_the_asset_and_completes_the_job(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")

    job = _commit(context, {"path": str(source), "mode": "copy"})

    assert job["status"] == "completed", job["error"]
    placed = context.data_dir / "models" / PLACEMENT
    assert (placed / WEIGHTS).read_bytes() == b"m" * 512


def test_import_commit_creates_the_job_already_running(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")

    job_id = models_api.import_commit(context, {"path": str(source), "mode": "copy"})["job_id"]

    assert context.job_store.get(str(job_id))["status"] == jobs_mod.STATUS_RUNNING


def test_import_commit_surfaces_the_gate_as_a_failed_job(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    flat = tmp_path / "random-weights"
    _write(flat / "whatever.bin", b"m" * 512)

    job = _commit(context, {"path": str(flat), "mode": "copy"})

    assert job["status"] == "failed"
    assert "未识别" in str(job["error"])
    placement = context.data_dir / "models" / "asr"
    assert not placement.exists() or list(placement.rglob("*")) == []


def test_the_row_points_at_the_copy_the_engine_actually_reads(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _install_companions(context.data_dir / "models")
    _commit(context, {"path": str(source), "mode": "register"})
    _commit(context, {"path": str(source), "mode": "copy"})

    row = next(item for item in models_api.list_models(context) if item["model_id"] == MODEL_ID)
    assert row["status"] == "installed"
    assert row["imported"]["mode"] == "copy"
    landed = context.data_dir / "models" / PLACEMENT
    assert row["imported"]["path"] == str(landed)
    assert {r["mode"] for r in models_api.import_records(context)["records"]} == {
        "register",
        "copy",
    }, "另一份仍在登记本里，业主才知道库里多了一份"


def test_imported_asset_is_marked_in_the_library(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _install_companions(context.data_dir / "models")
    _commit(context, {"path": str(source), "mode": "copy"})

    landed = next(row for row in models_api.list_models(context) if row["status"] == "installed")
    imported = landed["imported"]
    assert landed["model_id"] == MODEL_ID
    assert imported["mode"] == "copy"
    assert imported["source_path"] == str(source)
    assert imported["incomplete"] is False
    assert imported["imported_at"] > 0


def test_registered_only_asset_shows_as_an_external_path(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _commit(context, {"path": str(source), "mode": "register"})

    item = next(row for row in models_api.list_models(context) if row["model_id"] == MODEL_ID)
    assert item["status"] == "not_installed"
    assert item["imported"]["mode"] == "register"
    assert item["imported"]["path"] == str(source)


def test_unrecognized_directory_lands_in_the_registration_not_the_model_list(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    given = tmp_path / "同事给的模型"
    _write(given / "whatever.safetensors", b"s" * 512)
    _commit(
        context,
        {"path": str(given), "mode": "register", "external_kind": "tts", "label": "同事的音色"},
    )
    source = _source(tmp_path / "另一个下载")
    _commit(context, {"path": str(source), "mode": "register"})

    rows = models_api.list_models(context)
    assert all(row["model_id"] for row in rows)
    assert "同事的音色" not in {row["name"] for row in rows}

    records = models_api.import_records(context)["records"]
    assert {record["model_id"] for record in records} == {MODEL_ID, None}
    external = next(record for record in records if record["model_id"] is None)
    assert external["kind"] == "tts"
    assert external["label"] == "同事的音色"
    assert external["path"] == str(given)
    assert external["engine"] == ""


def test_unrecognized_directory_without_kind_is_refused(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    given = tmp_path / "同事给的模型"
    _write(given / "whatever.safetensors", b"s" * 512)
    job = _commit(context, {"path": str(given), "mode": "register"})
    assert job["status"] == "failed"
    assert "external_kind" in str(job["error"])


def test_import_forget_drops_the_record_and_keeps_the_owners_files(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _commit(context, {"path": str(source), "mode": "register"})

    result = models_api.import_forget(context, {"path": str(source)})

    assert result["ok"] is True
    assert models_api.import_records(context)["records"] == []
    assert (source / WEIGHTS).is_file(), "仅登记项忘记时不碰业主文件"


def test_import_forget_refuses_a_path_inside_the_library(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    inside = context.data_dir / "models" / PLACEMENT
    inside.mkdir(parents=True)
    with pytest.raises(RpcDomainError):
        models_api.import_forget(context, {"path": str(inside)})


def test_delete_of_a_registered_only_asset_only_forgets_the_record(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _commit(context, {"path": str(source), "mode": "register"})

    result = models_api.delete(context, {"model_id": MODEL_ID})

    assert result["ok"] is True
    assert (source / WEIGHTS).is_file(), "库外文件本体不动"
    assert models_api.import_records(context)["records"] == []


def test_delete_removes_a_landed_copy_and_its_record(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    source = _source(tmp_path / "下载")
    _install_companions(context.data_dir / "models")
    spec = next(s for s in registry.builtin_specs() if s.model_id == MODEL_ID)
    companions = [
        context.data_dir / "models" / need.placement
        for need in registry.required_specs(spec)
    ]
    _commit(context, {"path": str(source), "mode": "copy"})
    landed = context.data_dir / "models" / PLACEMENT

    result = models_api.delete(context, {"model_id": MODEL_ID})

    assert result["ok"] is True
    assert not landed.exists()
    assert all(not folder.exists() for folder in companions), "无人再用的伴随模型一并清理"
    assert models_api.import_records(context)["records"] == []
    assert (source / WEIGHTS).is_file(), "copy 模式下源目录保留"
