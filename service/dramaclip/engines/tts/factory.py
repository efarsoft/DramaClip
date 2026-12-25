"""TTS 引擎工厂（按 settings tts.engine 实例化）。

``supported()`` 与 ``create()`` 共用 ``_MODEL_DIRS`` 这一张表：模型清单里的
「引擎已接入」判据（``registry.engine_ready``）读的就是这里。任何一处再单独维护一份
名单，「就绪」就会退回成猜的——旧版引擎卡把某个引擎写死成 ``ok: true`` 正是这么来的。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.tts.base import EngineCaps, TtsEngine
from dramaclip.infra.dashscope_endpoint import is_dashscope_native

# 引擎 → 模型子目录（相对 models_dir）；None = 云端引擎，不需要本地模型。
_MODEL_DIRS: dict[str, Path | None] = {
    "edge": None,
    "cosyvoice_cloud": None,
    "openai_compat": None,
    "audiocpp": Path("tts") / "audiocpp",
}

# 旧引擎/模型家族名 → 工厂引擎名。
# 统一运行时（audio.cpp）把多个本地 TTS 家族收进同一个工厂引擎：``kokoro``、
# ``index_tts2`` 这些是 ``audiocpp`` 内部按音色 payload 自动选择的**模型家族**，
# 不是可独立实例化的引擎。但旧音色卡的 ``engine`` 字段与旧 ``tts.engine`` 设置里
# 仍可能写着家族名（甚至旧云端 id ``dashscope``）；在工厂校验/实例化前归一，
# 否则试听会被「未接入合成工厂」误拦。归一不换嗓子：具体模型家族由 voice 内容
# （预置音色名 vs 参考音频路径）在 audiocpp 引擎内部判定，payload 原样透传。
_ENGINE_ALIASES: dict[str, str] = {
    "kokoro": "audiocpp",
    "kokoro_tts": "audiocpp",
    "indextts2": "audiocpp",
    "index_tts2": "audiocpp",
    "qwen3tts": "audiocpp",
    "qwen3_tts": "audiocpp",
    "cosyvoice3": "audiocpp",
    "ming3tts": "audiocpp",
    "ming3_tts": "audiocpp",
    "voxcpm2": "audiocpp",
    "moss_tts_local": "audiocpp",
    "fireredtts3": "audiocpp",
    # 百炼 TTS 的旧工厂 id（注意与 ASR 的 ``dashscope_cloud`` 是不同命名空间，
    # 这里精确匹配，不会波及后者）。
    "dashscope": "cosyvoice_cloud",
}


def canonical_engine(engine: str | None) -> str:
    """把旧家族/旧引擎 id 归一到当前工厂 id；未知值原样返回（交由 supported 拒绝）。"""
    name = str(engine or "").strip()
    return _ENGINE_ALIASES.get(name, name)


def model_for_settings(settings: Any, engine: str | None = None) -> str:
    """当前 TTS 引擎该带的模型名：本地 audio.cpp 取候选 id（tts.audiocpp_model），云端取 tts.model。

    选引擎又不选模型，等于让默认值替所选引擎兜底：本地 `tts.audiocpp_model`
    就是「选为生效」落账的键。
    """
    name = canonical_engine(
        str(engine).strip() if engine is not None else settings.get("tts.engine")
    )
    if name == "audiocpp":
        return str(settings.get("tts.audiocpp_model", "") or "")
    if name in ("", "auto"):
        return str(
            settings.get("tts.audiocpp_model", "")
            or settings.get("tts.model", "")
            or ""
        )
    return str(settings.get("tts.model", "") or "")


def supported() -> frozenset[str]:
    """本工厂真能实例化出来的引擎名。"""
    return frozenset(_MODEL_DIRS)


def model_dir(models_dir: Path, engine: str) -> Path:
    """引擎实际加载模型的目录——与 registry 里该引擎登记项的 placement 必须是同一个地方。

    没有默认引擎：默认值等于替调用方回答「用哪个引擎」，漏传参数会安静地读错目录。
    """
    engine = canonical_engine(engine)
    relative = _MODEL_DIRS[engine]
    if relative is None:
        raise ValueError(f"{engine} 是云端引擎，没有本地模型目录")
    return models_dir / relative


def cloud_engine_for_endpoint(base_url: str) -> str:
    """tts_cloud 配置的端点形态 → 引擎名（镜像/连通测试/出片三处共用的单一判据）。

    百炼原生地址（含留空）= cosyvoice_cloud；其余地址 = OpenAI 兼容端点
    （openai_compat，/v1/audio/speech）。地址既是服务地址也是形态开关——
    「一处定义，三处引用」：改判定不许可只改镜像或只改测试。
    """
    return "cosyvoice_cloud" if is_dashscope_native(base_url) else "openai_compat"


def create(
    engine: str,
    models_dir: Path | None = None,
    *,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    device: str = "auto",
    data_dir: Path | None = None,
) -> TtsEngine:
    from dramaclip.engines.tts.pause import PauseTagEngine

    engine = canonical_engine(engine)
    return PauseTagEngine(
        _create_engine(
            engine,
            models_dir,
            api_key=api_key,
            model=model,
            base_url=base_url,
            device=device,
            data_dir=data_dir,
        )
    )


def _create_engine(
    engine: str,
    models_dir: Path | None = None,
    *,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    device: str = "auto",
    data_dir: Path | None = None,
) -> TtsEngine:
    device = _resolve_device(engine, device, data_dir)
    if engine == "edge":
        from dramaclip.engines.tts.engines.edge import EdgeTtsEngine

        return EdgeTtsEngine()
    if engine == "cosyvoice_cloud":
        from dramaclip.engines.tts.engines.dashscope import DashscopeCosyVoiceEngine

        return DashscopeCosyVoiceEngine(
            api_key=api_key, model=model or "cosyvoice-v2", base_url=base_url
        )
    if engine == "openai_compat":
        from dramaclip.engines.tts.engines.openai_compat import OpenaiCompatTtsEngine

        return OpenaiCompatTtsEngine(api_key=api_key, model=model, base_url=base_url)
    if engine == "audiocpp":
        from dramaclip.engines.tts.engines.audiocpp import AudiocppEngine

        return AudiocppEngine(
            _local_dir(engine, models_dir),
            device=device,
            data_dir=data_dir,
            model=model,
        )
    available = " / ".join(sorted(supported()))
    raise ValueError(f"未知 TTS 引擎: {engine}（可用: {available}）")


def capabilities(
    engine: str, models_dir: Path | None = None, data_dir: Path | None = None
) -> EngineCaps:
    """探测单个引擎的能力声明：任何探测异常都收进 reason，绝不向外抛。

    「单引擎探测炸了不许拖垮整体」——引擎卡列表逐个调这里，一个引擎缺依赖
    或探测代码有 bug，其余引擎的卡照常亮。构造失败（缺 models_dir、未知引擎）
    同样按不可用回答，因为那本来就是「这台机器上现在用不了」的一种。

    显式 cuda 撞上不可用的 cap 时，`ComputeUnavailableError` 落进这个 try/except，
    变成卡上的 reason 而不是炸掉整页——判据与 `create()` 同一份（`device_resolve`）。
    """
    try:
        return create(engine, models_dir, data_dir=data_dir).capabilities()
    except Exception as exc:  # noqa: BLE001 - 探测失败是一条诚实结果，不是异常
        return EngineCaps(available=False, reason=f"能力探测失败：{type(exc).__name__}: {exc}")


def _resolve_device(engine: str, device: str, data_dir: Path | None) -> str:
    """TTS 侧设备意图原样透传：audio.cpp 自己按二进制与显卡选后端。"""
    _ = (engine, data_dir)
    return device


def _local_dir(engine: str, models_dir: Path | None) -> Path:
    if models_dir is None:
        raise ValueError(f"{engine} 引擎需要 models_dir")
    return model_dir(models_dir, engine)
