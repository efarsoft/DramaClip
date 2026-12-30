"""口播语速的单一真相源：提示词教模型的、选段表给的、门禁算的，必须是同一个数。

**为什么单独一个模块**：0.2.7 实测稿（flow_1210_095551）里提示词写「按每秒约四个字」，
门禁 `estimate_duration` 用 3.4 字/秒——系统性超窗约 18%，模型照着教的话写，
每一句都在被自己的门禁判超窗。现在把常数与换算都收在这里：

- `CHARS_PER_SECOND` 供提示词文本引用（写进 prompt 的数字从这里取）；
- `estimate_duration(text)` 供门禁与铺轴算时长；
- `char_budget(duration_s)` 供选段表给每段「≤N 字」，与门禁同口径、反向同源，
  不会出现「表里说能写 16 字、门禁按 14 字算」这种自相矛盾。

放在 narration 包内且不 import 任何重模块：candidates / scriptwriter / flow_writer
都能引，不会绕出循环依赖。
"""

from __future__ import annotations

# 语速常数：不是行业口径，是量出来的（探针 scratch/_speed_probe.py，IndexTTS-2.5；
# 参考音 data/voices 默认自动参考音，14/36/63 字三档默认定速分别为
# 3.34 / 3.78 / 3.30 字/秒，合起来 3.45）。旧值 4.2 取自「约 250 字/分钟」的常识，
# 实际比它慢 ~20%——按窗口写字时这一笔就是把旁白写长，念到一半被止损改写或弃段。
# 取 3.4 而不是 3.45：宁可少写一句，也不要念不完。
CHARS_PER_SECOND = 3.4
MIN_DURATION_S = 1.0
# 字数上限的下限：再短的窗口也给够写一个短句（8 字约 2.4s），否则模型只能写「他走了。」
MIN_CHAR_BUDGET = 8
# 原声窗越界判定余量（秒）：段尾正好等于源长必须是绿的（end 与源长按 3 位小数入库，
# 素材帧栅格更粗）。layout / feasibility / modes_w5 / scene_selection 共用一份。
SOURCE_FIT_TOL_S = 0.05


def estimate_duration(text: str) -> float:
    """按文案字数估算 TTS 时长（合成后以实际音频时长回填）。"""
    return max(MIN_DURATION_S, round(len(text) / CHARS_PER_SECOND, 2))


def char_budget(duration_s: float) -> int:
    """一段画面装得下的口播字数上限（含标点，与 estimate_duration 严格互逆）。

    取整用「向下」，宁可让模型少写一个字，也不要它写满后被判超窗；
    下限 MIN_CHAR_BUDGET 保证极短窗也有一句可写。
    """
    return max(MIN_CHAR_BUDGET, int(duration_s * CHARS_PER_SECOND))
