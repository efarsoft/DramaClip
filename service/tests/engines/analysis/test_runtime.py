"""ASR 引擎选择的分派面：`supported()` 与工厂分支必须同源，未知引擎显式拒绝。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.analysis import runtime
from dramaclip.engines.analysis.transcriber import (
    AudiocppAsrEngine,
    DashscopeCloudAsrEngine,
    OpenaiCompatAsrEngine,
)
from dramaclip.infra import config
from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.registry import builtin_specs

_BUILDS: dict[str, type] = {
    "dashscope_cloud": DashscopeCloudAsrEngine,
    "openai_compat_asr": OpenaiCompatAsrEngine,
    "audiocpp": AudiocppAsrEngine,
}


def _settings(**overrides: str) -> config.Settings:
    return {**config.DEFAULTS, **overrides}


def test_every_supported_engine_builds_without_loading_a_model(tmp_path: Path) -> None:
    assert runtime.supported() == frozenset(_BUILDS)
    for engine, cls in _BUILDS.items():
        built = runtime._build_transcriber(_settings(**{"asr.engine": engine}), tmp_path)
        assert type(built) is cls


def test_unknown_engine_is_rejected_instead_of_silently_falling_back(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="未知 ASR 引擎: firedred"):
        runtime._build_transcriber(_settings(**{"asr.engine": "firedred"}), tmp_path)


def test_no_registry_entry_builds_unless_engine_ready(tmp_path: Path) -> None:
    for spec in (s for s in builtin_specs() if s.kind == "asr"):
        if registry.engine_ready(spec):
            built = runtime._build_transcriber(_settings(**{"asr.engine": spec.engine}), tmp_path)
            assert type(built) is _BUILDS[spec.engine]
        else:
            with pytest.raises(ValueError):
                runtime._build_transcriber(_settings(**{"asr.engine": spec.engine}), tmp_path)


def test_engine_path_matches_the_registry_placement(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    # model_path() 的兼容默认值是 MOSS；伴随模型虽同为 audiocpp/asr，不能拿来比。
    spec = next(s for s in builtin_specs() if s.model_id == "audiocpp-moss-asr")
    from dramaclip.engines.analysis.asr import audiocpp as audiocpp_asr

    expected = models_dir / spec.placement / spec.required_files[0]
    assert audiocpp_asr.model_path(models_dir) == expected


def test_asr_engines_declare_diarization_and_hotword_support(tmp_path: Path) -> None:
    for engine in _BUILDS:
        built = runtime._build_transcriber(_settings(**{"asr.engine": engine}), tmp_path)
        assert isinstance(built.supports_diarization, bool), engine
        assert isinstance(built.supports_hotwords, bool), engine


def test_diarization_defaults_to_auto_not_true() -> None:
    assert config.DEFAULTS["asr.diarization"] == "auto"


def test_diarization_auto_follows_the_engine(tmp_path: Path) -> None:
    local = runtime._build_transcriber(
        _settings(**{"asr.engine": "audiocpp", "asr.diarization": "auto"}), tmp_path
    )
    assert local._diarize is True  # noqa: SLF001 - 同包测试边界
    cloud = runtime._build_transcriber(
        _settings(
            **{"asr.engine": "dashscope_cloud", "asr.cloud_model": "fun-asr-flash",
               "asr.diarization": "auto"}
        ),
        tmp_path,
    )
    assert cloud.supports_diarization is False
    assert cloud._diarization is False  # noqa: SLF001 - 同包测试边界


def test_diarization_true_on_compat_asr_fails_loud(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="openai_compat_asr 不支持说话人分离"):
        runtime._build_transcriber(
            _settings(
                **{
                    "asr.engine": "openai_compat_asr",
                    "asr.base_url": "https://api.siliconflow.cn/v1",
                    "asr.diarization": "true",
                }
            ),
            tmp_path,
        )


def test_diarization_false_switches_off_a_capable_engine(tmp_path: Path) -> None:
    local = runtime._build_transcriber(
        _settings(**{"asr.engine": "audiocpp", "asr.diarization": "false"}), tmp_path
    )
    assert local._diarize is False  # noqa: SLF001 - 同包测试边界


def test_transcriber_rebuilds_when_base_url_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    builds: list[str] = []

    def _fake_build(settings, models_dir, data_dir=None):  # noqa: ANN001 - 测试桩
        builds.append(f"{settings.get('asr.engine')}|{settings.get('asr.base_url', '')}")
        return object()

    monkeypatch.setattr(runtime, "_build_transcriber", _fake_build)
    settings = _settings(**{"asr.engine": "dashscope_cloud", "asr.base_url": ""})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    first = rt.transcriber()
    settings["asr.engine"] = "openai_compat_asr"
    settings["asr.base_url"] = "https://api.groq.com/openai/v1"
    assert rt.transcriber() is not first
    assert builds[-1] == "openai_compat_asr|https://api.groq.com/openai/v1"


class _TrackedEngine:
    def __init__(self, name: str, events: list[str], *, fail_close: bool = False) -> None:
        self.name = name
        self.events = events
        self.fail_close = fail_close
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        self.events.append(f"close:{self.name}")
        if self.fail_close:
            raise RuntimeError("close boom")


def test_transcriber_builds_replacement_before_retiring_old(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    built: dict[str, _TrackedEngine] = {}

    def _fake_build(settings, models_dir, data_dir=None):  # noqa: ANN001 - 测试桩
        name = settings["asr.engine"]
        events.append(f"build:{name}")
        engine = _TrackedEngine(name, events)
        built[name] = engine
        return engine

    monkeypatch.setattr(runtime, "_build_transcriber", _fake_build)
    settings = _settings(**{"asr.engine": "audiocpp"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    first = rt.transcriber()
    assert events == ["build:audiocpp"]

    settings["asr.engine"] = "dashscope_cloud"
    second = rt.transcriber()
    assert second is built["dashscope_cloud"]
    assert events == ["build:audiocpp", "build:dashscope_cloud", "close:audiocpp"]
    assert first.close_calls == 1
    assert rt.transcriber() is second
    assert first.close_calls == 1


def test_transcriber_build_failure_keeps_old_instance_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _TrackedEngine("audiocpp", [])
    settings = _settings(**{"asr.engine": "audiocpp"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    monkeypatch.setattr(runtime, "_build_transcriber", lambda *_a, **_k: old)
    assert rt.transcriber() is old

    settings["asr.engine"] = "dashscope_cloud"

    def _fail(*_a: object, **_k: object) -> None:
        raise RuntimeError("build boom")

    monkeypatch.setattr(runtime, "_build_transcriber", _fail)
    with pytest.raises(RuntimeError, match="build boom"):
        rt.transcriber()
    assert old.close_calls == 0

    settings["asr.engine"] = "audiocpp"
    assert rt.transcriber() is old


def test_transcriber_close_failure_does_not_block_replacement(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = _TrackedEngine("audiocpp", [], fail_close=True)
    new = _TrackedEngine("dashscope_cloud", [])
    settings = _settings(**{"asr.engine": "audiocpp"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    monkeypatch.setattr(runtime, "_build_transcriber", lambda *_a, **_k: old)
    assert rt.transcriber() is old

    settings["asr.engine"] = "dashscope_cloud"
    monkeypatch.setattr(runtime, "_build_transcriber", lambda *_a, **_k: new)
    with caplog.at_level("WARNING"):
        assert rt.transcriber() is new
    assert old.close_calls == 1
    assert "旧实例退役失败" in caplog.text


def test_every_supported_engine_has_idempotent_close(tmp_path: Path) -> None:
    for engine in _BUILDS:
        built = runtime._build_transcriber(_settings(**{"asr.engine": engine}), tmp_path)
        built.close()
        built.close()


def test_transcriber_rebuilds_when_settings_change(monkeypatch: pytest.MonkeyPatch) -> None:
    builds: list[str] = []

    def _fake_build(settings, models_dir, data_dir=None):  # noqa: ANN001 - 测试桩
        engine = settings.get("asr.engine", "audiocpp")
        builds.append(engine)
        return object()

    monkeypatch.setattr(runtime, "_build_transcriber", _fake_build)
    settings = _settings(**{"asr.engine": "audiocpp"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))

    first = rt.transcriber()
    assert rt.transcriber() is first
    assert builds == ["audiocpp"]

    settings["asr.engine"] = "dashscope_cloud"
    rebuilt = rt.transcriber()
    assert rebuilt is not first
    assert builds == ["audiocpp", "dashscope_cloud"]


def test_recognition_model_is_a_registered_setting() -> None:
    assert config.DEFAULTS["asr.model"] == "audiocpp-moss-asr"


def test_selected_candidate_is_passed_to_the_engine(tmp_path: Path) -> None:
    built = runtime._build_transcriber(_settings(**{"asr.model": "audiocpp-moss-asr"}), tmp_path)
    assert built._model_id == "audiocpp-moss-asr"  # noqa: SLF001 - 同包测试边界


def test_unknown_candidate_fails_loud(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="尚未接入识别引擎"):
        runtime._build_transcriber(_settings(**{"asr.model": "audiocpp-unknown"}), tmp_path)


def test_every_registered_candidate_can_be_selected(tmp_path: Path) -> None:
    from dramaclip.engines.analysis.asr.candidates import CANDIDATES

    for model_id in CANDIDATES:
        built = runtime._build_transcriber(_settings(**{"asr.model": model_id}), tmp_path)
        assert built._model_id == model_id  # noqa: SLF001 - 同包测试边界


def test_missing_assets_names_the_missing_companion(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    spec = next(s for s in builtin_specs() if s.model_id == "audiocpp-moss-asr")
    base = models_dir / spec.placement
    base.mkdir(parents=True)
    (base / "model.gguf").write_bytes(b"x")
    reason = runtime.missing_assets(_settings(), models_dir)
    assert reason is not None
    assert "缺伴随模型" in reason
    assert "Qwen3 Forced Aligner" in reason
