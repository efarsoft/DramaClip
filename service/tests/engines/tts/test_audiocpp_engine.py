"""audio.cpp 引擎与 server 托管：变体后端、模型扫描、请求载荷、错误映射。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.tts import audiocpp_runtime, factory
from dramaclip.engines.tts.engines.audiocpp import AudiocppEngine
from dramaclip.infra import compute
from dramaclip.infra.model_manager import audio_assets


def _install_runtime(data_dir: Path, variant: str) -> None:
    root = audio_assets.tool_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    audio_assets.server_exe(data_dir).write_bytes(b"MZ")
    audio_assets.cli_exe(data_dir).write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": variant, "files": []}),
        encoding="utf-8",
    )


def _write_model(models_dir: Path, family: str, name: str = "model.gguf") -> Path:
    folder = models_dir / "tts" / "audiocpp" / family
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF")
    return path


def test_discover_models_by_family_dir(tmp_path: Path) -> None:
    assert audiocpp_runtime.discover_models(tmp_path / "missing") == {}
    (tmp_path / "index_tts2").mkdir()
    (tmp_path / "index_tts2" / "model.gguf").write_bytes(b"GGUF")
    (tmp_path / "kokoro_tts" / "nested").mkdir(parents=True)
    (tmp_path / "kokoro_tts" / "nested" / "file.gguf").write_bytes(b"GGUF")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "x.gguf").write_bytes(b"GGUF")
    found = audiocpp_runtime.discover_models(tmp_path)
    assert set(found) == {"index_tts2", "kokoro_tts"}
    assert found["kokoro_tts"].name == "file.gguf"


def test_backend_for_uses_installed_variant(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="未安装"):
        audiocpp_runtime.backend_for(tmp_path, "auto")

    expected = {"cuda133": "cuda", "cuda124": "cuda", "vulkan": "vulkan", "cpu": "cpu"}
    for variant, backend_name in expected.items():
        _install_runtime(tmp_path, variant)
        backend, _ = audiocpp_runtime.backend_for(tmp_path, "auto")
        assert backend == backend_name
    assert audiocpp_runtime.backend_for(tmp_path, "cpu") == ("cpu", "显式指定 CPU")
    with pytest.raises(compute.ComputeUnavailableError, match="CPU 档"):
        audiocpp_runtime.backend_for(tmp_path, "gpu")
    with pytest.raises(compute.ComputeUnavailableError, match="不支持"):
        audiocpp_runtime.backend_for(tmp_path, "xpu")


def test_backend_for_requires_marker(tmp_path: Path) -> None:
    root = audio_assets.tool_dir(tmp_path)
    root.mkdir(parents=True)
    audio_assets.server_exe(tmp_path).write_bytes(b"MZ")
    audio_assets.cli_exe(tmp_path).write_bytes(b"MZ")
    with pytest.raises(RuntimeError, match="安装标记"):
        audiocpp_runtime.backend_for(tmp_path, "auto")


def test_config_payload_describes_models(tmp_path: Path) -> None:
    models = {"index_tts2": tmp_path / "a.gguf", "kokoro_tts": tmp_path / "b.gguf"}
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe", data_dir=tmp_path, models=models,
        backend="cuda", threads=4,
    )
    cfg = server.config_payload(18888)
    assert cfg["host"] == "127.0.0.1" and cfg["port"] == 18888
    assert cfg["backend"] == "cuda" and cfg["device"] == 0 and cfg["threads"] == 4
    assert cfg["lazy_load"] is True and cfg["max_loaded_models"] == 1 and cfg["ui"] is False
    entries = {m["id"]: m for m in cfg["models"]}
    assert entries["index_tts2"]["family"] == "index_tts2"
    assert entries["index_tts2"]["path"] == str((tmp_path / "a.gguf").resolve())
    assert entries["index_tts2"]["task"] == "tts" and entries["index_tts2"]["mode"] == "offline"

    cpu = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe", data_dir=tmp_path, models=models, backend="cpu",
    )
    assert "device" not in cpu.config_payload(18888)

    named = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe", data_dir=tmp_path, models=models,
        backend="vulkan", device_name="Intel(R) Arc(TM) A770 Graphics",
    )
    named_cfg = named.config_payload(18888)
    assert named_cfg["device_name"] == "Intel(R) Arc(TM) A770 Graphics"
    assert "device" not in named_cfg


def test_ensure_falls_back_to_device_zero_when_named_gpu_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _DeadProc:
        def poll(self) -> int:
            return 1

    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe", data_dir=tmp_path,
        models={"kokoro_tts": tmp_path / "b.gguf"}, backend="vulkan",
        device_name="Intel(R) Arc(TM) A770 Graphics",
    )
    seen: list[str] = []

    def fake_start() -> None:
        seen.append(server._device_name)  # noqa: SLF001
        if len(seen) == 1:
            server._proc = _DeadProc()  # type: ignore[assignment]  # noqa: SLF001
            raise RuntimeError("audiocpp_server 提前退出，码 1")

    monkeypatch.setattr(server, "_start", fake_start)
    server.ensure()
    assert seen == ["Intel(R) Arc(TM) A770 Graphics", ""]
    assert server.config_payload(18888)["device"] == 0


def test_ensure_reports_missing_exe_and_leaves_no_config(tmp_path: Path) -> None:
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "missing.exe", data_dir=tmp_path,
        models={"kokoro_tts": tmp_path / "b.gguf"}, backend="cpu",
    )
    with pytest.raises(RuntimeError, match="拉起 audiocpp_server 失败"):
        server.ensure()
    assert list((tmp_path / "cache" / "audiocpp").glob("*.json")) == []


class _FakeProc:
    def poll(self) -> int | None:
        return None


class _SpeechHandler(BaseHTTPRequestHandler):
    calls: list[tuple[str, dict[str, Any]]] = []
    status = 200

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 接口
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append((self.path, body))
        if type(self).status == 200:
            data = b"RIFF-fake"
            self.send_response(200)
        else:
            data = json.dumps({"error": {"message": "boom"}}).encode()
            self.send_response(500)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture
def speech_server():
    _SpeechHandler.calls = []
    _SpeechHandler.status = 200
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _SpeechHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_server_request_speech_posts_and_maps_errors(tmp_path: Path, speech_server: int) -> None:
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe", data_dir=tmp_path, models={}, backend="cpu",
    )
    server._port = speech_server
    server._proc = _FakeProc()  # type: ignore[assignment]
    data = server.request_speech({"model": "index_tts2", "input": "你好"})
    assert data == b"RIFF-fake"
    path, body = _SpeechHandler.calls[-1]
    assert path == "/v1/audio/speech" and body["input"] == "你好"

    _SpeechHandler.status = 500
    with pytest.raises(RuntimeError, match="boom"):
        server.request_speech({"model": "index_tts2", "input": "你好"})


class _FakeAudiocppServer:
    instances: list[_FakeAudiocppServer] = []
    reply = b"RIFF-audio"
    fail: Exception | None = None

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.payloads: list[dict[str, Any]] = []
        self.closed = False
        type(self).instances.append(self)

    def request_speech(self, payload: dict[str, Any], *, timeout: float = 0.0) -> bytes:
        self.payloads.append(payload)
        if type(self).fail is not None:
            raise type(self).fail
        return type(self).reply

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_server(monkeypatch: pytest.MonkeyPatch) -> type[_FakeAudiocppServer]:
    _FakeAudiocppServer.instances = []
    _FakeAudiocppServer.fail = None
    _FakeAudiocppServer.reply = b"RIFF-audio"
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeAudiocppServer)
    return _FakeAudiocppServer


def test_engine_clone_payload_carries_emotion_and_duration(
    tmp_path: Path, fake_server: Any
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "index_tts2")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")

    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"), device="auto", data_dir=data_dir
    )
    caps = engine.capabilities()
    assert caps.available is True and caps.supports_cloning and caps.supports_emotion
    assert caps.speed_control == "native"

    out = tmp_path / "out.wav"
    engine.synthesize("你好，世界。", str(ref), out, emo="angry", duration_factor=1.2)
    assert out.read_bytes() == _FakeAudiocppServer.reply

    payload = fake_server.instances[-1].payloads[-1]
    assert payload["model"] == "index_tts2" and payload["input"] == "你好，世界。"
    assert payload["voice_ref"] == str(ref.resolve())
    options = payload["options"]
    assert options["emotion_alpha"] == 1.0 and options["duration_scale"] == 1.2
    values = [float(v) for v in options["emotion_vector"].split(",")]
    assert len(values) == 8 and values[1] > 0 and sum(values) <= 1.5

    report = engine.compute()
    assert report is not None and report.component == "tts.audiocpp" and report.actual == "cpu"
    engine.release_worker()
    assert fake_server.instances[-1].closed is True


def test_dots_tts_candidate_clones_with_reference_audio(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "dots_tts")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")

    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="auto",
        data_dir=data_dir,
        model="audiocpp-dots-tts",
    )
    caps = engine.capabilities()
    assert caps.available is True and caps.supports_cloning is True
    assert caps.supports_emotion is False

    out = tmp_path / "out.wav"
    engine.synthesize("你好，世界。", str(ref), out)
    assert out.read_bytes() == _FakeAudiocppServer.reply
    payload = fake_server.instances[-1].payloads[-1]
    assert payload["model"] == "dots_tts" and payload["voice_ref"] == str(ref.resolve())
    engine.release_worker()


def test_engine_kokoro_voice_payload_and_factory_wiring(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")

    missing = factory.create("audiocpp", models_dir, device="cpu", data_dir=data_dir)
    assert missing.capabilities().available is False

    _install_runtime(data_dir, "cpu")
    engine = factory.create("audiocpp", models_dir, device="cpu", data_dir=data_dir)
    caps = engine.capabilities()
    assert caps.available is True and caps.supports_emotion is False
    assert caps.supports_cloning is False

    out = tmp_path / "out.wav"
    engine.synthesize("你好。", "zf_001", out)
    payload = fake_server.instances[-1].payloads[-1]
    assert payload == {"model": "kokoro_tts", "input": "你好。", "voice": "zf_001"}

    clone_only_dir = tmp_path / "clone-only"
    (clone_only_dir / "index_tts2").mkdir(parents=True)
    (clone_only_dir / "index_tts2" / "m.gguf").write_bytes(b"GGUF")
    clone_only = AudiocppEngine(clone_only_dir, data_dir=data_dir)
    with pytest.raises(ValueError, match="kokoro_tts"):
        clone_only.synthesize("你好。", "zf_001", out)


def _spec_for_family(family: str):
    from dramaclip.infra.model_manager import registry

    for spec in registry.builtin_specs():
        if spec.engine == "audiocpp" and Path(spec.placement).name == family:
            return spec
    raise AssertionError(f"missing audiocpp spec for family {family}")


def test_selftest_voice_clone_family_replaces_preset_name_with_sample(
    tmp_path: Path,
) -> None:
    """选中 IndexTTS 等克隆家族时，设置里残留的 Kokoro 预置名不能把自检打红。"""
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    spec = _spec_for_family("index_tts2")
    _write_model(models_dir, "index_tts2")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        data_dir=data_dir,
        model=spec.model_id,
    )
    fallback = tmp_path / "bundled_ref.wav"

    assert engine.selftest_voice("zf_001", fallback) == str(fallback)
    assert engine.selftest_voice("", fallback) == str(fallback)
    # 已丢失的参考路径同样回退探针（自检验证引擎能力，不验证音色文件在不在）。
    assert engine.selftest_voice(str(tmp_path / "gone.wav"), fallback) == str(fallback)

    ref = tmp_path / "mine.wav"
    ref.write_bytes(b"RIFF")
    assert engine.selftest_voice(str(ref), fallback) == str(ref)


def test_selftest_voice_kokoro_drops_reference_path(tmp_path: Path) -> None:
    """Kokoro 预置家族不吃参考音频：误传文件路径时清空，交回内置默认嗓音。"""
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    spec = _spec_for_family("kokoro_tts")
    _write_model(models_dir, "kokoro_tts")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        data_dir=data_dir,
        model=spec.model_id,
    )
    ref = tmp_path / "mine.wav"
    ref.write_bytes(b"RIFF")

    assert engine.selftest_voice("zf_001", tmp_path / "fb.wav") == "zf_001"
    assert engine.selftest_voice(str(ref), tmp_path / "fb.wav") == ""


def test_selftest_voice_auto_routes_without_fixed_candidate(tmp_path: Path) -> None:
    """未固定候选时按音色自动路由：预置名在仅有克隆家族时回退随包参考音。"""
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _write_model(models_dir, "index_tts2")
    engine = AudiocppEngine(factory.model_dir(models_dir, "audiocpp"), data_dir=data_dir)
    fallback = tmp_path / "bundled_ref.wav"

    assert engine.selftest_voice("zf_001", fallback) == str(fallback)
    ref = tmp_path / "mine.wav"
    ref.write_bytes(b"RIFF")
    assert engine.selftest_voice(str(ref), fallback) == str(ref)


def test_engine_routes_clone_to_cosyvoice3_when_only_family(
    tmp_path: Path, fake_server: Any
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "cosyvoice3")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")

    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"), device="cpu", data_dir=data_dir
    )
    caps = engine.capabilities()
    assert caps.available is True and caps.supports_cloning is True
    assert caps.supports_emotion is False

    out = tmp_path / "out.wav"
    engine.synthesize("你好。", str(ref), out)
    payload = fake_server.instances[-1].payloads[-1]
    assert payload == {
        "model": "cosyvoice3",
        "input": "你好。",
        "voice_ref": str(ref.resolve()),
    }


def test_engine_reports_empty_audio(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")
    fake_server.reply = b""
    engine = AudiocppEngine(factory.model_dir(models_dir, "audiocpp"), data_dir=data_dir)
    with pytest.raises(RuntimeError, match="空音频"):
        engine.synthesize("你好。", "zf_001", tmp_path / "out.wav")


class _ExitedProc:
    def __init__(self, code: int = 1) -> None:
        self._code = code

    def poll(self) -> int:
        return self._code


def _make_server(tmp_path: Path) -> audiocpp_runtime.AudiocppServer:
    return audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe",
        data_dir=tmp_path,
        models={"kokoro_tts": tmp_path / "b.gguf"},
        backend="cpu",
    )


def test_espeak_paths_prefer_tool_dir_then_loader(tmp_path: Path) -> None:
    lib_name = audiocpp_runtime._espeak_library_name()  # noqa: SLF001
    tool_dir = audio_assets.tool_dir(tmp_path)
    (tool_dir / "espeak-ng-data").mkdir(parents=True)
    tool_lib = tool_dir / lib_name
    tool_lib.write_bytes(b"DLL")

    loader_lib = tmp_path / "loader.dll"
    loader_data = tmp_path / "loader-data"
    loader_data.mkdir()
    lib, data = audiocpp_runtime.espeak_native_paths(
        tmp_path, loader_paths=lambda: (loader_lib, loader_data)
    )
    assert lib == tool_lib and data == tool_dir / "espeak-ng-data"

    empty = tmp_path / "empty"
    empty.mkdir()
    lib, data = audiocpp_runtime.espeak_native_paths(
        empty, loader_paths=lambda: (loader_lib, loader_data)
    )
    assert lib == loader_lib and data == loader_data


def test_apply_espeak_env_sets_and_respects_existing(tmp_path: Path) -> None:
    lib = tmp_path / "espeak-ng.dll"
    data = tmp_path / "espeak-ng-data"
    env = audiocpp_runtime.apply_espeak_env({}, tmp_path, paths=(lib, data))
    assert env["AUDIOCPP_ESPEAK_LIBRARY"] == str(lib)
    assert env["AUDIOCPP_ESPEAK_DATA"] == str(data)

    kept = audiocpp_runtime.apply_espeak_env(
        {"AUDIOCPP_ESPEAK_LIBRARY": "custom.dll"},
        tmp_path,
        paths=(lib, data),
    )
    assert kept["AUDIOCPP_ESPEAK_LIBRARY"] == "custom.dll"
    assert kept["AUDIOCPP_ESPEAK_DATA"] == str(data)


def test_format_exit_includes_code_hint_log_path_and_tail(tmp_path: Path) -> None:
    log_path = tmp_path / "audiocpp-server-1.log"
    log_path.write_text(
        "some prior line\nCUDA error: no kernel image is available for execution\n",
        encoding="utf-8",
    )
    tail = log_path.read_text(encoding="utf-8")
    message = audiocpp_runtime.format_server_exit("启动后提前退出", 3, log_path, tail)
    assert "退出码 3" in message
    assert "no kernel image" in message
    assert "计算设备」改为 CPU" in message
    assert str(log_path) in message


def test_wait_healthy_reports_log_tail_on_early_exit(tmp_path: Path) -> None:
    server = _make_server(tmp_path)
    log_path = tmp_path / "server.log"
    log_path.write_text("ggml_cuda_compute_forward failed\nno kernel image\n", encoding="utf-8")
    server._log_path = log_path  # noqa: SLF001
    server._proc = _ExitedProc(7)  # type: ignore[assignment]  # noqa: SLF001

    with pytest.raises(RuntimeError) as excinfo:
        server._wait_healthy()  # noqa: SLF001
    message = str(excinfo.value)
    assert "退出码 7" in message and "no kernel image" in message
    assert server._log_handle is None  # noqa: SLF001


def test_request_io_message_reaps_dead_proc_with_log(tmp_path: Path) -> None:
    server = _make_server(tmp_path)
    log_path = tmp_path / "server.log"
    log_path.write_text("CUDA error: no kernel image\n", encoding="utf-8")
    server._log_path = log_path  # noqa: SLF001
    server._proc = _ExitedProc(10054)  # type: ignore[assignment]  # noqa: SLF001

    message = server._request_io_message("语音请求", ConnectionError("reset"))  # noqa: SLF001
    assert "进程退出" in message and "no kernel image" in message
    assert server._proc is None  # noqa: SLF001


def test_request_io_message_keeps_alive_proc_network_error(tmp_path: Path) -> None:
    server = _make_server(tmp_path)
    server._proc = _FakeProc()  # type: ignore[assignment]
    message = server._request_io_message("语音请求", OSError("boom"))  # noqa: SLF001
    assert "语音请求失败" in message and "boom" in message
    assert server._proc is not None  # noqa: SLF001


def test_ensure_restarts_after_runtime_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _make_server(tmp_path)
    server._proc = _ExitedProc(1)  # type: ignore[assignment]  # noqa: SLF001
    started: list[int] = []

    def fake_start() -> None:
        started.append(1)
        server._proc = _FakeProc()  # type: ignore[assignment]  # noqa: SLF001

    monkeypatch.setattr(server, "_start", fake_start)
    server.ensure()
    assert started == [1]
    assert server._proc is not None


def test_ensure_does_not_retry_another_device_for_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe",
        data_dir=tmp_path,
        models={"kokoro_tts": tmp_path / "b.gguf"},
        backend="vulkan",
        device_name="Radeon RX 5500 XT",
    )
    starts = 0

    def fake_start() -> None:
        nonlocal starts
        starts += 1
        server._proc = _ExitedProc(1)  # type: ignore[assignment]  # noqa: SLF001
        raise RuntimeError(_CONFIG_EMPTY_MODELS_EXIT)

    monkeypatch.setattr(server, "_start", fake_start)
    with pytest.raises(RuntimeError):
        server.ensure()
    # 指定设备失败后本可回退默认设备再试一次，但配置错误与设备无关：只启动一次。
    assert starts == 1
    assert not (tmp_path / "runtime" / "gpu_fuse.json").exists()


_GPU_CRASH = (
    "audiocpp_server 语音请求过程中进程退出，退出码 1\n"
    "CUDA error: no kernel image is available for execution on the device"
)
_ESPEAK_ERROR = (
    "audio.cpp 合成失败（HTTP 500）：Could not load eSpeak-ng; "
    "install the shared library or provide its path"
)


def test_cpu_fallback_contract_distinguishes_errors_and_intent() -> None:
    assert audiocpp_runtime.cpu_fallback_allowed(
        _GPU_CRASH, requested="auto", backend="cuda"
    )
    assert audiocpp_runtime.cpu_fallback_allowed(
        OSError("[WinError 10054] 远程主机强迫关闭了一个现有的连接。"),
        requested="auto",
        backend="vulkan",
    )
    # 显式 gpu 是承诺，不静默改道；CPU 已无更低档；业务错误换后端也会复现。
    assert not audiocpp_runtime.cpu_fallback_allowed(
        _GPU_CRASH, requested="gpu", backend="cuda"
    )
    assert not audiocpp_runtime.cpu_fallback_allowed(
        _GPU_CRASH, requested="auto", backend="cpu"
    )
    assert not audiocpp_runtime.cpu_fallback_allowed(
        _ESPEAK_ERROR, requested="auto", backend="cuda"
    )
    # 模型权重损坏/缺失与设备无关，进程虽退出也不应熔断 GPU。
    assert not audiocpp_runtime.cpu_fallback_allowed(
        "audiocpp_server 启动后提前退出，退出码 1\nfailed to load model: invalid magic",
        requested="auto",
        backend="cuda",
    )
    assert not audiocpp_runtime.is_gpu_backend_failure("音色不存在")


_CONFIG_EMPTY_MODELS_EXIT = (
    "audiocpp_server 启动后提前退出，退出码 1\n"
    "server config requires a non-empty models array unless ui_management is enabled"
)


def test_config_validation_exit_is_not_a_gpu_failure() -> None:
    # 空 models 是启动配置错误：换设备/熔断/CPU 重试都不会好，旧实现因“提前退出”弱信号误判。
    assert audiocpp_runtime.classify_failure(_CONFIG_EMPTY_MODELS_EXIT) == "config"
    assert not audiocpp_runtime.is_gpu_backend_failure(_CONFIG_EMPTY_MODELS_EXIT)
    assert not audiocpp_runtime.cpu_fallback_allowed(
        _CONFIG_EMPTY_MODELS_EXIT, requested="auto", backend="vulkan"
    )


def test_illegal_instruction_exit_is_runtime_incompatible_not_gpu() -> None:
    # 3221225501 == 0xC000001D（STATUS_ILLEGAL_INSTRUCTION）：退出码要格式化成 hex 才能归因，
    # 且它不是“换 GPU 后端/降级同包 CPU”能解决的设备兼容问题。
    formatted = audiocpp_runtime.format_server_exit(
        "任务请求过程中进程退出", 3221225501, None, ""
    )
    assert "0xc000001d" in formatted.lower()
    assert "CPU 变体" in formatted
    assert audiocpp_runtime.classify_failure(formatted) == "runtime"
    assert not audiocpp_runtime.cpu_fallback_allowed(
        formatted, requested="auto", backend="vulkan"
    )


def test_historical_misclassified_config_fuse_self_heals(tmp_path: Path) -> None:
    _install_runtime(tmp_path, "vulkan")
    # 旧版本把空 models 配置退出误写成 vulkan 熔断账。
    audiocpp_runtime.mark_gpu_incompatible(tmp_path, "vulkan", _CONFIG_EMPTY_MODELS_EXIT)
    assert (tmp_path / "runtime" / "gpu_fuse.json").is_file()
    # 新读取路径识别出它不是 GPU 故障：auto 保持 vulkan，并清掉这条脏账。
    backend, _ = audiocpp_runtime.backend_for(tmp_path, "auto")
    assert backend == "vulkan"
    assert not (tmp_path / "runtime" / "gpu_fuse.json").exists()


def test_circuit_breaker_makes_backend_for_resolve_cpu(tmp_path: Path) -> None:
    _install_runtime(tmp_path, "cuda124")
    try:
        assert audiocpp_runtime.backend_for(tmp_path, "auto")[0] == "cuda"
        audiocpp_runtime.mark_gpu_incompatible(tmp_path, "cuda", "no kernel image")
        backend, note = audiocpp_runtime.backend_for(tmp_path, "auto")
        assert backend == "cpu" and "自动降级" in note
        # 显式 gpu 不被熔断改写（承诺语义），仍返回 cuda。
        assert audiocpp_runtime.backend_for(tmp_path, "gpu")[0] == "cuda"
    finally:
        audiocpp_runtime.reset_gpu_compatibility(tmp_path)
    assert audiocpp_runtime.backend_for(tmp_path, "auto")[0] == "cuda"


def test_circuit_breaker_persists_across_restart(tmp_path: Path) -> None:
    _install_runtime(tmp_path, "cuda124")
    try:
        audiocpp_runtime.mark_gpu_incompatible(tmp_path, "cuda", "no kernel image")
        assert (tmp_path / "runtime" / "gpu_fuse.json").is_file()
        # 模拟重启：模块内没有内存态可清，账本文件本身让 auto 直接落 CPU。
        backend, note = audiocpp_runtime.backend_for(tmp_path, "auto")
        assert backend == "cpu" and "no kernel image" in note
        # 换变体重装后旧账对不上，自动失效。
        _install_runtime(tmp_path, "vulkan")
        assert audiocpp_runtime.backend_for(tmp_path, "auto")[0] == "vulkan"
        assert not audiocpp_runtime.gpu_disabled_reason(tmp_path, "vulkan")
    finally:
        audiocpp_runtime.reset_gpu_compatibility(tmp_path)
    assert not (tmp_path / "runtime" / "gpu_fuse.json").exists()


class _BackendAwareServer:
    instances: list[_BackendAwareServer] = []
    cuda_error: BaseException = RuntimeError(_GPU_CRASH)

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.backend = kwargs.get("backend")
        self.closed = False
        self.calls = 0
        type(self).instances.append(self)

    def request_speech(self, payload: dict[str, Any], *, timeout: float = 0.0) -> bytes:
        self.calls += 1
        if self.backend != "cpu":
            raise type(self).cuda_error
        return b"RIFF-cpu-audio"

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def backend_servers(monkeypatch: pytest.MonkeyPatch):
    _BackendAwareServer.instances = []
    _BackendAwareServer.cuda_error = RuntimeError(_GPU_CRASH)
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _BackendAwareServer)
    yield _BackendAwareServer
    audiocpp_runtime.reset_gpu_compatibility()


def _cuda_kokoro_engine(tmp_path: Path, device: str = "auto") -> tuple[AudiocppEngine, Path]:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cuda124")
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"), device=device, data_dir=data_dir
    )
    return engine, data_dir


def test_synthesize_retries_on_cpu_after_gpu_crash(
    tmp_path: Path, backend_servers: type[_BackendAwareServer]
) -> None:
    engine, data_dir = _cuda_kokoro_engine(tmp_path)
    out = tmp_path / "out.wav"
    try:
        engine.synthesize("你好。", "zf_001", out)
    finally:
        engine.release_worker()

    assert out.read_bytes() == b"RIFF-cpu-audio"
    cuda_servers = [s for s in backend_servers.instances if s.backend != "cpu"]
    cpu_servers = [s for s in backend_servers.instances if s.backend == "cpu"]
    assert len(cuda_servers) == 1 and cuda_servers[0].closed is True
    assert len(cpu_servers) == 1 and cpu_servers[0].calls == 1

    report = engine.compute()
    assert report is not None and report.fallback is True
    assert report.requested == "auto" and report.resolved == "cuda"
    assert report.actual == "cpu" and "自动改用 CPU" in report.reason
    assert audiocpp_runtime.gpu_disabled_reason(data_dir, "cuda")


def test_explicit_gpu_does_not_fallback(
    tmp_path: Path, backend_servers: type[_BackendAwareServer]
) -> None:
    engine, _ = _cuda_kokoro_engine(tmp_path, device="gpu")
    try:
        with pytest.raises(RuntimeError, match="no kernel image"):
            engine.synthesize("你好。", "zf_001", tmp_path / "out.wav")
    finally:
        engine.release_worker()
    assert len(backend_servers.instances) == 1
    assert backend_servers.instances[0].backend != "cpu"


def test_business_error_does_not_retry_on_cpu(
    tmp_path: Path, backend_servers: type[_BackendAwareServer]
) -> None:
    backend_servers.cuda_error = RuntimeError(_ESPEAK_ERROR)
    engine, _ = _cuda_kokoro_engine(tmp_path)
    try:
        with pytest.raises(RuntimeError, match="eSpeak"):
            engine.synthesize("你好。", "zf_001", tmp_path / "out.wav")
    finally:
        engine.release_worker()
    assert len(backend_servers.instances) == 1
    assert all(s.backend != "cpu" for s in backend_servers.instances)


def _crashed_gpu_server(tmp_path: Path, tail: str, monkeypatch: pytest.MonkeyPatch):
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe",
        data_dir=tmp_path,
        models={"kokoro_tts": tmp_path / "b.gguf"},
        backend="cuda",
    )
    server._proc = _ExitedProc(1)  # type: ignore[assignment]  # noqa: SLF001
    monkeypatch.setattr(server, "close", lambda: None)
    monkeypatch.setattr(server, "_log_tail", lambda: tail)
    return server


def test_request_crash_records_gpu_breaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _crashed_gpu_server(tmp_path, "CUDA error: no kernel image", monkeypatch)
    try:
        message = server._request_io_message("语音请求", OSError("reset"))  # noqa: SLF001
        assert "no kernel image" in message
        assert audiocpp_runtime.gpu_disabled_reason(tmp_path, "cuda")
    finally:
        audiocpp_runtime.reset_gpu_compatibility(tmp_path)


def test_non_gpu_crash_does_not_record_breaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _crashed_gpu_server(tmp_path, "Could not load eSpeak-ng", monkeypatch)
    try:
        server._request_io_message("语音请求", OSError("reset"))  # noqa: SLF001
        assert not audiocpp_runtime.gpu_disabled_reason(tmp_path, "cuda")
    finally:
        audiocpp_runtime.reset_gpu_compatibility(tmp_path)


def test_selected_candidate_overrides_default_clone_family(
    tmp_path: Path, fake_server: Any
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "index_tts2")
    _write_model(models_dir, "ming3_tts")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")

    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="cpu",
        data_dir=data_dir,
        model="audiocpp-ming3-tts",
    )
    out = tmp_path / "out.wav"
    engine.synthesize("你好。", str(ref), out)
    assert fake_server.instances[-1].payloads[-1] == {
        "model": "ming3_tts",
        "input": "你好。",
        "voice_ref": str(ref.resolve()),
    }
    engine.release_worker()


def test_selected_candidate_missing_fails_loud(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "index_tts2")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="cpu",
        data_dir=data_dir,
        model="audiocpp-ming3-tts",
    )
    with pytest.raises(ValueError, match="还没下载"):
        engine.synthesize("你好。", str(ref), tmp_path / "out.wav")


def test_selected_clone_candidate_routes_preset_voice_to_kokoro(
    tmp_path: Path, fake_server: Any
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")
    _write_model(models_dir, "voxcpm2")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="cpu",
        data_dir=data_dir,
        model="audiocpp-voxcpm2",
    )
    out = tmp_path / "out.wav"
    engine.synthesize("你好。", "zf_001", out)
    assert fake_server.instances[-1].payloads[-1] == {
        "model": "kokoro_tts",
        "input": "你好。",
        "voice": "zf_001",
    }
    engine.release_worker()


def test_selected_kokoro_routes_reference_voice_to_clone(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")
    _write_model(models_dir, "index_tts2")
    ref = tmp_path / "seed.wav"
    ref.write_bytes(b"RIFF")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="cpu",
        data_dir=data_dir,
        model="audiocpp-kokoro",
    )
    out = tmp_path / "out.wav"
    engine.synthesize("你好。", str(ref), out)
    assert fake_server.instances[-1].payloads[-1] == {
        "model": "index_tts2",
        "input": "你好。",
        "voice_ref": str(ref.resolve()),
    }
    engine.release_worker()


def test_selected_kokoro_keeps_preset_routing(tmp_path: Path, fake_server: Any) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "cpu")
    models_dir = data_dir / "models"
    _write_model(models_dir, "kokoro_tts")
    _write_model(models_dir, "index_tts2")
    engine = AudiocppEngine(
        factory.model_dir(models_dir, "audiocpp"),
        device="cpu",
        data_dir=data_dir,
        model="audiocpp-kokoro",
    )
    out = tmp_path / "out.wav"
    engine.synthesize("你好。", "zf_001", out)
    assert fake_server.instances[-1].payloads[-1] == {
        "model": "kokoro_tts",
        "input": "你好。",
        "voice": "zf_001",
    }
    engine.release_worker()


def test_model_for_settings_prefers_local_candidate_only_for_audiocpp() -> None:
    settings = {
        "tts.engine": "audiocpp",
        "tts.model": "cosyvoice-v2",
        "tts.audiocpp_model": "audiocpp-ming3-tts",
    }
    assert factory.model_for_settings(settings) == "audiocpp-ming3-tts"
    assert factory.model_for_settings(settings, "cosyvoice_cloud") == "cosyvoice-v2"
    assert factory.model_for_settings({"tts.engine": "edge"}) == ""
    auto = {"tts.engine": "auto", "tts.audiocpp_model": "", "tts.model": "m"}
    assert factory.model_for_settings(auto) == "m"
