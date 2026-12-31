"""云端 TTS 音色与模型代际裁决。

百炼不同模型的系统音色互不通用，且旧版本设置里的全局 ``tts.voice`` 可能是
Kokoro 音色、本地参考音频路径或 Edge 音色。这里只做两类确定性判断：

1. 旧全局值明显属于另一个引擎时，不允许跨引擎继承到百炼；
2. 已知系统音色与当前模型代际不匹配时，回落到该代际默认值/空值。

用户显式填写的克隆/设计音色 ID 无法靠命名穷举，必须原样保留，由服务商返回
准确错误，不能被本地猜测静默替换。
"""

from __future__ import annotations

from pathlib import Path

CLOUD_TTS_ENGINES = frozenset({"cosyvoice_cloud", "openai_compat"})

_AUDIO_FILE_SUFFIXES = frozenset({".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg"})
_LOCAL_PRESET_PREFIXES = ("zf_", "zm_")

# Qwen-Audio 3.0 文档中不带 _v3.6 后缀的系统音色。
_QWEN30_UNVERSIONED = frozenset(
    {
        "longanlingxin",
        "longanlufeng",
        "longanfengyue",
        "longanyuanfei",
        "longanlingxi",
        "longanxiaoxin",
    }
)

# CosyVoice v3 文档中不带 _v3 后缀的历史/标杆音色。
_COSY3_UNVERSIONED = frozenset({"longanyang", "longanhuan"})

# Qwen-TTS（qwen3-tts）使用独立的首字母大写音色名，与 qwen-audio 长 ID 体系不同。
_QWEN3_VOICES = frozenset(
    {
        "Cherry",
        "Serena",
        "Ethan",
        "Chelsie",
        "Momo",
        "Vivian",
        "Moon",
        "Maia",
        "Kai",
        "Nofish",
        "Bella",
        "Jennifer",
        "Ryan",
        "Katerina",
        "Aiden",
        "Eldric Sage",
        "Mia",
        "Mochi",
        "Bellona",
        "Vincent",
        "Bunny",
        "Neil",
        "Elias",
        "Arthur",
        "Nini",
        "Seren",
        "Pip",
        "Stella",
        "Bodega",
        "Sonrisa",
        "Alek",
        "Dolce",
        "Sohee",
        "Ono Anna",
        "Lenn",
        "Emilien",
        "Andre",
        "Radio Gol",
        "Jada",
        "Dylan",
        "Li",
        "Marcus",
        "Roy",
        "Peter",
        "Sunny",
        "Eric",
        "Rocky",
        "Kiki",
    }
)


def model_family(model: str) -> str:
    """模型 ID → 音色体系；未知第三方兼容模型返回 unknown。"""
    name = str(model or "").strip().lower()
    if "qwen3-tts" in name or name.startswith("qwen-tts"):
        return "qwen3"
    if "qwen-audio" in name:
        if "3.1" in name:
            return "qwen31"
        return "qwen30"
    if "v3.5" in name:
        return "cosy35"
    if "v3" in name:
        return "cosy3"
    if "v2" in name or "cosyvoice" in name:
        return "cosy2"
    return "unknown"


def default_cloud_voice(model: str) -> str:
    """该模型的安全默认系统音色；v3.5 无系统音色时返回空串。"""
    family = model_family(model)
    if family == "qwen3":
        return "Cherry"
    if family == "qwen31":
        return "longanhuan_v3.1"
    if family == "qwen30":
        return "longanhuan_v3.6"
    if family == "cosy35":
        return ""
    if family == "cosy2":
        return "longxiaochun_v2"
    # cosy3、空模型名（工厂历史默认 cosyvoice-v2 由引擎侧再兜底）和未知百炼
    # CosyVoice 模型沿用 v3 标杆音色；第三方兼容端点不应调用本函数。
    return "longanyang"


# 双人对谈 A 问 B 答的默认男女声部。只登记能确认同代际可用的系统音色；
# v3.5/未知模型可能是复刻 ID 体系，不能伪造一对系统音色。
_DUAL_VOICES: dict[str, tuple[str, str]] = {
    "qwen3": ("Ethan", "Cherry"),
    "qwen31": ("anmingyuan_v3.1", "longanhuan_v3.1"),
    "qwen30": ("longanlufeng", "longanhuan_v3.6"),
    "cosy2": ("longcheng_v2", "longxiaochun_v2"),
    "cosy3": ("longanyang", "longanhuan_v3"),
}


def default_dual_voices(model: str) -> tuple[str, str] | None:
    """返回当前模型代际的 A/B 默认音色；无法安全推断时返回 None。"""
    return _DUAL_VOICES.get(model_family(model))


def _can_replace_with_default_pair(model: str, fallback: str) -> bool:
    """主音色是否适合被双人默认声部接管。

    空值、跨引擎/跨代际污染和同代际系统音色可以交给内置 pair；用户自己的克隆 ID
    无法判断性别，也可能是刻意绑定的项目音色，保留并由上层提示 A/B 同源。
    """
    value = str(fallback or "").strip()
    if not value:
        return True
    if is_foreign_voice_for_engine("cosyvoice_cloud", value):
        return True
    if is_generation_mismatch(model, value):
        return True
    return system_voice_generation(value) == model_family(model)


def resolve_dual_slot_voice(
    engine: str,
    model: str,
    slot: str,
    configured: str,
    fallback: str = "",
) -> str:
    """解析双人 A/B 槽位音色。

    显式槽位优先；未配置时，已知百炼代际的系统主音色可展开成默认男女 pair。
    用户克隆 ID 或未知端点不伪造第二声部，回落主音色并交给同源预检提示。
    """
    engine_name = str(engine or "").strip()
    value = str(configured or "").strip()
    fallback_value = str(fallback or "").strip()
    pair = default_dual_voices(model) if engine_name == "cosyvoice_cloud" else None
    pair_voice = pair[0 if slot == "a" else 1] if pair is not None else ""

    if not value:
        if pair_voice and _can_replace_with_default_pair(model, fallback_value):
            return pair_voice
        return fallback_value

    foreign = is_foreign_voice_for_engine(engine_name, value)
    generation_mismatch = (
        engine_name == "cosyvoice_cloud" and is_generation_mismatch(model, value)
    )
    if foreign or generation_mismatch:
        if pair_voice and _can_replace_with_default_pair(model, fallback_value):
            return pair_voice
        return fallback_value
    return value


def is_local_reference_voice(voice: str) -> bool:
    """识别确定属于本地 TTS 的音色值：Kokoro ID、音频文件路径。"""
    value = str(voice or "").strip()
    if not value:
        return False
    if value.startswith(_LOCAL_PRESET_PREFIXES):
        return True
    suffix = Path(value.split("?", 1)[0]).suffix.lower()
    return suffix in _AUDIO_FILE_SUFFIXES


def is_foreign_voice_for_engine(engine: str, voice: str) -> bool:
    """旧全局音色是否明显不属于当前云端引擎。

    Edge 的 ``*-Neural`` 对本地 audio.cpp 也无意义，但本次只拦截已确认的云端
    跨体系污染；本地引擎仍保留原有路径/文件存在性判断。
    """
    name = str(engine or "").strip()
    value = str(voice or "").strip()
    if not value:
        return False
    if name in CLOUD_TTS_ENGINES:
        return is_local_reference_voice(value) or value.endswith("Neural")
    if name == "edge":
        return is_local_reference_voice(value)
    return False


def system_voice_generation(voice: str) -> str:
    """识别已知百炼系统音色的代际；克隆 ID/未知 ID 返回空串。"""
    value = str(voice or "").strip()
    if not value:
        return ""
    lower = value.lower()
    if lower in {voice.lower() for voice in _QWEN3_VOICES}:
        return "qwen3"
    if lower.startswith("qwen-audio-3.1-") or value.endswith("_v3.1"):
        return "qwen31"
    if (
        lower.startswith("qwen-audio-3.0-")
        or value.endswith("_v3.6")
        or value in _QWEN30_UNVERSIONED
    ):
        return "qwen30"
    if value.endswith("_v2"):
        return "cosy2"
    if value.endswith("_v3") or value in _COSY3_UNVERSIONED:
        return "cosy3"
    return ""


def is_generation_mismatch(model: str, voice: str) -> bool:
    """已知系统音色是否与目标模型代际冲突；用户克隆 ID 不做猜测。"""
    target = model_family(model)
    generation = system_voice_generation(voice)
    if target not in {"qwen3", "qwen30", "qwen31", "cosy2", "cosy3", "cosy35"}:
        return False
    if not generation:
        return False
    if target == "cosy35":
        # v3.5 不支持任何 v2/v3 系统音色。
        return generation in {"cosy2", "cosy3"}
    return generation != target


def legacy_voice_allowed(engine: str, voice: str, model: str = "") -> bool:
    """旧全局 ``tts.voice`` 能否被当前云端引擎继承。"""
    if is_foreign_voice_for_engine(engine, voice):
        return False
    if str(engine or "").strip() != "cosyvoice_cloud":
        return True
    return not is_generation_mismatch(model, voice)


def reconcile_voice(model: str, current: str) -> str:
    """启用/测试云端配置时校正音色；自定义克隆 ID 原样保留。

    返回空串表示该模型没有可自动回落的系统音色（如 v3.5），调用方应提示用户
    填写复刻/设计音色 ID，而不是伪造请求值。
    """
    value = str(current or "").strip()
    fallback = default_cloud_voice(model)
    if not value:
        return fallback
    if is_foreign_voice_for_engine("cosyvoice_cloud", value):
        return fallback
    if is_generation_mismatch(model, value):
        return fallback
    return value
