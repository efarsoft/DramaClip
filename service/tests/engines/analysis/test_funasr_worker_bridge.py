"""funasr venv worker 桥：协议往返、生命周期、引擎双分支装配（E-2）。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

from dramaclip.engines.analysis import transcriber
from dramaclip.engines.analysis.asr import sensevoice as sensevoice_mod
from dramaclip.engines.analysis.models import WordSpan
from dramaclip.infra.model_manager import tts_runtime, worker_bridge

# 桩 worker：按协议应答，raw 固定为一条两字词的 funasr 形状输出（ndarray 之外的
# 最小形状）；"boom" 入参命中错误路径。
_STUB_WORKER = """\
import json, sys
cfg = json.loads(sys.argv[1])
print(json.dumps({"ready": True, "device": cfg.get("device_probe", "cpu")}), flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    if req["kwargs"].get("boom"):
        print(json.dumps({"id": req["id"], "ok": False, "error": "boom 命中"}), flush=True)
        continue
    print(json.dumps({"id": req["id"], "ok": True, "raw": [
        {"text": "铺垫 反转", "timestamp": [[100, 400], [400, 900]]}
    ]}), flush=True)
"""


@pytest.fixture()
def stub_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub = tmp_path / "stub_worker.py"
    stub.write_text(_STUB_WORKER, encoding="utf-8")
    monkeypatch.setattr(tts_runtime, "venv_python", lambda _d: Path(sys.executable))
    from dramaclip.engines.tts.workers import funasr_worker

    monkeypatch.setattr(funasr_worker, "__file__", str(stub))


def test_bridge_roundtrip_error_path_and_close(stub_runtime: None) -> None:
    worker = transcriber._spawn_funasr_worker({
        "engine": "sensevoice", "device_probe": "cuda",
    })
    try:
        assert worker.device == "cuda", "就绪行回带 worker 实际解析到的 device"
        raw = worker.generate(input="x.wav", cache={}, language="zh", output_timestamp=True)
        assert raw[0]["text"] == "铺垫 反转"
        with pytest.raises(RuntimeError, match="boom"):
            worker.generate(input="x.wav", boom=True)
    finally:
        transcriber.shutdown_funasr_workers()
    assert worker._proc is None, "shutdown 后进程句柄收走"


def test_sensevoice_takes_worker_branch_when_inproc_missing(
    stub_runtime: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sensevoice_mod, "_inproc_funasr", lambda: None)
    engine = transcriber.SenseVoiceEngine(models_dir=Path("unused"))
    segments = engine.transcribe(Path("x.wav"))
    # P2-11：SenseVoice 保留字级 words（此前合并成单段丢弃——OCR 融合因此永远回落）
    assert len(segments) == 1
    assert segments[0].text == "铺垫反转"
    assert segments[0].words == [
        WordSpan(start=0.1, end=0.4, word="铺垫"),
        WordSpan(start=0.4, end=0.9, word="反转"),
    ]
    assert engine._model is not None and isinstance(engine._model, transcriber._FunasrWorker)
    transcriber.shutdown_funasr_workers()


def test_worker_missing_runtime_gives_install_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无进程内 funasr 且 venv 未装：启动失败文案必须指向安装入口，不许裸 OSError。"""
    monkeypatch.setattr(sensevoice_mod, "_inproc_funasr", lambda: None)
    monkeypatch.setattr(tts_runtime, "venv_python", lambda _d: tmp_path / "nope" / "python.exe")
    engine = transcriber.SenseVoiceEngine(models_dir=tmp_path)
    with pytest.raises(RuntimeError, match="本地运行环境不可用"):
        engine.transcribe(Path("x.wav"))


def test_analysis_ready_is_pure_file_check(tmp_path: Path) -> None:
    assert tts_runtime.analysis_ready(tmp_path) is False
    py = tmp_path / "runtimes" / "tts-venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    assert tts_runtime.analysis_ready(tmp_path) is False, "只有解释器不算装好"
    pkg = tmp_path / "runtimes" / "tts-venv" / "Lib" / "site-packages" / "funasr"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    assert tts_runtime.analysis_ready(tmp_path) is True


def test_supported_follows_runtime_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    from dramaclip.engines.analysis import runtime

    monkeypatch.setitem(sys.modules, "funasr", None)  # import funasr → ImportError
    monkeypatch.setattr(tts_runtime, "analysis_ready", lambda _d: True)
    assert {"sensevoice", "paraformer"} <= runtime.supported()
    monkeypatch.setattr(tts_runtime, "analysis_ready", lambda _d: False)
    assert "sensevoice" not in runtime.supported(), "两处都不可用时不进清单（引导安装）"


def test_worker_close_is_idempotent_and_unregisters(stub_runtime: None) -> None:
    worker = transcriber._spawn_funasr_worker({"engine": "sensevoice"})
    inner = worker._inner
    assert inner in worker_bridge._ACTIVE_WORKERS

    worker.close()
    assert worker._proc is None
    assert inner not in worker_bridge._ACTIVE_WORKERS
    worker.close()
    assert inner not in worker_bridge._ACTIVE_WORKERS


@pytest.mark.parametrize(
    "engine_cls", [transcriber.SenseVoiceEngine, transcriber.ParaformerEngine]
)
def test_engine_close_retires_funasr_worker(
    stub_runtime: None, monkeypatch: pytest.MonkeyPatch, engine_cls: type
) -> None:
    monkeypatch.setattr(sys.modules[engine_cls.__module__], "_inproc_funasr", lambda: None)
    engine = engine_cls(models_dir=Path("unused"))
    worker = engine._ensure_model()
    assert isinstance(worker, transcriber._FunasrWorker)
    assert worker._proc is not None

    engine.close()
    assert worker._proc is None
    assert engine._model is None
    assert worker._inner not in worker_bridge._ACTIVE_WORKERS
    engine.close()


def test_runtime_switch_retires_old_funasr_worker(
    stub_runtime: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.engines.analysis import runtime
    from dramaclip.infra import config

    monkeypatch.setattr(sensevoice_mod, "_inproc_funasr", lambda: None)
    settings = {**config.DEFAULTS, "asr.engine": "sensevoice"}
    rt = runtime.AnalysisRuntime(settings, Path("unused"))
    old = rt.transcriber()
    worker = old._ensure_model()
    assert worker._proc is not None

    settings["asr.engine"] = "faster_whisper"
    new = rt.transcriber()
    assert new is not old
    assert worker._proc is None, "配置切换后旧 FunASR worker 必须立即退役"
    assert worker._inner not in worker_bridge._ACTIVE_WORKERS


class _HungProc:
    def __init__(self) -> None:
        self.killed = threading.Event()
        self.stdout = self

    def readline(self) -> str:
        self.killed.wait(timeout=5)
        return ""

    def kill(self) -> None:
        self.killed.set()


@pytest.mark.parametrize(
    ("requested", "probed", "actual", "expected"),
    [
        ("xpu", "cpu", None, "XPU"),
        ("xpu", "cuda:0", None, "XPU"),
        ("xpu", "xpu", "cpu", "XPU"),
        ("cuda", "cpu", None, "CUDA"),
        ("cuda", "cuda:0", "cpu", "CUDA"),
        ("cuda", "cuda:0", "cuda", None),
        ("xpu", "xpu", "xpu", None),
        ("gpu", "cpu", None, "GPU"),
        ("gpu", "cuda:0", "cpu", "GPU"),
        ("gpu", "xpu", "xpu", None),
        ("auto", "xpu", "cpu", None),
        ("cpu", "cpu", "cpu", None),
    ],
)
def test_worker_device_contract_is_fail_closed_for_backend_pins(
    requested: str,
    probed: str,
    actual: str | None,
    expected: str | None,
) -> None:
    from dramaclip.engines.tts.workers import funasr_worker

    error = funasr_worker._device_contract_error(requested, probed, actual)

    if expected is None:
        assert error is None
    else:
        assert error is not None and expected in error


@pytest.mark.parametrize(
    ("requested", "probed", "reason", "expected"),
    [
        (
            "auto",
            "cpu",
            "torch.cuda.is_available() = False；torch.xpu.is_available() = False",
            "cpu",
        ),
        (
            "auto",
            "cpu",
            "RuntimeError: CUDA 算子失败；torch.xpu.is_available() = False",
            "cuda",
        ),
        (
            "auto",
            "cpu",
            "torch.cuda.is_available() = False；RuntimeError: XPU 算子失败",
            "xpu",
        ),
        ("gpu", "cpu", "RuntimeError: CUDA 算子失败", "cuda"),
        ("xpu", "cpu", "RuntimeError: XPU 算子失败", "xpu"),
    ],
)
def test_worker_probe_result_keeps_the_attempted_backend(
    requested: str,
    probed: str,
    reason: str,
    expected: str,
) -> None:
    from dramaclip.engines.tts.workers import funasr_worker

    resolved, fallback = funasr_worker._probe_outcome(requested, probed, reason)

    assert resolved == expected
    assert fallback is (expected != "cpu")


def test_venv_worker_uses_shared_watchdog_and_keeps_recovery_message() -> None:
    hung = _HungProc()
    worker = worker_bridge.VenvWorker(Path("unused"), {})
    worker._proc = hung  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="意外退出.*看门狗"):
        worker._readline(0.05)

    assert hung.killed.is_set(), "VenvWorker 必须走共享看门狗杀进程"


def test_worker_shutdown_registry_drains(stub_runtime: None) -> None:
    first = transcriber._spawn_funasr_worker({"engine": "sensevoice"})
    second = transcriber._spawn_funasr_worker({"engine": "sensevoice"})
    transcriber.shutdown_funasr_workers()
    assert first._proc is None and second._proc is None
    assert worker_bridge._ACTIVE_WORKERS == [], "注册表排空：二次 shutdown 空操作不炸"
    transcriber.shutdown_funasr_workers()
