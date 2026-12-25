"""云端资产自检（engines.selftest 的云端分支）：真往返自检 + 路由改道。

装测用户实锤（v0.2.6）：云端资产走本地路径必炸——ASR 被
``registry.find``（要本地权重）拦成 -32021「未安装」，TTS 的工厂
构造不带 api_key 成 -32603。修法=云端引擎分支改道到云端自检：
key/model 取自设置镜像，缺 Key 是自检结果（卡片态）不是 RPC 错误。
"""

from __future__ import annotations

import sqlite3
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import engines as engines_api
from dramaclip.engines import selftest as selftest_mod
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.transport.notify import Notifier

_ASR_CLOUD_ID = "dashscope-cloud-asr"
_TTS_CLOUD_ID = "cosyvoice-cloud"


def _context(memory_db: sqlite3.Connection, tmp_path: Path, settings: dict[str, str]) -> Any:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings=settings,
        notifier=Notifier(lambda _m: None),
    )


def _write_wav(path: Path, seconds: float = 0.3, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * seconds))


# --------------------------------------------------------------------- run_asr_cloud


def _fake_asr_cloud(
    monkeypatch: pytest.MonkeyPatch, *, text: str, boom: Exception | None = None
) -> dict[str, Any]:
    """桩掉 asr.cloud 模块上的引擎类：函数体每次 fresh import 取到的是它。"""
    captured: dict[str, Any] = {}

    class _Fake:
        def __init__(self, *, api_key: str, model: str, base_url: str = "") -> None:
            captured["api_key"] = api_key
            captured["model"] = model
            captured["base_url"] = base_url
            self.name = f"dashscope_cloud:{model}"

        def transcribe(self, wav: Path, language: str) -> list[Any]:
            captured["wav"] = wav
            captured["language"] = language
            if boom is not None:
                raise boom
            return [SimpleNamespace(text=text)]

    import dramaclip.engines.analysis.asr.cloud as asr_cloud

    monkeypatch.setattr(asr_cloud, "DashscopeCloudAsrEngine", _Fake)
    return captured


def test_asr_cloud_selftest_empty_key_is_a_result_not_an_error() -> None:
    result = selftest_mod.run_asr_cloud("  ", "qwen-audio-3.1-asr-flash")
    assert result["ok"] is False
    assert "需要 API Key" in result["error"]
    assert "云端配置" in result["error"], "话术要指路（引擎中心 → ASR → 云端配置）"


def test_asr_cloud_selftest_real_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _fake_asr_cloud(monkeypatch, text="今天天气不错")
    result = selftest_mod.run_asr_cloud("sk-test", "qwen-audio-3.1-asr-flash")

    assert result["ok"] is True
    assert result["chars"] == 6
    assert result["engine"] == "dashscope_cloud:qwen-audio-3.1-asr-flash"
    assert captured["api_key"] == "sk-test"
    assert captured["wav"].name == "ping_zh.wav", "自检吃随包短样例，不是 14 秒正式样例"


def test_asr_cloud_selftest_dispatches_compat_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _FakeCompat:
        def __init__(self, *, api_key: str, model: str, base_url: str) -> None:
            captured.update(api_key=api_key, model=model, base_url=base_url)
            self.name = f"openai_compat_asr:{model}"

        def transcribe(self, wav: Path, language: str) -> list[Any]:
            captured["wav"] = wav
            captured["language"] = language
            return [SimpleNamespace(text="兼容端点转写成功")]

    import dramaclip.engines.analysis.asr.openai_compat as compat

    monkeypatch.setattr(compat, "OpenaiCompatAsrEngine", _FakeCompat)
    result = selftest_mod.run_asr_cloud(
        "sk-test", "whisper-large-v3-turbo", "https://api.groq.com/openai/v1"
    )

    assert result["ok"] is True
    assert result["engine"] == "openai_compat_asr:whisper-large-v3-turbo"
    assert captured["base_url"] == "https://api.groq.com/openai/v1"
    assert captured["wav"].name == "ping_zh.wav"


def test_asr_cloud_selftest_empty_transcription_is_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_asr_cloud(monkeypatch, text="  ")
    result = selftest_mod.run_asr_cloud("sk-test", "qwen-audio-3.1-asr-flash")
    assert result["ok"] is False
    assert "转写结果为空" in result["error"]


def test_asr_cloud_selftest_engine_exception_is_red_with_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_asr_cloud(monkeypatch, text="", boom=RuntimeError("InvalidApiKey"))
    result = selftest_mod.run_asr_cloud("sk-test", "qwen-audio-3.1-asr-flash")
    assert result["ok"] is False
    assert "调用/推理失败" in result["error"]
    assert "InvalidApiKey" in result["error"], "异常原文就是自检结论，不包装不吞"


# --------------------------------------------------------------------- run_tts_cloud


def _fake_tts_factory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, boom: Exception | None = None
) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    class _Fake:
        name = "cosyvoice_cloud"

        def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
            captured["text"] = text
            captured["voice"] = voice
            captured["out"] = out_path
            if boom is not None:
                raise boom
            _write_wav(out_path)
            return out_path

    from dramaclip.engines.tts import factory

    def _create(engine: str, models_dir: Path | None = None, **kwargs: Any) -> _Fake:
        captured["engine"] = engine
        captured.update(kwargs)
        return _Fake()

    monkeypatch.setattr(factory, "create", _create)
    return captured


def test_tts_cloud_selftest_empty_key_is_a_result_not_an_error() -> None:
    result = selftest_mod.run_tts_cloud(
        "", "cosyvoice-v2", "", work_dir=Path("unused")
    )
    assert result["ok"] is False
    assert "需要 API Key" in result["error"]
    assert "云端配置" in result["error"]


def test_tts_cloud_selftest_real_synthesis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _fake_tts_factory(monkeypatch, tmp_path)
    (tmp_path / "cache").mkdir()
    result = selftest_mod.run_tts_cloud(
        "sk-tts", "cosyvoice-v2", "longxiaochun", work_dir=tmp_path / "cache"
    )

    assert result["ok"] is True
    assert result["engine"] == "cosyvoice_cloud"
    assert result["duration_s"] > 0
    assert captured["engine"] == "cosyvoice_cloud"
    assert captured["api_key"] == "sk-tts"
    assert captured["model"] == "cosyvoice-v2"
    assert captured["voice"] == "longxiaochun"
    assert not captured["out"].exists(), "自检产物用完即删，不占缓存目录"


def test_tts_cloud_selftest_synthesis_failure_is_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_tts_factory(monkeypatch, tmp_path, boom=ValueError("quota exceeded"))
    (tmp_path / "cache").mkdir()
    result = selftest_mod.run_tts_cloud("sk-tts", "cosyvoice-v2", "", work_dir=tmp_path / "cache")
    assert result["ok"] is False
    assert "合成失败" in result["error"]


# ------------------------------------------------------------------- 路由改道分支


@pytest.fixture
def forbid_registry_find(monkeypatch: pytest.MonkeyPatch) -> None:
    """云端分支不许碰本地权重查找——那正是 v0.2.6 炸 -32021 的位置。"""

    def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("云端自检走了 registry.find（本地权重口径）")

    monkeypatch.setattr(registry, "find", _boom)


def test_asr_route_branches_to_cloud_roundtrip(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    forbid_registry_find: None,
) -> None:
    captured: dict[str, Any] = {}

    def _fake(api_key: str, model: str, base_url: str = "") -> dict[str, Any]:
        captured["api_key"] = api_key
        captured["model"] = model
        captured["base_url"] = base_url
        return {"ok": True, "engine": "dashscope_cloud"}

    monkeypatch.setattr(selftest_mod, "run_asr_cloud", _fake)
    spec = downloader.spec_by_id(_ASR_CLOUD_ID)
    assert spec is not None and spec.kind == "asr"

    context = _context(
        memory_db,
        tmp_path,
        {"asr.api_key": "sk-live", "asr.cloud_model": "qwen-audio-3.1-asr-flash"},
    )
    result = engines_api.run(context, {"model_id": _ASR_CLOUD_ID})

    assert result["ok"] is True
    assert result["key"] == _ASR_CLOUD_ID, "落账键仍是资产 model_id（前端就绪卡片按它读）"
    assert captured["api_key"] == "sk-live"
    assert captured["model"] == "qwen-audio-3.1-asr-flash"


def test_tts_route_branches_to_cloud_synthesis(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    forbid_registry_find: None,
) -> None:
    captured: dict[str, Any] = {}

    def _fake(
        api_key: str,
        model: str,
        voice: str,
        *,
        work_dir: Path,
        engine: str = "cosyvoice_cloud",
        base_url: str = "",
    ) -> dict[str, Any]:
        captured.update(
            api_key=api_key,
            model=model,
            voice=voice,
            work_dir=work_dir,
            engine=engine,
            base_url=base_url,
        )
        return {"ok": True, "engine": engine}

    monkeypatch.setattr(selftest_mod, "run_tts_cloud", _fake)
    spec = downloader.spec_by_id(_TTS_CLOUD_ID)
    assert spec is not None and spec.kind == "tts"

    context = _context(
        memory_db,
        tmp_path,
        {
            "tts.api_key": "sk-tts-live",
            "tts.model": "cosyvoice-v2",
            "tts.voice.cosyvoice_cloud": "longxiaochun",
        },
    )
    result = engines_api.run(context, {"model_id": _TTS_CLOUD_ID})

    assert result["ok"] is True
    assert result["key"] == _TTS_CLOUD_ID
    assert captured["api_key"] == "sk-tts-live"
    assert captured["model"] == "cosyvoice-v2"
    assert captured["voice"] == "longxiaochun"
    assert captured["work_dir"] == tmp_path / "cache"
    assert captured["engine"] == "cosyvoice_cloud", "路由带资产引擎名（云端资产可能不是百炼形态）"
    assert captured["base_url"] == ""


def test_local_asr_route_still_checks_weights_first(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本地资产的原路径不动：未安装仍报 -32021（云端分支不许放宽本地判据）。"""
    spec = downloader.spec_by_id("audiocpp-moss-asr")
    assert spec is not None
    assert spec.engine not in engines_api._CLOUD_ENGINES

    with pytest.raises(Exception) as excinfo:  # noqa: PT011 - 按错误码断言
        engines_api.run(_context(memory_db, tmp_path, {}), {"model_id": "audiocpp-moss-asr"})
    assert getattr(excinfo.value, "code", None) == engines_api._ERR_SELFTEST_STATE
