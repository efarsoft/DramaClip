"""候选段表（S4）：把「选哪几段画面」做成一张可编号的清单，交给编剧按号填词。

**为什么换掉旧契约**：旧链路是「模型先写一句解说 + 附一段引文 → 用 difflib 模糊匹配
把引文锚回时间轴 → `end = start + 估算时长`」。三个坑都在真机里出现过：
引文匹配不到就顺延挪集、估算时长和实测差半句、以及最终铺出来的窗口可能落在
集尾之外。候选段表把顺序倒过来：**先由编排层算出真实存在的段（带集号与起止），
模型只负责「第几号、说什么」**，时间轴直接用候选的真实起止，不再二次推算。

判据（方案 §5.1）：模型输出的每个候选号都对应真实存在的段；无「窗口 0.5s 装 37 字」。

阈值默认 60（业主 2026-12-09 拍板：70 太紧——全职妈妈只剩 11 段；50 太松——出现
57~76 秒长尾段），按项目可在 50~70 调。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import (
    EpisodeMaterial,
    EpisodeScene,
    MaterialByEpisode,
    has_dialogue,
    scene_visual_score,
)
from dramaclip.engines.narration.modes import _RAW_CLIP_VISUAL_W
from dramaclip.engines.narration.pace import char_budget

DEFAULT_MIN_SCORE = 60.0
DEFAULT_MAX_GAP_S = 1.5  # 同集邻接合并：间隙 ≤1.5s 视为连续剧情（与 raw_clip 同口径）
DEFAULT_MAX_SPAN_S = 20.0  # 单段上限：超过就断开，长尾段装不下旁白节奏
MIN_SCORE_FLOOR = 50.0
MIN_SCORE_CEIL = 70.0
_QUOTE_CHARS = 40  # 表格里每段的台词摘要长度：够模型认出剧情，又不塞满上下文


@dataclass(frozen=True)
class Candidate:
    """一个候选段：真实存在、可直接铺进时间轴的一段画面。

    `number` 是给模型引用的编号（1 起、按集号与时间单调递增），也是回读时的唯一凭据：
    模型只许引用这个号，铺轴只用这里的 `episode_id/start/end`。
    """

    number: int
    episode_id: str
    episode_number: int
    start: float
    end: float
    score: float
    scene_count: int
    quote: str = ""

    @property
    def duration_s(self) -> float:
        return round(self.end - self.start, 3)

    @property
    def max_chars(self) -> int:
        """这段画面装得下的口播字数上限（含标点），与门禁 estimate_duration 同源。

        0.2.7 实测稿里表只给时长不给字数，模型自己做除法——4.4s 的窗写了 28 字。
        把除法在这里做完，提示词和门禁就不会各算各的。
        """
        return char_budget(self.duration_s)


def min_score_from_settings(settings: dict[str, str] | None) -> float:
    """`narration.candidates.min_score`（默认 60，夹在 50~70）。

    夹紧而不是报错：阈值是手感参数，写错一位（600）不该让整条方案失败；夹到边界
    后行为可解释，且日志层能看出「被夹过」。
    """
    raw = (settings or {}).get("narration.candidates.min_score", "")
    try:
        value = float(raw) if str(raw).strip() else DEFAULT_MIN_SCORE
    except ValueError:
        return DEFAULT_MIN_SCORE
    return max(MIN_SCORE_FLOOR, min(MIN_SCORE_CEIL, value))


def _quote_of(material: MaterialByEpisode | None, episode_id: str, start: float, end: float) -> str:
    """段内台词摘要：按时间交集取最长一两句，截 `_QUOTE_CHARS`。

    没有台词（动作戏）就返回空串——空串是有效答案（模型据此知道「这段没词可引」），
    不是「没查到」。
    """
    if material is None:
        return ""
    episode = material.get(episode_id)
    if episode is None:
        return ""
    hits = [
        seg.text.strip()
        for seg in episode.asr
        if seg.text.strip() and seg.end > start and seg.start < end
    ]
    joined = " ".join(hits)
    return joined[:_QUOTE_CHARS]


def build_candidates(
    scenes: list[EpisodeScene],
    material: MaterialByEpisode | None = None,
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    max_gap_s: float = DEFAULT_MAX_GAP_S,
    max_span_s: float = DEFAULT_MAX_SPAN_S,
    require_dialogue: bool = False,
) -> list[Candidate]:
    """按「有效分门槛 + 同集邻接合并 + 单段上限」产出候选段表。

    * 有效分 = 冲突分 + 画面加成（与 raw_clip 同口径，无画面轨时加成恒 0）；
    * 只合并**同集**且间隙 ≤`max_gap_s` 的相邻场景，合并后长度不得超 `max_span_s`；
    * 输出按（集号, 起点）单调递增，编号从 1 起——模型引用号即定位，不依赖顺序推理。
    """
    kept: list[EpisodeScene] = [
        scene
        for scene in scenes
        if _effective_score(material, scene) >= min_score
        and (not require_dialogue or has_dialogue(material, scene))
    ]
    kept.sort(key=lambda s: (s.number, s.start))

    blocks: list[list[EpisodeScene]] = []
    for scene in kept:
        block = blocks[-1] if blocks else None
        if block is not None:
            last = block[-1]
            gap = scene.start - last.end
            span = scene.end - block[0].start
            if (
                scene.episode_id == last.episode_id
                and 0.0 <= gap <= max_gap_s
                and span <= max_span_s
            ):
                block.append(scene)
                continue
        blocks.append([scene])

    candidates: list[Candidate] = []
    for index, block in enumerate(blocks, start=1):
        first, last = block[0], block[-1]
        candidates.append(
            Candidate(
                number=index,
                episode_id=first.episode_id,
                episode_number=first.number,
                start=round(first.start, 2),
                end=round(last.end, 2),
                score=round(max(_effective_score(material, s) for s in block), 1),
                scene_count=len(block),
                quote=_quote_of(material, first.episode_id, first.start, last.end),
            )
        )
    return candidates


def _effective_score(material: MaterialByEpisode | None, scene: EpisodeScene) -> float:
    if material is None:
        return float(scene.score)
    return float(scene.score) + (scene_visual_score(material, scene) - 5.0) * _RAW_CLIP_VISUAL_W


def as_table(candidates: list[Candidate]) -> list[dict[str, Any]]:
    """给 LLM 的候选表（普通 dict，直接进 prompt / JSON 协议）。"""
    return [
        {
            "no": item.number,
            "episode": item.episode_number,
            "start": item.start,
            "end": item.end,
            "seconds": item.duration_s,
            "score": item.score,
            "quote": item.quote,
        }
        for item in candidates
    ]


def candidates_from_inputs(
    episode_inputs: list[dict[str, Any]],
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    max_gap_s: float = DEFAULT_MAX_GAP_S,
    max_span_s: float = DEFAULT_MAX_SPAN_S,
) -> list[Candidate]:
    """从编剧入参（`episode_inputs`）直接算候选表：冲突窗 + 台词表都在里面。

    不额外要求调用方先造 `EpisodeScene`/`EpisodeMaterial`——整篇线的入参本来就已经
    带着这两份原料，多铺一层只会多一处会漂的转换。
    """
    scenes: list[EpisodeScene] = []
    material: MaterialByEpisode = {}
    for episode in episode_inputs:
        number = int(episode["number"])
        episode_id = str(episode.get("episode_id") or f"ep{number}")
        for window in episode.get("conflict_scores") or []:
            try:
                scenes.append(
                    EpisodeScene(
                        episode_id=episode_id,
                        number=number,
                        scene_index=int(window.get("scene_index") or 0),
                        start=float(window["start"]),
                        end=float(window["end"]),
                        score=int(float(window["score"])),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        asr = [
            AsrSegment(
                start=float(seg["start"]), end=float(seg["end"]), text=str(seg.get("text") or "")
            )
            for seg in (episode.get("segments") or [])
            if str(seg.get("text") or "").strip()
        ]
        material[episode_id] = EpisodeMaterial(number=number, asr=asr)
    return build_candidates(
        scenes,
        material,
        min_score=min_score,
        max_gap_s=max_gap_s,
        max_span_s=max_span_s,
    )
