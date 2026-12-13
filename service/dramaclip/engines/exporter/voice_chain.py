"""旁白人声统一链：highpass → 250Hz 轻减 → 轻压缩（0.2.8 E3）。

为什么挂在混音层、不进合成层：TTS 干音已经过 `level_fix` 拉平到 −13 LUFS，但音色
质感（闷/亮、齿音、厚度）随引擎与音色卡变。这条链统一旁白的「底色」，而**段缓存
（合成出来的 wav）不动**——进合成侧等于把全库缓存作废，而且同一句换个开关就对不上。
挂在段级混音里的第二个好处：只影响导出，试听与缓存都不受影响，关掉即回到旧音频。

参数只有这一处：改数字要重听 8 段真机 A/B（方案 §10「人声链改坏听感」）。
`highpass` 去 70Hz 以下的隆隆声；250Hz 轻减 2dB 是「闷」的主要频段；压缩把旁白
动态收一档，让连续解说与短句之间不再忽大忽小——后面 Phase C 整片 loudnorm 再统一
落 −14 LUFS，所以这里不做 makeup gain，免得先抬响再被压回去。
"""

from __future__ import annotations

import logging

from dramaclip.infra import config

_LOGGER = logging.getLogger(__name__)

SETTINGS_KEY = "audio.voice_chain"

# 频段与动态参数：见模块 docstring 的选定依据，别按单段听感改单值。
_HIGHPASS_HZ = 70
_MUD_HZ = 250
_MUD_Q = 1.0
_MUD_GAIN_DB = -2.0
# acompressor 只收线性阈值（0~1），换算在这里做一次，免得命令行里出现另一个口径
_COMPRESSOR_THRESHOLD_DB = -18.0
_COMPRESSOR_RATIO = 2.5
_COMPRESSOR_ATTACK_MS = 10
_COMPRESSOR_RELEASE_MS = 150


def chain_filter() -> str:
    """人声链的滤镜串——生产的唯一一处构造（探针与测试都读它）。"""
    threshold = 10 ** (_COMPRESSOR_THRESHOLD_DB / 20.0)
    return (
        f"highpass=f={_HIGHPASS_HZ},"
        f"equalizer=f={_MUD_HZ}:t=q:w={_MUD_Q:g}:g={_MUD_GAIN_DB:g},"
        f"acompressor=threshold={threshold:.5f}:ratio={_COMPRESSOR_RATIO:g}"
        f":attack={_COMPRESSOR_ATTACK_MS}:release={_COMPRESSOR_RELEASE_MS}"
    )


def enabled(settings: dict[str, str]) -> bool:
    """设置页开关（默认开）：读不到键即默认，坏了也按默认走——它是增强项，不挡出片。"""
    return config.get_bool(settings, SETTINGS_KEY)


def describe(settings: dict[str, str]) -> str:
    """导出一行留痕：事后对账「这条片到底过没过人声链」。"""
    if not enabled(settings):
        return "人声统一链：关（旁白按合成原样混入）"
    return (
        f"人声统一链：开（highpass {_HIGHPASS_HZ}Hz / {_MUD_HZ}Hz {_MUD_GAIN_DB:g}dB"
        f" / 压缩 {_COMPRESSOR_THRESHOLD_DB:g}dB {_COMPRESSOR_RATIO:g}:1）"
    )
