"""delogo 几何/时间窗必须进段签名（#236）。

回归背景：`erase_rects` / `erase_windows` 原本只传给 ffmpeg 切割命令，却不在
`_declared_inputs` 里——用户微调擦除框或字幕驻留窗后，段签名不变，`_reuse_job`
把旧涂抹的渲染段当缓存命中，表现为「改了 delogo 不生效」。

这里用 `encoder.export_plan` + 替身切割验证端到端失效，并直接钉住签名纯函数的
形状闸、集级隔离与跨集尾窗口径。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.exporter import encoder
from dramaclip.engines.exporter.segment_cache import _erase_signature
from dramaclip.engines.narration.models import PlanData, TimelineSegment


def _source(tmp_path: Path) -> Path:
    source = tmp_path / "ep1.mp4"
    if not source.exists():
        source.write_bytes(b"source-bytes")
    return source


def _plan() -> PlanData:
    return PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=10.0, audio="original"
            ),
            TimelineSegment(
                episode_id="ep1", start=10.0, end=20.0, audio="original"
            ),
        ],
    )


class _Spy:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], cancel: Any = None, **_k: Any) -> None:
        self.calls.append(list(args))
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).write_bytes(b"encoded:" + Path(args[-1]).name.encode())


def _seg_names(calls: list[list[str]]) -> list[str]:
    return [Path(args[-1]).name for args in calls]


def _fixed_provider(ass: Path):
    """原声字幕 provider：内容恒定，排除 ass hash 变化这个无关变量。"""

    def provider(_index: int, _start: float, _end: float) -> str:
        ass.write_text("[Script Info]\n恒定字幕", encoding="utf-8")
        return str(ass)

    return provider


def _export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    spy: _Spy,
    *,
    provider: Any = None,
    erase_rects: dict[str, list[tuple[float, float]]] | None = None,
    erase_windows: dict[str, list[tuple[float, float]]] | None = None,
    erase_bands: dict[str, tuple[float, float]] | None = None,
) -> Path:
    work = tmp_path / "work"
    monkeypatch.setattr(
        encoder.jitter, "safe_times", lambda s, e, _z, **_k: (s, e)
    )
    monkeypatch.setattr(
        encoder, "_concat", lambda _files, target, **_kw: Path(target).write_bytes(b"film")
    )
    monkeypatch.setattr(encoder, "_run_cut", spy)
    encoder.export_plan(
        _plan(),
        {"ep1": str(_source(tmp_path))},
        tmp_path / "out.mp4",
        work,
        video_codec="libx264",
        parallel=1,
        original_subtitle_provider=provider,
        subtitle_erase_rects=erase_rects,
        subtitle_erase_windows=erase_windows,
        subtitle_bands=erase_bands,
    )
    return work


def _sig(work: Path, index: int) -> dict[str, Any]:
    return json.loads((work / f"seg_{index:03d}.sig").read_text(encoding="utf-8"))


# ---- 端到端：改 delogo 输入必须重编，稳定后恢复复用 ----


def test_erase_window_change_reencodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ass = tmp_path / "prov.ass"
    rects = {"ep1": [(0.80, 0.86)]}
    _export(
        monkeypatch, tmp_path, _Spy(),
        provider=_fixed_provider(ass),
        erase_rects=rects,
        erase_windows={"ep1": [(1.0, 2.0)]},
    )
    work = tmp_path / "work"
    assert _sig(work, 0)["inputs"]["erase"] == {
        "rects": [[0.8, 0.86]],
        "windows": [[1.0, 2.0]],
    }

    changed = _Spy()
    _export(
        monkeypatch, tmp_path, changed,
        provider=_fixed_provider(ass),
        erase_rects=rects,
        erase_windows={"ep1": [(1.0, 2.5)]},
    )
    assert len(changed.calls) == 2, "驻留窗变了，同集挂擦除的两段都必须重编"

    stable = _Spy()
    _export(
        monkeypatch, tmp_path, stable,
        provider=_fixed_provider(ass),
        erase_rects=rects,
        erase_windows={"ep1": [(1.0, 2.5)]},
    )
    assert stable.calls == [], "窗口稳定后签名经 JSON 往返仍相等，必须恢复零重编"


def test_erase_geometry_change_reencodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ass = tmp_path / "prov.ass"
    windows = {"ep1": [(1.0, 2.0)]}
    _export(
        monkeypatch, tmp_path, _Spy(),
        provider=_fixed_provider(ass),
        erase_rects={"ep1": [(0.80, 0.86)]},
        erase_windows=windows,
    )
    changed = _Spy()
    _export(
        monkeypatch, tmp_path, changed,
        provider=_fixed_provider(ass),
        erase_rects={"ep1": [(0.78, 0.85)]},
        erase_windows=windows,
    )
    assert _seg_names(changed.calls) == ["seg_000.mp4", "seg_001.mp4"], (
        "擦除行框几何变了必须重编，不许复用旧涂抹段"
    )


def test_other_episode_windows_do_not_invalidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ass = tmp_path / "prov.ass"
    rects = {"ep1": [(0.80, 0.86)]}
    _export(
        monkeypatch, tmp_path, _Spy(),
        provider=_fixed_provider(ass),
        erase_rects=rects,
        erase_windows={"ep1": [(1.0, 2.0)]},
    )
    other_episode = _Spy()
    _export(
        monkeypatch, tmp_path, other_episode,
        provider=_fixed_provider(ass),
        erase_rects=rects,
        erase_windows={"ep1": [(1.0, 2.0)], "ep2": [(3.0, 4.0)]},
    )
    assert other_episode.calls == [], "别的集的擦除窗不进本集段签名，不应牵连重编"


def test_no_ass_segments_do_not_key_erase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """现状门控：不烧录/提供字幕 ass 的段，ffmpeg 命令本就不挂 delogo 矩形。

    因此 erase 配置变化不应让这些段缓存失效。若未来让 delogo 独立于字幕轨生效，
    需同时改 `_fresh_job` 的 ass 门控与 `_erase_signature`，本测试会提醒这一耦合。
    """
    _export(
        monkeypatch, tmp_path, _Spy(),
        erase_rects={"ep1": [(0.80, 0.86)]},
        erase_windows={"ep1": [(1.0, 2.0)]},
    )
    work = tmp_path / "work"
    assert _sig(work, 0)["inputs"]["erase"] is None

    changed = _Spy()
    _export(
        monkeypatch, tmp_path, changed,
        erase_rects={"ep1": [(0.70, 0.76)]},
        erase_windows={"ep1": [(5.0, 6.0)]},
    )
    assert changed.calls == [], "无 ass 段命令不含 delogo，改擦除参数不应触发重编"


# ---- 纯函数：形状闸、回退、窗口规范化与跨集尾窗 ----


def _ns(**kwargs: Any) -> SimpleNamespace:
    base = dict(
        subtitle_erase_rects=None,
        subtitle_bands=None,
        subtitle_erase_windows=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _seg(**kwargs: Any) -> SimpleNamespace:
    base = dict(episode_id="e1", tail_episode_id=None, tail_end=None)
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_signature_falls_back_to_band_after_shape_gate() -> None:
    config = _ns(
        subtitle_erase_rects={"e1": [(0.0, 0.005)]},  # 过矮，被形状闸剔除
        subtitle_bands={"e1": (0.70, 0.90)},
        subtitle_erase_windows={"e1": [(1.0, 2.0)]},
    )
    sig = _erase_signature(config, _seg(), "provider")
    assert sig is not None
    assert sig["rects"] == [[0.70, 0.90]], "显式框全被剔后必须回退整带，与命令一致"


def test_signature_none_when_ass_not_expected() -> None:
    config = _ns(
        subtitle_erase_rects={"e1": [(0.8, 0.86)]},
        subtitle_erase_windows={"e1": [(1.0, 2.0)]},
    )
    assert _erase_signature(config, _seg(), "none") is None


def test_signature_normalizes_windows_and_keeps_tail() -> None:
    config = _ns(
        subtitle_erase_rects={"e1": [(0.8, 0.86)]},
        subtitle_erase_windows={
            "e1": [(3.0, 4.0), (1.0, 2.0), (5.0, 5.0)]  # 乱序 + 零时长
        },
    )
    sig = _erase_signature(config, _seg(), "burner")
    assert sig is not None
    assert sig["windows"] == [[1.0, 2.0], [3.0, 4.0]], "排序并丢弃非正时长窗"
    assert "tail_windows" not in sig

    tail_config = _ns(
        subtitle_erase_rects={"e1": [(0.8, 0.86)]},
        subtitle_erase_windows={
            "e1": [(1.0, 2.0)],
            "e2": [(8.0, 9.0)],
        },
    )
    tail_seg = _seg(tail_episode_id="e2", tail_end=12.0)
    tail_sig = _erase_signature(tail_config, tail_seg, "burner")
    assert tail_sig is not None
    assert tail_sig["tail_windows"] == [[8.0, 9.0]], "跨集尾接段要纳入尾集驻留窗"
