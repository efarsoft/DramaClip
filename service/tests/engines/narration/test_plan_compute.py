"""方案配音：只汇总真实推理过的段；全缓存时 compute 为空。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.narration import synthesis
from dramaclip.infra import compute


class _Engine:
    name = "audiocpp"

    def __init__(self) -> None:
        self.report = compute.ComputeReport(
            component="tts.audiocpp", requested="cpu", resolved="cpu", actual="cpu",
        )

    def capabilities(self):  # type: ignore[no-untyped-def]
        return type("Caps", (), {"supports_cloning": False})()

    def synthesize(self, _text: str, _voice: str, out: Path) -> Path:
        out.write_bytes(b"RIFF")
        return out

    def compute(self):  # type: ignore[no-untyped-def]
        return self.report


def test_pool_collects_only_real_inference(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _Engine()
    pool = synthesis._EnginePool("audiocpp", tmp_path, None, device="cpu")
    monkeypatch.setattr(pool, "_instances", {"audiocpp": engine})
    path = pool.synthesize_item("s1", "你好", "", "", tmp_path, tmp_path / "cache")
    assert path.exists()
    reports = pool.compute_reports()
    assert [r.component for r in reports] == ["tts.audiocpp"]


def test_synthesize_emits_sanitized_voice_audit(monkeypatch, tmp_path: Path) -> None:
    engine = _Engine()
    pool = synthesis._EnginePool(
        "audiocpp", tmp_path, None, device="cpu", model="clone-model"
    )
    monkeypatch.setattr(pool, "_instances", {"audiocpp": engine})
    events: list[dict] = []

    pool.synthesize_item(
        "s1",
        "你好",
        str(tmp_path / "voices" / "speaker-a.wav"),
        "",
        tmp_path,
        tmp_path / "cache",
        on_audited=events.append,
    )

    assert len(events) == 1
    assert events[0]["engine"] == "audiocpp"
    assert events[0]["requested_engine"] == "audiocpp"
    assert events[0]["voice"] == "speaker-a.wav"
    assert events[0]["model"] == "clone-model"
    assert events[0]["source"] == "new"
    assert events[0]["fallback"] is False


def test_pool_cache_hit_has_no_report(monkeypatch, tmp_path: Path) -> None:
    engine = _Engine()
    pool = synthesis._EnginePool("audiocpp", tmp_path, None, device="cpu")
    monkeypatch.setattr(pool, "_instances", {"audiocpp": engine})
    cache = tmp_path / "cache"
    cache.mkdir()
    # 缓存键现在带引擎身份（显式 device 也进身份）：用同一个池的身份算键，
    # 否则写进去的是旧命名空间的条目，命中的自然不是它。
    key = synthesis._cache_key("你好", "audiocpp", "", "", pool._identity)  # noqa: SLF001
    (cache / f"{key}.mp3").write_bytes(b"RIFF")
    pool.synthesize_item("s1", "你好", "", "", tmp_path, cache)
    assert pool.compute_reports() == []
