"""逐句配音指标 tts_segment（#233）：区分工作目录复用/缓存命中/真合成。

走真实 `_EnginePool.synthesize_item` 落位与缓存逻辑，只把响度归一 mock 掉（那是
另一条已被 test_dry_level_hook 覆盖的 ffmpeg 链，这里不重复）。指标不得夹带文案。
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines.narration import synthesis, tts_telemetry
from dramaclip.infra import compute


class _Engine:
    name = "audiocpp"

    def __init__(self) -> None:
        self.calls = 0

    def capabilities(self):  # type: ignore[no-untyped-def]
        return type("Caps", (), {"supports_cloning": False})()

    def compute(self):  # type: ignore[no-untyped-def]
        return compute.ComputeReport(
            component="tts.audiocpp", requested="cpu", resolved="cpu", actual="cpu",
        )

    def synthesize(self, _text: str, _voice: str, out: Path) -> Path:
        self.calls += 1
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF")
        return out


def _pool(tmp_path: Path, data_dir: Path | None) -> synthesis._EnginePool:
    pool = synthesis._EnginePool(
        "audiocpp", tmp_path / "models", lambda *_a: None, device="cpu", data_dir=data_dir
    )
    pool._instances = {"audiocpp": _Engine()}  # noqa: SLF001 - 测试注入，绕开真模型
    return pool


def _segments(data_dir: Path) -> list[dict]:
    path = data_dir / "logs" / "metrics.jsonl"
    assert path.is_file()
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
    return [row for row in rows if row["event"] == "tts_segment"]


def test_three_audio_sources_are_classified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        synthesis.level_fix,
        "normalize_dry_level",
        lambda _p: SimpleNamespace(log_line=lambda: "ok", measured=True, note=""),
    )
    data_dir = tmp_path / "data"
    cache = tmp_path / "cache"
    w1, w2 = tmp_path / "w1", tmp_path / "w2"
    w1.mkdir()
    w2.mkdir()
    pool = _pool(tmp_path, data_dir)

    first = pool.synthesize_item("s1", "你好", "", "", w1, cache)
    second = pool.synthesize_item("s1", "你好", "", "", w1, cache)
    third = pool.synthesize_item("s1", "你好", "", "", w2, cache)

    assert first == second  # 工作目录复用同一路径
    assert third.exists()
    rows = _segments(data_dir)
    assert [(r["source"], r["inferred"]) for r in rows] == [
        ("new", True),
        ("workdir", False),
        ("cache", False),
    ]
    for row in rows:
        assert row["engine"] == "audiocpp"
        assert row["chars"] == 2
        assert row["wall_s"] >= 0.0
        assert row["normalized"] is True
        assert "text" not in row and "voice" not in row
    assert "你好" not in (data_dir / "logs" / "metrics.jsonl").read_text("utf-8")


def test_draft_pass_records_normalized_false(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def _must_not_run(_path: Path):  # noqa: ANN202
        raise AssertionError("草稿音不应跑响度归一")

    monkeypatch.setattr(synthesis.level_fix, "normalize_dry_level", _must_not_run)
    data_dir = tmp_path / "data"
    pool = _pool(tmp_path, data_dir)

    pool.synthesize_item(
        "s1", "你好", "", "", tmp_path / "w", tmp_path / "cache", normalize_level=False
    )

    row = _segments(data_dir)[0]
    assert row["normalized"] is False
    assert row["source"] == "new"


def test_none_data_dir_is_silent(tmp_path: Path) -> None:
    tts_telemetry.record_segment(
        None,
        engine="audiocpp",
        chars=1,
        wall_s=0.1,
        source="new",
        inferred=True,
        normalized=True,
    )
    assert not (tmp_path / "logs").exists()


class _FailingEngine:
    name = "audiocpp"

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def synthesize(self, _text: str, _voice: str, _out: Path) -> Path:
        raise self._exc


def _failed_rows(data_dir: Path) -> list[dict]:
    path = data_dir / "logs" / "metrics.jsonl"
    assert path.is_file()
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
    return [row for row in rows if row["event"] == "tts_segment_failed"]


def _failure_pool(tmp_path: Path, data_dir: Path, setting: str) -> synthesis._EnginePool:
    return synthesis._EnginePool(
        setting, tmp_path / "models", lambda *_a: None, device="cpu", data_dir=data_dir
    )


def test_explicit_engine_failure_emits_segment_failed(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    pool = _failure_pool(tmp_path, data_dir, "audiocpp")
    http_err = urllib.error.HTTPError("https://example.invalid/x", 429, "rate", {}, None)
    exc = RuntimeError("云端合成失败")
    exc.__cause__ = http_err
    pool._instances = {"audiocpp": _FailingEngine(exc)}  # noqa: SLF001

    with pytest.raises(RuntimeError, match="云端合成失败"):
        pool.synthesize_item(
            "s1", "你好", "", "", tmp_path / "w", tmp_path / "cache"
        )

    rows = _failed_rows(data_dir)
    assert len(rows) == 1
    row = rows[0]
    assert row["requested"] == "audiocpp"
    assert row["engine"] == "audiocpp"
    assert row["chars"] == 2
    assert row["error_kind"] == "rate_limited"
    assert row["http_status"] == 429
    assert row["attempts"] == 1
    assert row["fail_rate_limited"] == 1
    # 异常正文、文案、端点都不许进指标文件。
    raw = (data_dir / "logs" / "metrics.jsonl").read_text("utf-8")
    assert "云端合成失败" not in raw
    assert "你好" not in raw
    assert "example.invalid" not in raw


def test_auto_chain_all_failures_aggregates_buckets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    pool = _failure_pool(tmp_path, data_dir, "auto")

    def fake_create(name: str, *_a: object, **_k: object) -> _FailingEngine:
        if name == "edge":
            return _FailingEngine(
                urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
            )
        return _FailingEngine(TimeoutError("timed out"))

    monkeypatch.setattr(synthesis, "create_tts", fake_create)

    with pytest.raises(RuntimeError, match="全员失败"):
        pool.synthesize_item(
            "s1", "你好", "", "", tmp_path / "w", tmp_path / "cache"
        )

    rows = _failed_rows(data_dir)
    assert len(rows) == 1
    row = rows[0]
    assert row["requested"] == "auto"
    assert row["engine"] == "auto"
    assert row["error_kind"] == "all_engines_failed"
    assert row["attempts"] == 2
    assert row["fail_network"] == 1
    assert row["fail_timeout"] == 1
    assert "http_status" not in row


def test_failed_event_none_data_dir_silent(tmp_path: Path) -> None:
    counts = tts_telemetry.new_failure_counts()
    tts_telemetry.record_segment_failed(
        None,
        requested="auto",
        engine="auto",
        chars=1,
        wall_s=0.1,
        error_kind="all_engines_failed",
        attempts=1,
        counts=counts,
    )
    assert not (tmp_path / "logs").exists()
