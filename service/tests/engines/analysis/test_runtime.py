"""ASR 引擎选择的分派面：`supported()` 与工厂分支必须同源，未知引擎显式拒绝。

守卫口径：接进工厂的引擎才许构建；没接的（如已移除的 firedred）必须显式拒绝并报出
可用引擎——不许 ImportError，更不许静默回退（业主以为在用 A，实际被换了 B）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.analysis import runtime
from dramaclip.engines.analysis.transcriber import (
    AudiocppAsrEngine,
    DashscopeCloudAsrEngine,
    FasterWhisperEngine,
    OpenaiCompatAsrEngine,
    ParaformerEngine,
    SenseVoiceEngine,
)
from dramaclip.infra import config
from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.registry import builtin_specs

# 名单的第二份抄本，故意抄在测试里：supported() 少一个/多一个都会在这里撞车。
_BUILDS: dict[str, type] = {
    "faster_whisper": FasterWhisperEngine,
    "sensevoice": SenseVoiceEngine,
    "paraformer": ParaformerEngine,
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
    """firedred 已从清单移除、工厂里也没有：必须拒绝，且告诉业主可用的是谁。"""
    with pytest.raises(ValueError, match="未知 ASR 引擎: firedred"):
        runtime._build_transcriber(_settings(**{"asr.engine": "firedred"}), tmp_path)


def test_no_registry_entry_builds_unless_engine_ready(tmp_path: Path) -> None:
    """清单里每个 asr 项：要么工厂能建，要么 engine_ready 为 false——不得两头都不成立。

    ``fun_asr_nano`` 是独立精修通道（llama-funasr 二进制，不构建 AsrEngine），
    不在主转写工厂里，按设计排除。
    """
    for spec in (
        s
        for s in builtin_specs()
        if s.kind == "asr" and s.engine != "fun_asr_nano"
    ):
        if registry.engine_ready(spec):
            built = runtime._build_transcriber(_settings(**{"asr.engine": spec.engine}), tmp_path)
            assert type(built) is _BUILDS[spec.engine]
        else:
            with pytest.raises(ValueError):
                runtime._build_transcriber(_settings(**{"asr.engine": spec.engine}), tmp_path)


def test_engine_path_matches_the_registry_placement(tmp_path: Path) -> None:
    """funasr 两引擎自己拼的路径必须等于清单里的 placement，否则探测与加载会各读一份。"""
    models_dir = tmp_path / "models"
    for engine, cls in (("sensevoice", SenseVoiceEngine), ("paraformer", ParaformerEngine)):
        spec = next(s for s in builtin_specs() if s.engine == engine)
        engine_obj = cls(models_dir=models_dir)  # type: ignore[call-arg]
        assert engine_obj._model_dir == models_dir / spec.placement  # type: ignore[attr-defined]
    spec = next(s for s in builtin_specs() if s.engine == "audiocpp" and s.kind == "asr")
    from dramaclip.engines.analysis.asr import audiocpp as audiocpp_asr

    expected = models_dir / spec.placement / spec.required_files[0]
    assert audiocpp_asr.model_path(models_dir) == expected


def test_compute_type_setting_reaches_the_engine(tmp_path: Path) -> None:
    """接线验收：asr.compute_type 里写的档位必须原样到引擎手里——传没传得到，比传什么更先要命。

    反面即死设置：DEFAULTS 里写着、构造时没人传，GPU 白白闲置。
    """
    engine = runtime._build_transcriber(_settings(**{"asr.compute_type": "float16"}), tmp_path)
    assert isinstance(engine, FasterWhisperEngine)
    assert engine._compute_type == "float16"
    default = runtime._build_transcriber(_settings(), tmp_path)
    assert isinstance(default, FasterWhisperEngine)
    assert default._compute_type == config.DEFAULTS["asr.compute_type"]


def test_every_asr_engine_declares_diarization_support(tmp_path: Path) -> None:
    """每个引擎都要能回答「你能不能做说话人分离」：没有声明位，asr.diarization 就没人认领。"""
    for engine in _BUILDS:
        built = runtime._build_transcriber(_settings(**{"asr.engine": engine}), tmp_path)
        assert isinstance(built.supports_diarization, bool), engine


def test_every_asr_engine_declares_hotword_support(tmp_path: Path) -> None:
    """同上：没有声明位，「这个引擎吃不吃热词」就没人认领。

    SenseVoice 没有热词槽，收到热词直接拒绝；百炼同步接口的热词参数官方未给出，
    如实不透传。这两家每轮都带着热词表跑，用户得被明确告知，而不是逐集倒下。
    """
    expected = {
        "faster_whisper": True,
        "sensevoice": False,
        "paraformer": True,
        "dashscope_cloud": False,
        "openai_compat_asr": True,
    }
    for engine, supports in expected.items():
        built = runtime._build_transcriber(_settings(**{"asr.engine": engine}), tmp_path)
        assert built.supports_hotwords is supports, engine


def test_diarization_defaults_to_auto_not_true() -> None:
    """默认值不能是 true：默认引擎 faster_whisper 做不到的事，登记成真等于许一个假。"""
    assert config.DEFAULTS["asr.diarization"] == "auto"


def test_diarization_auto_follows_the_engine(tmp_path: Path) -> None:
    """auto = 引擎能做就做：paraformer 挂分离模型，云端按模型族判定。"""
    paraformer = runtime._build_transcriber(
        _settings(**{"asr.engine": "paraformer", "asr.diarization": "auto"}), tmp_path
    )
    assert paraformer.diarization is True, "paraformer 做得到，auto 就该给它挂上"
    cloud = runtime._build_transcriber(
        _settings(
            **{"asr.engine": "dashscope_cloud", "asr.cloud_model": "fun-asr-flash",
               "asr.diarization": "auto"}
        ),
        tmp_path,
    )
    assert cloud.supports_diarization is False, "fun-asr 系没有分离字段"
    assert cloud._diarization is False  # noqa: SLF001 - 同包测试边界

    whisper = runtime._build_transcriber(
        _settings(**{"asr.engine": "faster_whisper", "asr.diarization": "auto"}), tmp_path
    )
    assert whisper.supports_diarization is False


def test_diarization_true_on_an_unsupported_engine_fails_loud(tmp_path: Path) -> None:
    """显式 true 是用户下的命令：引擎做不到必须报错，静默少说话人＝改观众所见所闻。

    少说话人标签会让编剧台词本丢掉「谁在说」，并让自动音色挑选找不到主角。
    """
    with pytest.raises(ValueError, match="faster_whisper 不支持说话人分离"):
        runtime._build_transcriber(
            _settings(**{"asr.engine": "faster_whisper", "asr.diarization": "true"}), tmp_path
        )


def test_diarization_true_on_compat_asr_fails_loud(tmp_path: Path) -> None:
    """标准兼容协议没有统一说话人字段：显式 true 必须报错，不能伪造角色。"""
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


def test_transcriber_rebuilds_when_base_url_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    """端点形态切换必须重建：地址从空到有，不能继续用百炼 SDK 旧实例。"""
    builds: list[str] = []

    def _fake_build(settings, models_dir, data_dir=None):  # noqa: ANN001 - 测试桩
        builds.append(f"{settings.get('asr.engine')}|{settings.get('asr.base_url', '')}")
        return object()

    monkeypatch.setattr(runtime, "_build_transcriber", _fake_build)
    settings = _settings(
        **{"asr.engine": "dashscope_cloud", "asr.base_url": ""}
    )
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    first = rt.transcriber()
    settings["asr.engine"] = "openai_compat_asr"
    settings["asr.base_url"] = "https://api.groq.com/openai/v1"
    rebuilt = rt.transcriber()
    assert rebuilt is not first
    assert builds[-1] == "openai_compat_asr|https://api.groq.com/openai/v1"


def test_diarization_false_switches_off_a_capable_engine(tmp_path: Path) -> None:
    """false 是关掉，不是「按默认」：做得到也得听设置。"""
    paraformer = runtime._build_transcriber(
        _settings(**{"asr.engine": "paraformer", "asr.diarization": "false"}), tmp_path
    )
    assert paraformer.diarization is False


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
    settings = _settings(**{"asr.engine": "faster_whisper"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    first = rt.transcriber()
    assert events == ["build:faster_whisper"]

    settings["asr.engine"] = "sensevoice"
    second = rt.transcriber()
    assert second is built["sensevoice"]
    assert events == ["build:faster_whisper", "build:sensevoice", "close:faster_whisper"]
    assert first.close_calls == 1

    assert rt.transcriber() is second
    assert first.close_calls == 1, "设置未变不得重复退役旧实例"


def test_transcriber_build_failure_keeps_old_instance_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _TrackedEngine("faster_whisper", [])
    settings = _settings(**{"asr.engine": "faster_whisper"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    monkeypatch.setattr(runtime, "_build_transcriber", lambda *_a, **_k: old)
    assert rt.transcriber() is old

    settings["asr.engine"] = "sensevoice"

    def _fail(*_a: object, **_k: object) -> None:
        raise RuntimeError("build boom")

    monkeypatch.setattr(runtime, "_build_transcriber", _fail)
    with pytest.raises(RuntimeError, match="build boom"):
        rt.transcriber()
    assert old.close_calls == 0, "新实例构建失败时旧 worker 必须继续可用"

    settings["asr.engine"] = "faster_whisper"
    assert rt.transcriber() is old, "构建失败不得污染实例的配置签名"


def test_transcriber_close_failure_does_not_block_replacement(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = _TrackedEngine("faster_whisper", [], fail_close=True)
    new = _TrackedEngine("sensevoice", [])
    settings = _settings(**{"asr.engine": "faster_whisper"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))
    monkeypatch.setattr(runtime, "_build_transcriber", lambda *_a, **_k: old)
    assert rt.transcriber() is old

    settings["asr.engine"] = "sensevoice"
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
    """P1-2：实例身份键（引擎/模型/设备…）任何一个变化都必须退役旧单例重建。

    修复前 transcriber 首触后永久缓存——云端镜像改了 asr.engine，旧实例
    继续把素材送进旧引擎（计费与外发不受开关控制）。
    """
    builds: list[str] = []

    def _fake_build(settings, models_dir, data_dir=None):  # noqa: ANN001 - 测试桩
        engine = settings.get("asr.engine", "faster_whisper")
        builds.append(engine)
        return object()  # 任意不透明实例：身份可比即可

    monkeypatch.setattr(runtime, "_build_transcriber", _fake_build)
    settings = _settings(**{"asr.engine": "faster_whisper"})
    rt = runtime.AnalysisRuntime(settings, Path("models"))

    first = rt.transcriber()
    assert rt.transcriber() is first, "设置未变不得重建（模型加载昂贵）"
    assert builds == ["faster_whisper"]

    settings["asr.engine"] = "sensevoice"
    rebuilt = rt.transcriber()
    assert rebuilt is not first
    assert builds == ["faster_whisper", "sensevoice"]
