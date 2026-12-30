"""反推报告 v0（Markdown）：所有结论带证据，无证据写「未测」。

报告是 payload 的纯函数，不触 DB、不调模型；阈值与来源都写在登记头里，
每个数字都能回到样本范围与来源档位（spec §2.3 / §7）。
"""

from __future__ import annotations

from typing import Any


def _fmt_t(value: Any) -> str:
    if value is None:
        return "—"
    return f"{float(value):.1f}s"


def _quote(text: Any, limit: int = 60) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    return raw if len(raw) <= limit else raw[:limit] + "…"


def _evidence_line(item: dict[str, Any] | None) -> str:
    if not item:
        return "（无证据）"
    head = f"第{item.get('episode')}集 {_fmt_t(item.get('t'))}"
    text = _quote(item.get("text"))
    source = item.get("source") or "unknown"
    if text:
        return f"{head} [{source}] 「{text}」"
    frame = item.get("frame") or {}
    if frame:
        desc = " / ".join(str(frame[key]) for key in ("scene", "shot", "action") if frame.get(key))
        if desc:
            return f"{head} [{source}] 画面：{desc}"
    return f"{head} [{source}]"


def _header(payload: dict[str, Any]) -> list[str]:
    thresholds = payload.get("thresholds") or {}
    sources = payload.get("sources") or {}
    return [
        "## 登记头",
        "",
        f"- 剧名：{payload.get('title') or '未命名'}",
        f"- 模式：自家剧只读反推（story-understanding），schema={payload.get('schema')}，"
        f"model={payload.get('model')}",
        f"- LLM 调用：{'是' if payload.get('llm_used') else '否（确定性证据抽取）'}",
        f"- 样本范围：已分析 {payload.get('analyzed_episodes')} / 共 "
        f"{payload.get('total_episodes')} 集",
        f"- 转写来源：OCR 对白 {sources.get('dialogue_ocr_episodes', 0)} 集、"
        f"ASR 对白 {sources.get('dialogue_asr_episodes', 0)} 集；"
        f"时间轴 ASR {sources.get('timeline_asr_episodes', 0)} 集、"
        f"OCR {sources.get('timeline_ocr_episodes', 0)} 集",
        f"- 画面证据：visual_track 帧 {sources.get('frames_episodes', 0)} 集；"
        f"场景切分 {sources.get('scenes_episodes', 0)} 集；"
        f"高光 {sources.get('highlights_episodes', 0)} 集；"
        f"冲突分 {sources.get('conflicts_episodes', 0)} 集",
        f"- 阈值：长镜 > {thresholds.get('long_shot_s')}s；末句留白 ≥ "
        f"{thresholds.get('hook_gap_s')}s；开口最低 {thresholds.get('min_speak_seconds')}s",
        "- 口径：对白文本优先 OCR 字幕条，时间轴优先 ASR 段；缺来源标 unknown，不硬估；"
        "所有低置信结论均标「候选」。",
        "",
    ]


def _genre_and_motifs(payload: dict[str, Any]) -> list[str]:
    lines = ["## 题材与母题", ""]
    genre = payload.get("genre") or {}
    if genre.get("kind") == "unknown" or not genre.get("value"):
        lines.append("- 题材：未测（已有分析未产出 episode_analysis.genre）")
    else:
        eps = "、".join(str(no) for no in genre.get("episodes") or [])
        lines.append(
            f"- 题材：{genre['value']}（来源：episode_analysis.genre；集号：{eps}；"
            f"置信度 {genre.get('confidence')}）"
        )
    motifs = payload.get("motifs") or []
    if not motifs:
        lines.append("- 母题候选：无命中（词表未在台词中出现，不做推断）")
    else:
        lines.append("- 母题候选（词表命中，低置信仅进候选）：")
        for motif in motifs:
            eps = "、".join(str(no) for no in motif.get("episodes") or [])
            lines.append(
                f"  - {motif.get('label')}（{motif.get('id')}）：命中 {eps} 集，"
                f"置信度 {motif.get('confidence')}"
            )
            for ev in motif.get("evidence") or []:
                lines.append(
                    f"    - 第{ev.get('episode')}集 {_fmt_t(ev.get('t'))} "
                    f"[{ev.get('source')}] 「{_quote(ev.get('text'))}」"
                    f"（关键词：{ev.get('keyword')}）"
                )
    lines.append("")
    return lines


def _characters(payload: dict[str, Any]) -> list[str]:
    lines = ["## 人物功能位（候选）", ""]
    characters = payload.get("characters") or []
    if not characters:
        lines.append("- 未测：没有任何带说话人归属的 ASR 台词（OCR 字幕不伪造说话人）")
    else:
        lines.append(
            "- 说明：按开口时长排序，仅作候选，不是剧情判断；"
            f"共 {payload.get('characters_total', len(characters))} 人，"
            f"列出前 {len(characters)} 人。"
        )
        for person in characters:
            eps = "、".join(str(no) for no in person.get("episodes") or [])
            lines.append(
                f"- {person.get('canonical')}（{person.get('role')}，候选）："
                f"开口 {person.get('seconds')}s，集号 {eps}，首次 {person.get('first_seen')}"
            )
            for ev in person.get("evidence") or []:
                lines.append(
                    f"  - 第{ev.get('episode')}集 {_fmt_t(ev.get('t'))} "
                    f"[{ev.get('source')}] 「{_quote(ev.get('text'))}」"
                )
    lines.append("")
    return lines


def _beat_line(name: str, beat: dict[str, Any] | None) -> str:
    if not beat:
        return f"  - {name}：未测"
    extra = ""
    if beat.get("score") is not None:
        extra = f"，分 {beat.get('score')}"
    if beat.get("reason"):
        extra += f"，理由：{_quote(beat.get('reason'), 30)}"
    return f"  - {name}：{_evidence_line(beat)}{extra}"


def _val(value: Any, suffix: str = "") -> str:
    if value is None:
        return "未测"
    return f"{value}{suffix}"


def _metrics_line(ep: dict[str, Any], metrics: dict[str, Any]) -> str:
    parts = [
        f"时长 {_fmt_t(metrics.get('duration_s'))}",
        f"对白 {_val(metrics.get('dialogue_lines'))} 句"
        f"（来源 {ep.get('dialogue_source') or '未测'}）",
        f"发声时段 {_fmt_t(metrics.get('speech_seconds'))}",
        f"有声占比 {_val(metrics.get('speech_ratio'))}",
        f"语速 {_val(metrics.get('chars_per_second'), ' 字/秒')}",
        f"首句开口 {_fmt_t(metrics.get('first_voice_at'))}",
        f"平均镜长 {_fmt_t(metrics.get('avg_shot_s'))}",
        f"长镜占比 {_val(metrics.get('long_shot_ratio'))}",
        f"末句留白 {_fmt_t(metrics.get('closing_gap_s'))}",
    ]
    return "- 指标：" + "；".join(parts)


def _episodes(payload: dict[str, Any]) -> list[str]:
    lines = ["## 每集节拍与指标", ""]
    episodes = payload.get("episodes") or []
    if not episodes:
        lines.append("- 还没有已分析的集。")
        lines.append("")
        return lines
    for ep in episodes:
        metrics = ep.get("metrics") or {}
        beats = ep.get("beats") or {}
        hook = ep.get("ending_hook") or {}
        lines.append(f"### 第{ep.get('no')}集")
        lines.append(_metrics_line(ep, metrics))
        lines.append("- 节拍：")
        lines.append(_beat_line("开场", beats.get("opening")))
        lines.append(_beat_line("冲突", beats.get("conflict")))
        lines.append(_beat_line("高潮", beats.get("climax")))
        lines.append(_beat_line("结尾", beats.get("ending")))
        if hook.get("kind") == "unknown":
            lines.append("- 尾钩：未测（既无台词也无画面帧）")
        else:
            lines.append(
                f"- 尾钩候选：{hook.get('kind')}（置信度 {hook.get('confidence')}，"
                f"规则 {hook.get('rule')}）证据：{_evidence_line(hook.get('evidence'))}"
            )
        unknown = ep.get("unknown") or []
        if unknown:
            lines.append(f"- 盲区：{', '.join(str(item) for item in unknown)}")
        lines.append("")
    return lines


def _patterns(payload: dict[str, Any]) -> list[str]:
    patterns = payload.get("patterns") or {}
    lines = ["## 爽点与尾钩规律（候选）", ""]
    hooks = patterns.get("ending_hooks") or {}
    dominant = hooks.get("dominant")
    if dominant:
        eps = "、".join(str(no) for no in dominant.get("episodes") or [])
        lines.append(
            f"- 尾钩主类型：{dominant.get('kind')}（{dominant.get('count')}/"
            f"{hooks.get('total', 0)} 集，占比 {dominant.get('share')}，集号 {eps}）"
        )
    else:
        lines.append("- 尾钩主类型：未测（没有可分类的集尾台词）")
    for row in hooks.get("distribution") or []:
        eps = "、".join(str(no) for no in row.get("episodes") or [])
        lines.append(
            f"  - {row.get('kind')}：{row.get('count')} 集（占比 {row.get('share')}，集号 {eps}）"
        )
    climax = patterns.get("climax_points") or {}
    lines.append(f"- 高潮点：{climax.get('count', 0)} 集有高潮证据（高光优先，冲突分兜底）")
    gaps = patterns.get("closing_gaps") or {}
    lines.append(
        f"- 末句留白达到 {gaps.get('threshold_s')}s 的集：{gaps.get('count', 0)} 集"
        + (
            "（" + "、".join(str(no) for no in gaps.get("episodes") or []) + "）"
            if gaps.get("count")
            else ""
        )
    )
    shots = patterns.get("long_shots") or {}
    lines.append(
        f"- 含 >{shots.get('threshold_s')}s 长镜的集：{shots.get('count', 0)} 集"
        + (
            "（" + "、".join(str(no) for no in shots.get("episodes") or []) + "）"
            if shots.get("count")
            else ""
        )
    )
    lines.append("")
    return lines


def _unknowns(payload: dict[str, Any]) -> list[str]:
    lines = ["## 盲区清单（unknown 汇总，不做推断性补全）", ""]
    rows = payload.get("unknowns") or []
    if not rows:
        lines.append("- 无全剧级盲区。")
    for row in rows:
        lines.append(f"- {row.get('scope')}：{row.get('reason')}")
    by_metric = (payload.get("patterns") or {}).get("unknowns_by_metric") or []
    for row in by_metric:
        eps = "、".join(str(no) for no in row.get("episodes") or [])
        lines.append(
            f"- 单集指标 {row.get('metric')} 未测：{row.get('count')} 集（{eps}）"
        )
    lines.append("")
    return lines


def render_markdown(payload: dict[str, Any]) -> str:
    """StoryUnderstanding payload → 反推报告 v0（Markdown 文本）。"""
    lines = [f"# 《{payload.get('title') or '未命名'}》故事理解与反推报告 v0", ""]
    lines.extend(_header(payload))
    lines.extend(_genre_and_motifs(payload))
    lines.extend(_characters(payload))
    lines.extend(_episodes(payload))
    lines.extend(_patterns(payload))
    lines.extend(_unknowns(payload))
    lines.extend(
        [
            "## 边界声明",
            "",
            "- 本报告只读，不覆盖故事档案骨架（story_bible）与人工人物映射；",
            "- 不提供改写或生成新剧的入口；",
            "- 所有「候选」结论均置信度有限，需结合原片复核。",
            "",
        ]
    )
    return "\n".join(lines)
