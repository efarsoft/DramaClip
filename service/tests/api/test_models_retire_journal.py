"""强制重下的「退位账」：进程在下载中途被带走后，旧资产要能被启动补做请回原位。

背景：``models.download(force=True)`` 先把旧资产改名退位（``_backup_N``），由看门狗
线程在结局落定后还原或处置。进程一走看门狗跟着消失，旧资产就一直躺在暂存位——
已装模型悬空，而这个名字与「导入覆盖时业主要留的备份」同名，启动时不能按名字认。

钉四件事：① 退位后立刻落账，账上只有本次退位的项；② 成功/失败收尾都销账；
③ 启动补做只动账上列出的暂存位，暂存位不在时**绝不碰原位**；④ 账坏了不猜。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import models as models_api
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.model_manager import downloader, importer, registry
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

_MODEL_ID = "audiocpp-moss-asr"


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings={},
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
        notifier=Notifier(lambda _m: None),
    )


def _install_old_assets(models_dir: Path) -> tuple[Path, bytes]:
    """造一个 detect_status 认可的 audio.cpp GGUF 资产（含伴随模型）。"""
    asset_dir = models_dir / "asr/audiocpp/moss_transcribe_diarize"
    asset_dir.mkdir(parents=True)
    weights = b"old-weights"
    (asset_dir / "model.gguf").write_bytes(weights)
    spec = downloader.spec_by_id(_MODEL_ID)
    assert spec is not None
    for need in registry.required_specs(spec):
        folder = models_dir / need.placement
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.gguf").write_bytes(b"x")
    return asset_dir, weights


def _journal(models_dir: Path) -> Path:
    return models_dir / models_api._RETIRE_JOURNAL  # noqa: SLF001 - 同包测试边界


def _in_flight_state(models_dir: Path) -> tuple[Path, bytes, list[tuple[Path, Path]]]:
    """「强制重下进行到一半」的盘面与账：与 ``download(force=True)`` 退位后同一形态。

    旧资产在暂存位、账已落、原位上是下载器写到一半的新资产。
    """
    asset_dir, weights = _install_old_assets(models_dir)
    spec = downloader.spec_by_id(_MODEL_ID)
    assert spec is not None
    moves, _forget = models_api._retire_existing_assets(spec, models_dir)  # noqa: SLF001
    models_api._journal_write(models_dir, _MODEL_ID, moves)  # noqa: SLF001
    asset_dir.mkdir(parents=True)
    (asset_dir / "model.gguf.incomplete").write_bytes(b"half-downloaded")
    return asset_dir, weights, moves


# ── ① 退位即落账 ─────────────────────────────────────────────────────────


class _StalledDownload:
    """下载替身：什么都不做，结局由测试在收尾时自己交代（看门狗线程照常起）。"""

    def __init__(self) -> None:
        self.on_done: threading.Event | None = None
        self.on_result: Any = None

    def __call__(
        self,
        spec: object,
        models_dir: Path,
        notifier: object,
        cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: Any,
    ) -> None:
        self.on_done = on_done
        self.on_result = kwargs.get("on_result")


@pytest.fixture
def stalled_download(monkeypatch: pytest.MonkeyPatch) -> _StalledDownload:
    stub = _StalledDownload()
    monkeypatch.setattr(downloader, "download_in_background", stub)
    yield stub
    # 收尾：交代一个取消结局并放行看门狗，不让它带着连接活到下一个用例
    if stub.on_result is not None:
        stub.on_result("cancelled", "已取消")
    assert stub.on_done is not None
    stub.on_done.set()
    for thread in threading.enumerate():
        if thread.name.startswith("dl-watch-"):
            thread.join(5.0)


def test_force_download_journals_exactly_what_it_retired(
    memory_db: sqlite3.Connection, tmp_path: Path, stalled_download: _StalledDownload
) -> None:
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    asset_dir, weights = _install_old_assets(models_dir)
    # 导入覆盖留下的备份：业主要留的，与退位暂存同名——不许被记进退位账
    imported_backup = asset_dir.parent / "models--someone--else_backup_1"
    imported_backup.mkdir()
    (imported_backup / "keep.bin").write_bytes(b"mine")

    models_api.download(context, {"model_id": _MODEL_ID, "force": True})

    assert _journal(models_dir).is_file(), "退位之后、起下载之前必须落账"
    data = json.loads(_journal(models_dir).read_text(encoding="utf-8"))
    assert data["model_id"] == _MODEL_ID
    assert data["moves"] == [
        [str(asset_dir.parent / f"{asset_dir.name}_backup_1"), str(asset_dir)]
    ], "账上只有本次退位的那一项"
    assert (imported_backup / "keep.bin").read_bytes() == b"mine"
    assert weights  # 旧字节仍在暂存位（本用例只看账，还原由其余用例钉）


# ── ② 收尾销账 ───────────────────────────────────────────────────────────


def test_failed_download_restores_then_clears_the_journal(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """失败收尾走还原 + 销账：账留着会让下次启动去「还原」一份已经归位的资产。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    asset_dir, weights = _install_old_assets(models_dir)
    watchdogs: list[threading.Thread] = []

    def finish_now(
        _spec: object,
        _models_dir: Path,
        _notifier: object,
        _cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: Any,
    ) -> None:
        kwargs["on_result"]("failed", "网络中断")
        on_done.set()

    monkeypatch.setattr(downloader, "download_in_background", finish_now)
    before = {t.name for t in threading.enumerate()}
    models_api.download(context, {"model_id": _MODEL_ID, "force": True})
    watchdogs.extend(
        t for t in threading.enumerate() if t.name not in before and t.name.startswith("dl-watch-")
    )
    for thread in watchdogs:
        thread.join(5.0)

    assert (asset_dir / "model.gguf").read_bytes() == weights
    assert not _journal(models_dir).exists()
    assert not list(asset_dir.parent.glob("*_backup_*"))


# ── ③ 启动补做 ───────────────────────────────────────────────────────────


def test_startup_recovery_puts_old_assets_back_after_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """进程在强制重下中途被带走：按账把旧资产请回原位，半截新资产撤下，账销掉。"""
    models_dir = tmp_path / "models"
    asset_dir, weights, _moves = _in_flight_state(models_dir)

    summary = models_api.recover_retired_assets(models_dir)

    assert (asset_dir / "model.gguf").read_bytes() == weights, "旧资产必须回到原位且字节不变"
    assert not (asset_dir / "model.gguf.incomplete").exists(), "半截新资产要撤下，不冒充已装"
    assert not list(asset_dir.parent.glob("*_backup_*"))
    assert not _journal(models_dir).exists(), "还原干净就销账，下次启动不再动它"
    assert summary == {
        "model_id": _MODEL_ID,
        "restored": 1,
        "pending": 0,
        "unaccounted": 0,
    }


def test_recovery_without_a_journal_is_a_no_op(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    cache = models_dir / "asr/audiocpp/moss_transcribe_diarize_backup_1"
    cache.mkdir(parents=True)
    (cache / "model.gguf").write_bytes(b"import-backup")

    summary = models_api.recover_retired_assets(models_dir)

    assert summary["restored"] == 0 and summary["pending"] == 0
    assert (cache / "model.gguf").read_bytes() == b"import-backup", (
        "没有账就不许按名字动任何 *_backup_*：那可能是业主要留的导入备份"
    )


def test_recovery_never_touches_the_original_when_the_backup_is_gone(
    tmp_path: Path,
) -> None:
    """暂存位已经不在（业主自己把文件放回去了）：原位上的东西一个字节都不能动——
    没有东西可还原时去「还原」，只剩把原位清掉这一种结果。"""
    models_dir = tmp_path / "models"
    asset_dir, _weights, moves = _in_flight_state(models_dir)
    assert len(moves) == 1
    original = asset_dir  # 退位的是整个 placement 目录
    # 业主自己善后：清掉半截新资产，再把暂存位改回原名
    shutil.rmtree(original)
    moves[0][0].rename(original)
    assert (asset_dir / "model.gguf").is_file()

    summary = models_api.recover_retired_assets(models_dir)

    assert (asset_dir / "model.gguf").is_file(), "业主放回去的文件必须原样保留"
    assert not _journal(models_dir).exists(), "无从还原的账要销掉，不能每次启动空报"
    assert summary["restored"] == 0
    assert summary["unaccounted"] == len(moves)


def test_recovery_keeps_the_journal_when_a_restore_is_stuck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """还原没成（占用类失败）：账留着只记没归位的项，下次启动再试——不当成已恢复。"""
    models_dir = tmp_path / "models"
    _asset_dir, _weights, moves = _in_flight_state(models_dir)
    monkeypatch.setattr(
        importer, "restore_for_replace", lambda pending: [backup for backup, _o in pending]
    )

    summary = models_api.recover_retired_assets(models_dir)

    assert summary["pending"] == len(moves) and summary["restored"] == 0
    assert _journal(models_dir).is_file(), "还有项没归位，账不能销"
    kept = json.loads(_journal(models_dir).read_text(encoding="utf-8"))
    assert kept["moves"] == [[str(backup), str(original)] for backup, original in moves]


def test_corrupt_journal_is_quarantined_without_guessing(tmp_path: Path) -> None:
    """账读不出来就无从还原：不猜、不动盘面，只把坏账挪开并如实报告。"""
    models_dir = tmp_path / "models"
    asset_dir, _weights, moves = _in_flight_state(models_dir)
    _journal(models_dir).write_text("{not json", encoding="utf-8")
    (asset_dir / "model.gguf.incomplete").unlink()
    asset_dir.rmdir()

    summary = models_api.recover_retired_assets(models_dir)

    assert summary.get("broken") is True
    assert not _journal(models_dir).exists()
    assert _journal(models_dir).with_name(f"{_journal(models_dir).name}.broken").is_file()
    for backup, _original in moves:
        assert backup.is_dir(), "账坏了不许动暂存位"


# ── ④ 账写不出来就不起下载 ──────────────────────────────────────────────


def test_download_start_failure_restores_and_clears_the_journal(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """下载线程没起来：当场还原并收尾任务，不等下次启动。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    asset_dir, weights = _install_old_assets(models_dir)

    def explode(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(downloader, "download_in_background", explode)

    with pytest.raises(RuntimeError, match="can't start new thread"):
        models_api.download(context, {"model_id": _MODEL_ID, "force": True})

    assert (asset_dir / "model.gguf").read_bytes() == weights
    assert not _journal(models_dir).exists()
    assert context.cancel_events == {}
    job = context.job_store.list_recent()[0]
    assert job["status"] == "failed" and "下载未能启动" in str(job["error"])


def test_unwritable_journal_restores_before_any_download_starts(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """退了位却记不了账：立刻请回原位再报错，不留一份谁也不认领的暂存位。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    asset_dir, weights = _install_old_assets(models_dir)
    submitted: list[object] = []
    monkeypatch.setattr(downloader, "download_in_background", lambda *a, **k: submitted.append(a))

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(models_api, "_journal_write", refuse)

    with pytest.raises(RpcDomainError, match="已还原，未开始下载"):
        models_api.download(context, {"model_id": _MODEL_ID, "force": True})

    assert (asset_dir / "model.gguf").read_bytes() == weights
    assert submitted == [], "账没落成就不许起下载"
    assert context.job_store.list_recent() == [], "也不留一条没有下载的任务"
