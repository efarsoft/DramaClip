"""tts 命名空间：试听——配音域的即时反馈，只读语义（不改设置、不下载模型）。

试听的全部价值在于「听到的就是选的那一件」，而三个引擎对不认识的音色一律**静默回退**
（`engines/tts/engines/edge.py:28` 非 zh- 开头改用 DEFAULT_VOICE，`kokoro.py:33` 找不到
voices/<name>.pt 改用 zf_001）。出片路径保留这份宽容是为了兼容升级前的全局 tts.voice 键，
但试听不能跟着宽容：静默换嗓子等于让人拿别人的声音做决定，故这里把回退说破。
"""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines.tts import (
    factory,
    reference_clean,
    reference_qc,
    vocal_separation,
    voice_chain,
)
from dramaclip.engines.tts.base import DEFAULT_VOICE, audio_container, audio_duration_s
from dramaclip.engines.tts.cache_identity import preview_key
from dramaclip.engines.tts.factory import create as create_tts
from dramaclip.infra import run_ledger
from dramaclip.infra.compute import ComputeReport
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_TTS_PARAM = -32320
_ERR_TTS_SYNTH = -32321
_ERR_TTS_CLEAN = -32322
#: 音色卡不可用（形态/引擎/语种不符，已归档，designed 还没落种子）。
_ERR_VOICE_UNAVAILABLE = voice_chain.ERR_VOICE_UNAVAILABLE
#: 卡不存在：前端据此提示「这张卡没了」而不是内部错误。
_ERR_VOICE_NOT_FOUND = -32325

_ERR_TTS_PARAM = -32320
_ERR_TTS_SYNTH = -32321
_ERR_TTS_CLEAN = -32322

#: 试听短句：一句带停顿、转折和直接引语的台词，标点处理与语气一听便知差别。
PREVIEW_TEXT = "她推开门就愣住了：三年没见的妹妹，张口还是那句「哥，我回来了」。"
#: 上限按「几秒钟的样本」定：本地引擎一句长文可能占着执行池几十秒，那已经是出片不是试听。
MAX_PREVIEW_CHARS = 60
_PREVIEW_DIR = "tts-preview"


def register(router: Router, context: AppContext) -> None:
    router.register("tts.preview", lambda params: preview(context, params))
    router.register("tts.auto_voice", lambda params: auto_voice(context, params))
    router.register("tts.clean_reference", lambda params: clean_reference(context, params))



def auto_voice(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """从剧集自动提取主角参考音色：选段 → 抽音频 → 人声分离 → 设为 IndexTTS 参考。

    剧集本身就是最好的音色库：分析数据里「谁在什么时候说了什么」都有——选台词量
    最大的主角最清晰的 4~10 秒连续段。提取后直接写入 tts.voice.indextts2，
    用户不再需要手动找一段 wav（2026-09-30 出片预检拦截「voice 为空」的根治）。
    """
    from dramaclip.engines.tts import auto_voice as auto_voice_mod
    from dramaclip.infra.storage.repos import analysis as analysis_repo
    from dramaclip.infra.storage.repos import episodes as episodes_repo
    from dramaclip.infra.storage.repos import settings as settings_repo

    project_id = str(params.get("project_id", ""))
    episode_rows = [
        {"id": row["id"], "source_path": row["source_path"]}
        for row in episodes_repo.list_by_project(context.conn, project_id)
    ]
    analysis_by_id = {
        str(row["id"]): analysis_repo.get(context.conn, str(row["id"])) for row in episode_rows
    }
    job_id = context.job_store.create("voice_clean")
    context.job_store.mark_running(job_id)
    try:
        picked = auto_voice_mod.extract_auto_voice(analysis_by_id, context.data_dir, episode_rows)
        settings_repo.set_value(context.conn, "tts.voice.indextts2", picked["path"])
    except Exception as exc:  # noqa: BLE001 - 失败原因进任务行，界面才有的可看
        context.job_store.mark_failed(
            job_id, f"自动提取参考音色失败：{type(exc).__name__}: {exc}"
        )
        raise
    context.job_store.set_ref_id(job_id, str(picked["path"]))
    compute = picked.get("compute")
    if compute is not None:
        context.job_store.set_compute(job_id, [compute])
    context.job_store.mark_completed(job_id)
    quality = reference_qc.inspect_reference(Path(picked["path"]))
    return {
        "job_id": job_id,
        "path": picked["path"],
        "speaker": picked["speaker"],
        "start": picked["start"],
        "end": picked["end"],
        "seconds": picked["seconds"],
        "quality": quality.grade,
        "voice_set": "tts.voice.indextts2",
        "cleaned_with": picked.get("cleaned_with"),
        "compute": picked.get("compute"),
        "clean_reason": picked.get("clean_reason"),
    }

def clean_reference(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """参考音频清洗：mode=separate（MDX-Net 人声分离，默认）| fast（ffmpeg 滤镜链）。

    清洗是「改善参考」不是门禁：产物落 <stem>.cleaned.wav 与源同目录，返回产物
    质检报告由前端展示——用不用清洗产物仍由用户决定（B6 同款：报告不拦路）。
    本次用了哪种方法、跑在哪块算力上写进 `jobs.compute`（规格 §3.5：账在库，
    通知流不作真相源），任务行 `ref_id` 指向产物。
    """
    raw = str(params.get("path") or "").strip()
    if raw == "":
        raise RpcDomainError(_ERR_TTS_PARAM, "缺少参考音频路径（path）")
    src = Path(raw)
    if not src.is_file():
        raise RpcDomainError(_ERR_TTS_PARAM, f"参考音频不存在：{raw}")
    mode = str(params.get("mode") or "separate").strip()
    if mode not in {"fast", "separate"}:
        raise RpcDomainError(_ERR_TTS_PARAM, f"未知清洗模式「{mode}」（separate | fast）")
    job_id = context.job_store.create("voice_clean", str(reference_clean.cleaned_path(src)))
    context.job_store.mark_running(job_id)
    try:
        if mode == "fast":
            out = reference_clean.clean_reference(src)
            report = reference_clean.filter_report("用户选择快速滤镜清洗")
        else:
            # 显式 device="auto"：tts.device 只承诺 torch 那条栈，分离自己按 auto 解析
            separated = vocal_separation.clean_reference(
                context.data_dir / "models", src, device="auto"
            )
            out, report = separated.path, separated.compute
    except Exception as exc:  # noqa: BLE001 - 失败原因必须原样带出，不静默换档
        message = f"清洗失败：{type(exc).__name__}: {exc}"
        context.job_store.mark_failed(job_id, message)
        raise RpcDomainError(_ERR_TTS_CLEAN, message) from exc
    context.job_store.set_compute(job_id, [report.to_dict()])
    context.job_store.mark_completed(job_id)
    quality = reference_qc.inspect_reference(out)
    return {
        "job_id": job_id,
        "path": str(out),
        "compute": report.to_dict(),
        "quality": {
            "grade": quality.grade,
            "metrics": quality.metrics,
            "reasons": list(quality.reasons),
            "suggestions": list(quality.suggestions),
        },
    }


def preview(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """用指定（缺省取当前生效）引擎+音色合成一句短句，返回本机音频路径。

    失败一律抛 `RpcDomainError` 并带上原因——包括「换个引擎就能出声」的那几种：
    出声的若不是用户选的那件，比不出声更糟。
    """
    engine = str(params.get("engine") or context.settings.get("tts.engine") or "").strip()
    if engine not in factory.supported():
        raise RpcDomainError(
            _ERR_TTS_PARAM,
            f"配音引擎「{engine or '未指定'}」未接入合成工厂，不能试听"
            "（储备资产即便下载也还不能生效）",
        )
    text = str(params.get("text") or PREVIEW_TEXT).strip()
    if text == "":
        raise RpcDomainError(_ERR_TTS_PARAM, "试听文案不能为空")
    if len(text) > MAX_PREVIEW_CHARS:
        raise RpcDomainError(
            _ERR_TTS_PARAM,
            f"试听文案限 {MAX_PREVIEW_CHARS} 字以内（当前 {len(text)} 字）——长文请走出片流程",
        )
    models_dir = context.data_dir / "models"
    profile = _profile_param(context, params)
    voice, engine = _resolve_choice(context, engine, params, models_dir, profile=profile)
    profile_tag = voice_chain.tag_of(profile)
    # 试听是「这件资产真的出声了」的最便宜证据（几秒 vs 出一次片半小时）：
    # 成败都记账，界面上的「就绪」才有东西可指。
    try:
        path, report = _preview_audio(
            context, engine, voice, text, models_dir, profile_tag=profile_tag
        )
        duration = audio_duration_s(path)
        if duration <= 0:
            raise RpcDomainError(
                _ERR_TTS_SYNTH, f"试听音频时长无效（{duration:.2f}s）：{path}（换个音色再试）"
            )
    except Exception as exc:
        run_ledger.record(
            context.data_dir, engine, ok=False, note=f"{type(exc).__name__}: {exc}"
        )
        raise
    run_ledger.record(context.data_dir, engine, ok=True)
    result: dict[str, Any] = {
        "path": str(path),
        "duration_s": round(duration, 3),
        "engine": engine,
        "voice": voice,
        "text": text,
        "compute": report.to_dict() if report is not None else None,
        # 回执要说清「这次到底是不是按卡出的声」：前端据此显示卡名而不是引擎默认名
        "voice_profile_id": str((profile or {}).get("id") or ""),
    }
    quality = _reference_quality(engine, voice)
    if quality is not None:
        result["reference_quality"] = quality
    return result


def _reference_quality(engine: str, voice: str) -> dict[str, Any] | None:
    """B6：克隆引擎且 voice 是存在的文件时才附参考音频质检报告。

    附加字段，不阻断不报错：质检是报告不是门禁（poor 也照常合成返回 path，
    用户在试听时看到「这段参考质量差+为什么+怎么补救」，而不是出片后听出来）。
    result 的 schema 无 additionalProperties:false，contract_sync 只钉 required
    集合与方法名单——附加字段属开放集，不动 protocol/*（禁碰）也合法。
    """
    if engine not in ("indextts2", "audiocpp"):
        return None  # 固定音色表引擎（edge/kokoro）没有参考音频这一说
    ref = Path(voice)
    if voice == "" or not ref.is_file():
        return None  # 不是文件路径无从质检；合成失败自有报错，这里不替引擎判死
    quality = reference_qc.inspect_reference(ref)
    return {
        "grade": quality.grade,
        "reasons": list(quality.reasons),
        "suggestions": list(quality.suggestions),
    }


def _resolve_voice(
    context: AppContext, engine: str, params: dict[str, Any], models_dir: Path
) -> str:
    """音色取用顺序与出片一致：显式参数 → 该引擎的音色键 → 升级前的全局键。

    有 `profile_id` 时改走 `voice_chain.resolve`（显式 → 卡 → 引擎键 → 旧全局键），
    卡与引擎/语种不符直接报错——试听听到的必须是「用这张卡出片会听到的那把嗓子」。
    """
    profile = _profile_param(context, params)
    voice, _engine = _resolve_choice(context, engine, params, models_dir, profile=profile)
    return voice


def _profile_param(context: AppContext, params: dict[str, Any]) -> dict[str, Any] | None:
    """`profile_id` → 音色卡行。空串/缺省 = 不指定（旧三级回退）。"""
    profile_id = str(params.get("profile_id") or "").strip()
    if not profile_id:
        return None
    profile = profiles_repo.get(context.conn, profile_id)
    if profile is None:
        raise RpcDomainError(_ERR_VOICE_NOT_FOUND, f"没有这张音色: {profile_id}")
    return profile


def _resolve_choice(
    context: AppContext,
    engine: str,
    params: dict[str, Any],
    models_dir: Path,
    *,
    profile: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """返回 (voice, 实际引擎)。卡自带引擎时以卡为准（试听不替用户换嗓子）。

    `profile` 不传时按 `params.profile_id` 自己取——调用方（试听/长文工具/单测）
    都只给参数 dict，不必各自再翻译一遍「卡不存在」。
    """
    if profile is None:
        profile = _profile_param(context, params)
    try:
        choice = voice_chain.resolve(
            engine=engine,
            settings=context.settings,
            profile=profile,
            explicit=str(params.get("voice") or "").strip(),
            allow_engine_override=profile is not None,
        )
    except voice_chain.VoiceUnavailable as exc:
        raise RpcDomainError(_ERR_VOICE_UNAVAILABLE, str(exc)) from exc
    used = choice.engine or engine
    _assert_model_present(used, models_dir)
    _assert_voice_honest(used, choice.voice, models_dir)
    return choice.voice, used


def _assert_model_present(engine: str, models_dir: Path) -> None:
    try:
        path = factory.model_dir(models_dir, engine)
    except ValueError:
        return  # model_dir 对云端引擎抛的就是这句：没有本地模型这一说
    if not path.is_dir():
        raise RpcDomainError(
            _ERR_TTS_PARAM,
            f"「{engine}」的模型未下载：{path}（在引擎中心的资产库里下载或手动放置后再试听）",
        )


def _assert_voice_honest(engine: str, voice: str, models_dir: Path) -> None:
    if engine == "edge" and not voice.startswith("zh-"):
        raise RpcDomainError(
            _ERR_TTS_PARAM,
            f"Edge 没有音色「{voice or '未指定'}」——引擎会静默改用 {DEFAULT_VOICE}，"
            "那样听到的不是你要选的那把嗓子",
        )
    if engine == "kokoro":
        pt = factory.model_dir(models_dir, "kokoro") / "voices" / f"{voice}.pt"
        if not pt.is_file():
            raise RpcDomainError(
                _ERR_TTS_PARAM,
                f"Kokoro 没有音色「{voice or '未指定'}」（{pt.name} 不在模型的 voices/ 里）"
                "——引擎会静默改用 zf_001，那已经不是你在挑的音色",
            )


def _preview_audio(
    context: AppContext,
    engine: str,
    voice: str,
    text: str,
    models_dir: Path,
    *,
    profile_tag: str = "",
) -> tuple[Path, ComputeReport | None]:
    """内容寻址：engine/voice/text/device/model/音色卡 全进哈希，参数各异不互相冒充缓存。"""
    root = context.work_dir / _PREVIEW_DIR
    root.mkdir(parents=True, exist_ok=True)
    device = str(context.settings.get("tts.device") or "auto")
    # 模型名同样取自设置（云端配置启用时由 engine_configs 镜像写入）：漏了它
    # 等于让工厂的默认值替业主选模型——选的是 v3、试听的却是 v2
    model = str(context.settings.get("tts.model", ""))
    # 云端引擎的服务身份是 api_key（换账号/轮换密钥 = 换服务，P1-10 邻域实测
    # 口径）：键里不身份化，旧音频会冒充新服务的结果。明文不进文件名——只进
    # 哈希；本地引擎该键常态为空，缓存键不变。
    api_key = str(context.settings.get("tts.api_key", ""))
    # 兼容端点 TTS 的服务地址：同一 Key 指向不同端点 = 不同服务，键与构造都要带上
    base_url = str(context.settings.get("tts.base_url", ""))
    key = _content_key(
        engine,
        voice,
        text,
        device,
        model,
        api_key=api_key,
        base_url=base_url,
        profile=profile_tag,
    )
    cached = _find_cached(root, key)
    if cached is not None:
        return cached, _cached_compute(cached)
    return _synthesize(
        engine,
        voice,
        text,
        models_dir,
        root,
        key,
        api_key=api_key,
        model=model,
        base_url=base_url,
        device=device,
        data_dir=context.data_dir,
    )


def _content_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
    profile: str = "",
) -> str:
    """试听缓存键：与长文工具/导出共用同一套不可逆服务身份。"""
    return preview_key(engine, voice, text, device, model, api_key, base_url, profile)


_AUDIO_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".ogg", ".m4a"})


def _find_cached(root: Path, key: str) -> Path | None:
    """扩展名按探到的容器定，所以只能按前缀找；同名多条取字典序首条，保证可复现。"""
    hits = sorted(
        path
        for path in root.glob(f"{key}.*")
        if path.suffix.lower() in _AUDIO_SUFFIXES and _has_audio(path)
    )
    return hits[0] if hits else None


def _has_audio(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _sidecar_path(audio: Path) -> Path:
    return audio.with_name(audio.name + ".compute.json")


def _write_compute_sidecar(audio: Path, report: ComputeReport | None) -> None:
    """缓存命中的试听也要能说清“这段是谁在哪算的”：回执与音频同生共死。"""
    if report is None:
        return
    # sidecar 是说明性元数据，写不进去不影响试听
    with contextlib.suppress(OSError):
        _sidecar_path(audio).write_text(
            json.dumps(report.to_dict(), ensure_ascii=False), encoding="utf-8"
        )


def _cached_compute(audio: Path) -> ComputeReport | None:
    """读 sidecar；缺失/损坏一律返回 None——未知不等于 CPU，不许猜一个填上。"""
    try:
        data = json.loads(_sidecar_path(audio).read_text(encoding="utf-8"))
        report = ComputeReport(**data)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return replace(report, reason="缓存命中")


def _synthesize(
    engine: str,
    voice: str,
    text: str,
    models_dir: Path,
    root: Path,
    key: str,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    device: str = "auto",
    data_dir: Path | None = None,
) -> tuple[Path, ComputeReport | None]:
    """先写临时名、成功后按真实容器原子搬正：半途失败的残留不能被下次当成缓存播出去。

    产物以引擎**返回的路径**为准，不是临时名：云端引擎按 out_path 的扩展名决定落盘
    格式（要 .mp3 它就在旁边写一个 .wav 并返回那条），只认临时名会判「空文件」而
    每次试听都失败，还在缓存目录里留下一堆孤儿。
    """
    staging = root / f"{key}.{uuid.uuid4().hex}.mp3"
    produced = staging
    try:
        synthesizer = create_tts(
            engine,
            models_dir,
            api_key=api_key,
            model=model,
            base_url=base_url,
            device=device,
            data_dir=data_dir,
        )
        produced = synthesizer.synthesize(text, voice, staging)
        if not _has_audio(produced):
            raise RuntimeError("引擎返回了空文件（0 字节），没有任何声音可播")
        path = root / f"{key}.{_extension_of(produced)}"
        os.replace(produced, path)
        report = synthesizer.compute() if hasattr(synthesizer, "compute") else None
        _write_compute_sidecar(path, report)
    except Exception as exc:  # noqa: BLE001 - 失败原因必须原样带出，且不换个引擎重试
        raise RpcDomainError(
            _ERR_TTS_SYNTH, f"试听合成失败（引擎={engine}）：{type(exc).__name__}: {exc}"
        ) from exc
    finally:
        staging.unlink(missing_ok=True)
        if produced != staging:
            produced.unlink(missing_ok=True)  # 成功时已被搬走，这里只收失败残留
    return path, report


def _extension_of(path: Path) -> str:
    """格式名要拼进文件名：只留字母数字，探测失败也要有个能用的小写扩展名。"""
    token = audio_container(path).split(",")[0]
    return "".join(char for char in token if char.isalnum()).lower() or "audio"
