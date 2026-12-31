"""写稿提示词的剧情证据索引与跨集人物称谓表。

转写受上下文预算限制，只能按集均匀摘录，分析层标出的冲突/高光窗口与窗口里的
关键原句可能被抽样跳过；人物称呼也只散落在每集台词行之间，跨集看容易把同一
个人写成几种叫法。这里把 `episode_inputs` 里已有的分析结果整理成两块紧凑
证据，供剧本链与整篇线共用：

- 关键时刻索引：每集高分窗口与原句台词，按时间排序；
- 跨集人物与称谓表：台词里出现过的称呼、已有名字的说话人及集号分布。

两块都只是**证据摘录**：谁是谁由读台词的模型判断，模块不改写台词、不推断
人物关系，也不把声纹标签当成名字。
"""

from __future__ import annotations

from typing import Any

#: 每集最多列出的关键窗口数（全局预算更紧时降到 1）。
_MAX_WINDOWS_PER_EPISODE = 2
#: 全部集合计最多列出的关键窗口数（超出时每集至少保留 1 个）。
_MAX_TOTAL_WINDOWS = 120
#: 每个窗口最多带出的原句台词条数与单句、理由截断长度。
_LINES_PER_WINDOW = 2
_LINE_CLIP = 36
_REASON_CLIP = 24
#: 称谓表最多列出的词条数。
_MAX_CAST_TERMS = 16
_MAX_NAMED_SPEAKERS = 12
#: 称呼语境：每个称呼最多带 2 个已命名说话人与 1 句截断原话（让模型自己判断谁是谁）。
_MAX_SPEAKERS_PER_TERM = 2
_CONTEXT_CLIP = 20


def _clock(seconds: float) -> str:
    minutes, secs = divmod(max(int(seconds), 0), 60)
    return f"{minutes:02d}:{secs:02d}"


def _clip(text: str, limit: int) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def _episodes_label(numbers: list[int]) -> str:
    """「[1, 2, 3, 5] → 第1-3、5集」；空表返回空串。"""
    ordered = sorted({int(number) for number in numbers})
    if not ordered:
        return ""
    parts: list[str] = []
    start = previous = ordered[0]
    for number in ordered[1:]:
        if number == previous + 1:
            previous = number
            continue
        parts.append(f"{start}-{previous}" if start != previous else str(start))
        start = previous = number
    parts.append(f"{start}-{previous}" if start != previous else str(start))
    return f"第{'、'.join(parts)}集"


def _window(item: Any, kind: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    try:
        start = float(item["start"])
        end = float(item["end"])
        score = float(item.get("score") or 0.0)
    except (KeyError, TypeError, ValueError):
        return None
    if end <= start or start < 0:
        return None
    return {
        "kind": kind,
        "start": start,
        "end": end,
        "score": score,
        "reason": str(item.get("reason") or "").strip(),
    }


def _top_windows(episode: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    """单集高分窗口：高光与冲突窗口去重后按分取头部，再按时间回排。"""
    candidates: list[dict[str, Any]] = []
    for key, kind in (("highlights", "高光"), ("conflict_scores", "冲突")):
        for item in episode.get(key) or []:
            parsed = _window(item, kind)
            if parsed is not None:
                candidates.append(parsed)
    if not candidates:
        return []
    candidates.sort(key=lambda window: (-window["score"], window["start"]))
    picked: list[dict[str, Any]] = []
    for window in candidates:
        middle = (window["start"] + window["end"]) / 2
        if any(other["start"] <= middle <= other["end"] for other in picked):
            continue
        picked.append(window)
        if len(picked) >= limit:
            break
    return sorted(picked, key=lambda window: window["start"])


def _window_lines(segments: list[Any], start: float, end: float) -> list[str]:
    inside: list[tuple[float, str]] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        try:
            seg_start = float(segment.get("start", 0.0))
            seg_end = float(segment.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        if seg_end <= start or seg_start >= end:
            continue
        text = _clip(str(segment.get("text") or ""), _LINE_CLIP)
        if text:
            inside.append((seg_start, text))
    if len(inside) > _LINES_PER_WINDOW:
        chosen = sorted(inside, key=lambda pair: (-len(pair[1]), pair[0]))[:_LINES_PER_WINDOW]
        inside = sorted(chosen, key=lambda pair: pair[0])
    return [text for _start, text in inside]


def _render_window(window: dict[str, Any], segments: list[Any]) -> str:
    head = (
        f"- {_clock(window['start'])}-{_clock(window['end'])} "
        f"{window['kind']} {window['score']:.1f}"
    )
    reason = _clip(window["reason"], _REASON_CLIP)
    if reason:
        head += f"｜{reason}"
    quotes = _window_lines(segments, window["start"], window["end"])
    if quotes:
        head += "：" + "".join(f"「{quote}」" for quote in quotes)
    return head


def format_evidence_index(episode_inputs: list[dict[str, Any]]) -> str:
    """每集关键时刻索引块；没有任何分析窗口时整块缺席。"""
    candidates = [
        episode for episode in episode_inputs if _top_windows(episode, 1)
    ]
    if not candidates:
        return ""
    quota = max(1, min(_MAX_WINDOWS_PER_EPISODE, _MAX_TOTAL_WINDOWS // len(candidates)))
    blocks: list[str] = []
    for episode in candidates:
        windows = _top_windows(episode, quota)
        number = int(episode.get("number") or 0)
        lines = [f"【第{number}集·关键时刻】"]
        segments = list(episode.get("segments") or [])
        lines.extend(_render_window(window, segments) for window in windows)
        blocks.append("\n".join(lines))
    return (
        "关键时刻索引（分析层标出的冲突/高光窗口，按评分取头部、按时间排列，"
        "时间=该集相对秒；每行带窗口内原句台词，用来定位全剧最重要的镜头与冲突——"
        "写段取材与画面锚点优先围绕它们，但内容仍须与台词一致，不得据此编造事实）：\n"
        + "\n".join(blocks)
    )


def _cast_index(episode_inputs: list[dict[str, Any]]) -> dict[str, set[int]]:
    per_term: dict[str, set[int]] = {}
    for episode in episode_inputs:
        number = int(episode.get("number") or 0)
        for word in episode.get("cast") or ():
            term = str(word).strip()
            if term:
                per_term.setdefault(term, set()).add(number)
    return per_term


def _named_speaker_index(episode_inputs: list[dict[str, Any]]) -> dict[str, set[int]]:
    per_speaker: dict[str, set[int]] = {}
    for episode in episode_inputs:
        number = int(episode.get("number") or 0)
        for segment in episode.get("segments") or []:
            if not isinstance(segment, dict):
                continue
            speaker = str(segment.get("speaker") or "").strip()
            if not speaker or speaker.startswith("角色") or speaker == "未标注":
                continue
            per_speaker.setdefault(speaker, set()).add(number)
    return per_speaker


def _ranked_entries(index: dict[str, set[int]]) -> list[tuple[str, str]]:
    ordered = sorted(index.items(), key=lambda item: (-len(item[1]), min(item[1]), item[0]))
    return [(name, _episodes_label(sorted(episodes))) for name, episodes in ordered]


def _cast_contexts(
    episode_inputs: list[dict[str, Any]], terms: set[str]
) -> dict[str, dict[str, Any]]:
    """每个称呼在台词里的首条语境：已命名说话人 + 截断原句；只是证据摘录。"""
    contexts: dict[str, dict[str, Any]] = {}
    for episode in episode_inputs:
        for segment in episode.get("segments") or []:
            if not isinstance(segment, dict):
                continue
            text = str(segment.get("text") or "")
            speaker = str(segment.get("speaker") or "").strip()
            named = speaker and not speaker.startswith("角色") and speaker != "未标注"
            for term in terms:
                if term not in text:
                    continue
                entry = contexts.setdefault(term, {"speakers": [], "sample": ""})
                if (
                    named
                    and speaker not in entry["speakers"]
                    and len(entry["speakers"]) < _MAX_SPEAKERS_PER_TERM
                ):
                    entry["speakers"].append(speaker)
                if not entry["sample"]:
                    entry["sample"] = _clip(text, _CONTEXT_CLIP)
    return contexts


def _cast_label(term: str, episodes: str, context: dict[str, Any] | None) -> str:
    label = f"{term}（{episodes}"
    if context:
        speakers, sample = context["speakers"], context["sample"]
        if speakers:
            label += f"；{'、'.join(speakers)}说过"
        if sample:
            label += f"「{sample}」"
    return label + "）"


def format_character_table(episode_inputs: list[dict[str, Any]]) -> str:
    """跨集人物与称谓表；没有任何称呼或已命名说话人时整块缺席。"""
    cast_entries = _ranked_entries(_cast_index(episode_inputs))[:_MAX_CAST_TERMS]
    speaker_entries = _ranked_entries(_named_speaker_index(episode_inputs))[
        :_MAX_NAMED_SPEAKERS
    ]
    if not cast_entries and not speaker_entries:
        return ""
    contexts = _cast_contexts(episode_inputs, {name for name, _eps in cast_entries})
    lines = [
        "跨集人物与称谓表（全剧证据汇总；谁是谁按台词判断，不得编造或替人物起名）："
    ]
    if cast_entries:
        lines.append(
            "- 台词里出现过的称呼："
            + "、".join(_cast_label(name, eps, contexts.get(name)) for name, eps in cast_entries)
        )
    if speaker_entries:
        lines.append(
            "- 已有名字的说话人："
            + "、".join(f"{name}（{eps}）" for name, eps in speaker_entries)
        )
    lines.append(
        "- 一致性要求：同一人物全稿只用一种写法——已叫出名字或称呼的人，后文沿用同一叫法，"
        "不要换个称呼或用泛称指同一人；台词里没有的称谓不要发明。"
    )
    return "\n".join(lines)


def script_context_suffix(
    episode_inputs: list[dict[str, Any]],
    visual_block: str = "",
    mute_block: str = "",
) -> str:
    """写稿 user 提示词尾部附图块：证据索引、称谓表、画面轨、哑段画布。

    空块整段缺席，不为占位留空行。
    """
    blocks = (
        format_evidence_index(episode_inputs),
        format_character_table(episode_inputs),
        visual_block,
        mute_block,
    )
    return "".join(f"\n\n{block}" for block in blocks if block)
