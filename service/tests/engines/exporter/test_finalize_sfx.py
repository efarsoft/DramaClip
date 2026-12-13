"""收口层的转场音效分支（0.2.8 E2）：开关、事件表来源、失败降级。

不真跑 ffmpeg：事件规划与混音各有自己的用例，这里钉的是**谁在什么时候被调用**
——音效排错位置就有两项验收同时失守（躲床被音效压、响度没算进音效）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.exporter import finalize


def _cues() -> list[cue_mod.BedCue]:
    return [
        cue_mod.BedCue(start=0.0, end=30.0, emotion="anger", first=0, last=2, track=None),
        cue_mod.BedCue(start=30.0, end=70.0, emotion="sadness", first=3, last=6, track=None),
    ]


def _offsets() -> list[dict[str, float | int | str]]:
    return [{"seq": index, "film_start": index * 10.0} for index in range(10)]


def _film(tmp_path: Path) -> Path:
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")
    return film


def _run(
    film: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    duration_s: float = 95.0,
    **overrides: Any,
) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        finalize.ffprobe_mod, "probe", lambda _p: SimpleNamespace(duration_s=duration_s)
    )
    base: dict[str, Any] = {
        "cancel": None,
        "bgm_track": None,
        "loudness_target": None,
        "aigc_stamp": None,
        "segment_offsets_sink": None,
        "on_progress": None,
        "mix_bgm_fn": lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该混床")),
        "normalize_fn": lambda *_a, **_k: seen.setdefault("normalized", True),
        "stamp_fn": lambda *_a, **_k: None,
        "segment_offsets_fn": lambda _m: seen.setdefault("offsets", _offsets()),
    }
    base.update(overrides)
    finalize.finalize_export([object()] * 10, film, tmp_path / "work", **base)
    return seen


def test_switch_off_never_touches_the_film(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    film = _film(tmp_path)
    seen = _run(film, tmp_path, monkeypatch, sfx_enabled=False)
    assert "offsets" not in seen, "音效关着不必为此算段偏移"
    assert film.read_bytes() == b"film"


def test_events_come_from_measured_offsets_and_land_after_the_bed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """音效输入是混床之后的文件：音效不许进 sidechain 触发路。"""
    film = _film(tmp_path)
    calls: list[dict[str, Any]] = []

    def mix(film_path: Path, track: Path, work_dir: Path, **kwargs: Any) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        staged = work_dir / "staged.mov"
        staged.write_bytes(b"bedded")
        calls.append({"bed": str(track)})
        return staged

    def overlay(source: Path, events: Any, work_dir: Path, **kwargs: Any) -> Path:
        calls.append(
            {
                "source": source.read_bytes(),
                "events": [(event.kind, event.at_s) for event in events],
                "kwargs": kwargs,
            }
        )
        work_dir.mkdir(parents=True, exist_ok=True)
        out = work_dir / "sfx.mov"
        out.write_bytes(b"sfxed")
        return out

    _run(
        film,
        tmp_path,
        monkeypatch,
        bgm_track=tmp_path / "song.mp3",
        loudness_target=object(),
        mix_bgm_fn=mix,
        overlay_fn=overlay,
        sfx_enabled=True,
        bgm_cues=_cues(),
        bgm_cache_dir=tmp_path / "cache",
        bed_build_fn=lambda *_a, **_k: tmp_path / "bed.wav",
    )

    assert len(calls) == 2, "先混床、后铺音效，顺序不许反"
    overlay_call = calls[1]
    assert overlay_call["source"] == b"bedded", "音效必须铺在混床产物上"
    kinds = [kind for kind, _at in overlay_call["events"]]
    assert kinds == ["open", "cue", "cta"], "三个位置都在、按时间排"
    times = dict(overlay_call["events"])
    assert times["open"] == pytest.approx(0.15)
    assert times["cta"] == pytest.approx(90.0), "CTA 取最后一段的实测起点"
    assert times["cue"] == pytest.approx(30.0), "cue 切换点取该 cue 首段起点"
    assert overlay_call["kwargs"]["lossless_intermediate"] is True
    assert film.read_bytes() == b"sfxed"


def test_unmeasurable_offsets_skip_the_sfx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    film = _film(tmp_path)
    seen = _run(
        film,
        tmp_path,
        monkeypatch,
        sfx_enabled=True,
        segment_offsets_fn=lambda _m: None,
        overlay_fn=lambda *_a, **_k: seen.setdefault("overlay", True),
    )
    assert "overlay" not in seen
    assert film.read_bytes() == b"film", "偏移测不出就不铺，不拿声明值凑"


def test_overlay_failure_keeps_the_film(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    film = _film(tmp_path)

    def boom(*_a: Any, **_k: Any) -> Path:
        raise RuntimeError("ffmpeg 炸了")

    seen = _run(film, tmp_path, monkeypatch, sfx_enabled=True, overlay_fn=boom)
    assert "normalized" not in seen, "没有响度目标时不该调归一"
    assert film.read_bytes() == b"film", "音效是增强项：失败不许挡已拼好的成片"
