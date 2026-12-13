"""成片 contact sheet（V 线）：落盘位置、生成一次就够、生不出来不挡成绩单。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.api import export_sheet
from dramaclip.engines.analysis import contact_sheet


def test_sheet_lands_in_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Path] = []

    def _fake(video: Path, out: Path, *, duration_s: float, **_k: object) -> Path:
        calls.append(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"png")
        return out

    monkeypatch.setattr(contact_sheet, "build_contact_sheet", _fake)
    out = export_sheet.ensure_sheet(tmp_path, "ex_1", tmp_path / "film.mp4", duration_s=60.0)
    assert out == tmp_path / "contact_sheets" / "ex_1.png"
    assert out is not None and out.is_file()
    assert calls == [out]


def test_second_call_does_not_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """自检可重测，但拼图不许每次重抽 16 帧：文件在就跳过。"""
    out = export_sheet.sheet_path(tmp_path, "ex_1")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"png")

    def _boom(*_a: object, **_k: object) -> Path:
        raise AssertionError("文件已在，不该重跑 ffmpeg")

    monkeypatch.setattr(contact_sheet, "build_contact_sheet", _boom)
    sheet = export_sheet.ensure_sheet(tmp_path, "ex_1", tmp_path / "film.mp4", duration_s=60.0)
    assert sheet == out


def test_failure_returns_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """拼图生成失败：None（空串入回执），成绩单照落——增强项不该改交付结论。"""

    def _boom(*_a: object, **_k: object) -> Path:
        raise contact_sheet.runner.FfmpegError("编不出来")

    monkeypatch.setattr(contact_sheet, "build_contact_sheet", _boom)
    assert export_sheet.ensure_sheet(
        tmp_path, "ex_1", tmp_path / "film.mp4", duration_s=60.0
    ) is None


def test_no_duration_skips(tmp_path: Path) -> None:
    """时长量不到：不猜着抽帧，直接 None。"""
    assert export_sheet.ensure_sheet(
        tmp_path, "ex_1", tmp_path / "film.mp4", duration_s=None
    ) is None
