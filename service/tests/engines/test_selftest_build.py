"""selftest._build_asr 的分派与 run_asr 的空结果口径。"""

from dataclasses import replace
from pathlib import Path

import pytest

from dramaclip.engines import selftest
from dramaclip.engines.analysis.transcriber import AudiocppAsrEngine
from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.registry import ModelSpec


def _spec(engine: str) -> ModelSpec:
    for spec in registry.builtin_specs():
        if spec.engine == engine and spec.kind == "asr" and not spec.companion:
            return spec
    raise AssertionError(f"内置清单里没有 engine={engine} 的识别候选")


def test_build_asr_dispatches_to_audiocpp(tmp_path: Path) -> None:
    built = selftest._build_asr(tmp_path, _spec("audiocpp"), "cpu")
    assert isinstance(built, AudiocppAsrEngine)


def test_build_asr_unknown_engine_says_so(tmp_path: Path) -> None:
    unknown = replace(_spec("audiocpp"), engine="no_such_engine")
    with pytest.raises(ValueError, match="没有能力层自检实现"):
        selftest._build_asr(tmp_path, unknown, "cpu")


class _MuteAsr:
    name = "audiocpp"

    def transcribe(self, wav_path: Path, language: str = "zh", *, hotwords: str = "") -> list:  # type: ignore[type-arg]
        return []


def test_run_asr_empty_transcript_is_not_green(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(selftest, "_build_asr", lambda *_a, **_k: _MuteAsr())
    result = selftest.run_asr(tmp_path, _spec("audiocpp"))
    assert result["ok"] is False
    assert "转写结果为空" in str(result["error"])
