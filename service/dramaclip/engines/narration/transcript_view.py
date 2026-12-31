"""跨集转写的喂料视野：开头几集整集全量，其余集按剩余预算均匀摘录。

开头集承载人物关系、起因与第一个反转——每集只掏几行，模型看不清谁是谁、
为什么翻脸；整集喂全后再把剩余预算摊给后续各集，兼顾起因可读与全剧覆盖。
摘录与保底口径对模型如实交代（见 transcript_note），不做静默取样。
"""

from __future__ import annotations

from typing import Any

TOTAL_LINE_CAP = 800
EPISODE_LINE_CAP = 80
MIN_LINES_PER_EPISODE = 3
FULL_OPENING_EPISODES = 3


def sampling_quota(
    episode_count: int, *, total_cap: int = TOTAL_LINE_CAP,
    episode_cap: int = EPISODE_LINE_CAP, min_lines_per_episode: int = MIN_LINES_PER_EPISODE,
) -> int:
    """跨集转写的每集摘录配额；紧凑模式可把保底线降到 1。"""
    if episode_count <= 0:
        return 0
    return min(max(total_cap // episode_count, min_lines_per_episode), episode_cap)


def pick_across(segments: list[dict[str, Any]], quota: int) -> list[dict[str, Any]]:
    """单集内跨头尾均匀取 quota 段（必含首段与尾段）。"""
    if quota <= 0 or not segments:
        return []
    last = len(segments) - 1
    if last < quota:  # 配额够整集：一段不丢
        return list(segments)
    if quota == 1:
        return [segments[last]]  # 只能留一段时留集尾（钩子）
    indices = sorted({round(i * last / (quota - 1)) for i in range(quota)})
    return [segments[i] for i in indices]


def view_plan(
    usable: list[dict[str, Any]], *, total_cap: int = TOTAL_LINE_CAP,
    episode_cap: int = EPISODE_LINE_CAP,
    min_lines_per_episode: int = MIN_LINES_PER_EPISODE,
    full_opening: int = FULL_OPENING_EPISODES,
) -> tuple[list[list[dict[str, Any]]], int]:
    """逐集选段：返回 (每集选出的段列表, 整集全量的开头集数)。

    开头集在不挤掉其余集保底行数的前提下整集全量（超长集按 episode_cap 均匀取）；
    其余集均分剩余预算。总行数受 total_cap 约束。
    """
    count = len(usable)
    full = 0
    used = 0
    while full < min(full_opening, count):
        size = min(len(usable[full]["segments"]), episode_cap)
        reserve = min_lines_per_episode * (count - full - 1)
        if used + size + reserve > total_cap:
            break
        used += size
        full += 1
    picks = [
        pick_across(list(usable[index]["segments"]), episode_cap) for index in range(full)
    ]
    rest = count - full
    if rest > 0:
        quota = min(max((total_cap - used) // rest, min_lines_per_episode), episode_cap)
        picks.extend(
            pick_across(list(usable[index]["segments"]), quota)
            for index in range(full, count)
        )
    return picks, full


def transcript_note(
    *, episode_count: int, total_segments: int, quota: int, kept: int,
    full_opening: int = 0,
) -> str:
    """向模型交代看到的是整集全量还是配额摘录；静默取样等于骗模型。"""
    dropped = max(total_segments - kept, 0)
    if dropped == 0:
        return f"\n（共 {episode_count} 集、{total_segments} 段转写，以下即全量逐字。）"
    opening = f"开头 {full_opening} 集为整集全量逐字，其余集" if full_opening else "每集"
    return (
        f"\n（共 {episode_count} 集、{total_segments} 段转写；受上下文预算限制，"
        f"{opening}跨头尾均匀摘录约 {quota} 段、合计 {kept} 段，另有约 {dropped} 段未列出。"
        "每集首尾台词均已保留，中间为等距抽样——"
        "请据此判断全剧故事线、以及各集在高潮曲线上的位置。）"
    )


def view_summary(episode_count: int, *, full_opening: int = FULL_OPENING_EPISODES) -> str:
    """作业日志用的一句话视野摘要。"""
    return (
        f"开头至多 {min(full_opening, max(episode_count, 1))} 集优先整集全量，"
        f"其余每集均匀摘录（总量上界 {TOTAL_LINE_CAP} 行）"
    )
