"""audio.cpp 通用宿主与分离适配：模型发现、任务请求、宿主租约、vocals 落盘。"""

from __future__ import annotations

import base64
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.tts import audiocpp_runtime, audiocpp_separation, vocal_separation
from dramaclip.infra.model_manager import audio_assets


def _install_runtime(data_dir: Path, variant: str = "cpu") -> None:
    root = audio_assets.tool_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    audio_assets.server_exe(data_dir).write_bytes(b"MZ")
    audio_assets.cli_exe(data_dir).write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": variant, "files": []}),
        encoding="utf-8",
    )


def _write_gguf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF")
    return path


def _wav_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\0\0" * 240)
    return buf.getvalue()


def test_discover_host_models_combines_tts_and_sep(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    tts_path = _write_gguf(
        data_dir / "models/tts/audiocpp/kokoro_tts/Kokoro-GGUF/kokoro.gguf"
    )
    sep_path = _write_gguf(
        data_dir / "models/sep/audiocpp/htdemucs/HTDemucs-GGUF/htdemucs.gguf"
    )
    music_path = _write_gguf(
        data_dir / "models/music/audiocpp/ace_step/ACE-Step1.5-GGUF/turbo/ace-step.gguf"
    )
    models = audiocpp_runtime.discover_host_models(data_dir)
    assert {m.id: m.task for m in models} == {
        "kokoro_tts": "tts",
        "htdemucs": "sep",
        "ace_step": "gen",
    }

    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe",
        data_dir=data_dir,
        models=models,
        backend="cpu",
    )
    entries = {m["id"]: m for m in server.config_payload(18888)["models"]}
    assert entries["kokoro_tts"]["task"] == "tts"
    assert entries["htdemucs"]["task"] == "sep"
    assert entries["ace_step"]["task"] == "gen"
    assert entries["htdemucs"]["path"] == str(sep_path.resolve())
    assert entries["kokoro_tts"]["path"] == str(tts_path.resolve())
    assert entries["ace_step"]["path"] == str(music_path.resolve())


def test_discover_models_prefers_q8_for_ace_step(tmp_path: Path) -> None:
    folder = tmp_path / "models/music/audiocpp/ace_step/ACE-Step1.5-GGUF/turbo"
    folder.mkdir(parents=True)
    bf16 = folder / "ace-step-1.5-turbo-bf16.gguf"
    q8 = folder / "ace-step-1.5-turbo-q8_0.gguf"
    bf16.write_bytes(b"BF16")
    q8.write_bytes(b"Q8")

    found = audiocpp_runtime.discover_models(
        tmp_path / "models/music/audiocpp", families=("ace_step",)
    )

    assert found == {"ace_step": q8}


class _TaskHandler(BaseHTTPRequestHandler):
    calls: list[tuple[str, dict[str, Any]]] = []
    status = 200

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 接口
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append((self.path, body))
        if type(self).status == 200:
            data = json.dumps({"named_audio_outputs": [{"id": "vocals"}]}).encode()
            self.send_response(200)
        else:
            data = json.dumps({"error": {"message": "separate boom"}}).encode()
            self.send_response(503)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: object) -> None:
        return


class _FakeProc:
    def poll(self) -> int | None:
        return None


@pytest.fixture
def task_server():
    _TaskHandler.calls = []
    _TaskHandler.status = 200
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _TaskHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_server_request_task_posts_and_maps_errors(
    tmp_path: Path, task_server: int
) -> None:
    server = audiocpp_runtime.AudiocppServer(
        exe=tmp_path / "audiocpp_server.exe",
        data_dir=tmp_path,
        models=[],
        backend="cpu",
    )
    server._port = task_server
    server._proc = _FakeProc()  # type: ignore[assignment]
    data = server.request_task("htdemucs", {"audio": "a.wav"})
    assert data["named_audio_outputs"][0]["id"] == "vocals"
    path, body = _TaskHandler.calls[-1]
    assert path == "/v1/tasks/run"
    assert body == {"model": "htdemucs", "request": {"audio": "a.wav"}}

    _TaskHandler.status = 503
    with pytest.raises(RuntimeError, match="separate boom"):
        server.request_task("htdemucs", {"audio": "a.wav"})


class _FakeServer:
    instances: list[_FakeServer] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.closed = False
        self.tasks: list[tuple[str, dict[str, Any]]] = []
        type(self).instances.append(self)

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.tasks.append((model_id, request))
        return {"named_audio_outputs": []}

    def request_speech(self, payload: dict[str, Any], **_kwargs: Any) -> bytes:
        self.tasks.append((str(payload.get("model")), payload))
        return b"RIFF"

    def close(self) -> None:
        self.closed = True


def test_host_reuses_server_and_closes_after_last_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir)
    _write_gguf(data_dir / "models/sep/audiocpp/htdemucs/m.gguf")
    for host in list(audiocpp_runtime._HOSTS.values()):
        host.close()
    audiocpp_runtime._HOSTS.clear()
    _FakeServer.instances = []
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    try:
        first = audiocpp_runtime.acquire_host(data_dir, "cpu")
        second = audiocpp_runtime.acquire_host(data_dir, "cpu")
        assert first is second
        first.request_task("htdemucs", {"audio": "a.wav"})
        second.request_task("htdemucs", {"audio": "b.wav"})
        assert len(_FakeServer.instances) == 1
        server = _FakeServer.instances[0]
        assert [call[1]["audio"] for call in server.tasks] == ["a.wav", "b.wav"]
        assert server.kwargs["models"][0].task == "sep"

        first.release()
        assert server.closed is False
        second.release()
        assert server.closed is True
        assert not audiocpp_runtime._HOSTS
    finally:
        for host in list(audiocpp_runtime._HOSTS.values()):
            host.close()
        audiocpp_runtime._HOSTS.clear()


def test_host_uses_selected_music_model_over_discovered_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir)
    old = tmp_path / "old-q8.gguf"
    new = tmp_path / "new-bf16.gguf"
    old.write_bytes(b"GGUF")
    new.write_bytes(b"GGUF")
    monkeypatch.setattr(
        audiocpp_runtime,
        "discover_host_models",
        lambda _data: [
            audiocpp_runtime.AudiocppModel(
                id="htdemucs", family="htdemucs", path=old, task="sep"
            ),
            audiocpp_runtime.AudiocppModel(
                id="ace_step", family="ace_step", path=old, task="gen"
            ),
        ],
    )
    _FakeServer.instances = []
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    try:
        host = audiocpp_runtime.acquire_host(data_dir, "cpu", music_model=new)
        host.ensure()
        models = _FakeServer.instances[0].kwargs["models"]
        ace = [item for item in models if item.family == "ace_step"]
        assert len(ace) == 1 and ace[0].path == new
        host.release()
    finally:
        for host in list(audiocpp_runtime._HOSTS.values()):
            host.close()
        audiocpp_runtime._HOSTS.clear()


def test_host_prefers_intel_arc_when_multiple_vulkan_adapters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir, "vulkan")
    _write_gguf(data_dir / "models/tts/audiocpp/kokoro_tts/k.gguf")
    _FakeServer.instances = []
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    monkeypatch.setattr(
        audiocpp_runtime.gpu,
        "snapshot",
        lambda: {
            "adapters": [
                {
                    "name": "Intel(R) Iris(R) Xe Graphics",
                    "vendor": "intel",
                    "dedicated_video_mb": 128,
                },
                {
                    "name": "Intel(R) Arc(TM) A550M Graphics",
                    "vendor": "intel",
                    "dedicated_video_mb": 4096,
                },
            ]
        },
    )
    try:
        host = audiocpp_runtime.acquire_host(data_dir, "vulkan")
        host.request_speech({"model": "kokoro_tts", "input": "hi"})
        assert (
            _FakeServer.instances[0].kwargs["device_name"]
            == "Intel(R) Arc(TM) A550M Graphics"
        )
        host.release()
    finally:
        for host in list(audiocpp_runtime._HOSTS.values()):
            host.close()
        audiocpp_runtime._HOSTS.clear()


def test_host_refreshes_when_new_model_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir)
    _write_gguf(data_dir / "models/tts/audiocpp/kokoro_tts/k.gguf")
    _FakeServer.instances = []
    monkeypatch.setattr(audiocpp_runtime, "AudiocppServer", _FakeServer)
    try:
        host = audiocpp_runtime.acquire_host(data_dir, "cpu")
        host.request_speech({"model": "kokoro_tts", "input": "hi"})
        assert len(_FakeServer.instances) == 1

        _write_gguf(data_dir / "models/sep/audiocpp/htdemucs/m.gguf")
        host.request_task("htdemucs", {"audio": "a.wav"})
        assert len(_FakeServer.instances) == 2
        assert _FakeServer.instances[0].closed is True
        assert {m.id for m in _FakeServer.instances[1].kwargs["models"]} == {
            "kokoro_tts",
            "htdemucs",
        }
        host.release()
    finally:
        for host in list(audiocpp_runtime._HOSTS.values()):
            host.close()
        audiocpp_runtime._HOSTS.clear()


class _FakeHost:
    def __init__(self) -> None:
        self.tasks: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.tasks.append((model_id, request))
        return {
            "named_audio_outputs": [
                {"id": "drums", "audio": base64.b64encode(b"RIFF-drums").decode()},
                {"id": "vocals", "audio": base64.b64encode(_wav_bytes()).decode()},
            ]
        }

    def release(self) -> None:
        self.releases += 1


def test_clean_reference_writes_vocals_and_compute_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir, "cpu")
    fake_host = _FakeHost()
    seen_convert: list[Path] = []

    def fake_convert(src: Path, dest: Path) -> None:
        seen_convert.append(src)
        dest.write_bytes(b"RIFF-input")

    monkeypatch.setattr(
        audiocpp_separation,
        "ensure_model",
        lambda _m: audiocpp_separation.model_path(models_dir),
    )
    monkeypatch.setattr(audiocpp_separation, "_convert_input", fake_convert)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: fake_host)
    src = tmp_path / "main.wav"
    src.write_bytes(b"RIFF-source")

    result = audiocpp_separation.clean_reference(models_dir, src, device="auto")

    assert seen_convert == [src]
    assert fake_host.releases == 1
    assert fake_host.tasks[0][0] == "htdemucs"
    assert fake_host.tasks[0][1]["audio"].endswith("input-44k-stereo.wav")
    assert result.path == src.with_name("main.cleaned.wav")
    assert result.path.read_bytes() == _wav_bytes()
    assert result.compute.component == "tts.separation"
    assert result.compute.actual == "cpu"
    assert result.compute.resolved == "cpu"


def test_vocal_separation_routes_to_audiocpp_without_legacy_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    src = tmp_path / "src.wav"
    src.write_bytes(b"RIFF")
    fake_py = tmp_path / "python.exe"
    fake_py.write_bytes(b"")
    monkeypatch.setattr(vocal_separation, "_venv_python", lambda: fake_py, raising=False)
    monkeypatch.setattr(audiocpp_separation, "available", lambda _m: True)

    fake_result = audiocpp_separation.SeparationResult(
        path=tmp_path / "src.cleaned.wav",
        compute=audiocpp_separation.ComputeReport(
            component="tts.separation", requested="auto", resolved="cpu", actual="cpu"
        ),
    )
    monkeypatch.setattr(
        audiocpp_separation, "clean_reference", lambda *_a, **_k: fake_result
    )
    assert vocal_separation.clean_reference(models_dir, src).path == fake_result.path

    def fail(*_a: object, **_k: object) -> object:
        raise RuntimeError("audio.cpp 崩了")

    monkeypatch.setattr(audiocpp_separation, "clean_reference", fail)
    with pytest.raises(RuntimeError, match="audio.cpp 崩了"):
        vocal_separation.clean_reference(models_dir, src)


def test_ensure_model_tries_modelscope_first_and_checks_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_download(url: str, dest: Path, size: int, **kwargs: Any) -> None:
        calls.append({"url": url, "size": size, **kwargs})
        if len(calls) == 1:
            raise RuntimeError("modelscope 超时")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"model")

    monkeypatch.setattr(audiocpp_separation, "download_file", fake_download)
    path = audiocpp_separation.ensure_model(tmp_path)
    assert path == audiocpp_separation.model_path(tmp_path)
    assert len(calls) == 2
    assert "modelscope.cn" in calls[0]["url"]
    assert calls[0]["size"] == audiocpp_separation._MODEL_SIZE
    assert calls[0]["expected_sha256"] == audiocpp_separation._MODEL_SHA256
