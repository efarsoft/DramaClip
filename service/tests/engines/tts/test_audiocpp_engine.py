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
