"""原子写：成功替换、失败保旧、并发临时名不互撞。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dramaclip.infra import atomic_file


def test_atomic_write_replaces_target_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "trace.json"
    target.write_text("old", encoding="utf-8")
    atomic_file.atomic_write_text(target, "new", encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "new"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_failure_keeps_old_target_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "trace.json"
    target.write_text("old", encoding="utf-8")

    def fail_replace(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(atomic_file.os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        atomic_file.atomic_write_text(target, "new", encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.glob("*.tmp")) == []


def test_concurrent_atomic_writes_never_expose_partial_json(tmp_path: Path) -> None:
    target = tmp_path / "trace.json"

    def write(index: int) -> None:
        atomic_file.atomic_write_json(target, {"index": index, "text": "x" * 1000})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(32)))
    import json

    data = json.loads(target.read_text(encoding="utf-8"))
    assert 0 <= data["index"] < 32
    assert data["text"] == "x" * 1000
    assert list(tmp_path.glob("*.tmp")) == []
