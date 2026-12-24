"""api/tts.preview：配音域的即时反馈——用当前引擎+音色合成一句短句给业主听。

试听的全部价值在于「听到的就是选的那一件」。引擎侧对不认识的音色可能静默回退
（如 edge 的默认音色），所以本接口的首要职责是把这些情况挡下来并说清原因，
而不是想办法出声。合成全程打桩：不触网、不加载真模型。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import tts as tts_api
from dramaclip.engines.tts import factory
from dramaclip.infra import config, run_ledger


class FakeEngine:
    """替身引擎：记下每次调用、create 收到的引擎名与凭据参数，并按 `payload` 写产物。"""

    def __init__(self, payload: bytes = b"audio-bytes") -> None:
        self.name = "fake"
        self.payload = payload
        self.calls: list[tuple[str, str, Path]] = []
        self.created: list[str] = []
        self.auth: list[tuple[str, str]] = []

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        self.calls.append((text, voice, out_path))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(self.payload)
        return out_path


class SuffixSwappingEngine(FakeEngine):
    """云端引擎的形态：扩展名不合口味就在旁边另写一个文件并**返回那条路径**。

    dashscope 拿 `.mp3` 会落 `.wav`（见 engines/tts/engines/dashscope.py），
    调用方只认自己给的临时名就会判「空文件」——替身必须真换个路径。
    """

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        self.calls.append((text, voice, out_path))
        produced = out_path.with_suffix(".wav")
        produced.parent.mkdir(parents=True, exist_ok=True)
        produced.write_bytes(self.payload)
        return produced


class ExplodingEngine(FakeEngine):
    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        self.calls.append((text, voice, out_path))
        raise RuntimeError("模型文件读不出来")


def _context(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        data_dir=tmp_path,
        work_dir=tmp_path / "cache" / "analysis",
        settings=dict(config.DEFAULTS),
        # 音色卡仓储在测试里被 monkeypatch；context.conn 仅需存在以便参数求值。
        conn=None,
    )


def _install_audiocpp_model(models_dir: Path) -> None:
    (factory.model_dir(models_dir, "audiocpp")).mkdir(parents=True, exist_ok=True)


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    """替身工厂：create 返回同一个替身，被要求的引擎名记在 `created`。"""
    return _install(monkeypatch, FakeEngine())


def _install(monkeypatch: pytest.MonkeyPatch, stub: FakeEngine) -> FakeEngine:
    def _create(
        name: str,
        models_dir: Path | None = None,
        *,
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        device: str = "auto",
        data_dir: Path | None = None,
    ) -> FakeEngine:
        stub.created.append(name)
        stub.auth.append((api_key, model))
        stub.device = device
        return stub

    monkeypatch.setattr(tts_api, "create_tts", _create)
    monkeypatch.setattr(tts_api, "audio_duration_s", lambda _path: 2.5)
    monkeypatch.setattr(tts_api, "audio_container", lambda _path: "mp3")
    return stub


@pytest.fixture
def swapping_engine(monkeypatch: pytest.MonkeyPatch) -> SuffixSwappingEngine:
    stub = SuffixSwappingEngine()
    _install(monkeypatch, stub)
    monkeypatch.setattr(tts_api, "audio_container", lambda _path: "wav")
    return stub


def test_preview_uses_engine_and_voice_from_settings(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    context = _context(tmp_path)

    result = tts_api.preview(context, {})

    assert context.settings["tts.engine"] == "edge"
    assert [voice for (_text, voice, _path) in fake_engine.calls] == [
        "zh-CN-XiaoxiaoNeural"
    ]
    assert result["engine"] == "edge"
    assert result["voice"] == "zh-CN-XiaoxiaoNeural"
    assert result["duration_s"] == 2.5
    assert result["text"].strip() != ""
    assert Path(result["path"]).is_file()


def test_preview_params_override_settings(tmp_path: Path, fake_engine: FakeEngine) -> None:
    context = _context(tmp_path)

    result = tts_api.preview(
        context, {"engine": "edge", "voice": "zh-CN-YunjianNeural", "text": "这一句我自己写"}
    )

    assert fake_engine.created == ["edge"]
    assert fake_engine.calls[0][:2] == ("这一句我自己写", "zh-CN-YunjianNeural")
    assert result["engine"] == "edge"


def test_preview_writes_the_run_ledger_so_ready_has_evidence(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    """试听是「真的出声了」最便宜的证据：几秒就能把「还没试听过」变成有据可查。"""
    run_ledger.reset_cache()
    context = _context(tmp_path)

    tts_api.preview(context, {})

    row = run_ledger.load(tmp_path)["edge"]
    assert row["ok"] is True and row["ts"] > 0


def test_failed_preview_is_recorded_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """试听炸了也要记：界面不许一直挂着上一次成功的时间。"""
    run_ledger.reset_cache()
    _install(monkeypatch, ExplodingEngine())
    context = _context(tmp_path)

    from dramaclip.transport.rpc import RpcDomainError

    # 点名类型：preview 把引擎异常包成 RpcDomainError 抛给桌面端；裸 Exception 会把
    # 「试听因为别的原因炸了」也算通过
    with pytest.raises(RpcDomainError, match="模型文件读不出来"):
        tts_api.preview(context, {})

    row = run_ledger.load(tmp_path)["edge"]
    assert row["ok"] is False and "模型文件读不出来" in row["note"]


def test_preview_rejects_unwired_engine_without_touching_factory(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    """储备引擎点了试听就出声 = 骗业主说这能力已经能用。"""
    context = _context(tmp_path)

    with pytest.raises(Exception, match="未接入"):
        tts_api.preview(context, {"engine": "nonexistent", "voice": "default"})

    assert fake_engine.created == []


def test_preview_rejects_edge_voice_the_engine_would_swap(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    context = _context(tmp_path)

    with pytest.raises(Exception, match="音色"):
        tts_api.preview(context, {"engine": "edge", "voice": "zf_001"})

    assert fake_engine.created == []


def test_preview_rejects_missing_local_model(tmp_path: Path, fake_engine: FakeEngine) -> None:
    """本地引擎没下载模型时不该闷着合成——下载入口在资产库里，这里要说清缺什么。"""
    context = _context(tmp_path)

    with pytest.raises(Exception, match="未下载"):
        tts_api.preview(context, {"engine": "audiocpp", "voice": "zf_xiaoxiao"})

    assert fake_engine.created == []


def test_preview_rejects_blank_text(tmp_path: Path, fake_engine: FakeEngine) -> None:
    context = _context(tmp_path)

    with pytest.raises(Exception, match="试听文案"):
        tts_api.preview(context, {"engine": "edge", "text": "   "})

    assert fake_engine.created == []


def test_preview_caps_text_length(tmp_path: Path, fake_engine: FakeEngine) -> None:
    """不限量会让一句「试听」变成几分钟的本地推理，占着执行池还不一定出得来。"""
    context = _context(tmp_path)

    with pytest.raises(Exception, match="字以内"):
        tts_api.preview(context, {"engine": "edge", "text": "字" * 200})

    assert fake_engine.created == []


def test_preview_reports_engine_failure_instead_of_swapping_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配音失败就是失败：绝不换个引擎再试一次（那是拿假声音冒充业主选的引擎）。"""
    context = _context(tmp_path)
    stub = ExplodingEngine()
    created: list[str] = []

    def _create(
        name: str,
        models_dir: Path | None = None,
        *,
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        device: str = "auto",
        data_dir: Path | None = None,
    ) -> ExplodingEngine:
        created.append(name)
        return stub

    monkeypatch.setattr(tts_api, "create_tts", _create)

    with pytest.raises(Exception, match="模型文件读不出来") as exc:
        tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-YunxiNeural"})

    assert created == ["edge"]
    assert "edge" in str(exc.value)


def test_preview_rejects_empty_output_file(tmp_path: Path, fake_engine: FakeEngine) -> None:
    """0 字节产物在浏览器里就是「点了没声」，必须在服务端判死。"""
    context = _context(tmp_path)
    fake_engine.payload = b""

    with pytest.raises(Exception, match="空"):
        tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-YunxiNeural"})


def test_preview_rejects_invalid_duration(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path)
    monkeypatch.setattr(tts_api, "audio_duration_s", lambda _path: 0.0)

    with pytest.raises(Exception, match="时长"):
        tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-YunxiNeural"})


def test_preview_caches_by_engine_voice_text(tmp_path: Path, fake_engine: FakeEngine) -> None:
    """同样的引擎+音色+文案不必重复合成；换任一要素必须重合成。"""
    context = _context(tmp_path)

    first = tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-YunxiNeural"})
    second = tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-YunxiNeural"})
    third = tts_api.preview(context, {"engine": "edge", "voice": "zh-CN-XiaoxiaoNeural"})

    assert first["path"] == second["path"]
    assert len(fake_engine.calls) == 2
    assert third["path"] != first["path"]
    assert Path(first["path"]).parent == context.work_dir / "tts-preview"


def test_preview_names_the_file_by_the_container_the_engine_wrote(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """扩展名要按落盘字节真实的容器写：audio.cpp 出的是 WAV，Edge 出的才是 MP3。

    浏览器只按 Content-Type（我们按扩展名给）决定能不能播，名字骗人等于点了没声。
    """
    context = _context(tmp_path)
    _install_audiocpp_model(context.data_dir / "models")
    monkeypatch.setattr(tts_api, "audio_container", lambda _path: "wav")

    result = tts_api.preview(context, {"engine": "audiocpp", "voice": "zf_xiaoxiao"})

    assert Path(result["path"]).suffix == ".wav"
    assert list((context.work_dir / "tts-preview").iterdir()) == [Path(result["path"])]


def test_preview_reuses_the_cached_file_whatever_its_container(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path)
    _install_audiocpp_model(context.data_dir / "models")
    monkeypatch.setattr(tts_api, "audio_container", lambda _path: "wav")

    first = tts_api.preview(context, {"engine": "audiocpp", "voice": "zf_xiaoxiao"})
    second = tts_api.preview(context, {"engine": "audiocpp", "voice": "zf_xiaoxiao"})

    assert first["path"] == second["path"]
    assert len(fake_engine.calls) == 1


def test_preview_honors_the_artifact_the_cloud_engine_returns(
    tmp_path: Path, swapping_engine: SuffixSwappingEngine
) -> None:
    """云端引擎拿 .mp3 却落 .wav 并返回那条：只认临时名会判「空文件」，试听永远不出声。

    钉的不只是「能出声」，还有缓存目录里只剩正主——临时名和引擎产物都不能留成孤儿。
    """
    context = _context(tmp_path)

    result = tts_api.preview(context, {"engine": "cosyvoice_cloud", "voice": "longxiaochun_v2"})

    path = Path(result["path"])
    assert path.is_file() and path.suffix == ".wav"
    assert Path(result["path"]).parent == context.work_dir / "tts-preview"
    assert list((context.work_dir / "tts-preview").iterdir()) == [path]


def test_preview_reuses_a_cloud_artifact_by_its_real_container(
    tmp_path: Path, swapping_engine: SuffixSwappingEngine
) -> None:
    """第二次试听必须命中第一次那条：按 staging 名找缓存的话，每次都重新付费。"""
    context = _context(tmp_path)
    params = {"engine": "cosyvoice_cloud", "voice": "longxiaochun_v2"}

    first = tts_api.preview(context, params)
    second = tts_api.preview(context, params)

    assert first["path"] == second["path"]
    assert len(swapping_engine.calls) == 1
    assert list((context.work_dir / "tts-preview").iterdir()) == [Path(first["path"])]


def test_preview_passes_the_cloud_key_and_model_from_settings(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    """tts.model 漏传就等于让工厂的默认值替业主选模型——选 v3、听的却是 v2。"""
    context = _context(tmp_path)
    context.settings["tts.api_key"] = "sk-cloud"
    context.settings["tts.model"] = "cosyvoice-v3-flash"

    tts_api.preview(context, {"engine": "cosyvoice_cloud", "voice": "longxiaochun_v2"})

    assert fake_engine.auth == [("sk-cloud", "cosyvoice-v3-flash")]


def test_preview_refuses_a_container_name_that_is_not_a_filename(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """探测到的格式名会拼进文件名：非字母数字一律剔除，落点不得越出缓存目录。"""
    context = _context(tmp_path)
    _install_audiocpp_model(context.data_dir / "models")
    monkeypatch.setattr(tts_api, "audio_container", lambda _path: "../../escape")
    root = context.work_dir / "tts-preview"

    result = tts_api.preview(context, {"engine": "audiocpp", "voice": "zf_xiaoxiao"})

    assert Path(result["path"]).parent == root
    assert Path(result["path"]).suffix == ".escape"


def test_preview_declares_container_probing() -> None:
    """探测函数与 audio_duration_s 同源（ffprobe），这里只钉它是可替换的单点。"""
    assert callable(tts_api.audio_container)


def test_preview_params_declared_in_schema(repo_root: Path) -> None:
    """RPC 参数只有 schema 一份真相源：这里钉住 result 的必填字段形状与字数上限。

    `maxLength` 与运行时常量的对账抄的是 jobs.list 的先例——Router 不校验 schema，
    钳制必须由 handler 自己做，而 schema 不随 sidecar 打包，两处漂移只能靠用例钉。
    """
    import json

    path = repo_root / "protocol" / "schemas" / "tts.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    method = next(m for m in schema["x-methods"] if m["name"] == "tts.preview")

    assert sorted(method["result"]["required"]) == ["duration_s", "engine", "path", "text", "voice"]
    # profile_id 是 0.2.8 音色库加的第四个别名：按卡试听（试听与出片同一把嗓子）
    assert set(method["params"]["properties"]) == {"engine", "voice", "text", "profile_id"}
    assert method["params"]["properties"]["text"]["maxLength"] == tts_api.MAX_PREVIEW_CHARS


def test_preview_canonicalizes_legacy_family_engine(
    tmp_path: Path, fake_engine: FakeEngine
) -> None:
    """旧设置/旧调用直接传 kokoro 家族名时，按 audiocpp 工厂合成而不是报「未接入」。"""
    context = _context(tmp_path)
    _install_audiocpp_model(context.data_dir / "models")

    result = tts_api.preview(
        context, {"engine": "kokoro", "voice": "zf_001", "text": "试听一句。"}
    )

    assert fake_engine.created == ["audiocpp"]
    assert result["engine"] == "audiocpp"
    assert result["voice"] == "zf_001"


def test_preview_canonicalizes_engine_stored_on_voice_profile(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """音色卡 engine 存的是家族名（kokoro/indextts2）时，卡自带引擎覆盖后仍能试听。

    这是资源库每张卡都报「配音引擎 kokoro 未接入合成工厂」的回归用例：
    归一必须发生在 profile 引擎覆盖之后的最终校验，而不只是入口参数。
    """
    context = _context(tmp_path)
    _install_audiocpp_model(context.data_dir / "models")
    # 固定音色卡要过「Kokoro 模型已下载」能力检查（voice_capability.profile_issue）：
    # 本用例只验证家族名归一，把 Kokoro 家族的 GGUF 一并落盘。
    kokoro_dir = context.data_dir / "models" / "tts" / "audiocpp" / "kokoro_tts"
    kokoro_dir.mkdir(parents=True, exist_ok=True)
    (kokoro_dir / "kokoro_tts.gguf").write_bytes(b"")
    profile = {
        "id": "vp_kokoro_seed",
        "engine": "kokoro",
        "kind": "preset.local",
        "payload": "zf_001",
        "lang": "zh",
        "archived_at": None,
        "name": "知夏",
    }
    monkeypatch.setattr(
        tts_api.profiles_repo, "get", lambda _conn, pid: profile if pid == profile["id"] else None
    )

    result = tts_api.preview(context, {"profile_id": profile["id"], "text": "试听一句。"})

    assert fake_engine.created == ["audiocpp"]
    assert result["engine"] == "audiocpp"
    assert result["voice"] == "zf_001"
    assert result["voice_profile_id"] == profile["id"]


def test_preview_still_rejects_unknown_engine_after_profile_override(
    tmp_path: Path, fake_engine: FakeEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """归一不洗白真正不存在的引擎：卡指向未知引擎时仍报「未接入」，且不触达工厂。"""
    context = _context(tmp_path)
    profile = {
        "id": "vp_gone",
        "engine": "sherpa_melo",
        "kind": "preset.local",
        "payload": "x",
        "lang": "zh",
        "archived_at": None,
        "name": "已撤引擎卡",
    }
    monkeypatch.setattr(
        tts_api.profiles_repo, "get", lambda _conn, pid: profile if pid == profile["id"] else None
    )

    with pytest.raises(Exception, match="未接入"):
        tts_api.preview(context, {"profile_id": profile["id"]})

    assert fake_engine.created == []
