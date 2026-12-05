"""模型列表状态缓存的落盘快照（2026-12-05）：重启首屏不再付 17~19s 冷扫。

真机取证：新进程第一次 ``models.list`` 要 17.1s（23 个 spec 逐个走 placement 树），
落到 RPC 池里就是一条 20s 的慢查询；桌面端每次重启都要重付一次。快照让首查立刻
回上一进程的结论，后台再把 23 个 spec 重扫一遍纠偏。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import registry


@pytest.fixture(autouse=True)
def _clean_caches() -> None:
    registry._STATUS_CACHE.clear()
    registry._SIZE_CACHE.clear()
    registry._STATUS_DISK_LOADED.clear()


def _spec() -> registry.ModelSpec:
    return registry.ModelSpec(
        model_id="probe-model",
        kind="asr",
        engine="whisper",
        repo_id="org/probe",
        placement="probe",
        name="探针模型",
    )


def test_snapshot_served_before_any_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """盘上有快照时首查立刻返回，绝不同步等扫描（后台线程去扫，慢也不影响本次）。"""
    models_dir = tmp_path / "models"
    cache = registry.status_cache_path(models_dir)
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps({"probe-model": {"status": "installed", "path": "x", "size_bytes": None}}),
        encoding="utf-8",
    )
    spec = _spec()
    monkeypatch.setattr(registry, "builtin_specs", lambda: [spec])

    def slow_status(*_args: object, **_kwargs: object) -> dict[str, object]:
        time.sleep(5.0)
        return {"status": "missing", "path": None, "size_bytes": None}

    monkeypatch.setattr(registry, "detect_status", slow_status)
    started = time.monotonic()
    result = registry._cached_detect(models_dir, spec)
    assert time.monotonic() - started < 1.0, "首查被同步扫描拖住了"
    assert result["status"] == "installed", "必须回盘上旧值"


def test_fresh_scan_is_written_to_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    monkeypatch.setattr(
        registry,
        "detect_status",
        lambda *_args, **_kwargs: {"status": "installed", "path": "p", "size_bytes": 1},
    )
    assert registry._cached_detect(models_dir, _spec())["status"] == "installed"
    cache = registry.status_cache_path(models_dir)
    assert cache.is_file(), "扫完必须落盘，否则下次重启又付一次 17s"
    assert json.loads(cache.read_text(encoding="utf-8"))["probe-model"]["status"] == "installed"


def test_invalidate_drops_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    monkeypatch.setattr(
        registry,
        "detect_status",
        lambda *_args, **_kwargs: {"status": "installed", "path": "p", "size_bytes": 1},
    )
    registry._cached_detect(models_dir, _spec())
    cache = registry.status_cache_path(models_dir)
    assert cache.is_file()

    registry.invalidate_model_caches(models_dir)
    assert not cache.exists(), "装/卸/导入之后重启，旧结论不许再回给界面"
    assert not any(key[0] == str(models_dir) for key in registry._STATUS_CACHE)


def test_corrupt_snapshot_falls_back_to_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    cache = registry.status_cache_path(models_dir)
    cache.parent.mkdir(parents=True)
    cache.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(
        registry,
        "detect_status",
        lambda *_args, **_kwargs: {"status": "missing", "path": None, "size_bytes": None},
    )
    assert registry._cached_detect(models_dir, _spec())["status"] == "missing"


def test_size_prefetch_does_not_block_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """体积补算的重扫不许捏着状态锁：真机上它把 models.list 顶了 23s（2026-12-05）。"""
    models_dir = tmp_path / "models"
    spec = _spec()
    (models_dir / spec.placement).mkdir(parents=True)
    monkeypatch.setattr(
        registry,
        "detect_status",
        lambda *_args, **_kwargs: {"status": "installed", "path": "p", "size_bytes": 1},
    )
    assert registry._cached_detect(models_dir, spec)["status"] == "installed"

    gate = threading.Event()
    started = threading.Event()

    def slow_status(*_args: object, **_kwargs: object) -> dict[str, object]:
        started.set()
        gate.wait(5.0)
        return {"status": "installed", "path": "p", "size_bytes": 2}

    monkeypatch.setattr(registry, "builtin_specs", lambda: [spec])
    monkeypatch.setattr(registry, "detect_status", slow_status)
    worker = threading.Thread(target=registry.fill_size_cache, args=(models_dir,), daemon=True)
    worker.start()
    try:
        assert started.wait(2.0), "补算线程没跑起来"
        began = time.monotonic()
        assert registry._cached_detect(models_dir, spec)["status"] == "installed"
        assert time.monotonic() - began < 1.0, "列表读被补算的目录扫描堵在锁上"
    finally:
        gate.set()
        worker.join(5.0)
