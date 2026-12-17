"""能力层自检（规格 §10.3）：文件校验只证明文件在，不证明能推——真跑一段才算数。

ASR 真转写随包样例 ``resources/selftest/sample_zh.wav``（来历见 resources/selftest/README.md）；
云端 ASR 连通测试另有短样例 ``resources/selftest/ping_zh.wav``；
TTS 走与 tts.preview 同一条工厂路径真合成一句。结果落盘 ``models/selftest.json``（不落盘则
每次重启都退回「未自检」）：「就绪」= 文件层校验过 + 能力层自检过（§10.1）；
自检失败**不是异常**而是一条诚实结果（ok=False + error 原文）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from dramaclip.infra import compute
from dramaclip.infra.model_manager.registry import ModelSpec
from dramaclip.infra.paths import resolve_resources_dir

#: 自检短句：够引擎走完「加载→推理→出声」全程，又短到不占用执行池几十秒。
SELFTEST_TEXT = "自检：一二三，今天天气不错，适合测试语音合成。"
_RESULTS_NAME = "selftest.json"


def sample_wav() -> Path:
    """随包 ASR 样例（只读资源，不进 data/）。"""
    return resolve_resources_dir() / "selftest" / "sample_zh.wav"


def ping_wav() -> Path:
    """随包 ASR 连通测试短样例：够出字、又比 14 秒自检样例省一半上传与识别时间。"""
    return resolve_resources_dir() / "selftest" / "ping_zh.wav"


def sample_ref_voice() -> Path:
    """随包 TTS 克隆参考音（Kokoro zf_001 合成，来历见 resources/selftest/README.md）。

    克隆引擎（IndexTTS / audio.cpp 克隆系）零样本合成本来就要一段参考音频；业主还没在
    配音页选参考时，自检用这段随包样例顶上——能力自检验的是「引擎能不能出声」，
    不是「业主配没配过音色」，两件事混在一起，新机器点自检就永远红。
    """
    return resolve_resources_dir() / "selftest" / "sample_ref_voice.wav"


def run_asr(
    models_dir: Path,
    spec: ModelSpec,
    *,
    device: str = "auto",
    compute_type: str = "auto",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """ASR 自检：真加载、真转写。调用方保证模型已安装（缺模型是前置错误，不是自检结果）。"""
    sample = sample_wav()
    if not sample.is_file():
        return _fail(f"随包样例音频缺失：{sample}——安装包不完整，请重装")
    started = time.monotonic()
    try:
        # 构建也在自检范围内：「加载成功」本身就是判据的一半（缺 cuDNN、权重损坏
        # 都在构建期炸），不许把加载失败抛成 RPC 内部错误冒充「自检没跑」。
        engine = _build_asr(models_dir, spec, device, compute_type, data_dir)
        segments = engine.transcribe(sample, "zh")
    except Exception as exc:  # noqa: BLE001 - 自检要的就是真异常原文，不包装不吞
        return _fail(f"加载/推理失败：{type(exc).__name__}: {exc}")
    elapsed = time.monotonic() - started
    text = "".join(segment.text for segment in segments).strip()
    if not text:
        # 随包样例是真人语音（SenseVoice/Whisper 实测都能转出全文）：空结果 = 没跑通。
        # 2026-09-24 实测教训：paraformer 原始输出缺 timestamp 时解析整条丢弃，
        # chars=0 却 ok=true——加载成功 ≠ 出字，假绿比红更坏。
        return _fail(
            "转写结果为空——随包样例是真人语音，空结果说明引擎没真跑通"
            "（常见原因：输出解析丢字，或缺时间戳被整条丢弃）"
        )
    report = engine.compute() if hasattr(engine, "compute") else None
    if report is not None:
        try:
            compute.assert_success(report)
        except compute.ComputeUnavailableError as exc:
            return {**_fail(str(exc)), "compute": report.to_dict()}
    return {
        "ok": True,
        "engine": engine.name,
        "chars": len(text),
        "elapsed_s": round(elapsed, 2),
        "text": text[:60],
        "compute": report.to_dict() if report is not None else None,
    }


def run_tts(
    models_dir: Path,
    work_dir: Path,
    spec: ModelSpec,
    voice: str,
    *,
    device: str = "auto",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """TTS 自检：真合成一句短话并验证时长——空文件/0 时长都算不过。"""
    from dramaclip.engines.tts import factory
    from dramaclip.engines.tts.base import audio_duration_s

    try:
        engine_dir = factory.model_dir(models_dir, spec.engine)
    except ValueError:
        engine_dir = None  # 云端引擎（edge）：没有本地模型这一说
    if engine_dir is not None and not engine_dir.is_dir():
        return _fail(f"模型未下载：{engine_dir}——先下载或导入再自检")
    engine = factory.create(spec.engine, models_dir, device=device, data_dir=data_dir)
    if voice == "" and engine.capabilities().supports_cloning:
        # 克隆引擎没有「默认嗓音」可回退：业主未选参考时用随包样例顶上，
        # 让「引擎能不能出声」与「业主配没配过音色」两件事分开。
        voice = str(sample_ref_voice())
    out = work_dir / f"selftest-{spec.engine}.wav"
    started = time.monotonic()
    try:
        engine.synthesize(SELFTEST_TEXT, voice, out)
    except Exception as exc:  # noqa: BLE001 - 同上：失败原文就是自检结论
        return _fail(f"合成失败：{type(exc).__name__}: {exc}")
    elapsed = time.monotonic() - started
    duration = audio_duration_s(out) if out.is_file() else 0.0
    out.unlink(missing_ok=True)
    if duration <= 0:
        return _fail("合成结果不是有效音频（0 字节或时长无效）")
    report = engine.compute() if hasattr(engine, "compute") else None
    if report is not None:
        try:
            compute.assert_success(report)
        except compute.ComputeUnavailableError as exc:
            return {**_fail(str(exc)), "compute": report.to_dict()}
    return {
        "ok": True,
        "engine": spec.engine,
        "duration_s": round(duration, 2),
        "elapsed_s": round(elapsed, 2),
        "compute": report.to_dict() if report is not None else None,
    }


def run_asr_cloud(api_key: str, model: str, base_url: str = "") -> dict[str, Any]:
    """云端 ASR 自检：随包真人短样例真上传真转写——云端没有本地权重可查，
    「文件校验通过」不等于「链路能跑」，能力自检就是一次真实往返（短样例
    够出字，比 14 秒自检样例省一半上传与识别时间）。

    地址是形态开关：空=百炼 SDK 固定端点，非空=标准 OpenAI 音频转写。
    """
    from dramaclip.engines.analysis.asr.cloud import DashscopeCloudAsrEngine
    from dramaclip.engines.analysis.asr.endpoint import cloud_engine_for_endpoint
    from dramaclip.engines.analysis.asr.openai_compat import OpenaiCompatAsrEngine

    sample = ping_wav()
    if not sample.is_file():
        return _fail(f"随包样例音频缺失：{sample}——安装包不完整，请重装")
    if api_key.strip() == "":
        return _fail("需要 API Key：引擎中心 → 语音识别 ASR → 云端配置，启用并保存密钥")
    started = time.monotonic()
    try:
        # 构造也在自检范围内（云端构造不拦 Key，失败在调用期如实呈现）
        if cloud_engine_for_endpoint(base_url) == "openai_compat_asr":
            engine: OpenaiCompatAsrEngine | DashscopeCloudAsrEngine = OpenaiCompatAsrEngine(
                api_key=api_key, model=model, base_url=base_url
            )
        else:
            engine = DashscopeCloudAsrEngine(api_key=api_key, model=model)
        segments = engine.transcribe(sample, "zh")
    except Exception as exc:  # noqa: BLE001 - 自检要的就是真异常原文，不包装不吞
        return _fail(f"调用/推理失败：{type(exc).__name__}: {exc}")
    elapsed = time.monotonic() - started
    text = "".join(segment.text for segment in segments).strip()
    if not text:
        return _fail("转写结果为空——随包样例是真人语音，空结果说明云端链路没跑通")
    return {
        "ok": True,
        "engine": engine.name,
        "chars": len(text),
        "elapsed_s": round(elapsed, 2),
        "text": text[:60],
        "compute": None,
    }


def run_tts_cloud(
    api_key: str,
    model: str,
    voice: str,
    *,
    work_dir: Path,
    engine: str = "cosyvoice_cloud",
    base_url: str = "",
) -> dict[str, Any]:
    """云端 TTS 自检：真合成一句短话并验证时长——与本地 run_tts 同判据。

    voice 传空由引擎侧按模型代际取默认音色（云端默认音色体系互不相通）；
    engine/base_url 按资产分派（openai_compat 资产走兼容端点往返）。
    """
    from dramaclip.engines.tts import factory

    if api_key.strip() == "":
        return _fail("需要 API Key：引擎中心 → 配音 TTS → 云端配置，启用并保存密钥")
    try:
        engine_obj = factory.create(engine, api_key=api_key, model=model, base_url=base_url)
    except Exception as exc:  # noqa: BLE001 - 同上：失败原文就是自检结论
        return _fail(f"加载失败：{type(exc).__name__}: {exc}")
    out = work_dir / f"selftest-{engine}.wav"
    started = time.monotonic()
    try:
        engine_obj.synthesize(SELFTEST_TEXT, voice, out)
    except Exception as exc:  # noqa: BLE001 - 同上：失败原文就是自检结论
        return _fail(f"合成失败：{type(exc).__name__}: {exc}")
    from dramaclip.engines.tts.base import audio_duration_s

    elapsed = time.monotonic() - started
    duration = audio_duration_s(out) if out.is_file() else 0.0
    out.unlink(missing_ok=True)
    if duration <= 0:
        return _fail("合成结果不是有效音频（0 字节或时长无效）")
    return {
        "ok": True,
        "engine": engine_obj.name,
        "duration_s": round(duration, 2),
        "elapsed_s": round(elapsed, 2),
        "compute": None,
    }


def run_vision(
    models_dir: Path,
    spec: ModelSpec,
    *,
    device: str,
    data_dir: Path,
    work_dir: Path,
) -> dict[str, Any]:
    """VL 自检：真拉起 llama-server + 单帧真描述（CPU 加载 2.75GB 权重几十秒起）。

    测试素材是 ffmpeg 内置 testsrc 合成的 1 秒测试卡——采样/编码/请求/解析全链
    真跑；描述非空即过（彩条测试卡也能出画面描述，验的是「能不能推」不是
    「描述得好不好」）。会话用完即关，不留 llama-server 驻留。"""
    from dramaclip.engines.vision import runtime as vision_runtime
    from dramaclip.infra.ffmpeg import runner as ffmpeg_runner

    settings = {"vision.model": spec.model_id, "vision.device": device}
    session = vision_runtime.open_session(data_dir, models_dir, settings)
    if session is None:
        return _fail(
            "本地视觉运行时未就绪（缺 llama-server.exe 或主模型/mmproj 双文件不全）"
            "——先装视觉运行时或重下模型"
        )
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    video = work_dir / "selftest-vl.mp4"
    try:
        ffmpeg_runner.run(
            [
                "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=15",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(video),
            ],
            timeout_s=60,
        )
        started = time.monotonic()
        frames = session.describe_episode(video, 1.0, work_dir, count=1)
        elapsed = round(time.monotonic() - started, 2)
        text = "".join(
            f"{frame.get('shot') or ''}{frame.get('scene') or ''}{frame.get('action') or ''}"
            for frame in frames
        ).strip()
        if not text:
            return _fail("视觉描述为空——llama-server 没有真跑通（详见 backend.log）")
        return {
            "ok": True,
            "engine": spec.engine,
            "frames": len(frames),
            "elapsed_s": elapsed,
            "text": text[:60],
        }
    except Exception as exc:  # noqa: BLE001 - 自检要的就是真异常原文，不包装不吞
        return _fail(f"加载/推理失败：{type(exc).__name__}: {exc}")
    finally:
        session.close()


def _build_asr(
    models_dir: Path,
    spec: ModelSpec,
    device: str,
    compute_type: str,
    data_dir: Path | None = None,
) -> Any:
    from dramaclip.engines.analysis.runtime import resolve_asr_device
    from dramaclip.engines.analysis.transcriber import (
        AudiocppAsrEngine,
        FasterWhisperEngine,
        ParaformerEngine,
        SenseVoiceEngine,
    )

    # 判据只有一份：自检调 runtime 的同一个解析函数，否则「自检能过、正式转写
    # 却是另一条设备路」就是规格 §1 里那类假读数
    device = resolve_asr_device(spec.engine, device, data_dir)
    if spec.engine == "faster_whisper":
        size = spec.model_id.removeprefix("faster-whisper-")
        return FasterWhisperEngine(
            size,
            device=device,
            models_dir=models_dir / "asr" / "faster-whisper",
            compute_type=compute_type,
        )
    if spec.engine == "sensevoice":
        return SenseVoiceEngine(models_dir=models_dir, device=device)
    if spec.engine == "audiocpp":
        return AudiocppAsrEngine(
            models_dir=models_dir,
            data_dir=data_dir or models_dir.parent,
            device=device,
        )
    if spec.engine == "paraformer":
        # compute_type 是 whisper（ctranslate2）的概念，funasr 栈不认；device 则是
        # funasr/torch 自己的设备语义，自检必须与正式转写同一条路径。
        return ParaformerEngine(models_dir=models_dir, device=device)
    raise ValueError(f"{spec.engine} 没有能力层自检实现（只有 ASR/TTS 有真推理可跑）")


def _fail(error: str) -> dict[str, Any]:
    return {"ok": False, "error": error}


# --------------------------------------------------------------------------- 结果落盘


def load_results(models_dir: Path) -> dict[str, Any]:
    """历史自检结果（key → 结果）。

    文件读坏时返回空表而不是报错：自检结果是可重跑的缓存数据，不是资产——
    丢了就等于「未自检」，这个降级本身是诚实的（UI 会要求重跑，不会发绿灯）。
    """
    path = models_dir / _RESULTS_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_result(models_dir: Path, key: str, result: dict[str, Any]) -> dict[str, Any]:
    """写入一条自检结果（临时名+原子改名：半途崩溃不得留下半截 JSON）。"""
    data = load_results(models_dir)
    stamped = {**result, "at": int(time.time() * 1000)}
    data[key] = stamped
    models_dir.mkdir(parents=True, exist_ok=True)
    path = models_dir / _RESULTS_NAME
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return stamped
