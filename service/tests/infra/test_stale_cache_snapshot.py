from __future__ import annotations

import json
import threading
from pathlib import Path

from dramaclip.infra.stale_cache import StaleWhileRevalidate


def test_snapshot_served_without_probe_on_restart(tmp_path: Path) -> None:
    """进程重启后第一次 get 立刻回盘上旧值，探测在后台跑：不再占住调用方几十秒。"""
    path = tmp_path / "cache" / "status.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"value": {"installed": True}}), encoding="utf-8")

    gate = threading.Event()
    calls: list[str] = []

    def probe(key: str) -> dict[str, object]:
        calls.append(key)
        gate.wait(5.0)
        return {"installed": False}

    cache = StaleWhileRevalidate(probe, ttl_s=60.0, snapshot_path=lambda _key: path)
    assert cache.get("k") == {"installed": True}, "旧快照必须同步返回，不等后台探测"
    gate.set()
    for _ in range(100):
        if calls:
            break
        threading.Event().wait(0.01)
    assert calls == ["k"], "后台仍要刷新一次"


def test_probe_result_written_and_invalidate_drops_it(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "status.json"
    cache = StaleWhileRevalidate(
        lambda _key: {"installed": False},
        ttl_s=60.0,
        snapshot_path=lambda _key: path,
    )
    assert cache.get("k") == {"installed": False}
    for _ in range(100):
        if path.is_file():
            break
        threading.Event().wait(0.01)
    assert json.loads(path.read_text(encoding="utf-8"))["value"] == {"installed": False}

    cache.invalidate("k")
    assert not path.exists(), "装/卸运行环境后旧快照不许再回给界面"


def test_corrupt_snapshot_falls_back_to_sync_probe(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "status.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    cache = StaleWhileRevalidate(
        lambda _key: {"installed": True}, ttl_s=60.0, snapshot_path=lambda _key: path
    )
    assert cache.get("k") == {"installed": True}
