"""IndexTTS 辅助模型：半包必须判坏，网络失败必须能重试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.tts.workers import indextts_aux


def test_partial_weight_is_invalid_and_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "hf_cache"
    weight = cache / "w2v-bert-2.0" / "model.safetensors"
    weight.parent.mkdir(parents=True)
    weight.write_bytes(b"x" * 72)
    residue = weight.parent / "model.safetensors.incomplete"
    residue.write_bytes(b"x" * 10)
    monkeypatch.setitem(indextts_aux._EXPECTED, "w2v-bert-2.0/model.safetensors", 4_000_000_000)

    assert weight in indextts_aux.invalid_files(cache)
    indextts_aux._clean(weight)
    assert not weight.exists()
    assert not residue.exists()


def test_exact_size_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "hf_cache"
    weight = cache / "w2v-bert-2.0" / "model.safetensors"
    weight.parent.mkdir(parents=True)
    weight.write_bytes(b"x" * 128)
    monkeypatch.setitem(indextts_aux._EXPECTED, "w2v-bert-2.0/model.safetensors", 128)

    assert weight not in indextts_aux.invalid_files(cache)


def test_retry_reruns_transient_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    sleeps: list[int] = []

    def flaky() -> None:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ConnectionError("connection broken")

    monkeypatch.setattr(indextts_aux.time, "sleep", sleeps.append)
    indextts_aux._retry("w2v", flaky)
    assert calls == 3
    assert sleeps == [1, 2]
