"""运行账本：只记真跑过的，跑挂的也记，且写入永不咬人。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.infra import run_ledger


@pytest.fixture(autouse=True)
def _fresh_throttle() -> None:
    run_ledger.reset_cache()


def test_success_is_recorded_where_the_ui_reads_it(tmp_path: Path) -> None:
    run_ledger.record(tmp_path, "indextts2", ok=True, now_ms=1_000_000)
    rows = run_ledger.load(tmp_path)
    assert rows["indextts2"] == {"ts": 1_000_000, "ok": True, "note": ""}
    assert run_ledger.ledger_path(tmp_path).is_file()


def test_failure_carries_the_reason_and_wins_over_the_old_success(tmp_path: Path) -> None:
    run_ledger.record(tmp_path, "indextts2", ok=True, now_ms=1_000_000)
    run_ledger.record(tmp_path, "indextts2", ok=False, note="RuntimeError: 运行环境不可用",
                      now_ms=2_000_000)
    row = run_ledger.load(tmp_path)["indextts2"]
    assert row["ok"] is False
    assert "运行环境不可用" in row["note"]
    assert row["ts"] == 2_000_000


def test_repeated_successes_are_throttled_but_failures_are_not(tmp_path: Path) -> None:
    """一段一段合成会把这里写成热路径：30 秒内的重复成功只落一次盘，失败不受限。"""
    run_ledger.record(tmp_path, "kokoro", ok=True, now_ms=1_000_000)
    run_ledger.record(tmp_path, "kokoro", ok=True, now_ms=1_010_000)
    assert run_ledger.load(tmp_path)["kokoro"]["ts"] == 1_000_000
    # 过了节流窗口，成功照常刷新
    run_ledger.record(tmp_path, "kokoro", ok=True, now_ms=1_040_000)
    assert run_ledger.load(tmp_path)["kokoro"]["ts"] == 1_040_000
    # 失败永远记：那是界面上最该看到的一条
    run_ledger.record(tmp_path, "kokoro", ok=False, now_ms=1_041_000)
    assert run_ledger.load(tmp_path)["kokoro"]["ok"] is False


def test_each_engine_keeps_its_own_row(tmp_path: Path) -> None:
    run_ledger.record(tmp_path, "indextts2", ok=True, now_ms=1_000_000)
    run_ledger.record(tmp_path, "edge", ok=True, now_ms=1_000_000)
    assert set(run_ledger.load(tmp_path)) == {"indextts2", "edge"}


def test_no_ledger_means_never_ran_not_an_error(tmp_path: Path) -> None:
    assert run_ledger.load(tmp_path) == {}
    assert run_ledger.load(None) == {}


def test_corrupt_file_is_treated_as_empty(tmp_path: Path) -> None:
    path = run_ledger.ledger_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    assert run_ledger.load(tmp_path) == {}
    # 坏文件不该让下一次记录一起失败
    run_ledger.record(tmp_path, "indextts2", ok=True, now_ms=1_000_000)
    assert run_ledger.load(tmp_path)["indextts2"]["ok"] is True


def test_blank_engine_is_ignored(tmp_path: Path) -> None:
    run_ledger.record(tmp_path, "", ok=True, now_ms=1_000_000)
    assert run_ledger.load(tmp_path) == {}


def test_note_is_truncated_to_keep_the_panel_readable(tmp_path: Path) -> None:
    run_ledger.record(tmp_path, "indextts2", ok=False, note="x" * 500, now_ms=1_000_000)
    assert len(run_ledger.load(tmp_path)["indextts2"]["note"]) == 200
