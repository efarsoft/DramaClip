"""engines.selftest：能力层自检（§10.3）——文件在 ≠ 能推，真跑一段才算数。

守卫口径：随包样例真在包里、真是 16k 单声道 wav；ASR 自检打桩引擎、不打桩「是否安装」
前置判据；加载/推理失败是诚实结果（ok=false + 原文），不是 RPC 异常；未安装/储备资产是
前置错误，不许假装跑过；云端域委托 engine_configs.test；每次结果落账（重启不丢）。
"""

from __future__ import annotations

import sqlite3
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import engines as engines_api
from dramaclip.engines import selftest as selftest_mod
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

_TEXT = "欢迎使用短剧切片工具"


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda _m: None),
    )


def _install_moss(tmp_path: Path) -> None:
    """摆出「已安装」的形态：registry.find 命中是自检的前置判据，不打桩。"""
    target = (
        tmp_path / "models" / "asr/audiocpp/moss_transcribe_diarize"
        / "MOSS-Transcribe-Diarize-GGUF" / "moss-transcribe-diarize-bf16.gguf"
    )
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x" * 16)


class _FakeAsr:
    name = "audiocpp:moss"

    def transcribe(self, wav_path: Path, language: str = "zh", *, hotwords: str = "") -> list:
        assert Path(wav_path).is_file(), "自检必须真把随包样例喂给引擎"
        assert language == "zh"
        return [AsrSegment(start=0.0, end=3.0, text=_TEXT, words=[])]


# ---------------------------------------------------------------- 随包样例


def test_sample_wav_ships_with_the_package() -> None:
    """样例进包是自检成立的前提：格式与时长都量一遍，丢了/坏了这里先红。"""
    sample = selftest_mod.sample_wav()
    assert sample.is_file(), "随包样例缺失：resources/selftest/sample_zh.wav"
    with wave.open(str(sample)) as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000
        duration = wav.getnframes() / wav.getframerate()
        assert 5 <= duration <= 30, f"样例时长 {duration:.1f}s 超出 5–30s 约定"


def test_ping_wav_ships_with_the_package() -> None:
    """云端 ASR 连通测试的短样例也必须进包：格式、声道、时长都量一遍。"""
    sample = selftest_mod.ping_wav()
    assert sample.is_file(), "随包连通样例缺失：resources/selftest/ping_zh.wav"
    with wave.open(str(sample)) as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000
        duration = wav.getnframes() / wav.getframerate()
        assert 5 <= duration <= 15, f"连通样例时长 {duration:.1f}s 超出 5–15s 约定"


# ---------------------------------------------------------------- ASR


def test_asr_selftest_runs_and_lands_in_the_ledger(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_moss(tmp_path)
    monkeypatch.setattr(selftest_mod, "_build_asr", lambda *_a, **_k: _FakeAsr())
    context = _context(memory_db, tmp_path)

    result = engines_api.run(context, {"model_id": "audiocpp-moss-asr"})

    assert result["ok"] is True
    assert result["chars"] == len(_TEXT)
    assert result["text"] == _TEXT
    assert result["key"] == "audiocpp-moss-asr"
    assert result["elapsed_s"] >= 0
    ledger = engines_api.results(context)
    assert ledger["audiocpp-moss-asr"]["ok"] is True
    assert ledger["audiocpp-moss-asr"]["at"] > 0


def test_asr_selftest_engine_failure_is_an_honest_result(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """加载/推理炸了：ok=false + 异常原文落账——失败本身就是答案，不是 RPC 异常。"""
    _install_moss(tmp_path)

    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("cuDNN 找不到")

    monkeypatch.setattr(selftest_mod, "_build_asr", boom)
    context = _context(memory_db, tmp_path)

    result = engines_api.run(context, {"model_id": "audiocpp-moss-asr"})

    assert result["ok"] is False
    assert "cuDNN 找不到" in str(result["error"])
    assert engines_api.results(context)["audiocpp-moss-asr"]["ok"] is False


def test_asr_selftest_forwards_device_from_settings(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """自检与正式转写必须同一副嗓子：asr.device 一路传到构建，data_dir 也在这一路里。"""
    _install_moss(tmp_path)
    captured: list[tuple[object, ...]] = []

    def recorder(*args: object) -> _FakeAsr:
        captured.append(args)
        return _FakeAsr()

    monkeypatch.setattr(selftest_mod, "_build_asr", recorder)
    context = _context(memory_db, tmp_path)
    context.settings = {"asr.device": "cuda"}

    result = engines_api.run(context, {"model_id": "audiocpp-moss-asr"})

    assert result["ok"] is True
    assert len(captured) == 1
    _models_dir, _spec, device, data_dir = captured[0]
    assert device == "cuda"
    assert data_dir == tmp_path


def test_asr_selftest_refuses_when_model_missing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """没装模型就没有自检对象：前置错误说清「先下载或导入」，不许假装跑过。"""
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError, match="未安装"):
        engines_api.run(context, {"model_id": "audiocpp-moss-asr"})


# ---------------------------------------------------------------- VL


def test_vision_selftest_launches_session_and_records(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """VL 自检：open_session → 真合成测试卡 → 单帧描述 → 落账。

    2026-11-19 业主实锤「文案让点自检、资产行却没有按钮」——后端也没这条
    vision 分派，本用例钉住整条链。"""
    model_dir = tmp_path / "models" / "vl" / "qwen3-vl-4b"
    model_dir.mkdir(parents=True)
    (model_dir / "Qwen3VL-4B-Instruct-Q4_K_M.gguf").write_bytes(b"x")
    (model_dir / "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf").write_bytes(b"x")

    class _FakeSession:
        def describe_episode(self, video, episode_s, work_dir, *, count=1, on_progress=None):  # noqa: ANN001, ARG002
            assert Path(video).is_file(), "自检必须真合成测试卡视频"
            return [{"shot": "彩条", "scene": "测试卡", "action": "滚动", "watch_score": 5}]

        def close(self) -> None:
            pass

    import dramaclip.infra.ffmpeg.runner as ffmpeg_runner
    from dramaclip.engines.vision import runtime as vision_runtime

    monkeypatch.setattr(vision_runtime, "open_session", lambda *a, **k: _FakeSession())

    def fake_run(args, **_kwargs):  # noqa: ANN001, ANN003
        Path(args[-1]).write_bytes(b"mp4")

    monkeypatch.setattr(ffmpeg_runner, "run", fake_run)
    context = _context(memory_db, tmp_path)

    result = engines_api.run(context, {"model_id": "qwen3-vl-4b"})

    assert result["ok"] is True
    assert result["frames"] == 1
    saved = selftest_mod.load_results(context.data_dir / "models")
    assert saved["qwen3-vl-4b"]["ok"] is True


def test_vision_selftest_refuses_when_model_missing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError, match="未安装"):
        engines_api.run(context, {"model_id": "qwen3-vl-8b"})


# ---------------------------------------------------------------- TTS


def test_tts_selftest_synthesizes_and_measures(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.engines.tts import factory

    (tmp_path / "models" / "tts" / "audiocpp").mkdir(parents=True)

    class _FakeTts:
        def capabilities(self):
            from dramaclip.engines.tts.base import EngineCaps

            return EngineCaps(sample_rate=24000, supports_cloning=False)

        def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
            assert text == selftest_mod.SELFTEST_TEXT
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(out_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(b"\x00\x00" * 16000)  # 1 秒静音
            return out_path

    monkeypatch.setattr(
        factory, "create", lambda engine, models_dir=None, **_kwargs: _FakeTts()
    )
    monkeypatch.setattr(
        "dramaclip.engines.tts.base.audio_duration_s", lambda path: 1.0
    )
    context = _context(memory_db, tmp_path)

    result = engines_api.run(context, {"model_id": "audiocpp-kokoro"})

    assert result["ok"] is True
    assert result["duration_s"] == 1.0
    assert result["key"] == "audiocpp-kokoro"


def test_tts_selftest_reports_missing_weights(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """模型目录不在：不触合成，直接给「先下载或导入」的诚实结论。"""
    result = engines_api.run(_context(memory_db, tmp_path), {"model_id": "audiocpp-kokoro"})
    assert result["ok"] is False
    assert "未下载" in str(result["error"])


# ---------------------------------------------------------------- 云端域


def test_cloud_selftest_delegates_to_engine_configs(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configs_repo.create(
        memory_db, "llm", "测试配置", "https://api.example.com", "key-1", "model-x"
    )
    configs_repo.set_enabled(memory_db, "llm", str(config["id"]))
    seen: dict[str, str] = {}

    def fake_test(_context: object, params: dict[str, str]) -> dict[str, object]:
        seen.update(params)
        return {"ok": True, "latency_s": 0.5, "error": None}

    monkeypatch.setattr(engines_api.engine_configs, "test", fake_test)

    result = engines_api.run(_context(memory_db, tmp_path), {"domain": "llm"})

    assert result["ok"] is True
    assert result["key"] == "cloud:llm"
    assert seen["base_url"] == "https://api.example.com"
    assert seen["model"] == "model-x"
    # 域必须透传：漏了 domain 会一律掉进 LLM ping 分支，asr/tts/image 云端自检全变成打 LLM
    assert seen["domain"] == "llm"
    # 密钥改走服务端内部取值：委托参数只带 id，不带明文
    assert seen["id"] == str(config["id"])
    assert seen["api_key"] == ""


def test_cloud_selftest_without_enabled_config_says_so(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(RpcDomainError, match="没有启用中的配置"):
        engines_api.run(_context(memory_db, tmp_path), {"domain": "llm"})


def test_selftest_needs_a_target(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(RpcDomainError) as exc:
        engines_api.run(_context(memory_db, tmp_path), {})
    assert exc.value.code == -32020


def test_ledger_survives_reload_and_ignores_corruption(tmp_path: Path) -> None:
    models = tmp_path / "models"
    selftest_mod.save_result(models, "audiocpp-moss-asr", {"ok": True, "chars": 56})
    assert selftest_mod.load_results(models)["audiocpp-moss-asr"]["chars"] == 56
    # 账本读坏 = 空表（未自检），不是异常：UI 会要求重跑，不会发绿灯
    (models / "selftest.json").write_text("{broken", encoding="utf-8")
    assert selftest_mod.load_results(models) == {}


# ---------------------------------------------------------------- 克隆引擎的参考音回落


class _FakeCloneEngine:
    """替身克隆引擎：capabilities 声明 supports_cloning，synth 写有效 wav。"""

    name = "audiocpp"

    def capabilities(self) -> SimpleNamespace:
        from dramaclip.engines.tts.base import EngineCaps

        return EngineCaps(sample_rate=24000, supports_cloning=True)

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        self.voice_used = voice
        with wave.open(str(out_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x10" * 16000)
        return out_path


class _FakeFixedEngine(_FakeCloneEngine):
    name = "edge"

    def capabilities(self) -> SimpleNamespace:
        from dramaclip.engines.tts.base import EngineCaps

        return EngineCaps(sample_rate=24000, supports_cloning=False)


def _run_tts_with(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, engine: object, voice: str
) -> dict:
    from dramaclip.engines.tts import factory

    (tmp_path / "models" / "tts" / "audiocpp").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        factory, "create", lambda name, models_dir=None, **_kwargs: engine
    )
    return selftest_mod.run_tts(tmp_path / "models", tmp_path, _indextts_spec(), voice)


def _indextts_spec():
    from dramaclip.infra.model_manager import registry

    for spec in registry.builtin_specs():
        if spec.model_id == "audiocpp-indextts2":
            return spec
    raise AssertionError("audiocpp-indextts2 spec missing")


def test_clone_engine_without_voice_falls_back_to_bundled_sample(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """业主没选参考音色时，克隆引擎自检用随包样例顶上——能力自检≠音色配置检查。"""
    engine = _FakeCloneEngine()
    result = _run_tts_with(monkeypatch, tmp_path, engine, voice="")

    assert result["ok"] is True
    assert Path(engine.voice_used) == selftest_mod.sample_ref_voice()
    assert selftest_mod.sample_ref_voice().is_file(), "随包样例参考音必须真在包里"


def test_clone_engine_keeps_user_voice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    engine = _FakeCloneEngine()
    _run_tts_with(monkeypatch, tmp_path, engine, voice="D:/ref/mine.wav")
    assert engine.voice_used == "D:/ref/mine.wav", "业主选过的参考不许被样例顶掉"


def test_fixed_engine_gets_empty_voice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """固定音色表引擎（edge/kokoro）不吃参考音：voice 原样为空，引擎自己回默认。"""
    engine = _FakeFixedEngine()
    _run_tts_with(monkeypatch, tmp_path, engine, voice="")
    assert engine.voice_used == ""


class _FakeRoutedEngine(_FakeCloneEngine):
    """带家族自检探针钩子的引擎（模拟 audio.cpp 多家族归一）。"""

    def __init__(self) -> None:
        self.received: tuple[str, str] | None = None
        self.voice_used = ""

    def selftest_voice(self, voice: str, fallback_ref: Path) -> str:
        self.received = (voice, str(fallback_ref))
        return "probed-ref.wav"


def test_engine_specific_probe_voice_normalizes_before_synthesis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """引擎实现了 selftest_voice 时，run_tts 先把原始音色设置交给它归一。"""
    engine = _FakeRoutedEngine()
    result = _run_tts_with(monkeypatch, tmp_path, engine, voice="zf_001")

    assert result["ok"] is True
    assert engine.received is not None and engine.received[0] == "zf_001"
    assert Path(engine.received[1]) == selftest_mod.sample_ref_voice()
    assert engine.voice_used == "probed-ref.wav"



def test_selftest_runs_are_serialized(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """自检真拉引擎（几十秒到上百秒）：并发点击必须排队，不许同时拉多份权重。"""
    import threading
    import time

    active = 0
    peak = 0
    guard = threading.Lock()

    def slow_local(_context: object, _models_dir: Path, _model_id: str) -> dict:
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with guard:
            active -= 1
        return {"ok": True}

    monkeypatch.setattr(engines_api, "_local", slow_local)
    ctx = _context(None, tmp_path)  # type: ignore[arg-type]
    threads = [
        threading.Thread(target=engines_api.run, args=(ctx, {"model_id": "m"}))
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak == 1, f"自检并发度应为 1，实测峰值 {peak}"


def test_watchdog_dump_lands_in_watchdog_log(tmp_path: Path) -> None:
    """线程栈看门狗写 logs/watchdog.log（不再只进 stderr，Electron 那边不落盘）。"""
    from dramaclip import service_app

    path = tmp_path / "logs" / "watchdog.log"
    service_app._dump_thread_stacks(path)
    text = path.read_text(encoding="utf-8")
    assert "Current thread" in text or "Thread" in text
    assert "[watchdog]" in text


def test_watchdog_rotates_oversized_dump(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """超过大小上限的旧 watchdog.log 滚为 .1，新转储写回新的 watchdog.log。"""
    from dramaclip import service_app

    monkeypatch.setattr(service_app, "_WATCHDOG_MAX_BYTES", 64)
    path = tmp_path / "watchdog.log"
    path.write_text("旧栈" * 100, encoding="utf-8")

    service_app._dump_thread_stacks(path)

    rolled = tmp_path / "watchdog.log.1"
    assert rolled.exists(), "超阈值文件应滚动为 .1"
    assert "旧栈" in rolled.read_text(encoding="utf-8")
    fresh = path.read_text(encoding="utf-8")
    assert "[watchdog]" in fresh and "旧栈" not in fresh


def test_watchdog_rotation_keeps_only_configured_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """滚动时 .1→.2 顺延，超出备份份数的最旧一份被丢弃，不无限生成 .N。"""
    from dramaclip import service_app

    monkeypatch.setattr(service_app, "_WATCHDOG_MAX_BYTES", 64)
    monkeypatch.setattr(service_app, "_WATCHDOG_BACKUP_COUNT", 2)
    path = tmp_path / "watchdog.log"
    path.write_text("当前" * 100, encoding="utf-8")
    tmp_path.joinpath("watchdog.log.1").write_text("一份" * 100, encoding="utf-8")
    tmp_path.joinpath("watchdog.log.2").write_text("二份" * 100, encoding="utf-8")

    service_app._rotate_watchdog_if_oversized(path)

    assert (tmp_path / "watchdog.log.1").read_text(encoding="utf-8").startswith("当前")
    assert (tmp_path / "watchdog.log.2").read_text(encoding="utf-8").startswith("一份")
    assert not (tmp_path / "watchdog.log.3").exists()


def test_watchdog_small_file_not_rotated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """未超阈值时不产生备份文件，避免每分钟无意义改名。"""
    from dramaclip import service_app

    monkeypatch.setattr(service_app, "_WATCHDOG_MAX_BYTES", 8 * 1024 * 1024)
    path = tmp_path / "watchdog.log"
    path.write_text("small", encoding="utf-8")

    service_app._rotate_watchdog_if_oversized(path)

    assert path.read_text(encoding="utf-8") == "small"
    assert not (tmp_path / "watchdog.log.1").exists()
