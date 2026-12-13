"""收口层的 BGM 分支（0.2.8 E1）：单曲 / cue 床 / 偏移不可测时降级。

这一段是接线，不真跑 ffmpeg：拼床与混音都有各自的真机用例，这里钉的是
**谁在什么时候被调用**——错一步的后果是「片尾没声」或「拿声明值当刻度」。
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
        cue_mod.BedCue(start=70.0, end=100.0, emotion="triumph", first=7, last=9, track=None),
    ]


def _offsets() -> list[dict[str, float | int | str]]:
    return [{"seq": index, "film_start": index * 9.6} for index in range(10)]


def _film(tmp_path: Path) -> Path:
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")
    return film


def test_cue_bed_is_built_then_mixed_with_bed_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    film = _film(tmp_path)
    monkeypatch.setattr(
        finalize.ffprobe_mod, "probe", lambda _p: SimpleNamespace(duration_s=96.0)
    )
    seen: dict[str, Any] = {}

    def bed_build(
        cues: Any, spans: Any, cache_dir: Path, work_dir: Path, *, cancel: Any = None
    ) -> Path:
        seen["spans"] = list(spans)
        seen["cache_dir"] = cache_dir
        bed = tmp_path / "bed.wav"
        bed.write_bytes(b"bed")
        return bed

    def mix(film_path: Path, bed: Path, work_dir: Path, **kwargs: Any) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        seen["mix"] = (bed, kwargs)
        staged = work_dir / "staged.mov"
        staged.write_bytes(b"staged")
        return staged

    offsets_out: list[list[dict[str, float | int | str]]] = []
    finalize.finalize_export(
        [object()] * 10,
        film,
        tmp_path / "work",
        cancel=None,
        bgm_track=None,
        loudness_target=object(),
        aigc_stamp=None,
        segment_offsets_sink=offsets_out.append,  # type: ignore[arg-type]
        on_progress=None,
        mix_bgm_fn=mix,
        normalize_fn=lambda *_a, **_k: None,
        stamp_fn=lambda *_a, **_k: None,
        segment_offsets_fn=lambda _m: _offsets(),
        bgm_cues=_cues(),
        bgm_cache_dir=tmp_path / "cache",
        bed_build_fn=bed_build,
    )

    assert seen["spans"] == pytest.approx([28.8, 38.4, 28.8]), "成片坐标按段偏移换算"
    bed, kwargs = seen["mix"]
    assert kwargs["bed_ready"] is True, "拼好的床不许在混音层再算首拍/循环"
    assert kwargs["lossless_intermediate"] is True, "有响度目标时走 PCM 中间件"
    assert film.read_bytes() == b"staged", "归一后的 staged 必须替换成片"
    assert offsets_out and len(offsets_out[0]) == 10, "偏移回执照旧产出（只算一次）"


def test_unmeasurable_offsets_skip_the_bed_entirely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """偏移测不出：不拼床、不混音——拿比例缩放会把换曲点挪进别的场景。"""
    film = _film(tmp_path)
    monkeypatch.setattr(
        finalize.ffprobe_mod, "probe", lambda _p: SimpleNamespace(duration_s=96.0)
    )
    built: list[object] = []
    mixed: list[object] = []

    finalize.finalize_export(
        [object()] * 10,
        film,
        tmp_path / "work",
        cancel=None,
        bgm_track=None,
        loudness_target=None,
        aigc_stamp=None,
        segment_offsets_sink=None,
        on_progress=None,
        mix_bgm_fn=lambda *a, **k: mixed.append(a),
        normalize_fn=lambda *_a, **_k: None,
        stamp_fn=lambda *_a, **_k: None,
        segment_offsets_fn=lambda _m: None,
        bgm_cues=_cues(),
        bgm_cache_dir=tmp_path / "cache",
        bed_build_fn=lambda *a, **k: built.append(a),
    )

    assert built == [] and mixed == []
    assert film.read_bytes() == b"film", "不铺床的成片一个字都不该动"


def test_single_track_path_keeps_the_old_call_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """单曲仍走旧调用（不带 bed_ready）：A/B 与回退路径必须与 0.2.7 一致。"""
    film = _film(tmp_path)
    seen: dict[str, Any] = {}

    def mix(film_path: Path, track: Path, work_dir: Path, **kwargs: Any) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        seen.update(kwargs)
        staged = work_dir / "staged.mov"
        staged.write_bytes(b"staged")
        return staged

    finalize.finalize_export(
        [object()],
        film,
        tmp_path / "work",
        cancel=None,
        bgm_track=tmp_path / "song.mp3",
        loudness_target=object(),
        aigc_stamp=None,
        segment_offsets_sink=None,
        on_progress=None,
        mix_bgm_fn=mix,
        normalize_fn=lambda *_a, **_k: None,
        stamp_fn=lambda *_a, **_k: None,
        segment_offsets_fn=lambda _m: None,
    )

    assert seen["bed_ready"] is False
    assert film.read_bytes() == b"staged"
