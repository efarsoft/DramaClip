"""音色能力口径：参考音色（可克隆）与模型固定音色。

三类发声方式分开看：
- 参考音色（kind=reference）：真源是 seed.wav，由已安装的克隆模型发声，不绑死某一个模型；
- 模型固定音色（preset.local / preset.cloud）：绑定某个模型的固定音色名（Kokoro、Edge、云端预设），
  不支持克隆，也不能拿给克隆模型用；
- 云端实时音色（cloud_live / designed）：本版不出片。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.tts import audiocpp_runtime

KOKORO_FAMILY = "kokoro_tts"
#: 接受参考音频的 audio.cpp 家族；顺序即未选定候选时的默认顺序
CLONE_FAMILIES: tuple[str, ...] = (
    "index_tts2",
    "qwen3_tts",
    "cosyvoice3",
    "ming3_tts",
    "voxcpm2",
    "moss_tts_local",
    "fireredtts3",
    "dots_tts",
)
CLONE_ENGINES = frozenset({"audiocpp"})


def is_reference(profile: dict[str, Any]) -> bool:
    return str(profile.get("kind") or "") == "reference"


def is_fixed_preset(profile: dict[str, Any]) -> bool:
    return str(profile.get("kind") or "").startswith("preset.")


def installed_families(data_dir: Path) -> set[str]:
    """已落盘的 audio.cpp 模型家族（只认 GGUF 真实存在）。"""
    model_dir = data_dir / "models" / "tts" / "audiocpp"
    return set(audiocpp_runtime.discover_models(model_dir).keys())


def profile_issue(
    profile: dict[str, Any],
    *,
    engine: str,
    data_dir: Path | None = None,
) -> str:
    """这张卡在当前引擎/模型下能不能发声；空串=没问题，否则给用户可行动原因。"""
    kind = str(profile.get("kind") or "")
    if kind == "reference":
        if engine not in CLONE_ENGINES:
            return (
                "这张是参考音色（可克隆），需要本地克隆模型发声；"
                f"当前引擎是 {engine or '未指定'}，请改用模型固定音色，或把配音引擎切回本地配音"
            )
        if data_dir is not None:
            installed = installed_families(data_dir)
            if not any(family in installed for family in CLONE_FAMILIES):
                return (
                    "还没安装可克隆的配音模型（如 IndexTTS2 / Qwen3-TTS）："
                    "到引擎中心下载后再用这张参考音色"
                )
        return ""
    if (
        engine == "audiocpp"
        and kind.startswith("preset.")
        and data_dir is not None
        and KOKORO_FAMILY not in installed_families(data_dir)
    ):
        return "这张是 Kokoro 的模型固定音色，但还没下载 Kokoro 模型：到引擎中心下载后再用"
    return ""
