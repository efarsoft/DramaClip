"""转场音效的事件规划（0.2.8 E2）：只算「在哪一秒响哪一种」，不碰音频。

三个位置，一个都不多：

- **open**：开场第一段起点后 `OPEN_AT_S`——压在人声第一个字之前，给片子一个
  起手；落在 0 会被容器 priming 吃掉半截。
- **cta**：最后一段（收尾的旁白/CTA）起点——那一声「叮」是「重点来了」的听感标记。
- **cue**：E1 分情绪床的每个切换点（不含第一个 cue，它等于开场）——换情绪时
  一次「呼」，把换曲的接缝盖掉。

防堆叠：任意两个事件的间隔小于 `SFX_MIN_GAP_S` 只留先到的那个；同一种音在
1.2 秒内连响两下会明显像故障而不是设计。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: 开场音效的入点：留 0.15s 给容器/编码器的起始 priming。
OPEN_AT_S = 0.15
#: 两个音效的最小间隔（秒）。素材本身 1.2–1.4s，间隔小于一条素材长就会叠成一团。
SFX_MIN_GAP_S = 1.2
#: 离片尾不足这个距离的事件直接丢：音效被切一半比不响更难受。
_TAIL_GUARD_S = 0.5


@dataclass(frozen=True)
class SfxEvent:
    kind: str
    at_s: float


def _accept(accepted: list[SfxEvent], event: SfxEvent, min_gap: float) -> None:
    if all(abs(event.at_s - other.at_s) >= min_gap for other in accepted):
        accepted.append(event)


def plan_events(
    segment_starts: Sequence[float],
    cue_starts: Sequence[float],
    film_duration: float,
    *,
    open_at: float = OPEN_AT_S,
    min_gap: float = SFX_MIN_GAP_S,
) -> list[SfxEvent]:
    """按「开场 → CTA → cue 切换」的优先级挑事件，返回按时间排好的列表。

    优先级不是时间顺序：冲突时留开场/CTA，丢 cue——换情绪的接缝少一声「呼」
    只是少了点味道，金句少了「叮」等于漏了设计意图。
    """
    limit = film_duration - _TAIL_GUARD_S
    accepted: list[SfxEvent] = []
    if open_at < limit:
        accepted.append(SfxEvent("open", round(open_at, 3)))
    if segment_starts:
        cta = round(float(segment_starts[-1]), 3)
        if cta < limit:
            _accept(accepted, SfxEvent("cta", cta), min_gap)
    for raw in cue_starts:
        at = round(float(raw), 3)
        if at < limit:
            _accept(accepted, SfxEvent("cue", at), min_gap)
    return sorted(accepted, key=lambda event: event.at_s)
