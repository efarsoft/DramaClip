"""Kokoro 必须真的 .to(device)；显式 cuda 失败不回退，auto 回退要记账。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines.tts.engines import kokoro as kokoro_mod
from dramaclip.engines.tts.workers import probe_torch as probe_torch_mod
from dramaclip.infra import compute


class _FakeModel:
    def __init__(self, config: str, model: str) -> None:
        self.device = "cpu"
        self.moved_to: str | None = None

    def to(self, device: object) -> _FakeModel:
        self.moved_to = str(device)
        self.device = self.moved_to
        return self

    def eval(self) -> _FakeModel:
        return self


def test_kokoro_moves_model_to_cpu(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(kokoro_mod, "_kokoro_importable", lambda: True)
    fake_kokoro = SimpleNamespace(KPipeline=lambda **_: object())
    fake_model_mod = SimpleNamespace(KModel=_FakeModel)
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setitem(sys.modules, "kokoro.model", fake_model_mod)
    engine = kokoro_mod.KokoroEngine(tmp_path, device="cpu")
    engine._ensure_pipeline()
    report = engine.compute()
    assert report is not None
    assert (report.requested, report.actual, report.fallback) == ("cpu", "cpu", False)


def test_kokoro_explicit_cuda_probe_failure_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # _ensure_pipeline 先 import kokoro 再探针：CI（及任何没装 kokoro 的干净环境）
    # 必须给假模块，否则探针的承诺异常被 ModuleNotFoundError 抢先（本机残留包掩护实证）
    fake_kokoro = SimpleNamespace(KPipeline=lambda **_: object())
    fake_model_mod = SimpleNamespace(KModel=_FakeModel)
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setitem(sys.modules, "kokoro.model", fake_model_mod)
    monkeypatch.setattr(probe_torch_mod, "probe_device", lambda _d, **_kw: ("cpu", "cuda 不可用"))
    engine = kokoro_mod.KokoroEngine(tmp_path, device="cuda")
    with pytest.raises(compute.ComputeUnavailableError):
        engine._ensure_pipeline()


def test_kokoro_importable_needs_zh_g2p(monkeypatch: pytest.MonkeyPatch) -> None:
    """进程内判据必须探到 misaki.zh：kokoro 只声明 misaki[en]。

    缺 zh extra（ordered-set/cn2an/pypinyin-dict）时 KPipeline(lang_code="z")
    会死在 ``from ordered_set import OrderedSet``——那时该退回 tts-venv worker，
    而不是把一条 ModuleNotFoundError 当成引擎结论报给自检（2026-12-10 实锤：
    r4 包 _internal 里 ordered_set/cn2an 两样全无，Kokoro 自检必红）。
    """
    import importlib.util

    real = importlib.util.find_spec

    def fake(name: str, package: str | None = None):
        if name == "misaki.zh":
            return None
        return real(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake)
    assert kokoro_mod._kokoro_importable() is False
