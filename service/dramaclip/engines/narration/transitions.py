"""按跳距给时间轴赋转场：连续镜头切、换场浅淡、跨集入黑。"""

from __future__ import annotations

from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.engines.subtitle.emotion_matcher import match_emotion

_NEIGHBOR_CUT_S = 1.0
#: 同集两处 fade 之间的最短间隔（秒）：淡得太密等于一直在闪，间隔内后一处降为硬切。
_MIN_FADE_SPACING_S = 2.0


def apply(plan: PlanData, *, prefer_cuts: frozenset[int] = frozenset()) -> PlanData:
    """给方案时间轴打好转场标记，并给未盖章的旁白段盖上情绪。

    ``prefer_cuts``：编排层判定「接缝正落在镜头切点上」的段下标——画面在那里
    本来就换镜头，硬切比叠淡干净；其余接缝照跳距规则赋值。
    """
    return plan.model_copy(
        update={"timeline": _stamp_emotions(assign_transitions(plan.timeline, prefer_cuts))}
    )


def _stamp_emotions(segments: list[TimelineSegment]) -> list[TimelineSegment]:
    out: list[TimelineSegment] = []
    for segment in segments:
        if segment.emotion_label or not segment.subtitle_text:
            out.append(segment)
            continue
        out.append(
            segment.model_copy(update={"emotion_label": match_emotion(segment.subtitle_text)})
        )
    return out


def assign_transitions(
    segments: list[TimelineSegment], prefer_cuts: frozenset[int] = frozenset()
) -> list[TimelineSegment]:
    """片头钩子保持切；同集 <1s 贴着切；同集换场 fade；跨集 black。flash 不再赋。

    prefer_cuts 命中且同集的接缝一律 cut：剪口已在换镜头处，fade 是糊上第二次变化。
    同集里两处 fade 落点相距不足 _MIN_FADE_SPACING_S 时后一处降为 cut：
    淡得太密在观感上就是来回闪，密度交给硬切扛。
    """
    out: list[TimelineSegment] = []
    last_fade: tuple[str, float] | None = None
    for index, segment in enumerate(segments):
        if index == 0:
            kind: str = "cut"
        else:
            prev = segments[index - 1]
            if segment.episode_id != prev.episode_id:
                kind = "black"
                last_fade = None
            elif index in prefer_cuts:
                kind = "cut"
            else:
                gap = segment.start - prev.end
                kind = "cut" if 0.0 <= gap < _NEIGHBOR_CUT_S else "fade"
                if (
                    kind == "fade"
                    and last_fade is not None
                    and last_fade[0] == segment.episode_id
                    and segment.start - last_fade[1] < _MIN_FADE_SPACING_S
                ):
                    kind = "cut"
        if kind == "fade":
            last_fade = (segment.episode_id, segment.start)
        out.append(segment.model_copy(update={"transition": kind}))
    return out
