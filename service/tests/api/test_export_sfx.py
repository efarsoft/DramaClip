"""转场音效门禁（export._plan_sfx，0.2.8 E2）：设置关 / 素材缺＝不加音效。

素材随包自带，缺只可能是被删或打包漏了——这两种情况都必须**明说**，
不许悄悄静音出片（那会让人以为是「这个开关不好用」）。
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

from dramaclip.api import export as export_api
from dramaclip.api import export_render
from dramaclip.transport.notify import Notifier


def _context(memory_db: sqlite3.Connection, **settings: str) -> SimpleNamespace:
    sent: list[dict[str, Any]] = []
    return SimpleNamespace(
        conn=memory_db,
        settings={"audio.sfx.enabled": "1", **settings},
        notifier=Notifier(sent.append),
        sent=sent,
    )


def test_switch_off_returns_false_silently(
    memory_db: sqlite3.Connection, monkeypatch: Any
) -> None:
    called: list[bool] = []
    monkeypatch.setattr(
        export_render.sfx_assets, "missing_kinds", lambda *_a: called.append(True) or []
    )
    context = _context(memory_db, **{"audio.sfx.enabled": "0"})
    assert export_api._plan_sfx(context) is False
    assert called == [], "关着就别去查素材"


def test_switch_on_with_assets_returns_true_and_notes_it(
    memory_db: sqlite3.Connection, monkeypatch: Any
) -> None:
    monkeypatch.setattr(export_render.sfx_assets, "missing_kinds", lambda *_a: [])
    context = _context(memory_db)
    assert export_api._plan_sfx(context) is True
    assert any("转场音效" in str(m["params"]["message"]) for m in context.sent)


def test_missing_assets_turn_the_feature_off_and_say_which(
    memory_db: sqlite3.Connection, monkeypatch: Any
) -> None:
    monkeypatch.setattr(export_render.sfx_assets, "missing_kinds", lambda *_a: ["cta"])
    context = _context(memory_db)
    assert export_api._plan_sfx(context) is False
    texts = [str(m["params"]["message"]) for m in context.sent]
    assert any("转场音效素材缺失" in text for text in texts), "缺素材要进回执，不是只写日志"
    assert any("cta" in text for text in texts), "回执要写明缺哪一类"
