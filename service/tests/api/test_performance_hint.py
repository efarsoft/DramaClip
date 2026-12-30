"""export.performance_hint 接线：读 publish 回流 → 本剧建议；缺 project_id 拒。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.transport.rpc import RpcDomainError


def _entry(export_id: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "export_id": export_id,
        "project_id": "p1",
        "project_name": "剧一",
        "mode": "full_narration",
        "arc": "revenge_ledger",
        "angle": "复仇",
        "duration_s": 60.0,
        "platform": "抖音",
        "plays": 1000,
        "retention_pct": 30.0,
    }
    return {**base, **over}


def _ctx() -> SimpleNamespace:
    return SimpleNamespace(conn=None, settings={})


def test_performance_hint_reads_publish_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [_entry(f"e{i}", retention_pct=30 + i) for i in range(3)]
    monkeypatch.setattr(
        export_api.exports_repo, "list_publish_entries", lambda _conn: entries
    )
    out = export_api.performance_hint(_ctx(), {"project_id": "p1"})
    assert out["sufficient"] is True
    assert out["samples"] == 3
    assert out["best_mode"]["value"] == "full_narration"
    assert out["lines"]


def test_performance_hint_requires_project_id() -> None:
    with pytest.raises(RpcDomainError):
        export_api.performance_hint(_ctx(), {})
