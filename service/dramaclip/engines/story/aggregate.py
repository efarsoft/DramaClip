"""跨集合并：把每集抽取拼成 StoryUnderstanding 与快照哈希。

- 题材：取 episode_analysis.genre 并附集号证据，缺就 unknown；
- 母题：词表命中的候选，带集号/时间/原句，缺则空表；
- 人物功能位：按开口时长排序的候选（人工映射只用来合并称呼，不写回）；
- 规律：集尾钩分布、高潮点、末句留白、长镜占比，全部标 candidate；
- 无证据的项进入 unknowns，不做推断性补全。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from dramaclip.engines.analysis.speaker_identity import speaker_name_of
from dramaclip.engines.story import rules
from dramaclip.engines.story import sources as src
from dramaclip.engines.story.extract import extract_episode

#: 人物功能位候选最多保留条数（其余只计数，不丢统计）。
MAX_CHARACTERS = 20
#: 每个母题最多保留的原句证据条数。
MAX_MOTIF_EVIDENCE = 3
#: 每个人物最多保留的原句证据条数。
MAX_CHAR_EVIDENCE = 3


def _genre(entries: list[dict[str, Any]]) -> dict[str, Any]:
    by_genre: dict[str, list[int]] = {}
    for entry in entries:
        genre = entry.get("genre")
        if genre:
            by_genre.setdefault(str(genre), []).append(int(entry["no"]))
    if not by_genre:
        return {
            "value": None,
            "kind": "unknown",
            "confidence": 0.0,
            "episodes": [],
            "evidence": [],
            "all": [],
        }
    ranked = sorted(by_genre.items(), key=lambda kv: (-len(kv[1]), kv[1][0], kv[0]))
    value, episodes = ranked[0]
    analyzed = len(entries)
    return {
        "value": value,
        "kind": "source",
        "confidence": round(len(episodes) / analyzed, 3) if analyzed else 0.0,
        "episodes": sorted(episodes),
        "evidence": [
            {"episode": no, "genre": value, "source": "episode_analysis.genre"}
            for no in sorted(episodes)
        ],
        "all": [
            {"value": genre, "episodes": sorted(nos), "count": len(nos)}
            for genre, nos in sorted(by_genre.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ],
    }


def _motifs(
    entries: list[dict[str, Any]], dialogue_by_episode: dict[int, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    bucket: dict[str, dict[str, Any]] = {}
    for entry in entries:
        no = int(entry["no"])
        lines = dialogue_by_episode.get(no, [])
        for hit in rules.match_motifs(lines, no):
            item = bucket.setdefault(
                hit["id"],
                {
                    "id": hit["id"],
                    "label": hit["label"],
                    "kind": "candidate",
                    "episodes": [],
                    "evidence": [],
                },
            )
            if no not in item["episodes"]:
                item["episodes"].append(no)
            if len(item["evidence"]) < MAX_MOTIF_EVIDENCE:
                item["evidence"].append(
                    {
                        "episode": no,
                        "t": src.round3(hit["t"]),
                        "text": hit["text"],
                        "source": hit["source"],
                        "keyword": hit["keyword"],
                    }
                )
    analyzed = len(entries)
    out = []
    for item in bucket.values():
        item["episodes"] = sorted(item["episodes"])
        item["confidence"] = round(len(item["episodes"]) / analyzed, 3) if analyzed else 0.0
        out.append(item)
    out.sort(key=lambda item: (-len(item["episodes"]), item["id"]))
    return out


def _characters(
    asr_by_episode: dict[int, list[dict[str, Any]]], mapping: dict[str, str]
) -> tuple[list[dict[str, Any]], int]:
    bucket: dict[str, dict[str, Any]] = {}
    for no in sorted(asr_by_episode):
        for line in asr_by_episode[no]:
            speaker = str(line.get("speaker") or "").strip()
            if not speaker:
                continue
            name = speaker_name_of(mapping, no, speaker)
            key = f"name:{name}" if name else f"label:{no}:{speaker}"
            entry = bucket.setdefault(
                key,
                {
                    "canonical": name or f"{speaker}（第{no}集）",
                    "named": bool(name),
                    "labels": [],
                    "episodes": [],
                    "seconds": 0.0,
                    "first_seen": None,
                    "evidence": [],
                },
            )
            if speaker not in entry["labels"]:
                entry["labels"].append(speaker)
            if no not in entry["episodes"]:
                entry["episodes"].append(no)
            entry["seconds"] += float(line["end"]) - float(line["start"])
            if entry["first_seen"] is None:
                entry["first_seen"] = f"第{no}集 {float(line['start']):.1f}s"
            if len(entry["evidence"]) < MAX_CHAR_EVIDENCE:
                entry["evidence"].append(
                    {
                        "episode": no,
                        "t": src.round3(line["start"]),
                        "text": line["text"],
                        "source": "asr",
                    }
                )
    ranked = [entry for entry in bucket.values() if entry["seconds"] >= src.MIN_SPEAK_SECONDS]
    ranked.sort(key=lambda item: (-item["seconds"], item["canonical"]))
    total = len(ranked)
    for rank, entry in enumerate(ranked[:MAX_CHARACTERS], start=1):
        entry["rank"] = rank
        entry["role"] = rules.role_for_rank(rank)
        entry["kind"] = "candidate"
        entry["role_note"] = rules.ROLE_NOTE
        entry["seconds"] = round(entry["seconds"], 2)
        entry["episodes"] = sorted(entry["episodes"])
    return ranked[:MAX_CHARACTERS], total


def _patterns(entries: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, dict[str, Any]] = {}
    for entry in entries:
        hook = entry["ending_hook"]
        kind = str(hook.get("kind") or "")
        if not kind or kind == "unknown":
            continue
        group = groups.setdefault(
            kind, {"kind": kind, "label": kind, "count": 0, "episodes": []}
        )
        group["count"] += 1
        group["episodes"].append(int(entry["no"]))
    total = sum(group["count"] for group in groups.values())
    distribution = []
    for group in groups.values():
        group["share"] = round(group["count"] / total, 3) if total else 0.0
        group["episodes"] = sorted(group["episodes"])
        distribution.append(group)
    distribution.sort(key=lambda g: (-g["count"], g["kind"]))

    climax_points = []
    closing_gaps: list[int] = []
    long_shots: list[int] = []
    for entry in entries:
        climax = entry["beats"].get("climax")
        if climax:
            climax_points.append(climax)
        gap = entry["ending_hook"].get("gap_s")
        if gap is not None and gap >= src.HOOK_GAP_S:
            closing_gaps.append(int(entry["no"]))
        ratio = entry["metrics"].get("long_shot_ratio")
        if ratio is not None and ratio > 0:
            long_shots.append(int(entry["no"]))

    missing_by_metric: dict[str, list[int]] = {}
    for entry in entries:
        for key in entry.get("unknown") or []:
            missing_by_metric.setdefault(str(key), []).append(int(entry["no"]))
    unknown_rows = [
        {"metric": metric, "episodes": sorted(nos), "count": len(nos)}
        for metric, nos in sorted(missing_by_metric.items())
    ]
    return {
        "ending_hooks": {
            "candidate": True,
            "total": total,
            "distribution": distribution,
            "dominant": distribution[0] if distribution else None,
        },
        "climax_points": {
            "candidate": True,
            "count": len(climax_points),
            "points": climax_points,
        },
        "closing_gaps": {
            "candidate": True,
            "threshold_s": src.HOOK_GAP_S,
            "count": len(closing_gaps),
            "episodes": sorted(closing_gaps),
        },
        "long_shots": {
            "candidate": True,
            "threshold_s": src.LONG_SHOT_S,
            "count": len(long_shots),
            "episodes": sorted(long_shots),
        },
        "unknowns_by_metric": unknown_rows,
    }


def _sources_summary(entries: list[dict[str, Any]]) -> dict[str, Any]:
    def count(key: str) -> int:
        return sum(1 for entry in entries if entry.get("sources", {}).get(key))

    return {
        "analyzed_episodes": len(entries),
        "dialogue_ocr_episodes": sum(
            1 for entry in entries if entry.get("dialogue_source") == "ocr"
        ),
        "dialogue_asr_episodes": sum(
            1 for entry in entries if entry.get("dialogue_source") == "asr"
        ),
        "timeline_asr_episodes": sum(
            1 for entry in entries if entry.get("timeline_source") == "asr"
        ),
        "timeline_ocr_episodes": sum(
            1 for entry in entries if entry.get("timeline_source") == "ocr"
        ),
        "scenes_episodes": count("scenes"),
        "frames_episodes": count("frames"),
        "highlights_episodes": count("highlights"),
        "conflicts_episodes": count("conflicts"),
        "genre_episodes": count("genre"),
    }


def _top_unknowns(
    entries: list[dict[str, Any]], genre: dict[str, Any], motifs: list[dict[str, Any]]
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if genre["kind"] == "unknown":
        out.append(
            {
                "scope": "genre",
                "reason": "已有分析未产出题材（episode_analysis.genre 为空）",
            }
        )
    if not motifs:
        out.append(
            {
                "scope": "motifs",
                "reason": "母题词表未在台词中命中（只列已命中候选，不做推断）",
            }
        )
    if not any(entry["sources"]["dialogue"] for entry in entries):
        out.append(
            {
                "scope": "dialogue",
                "reason": "没有任何已分析集存在可用的 OCR/ASR 台词",
            }
        )
    if not any(entry["sources"]["frames"] for entry in entries):
        out.append(
            {
                "scope": "visual_frames",
                "reason": "没有任何已分析集存在 visual_track 帧证据，画面类结论未测",
            }
        )
    return out


def build(
    *,
    title: str,
    episodes: list[dict[str, Any]],
    analyses: dict[str, dict[str, Any]],
    mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """组装 StoryUnderstanding。episodes 带 id/episode_number/duration，analyses 以集 id 为键。"""
    pairs = mapping or {}
    entries: list[dict[str, Any]] = []
    dialogue_by_episode: dict[int, list[dict[str, Any]]] = {}
    asr_by_episode: dict[int, list[dict[str, Any]]] = {}
    for episode in sorted(episodes, key=lambda ep: int(ep.get("episode_number") or 0)):
        record = analyses.get(str(episode.get("id")))
        if record is None:
            continue
        entry = extract_episode(episode, record)
        entries.append(entry)
        dialogue_by_episode[int(entry["no"])] = src.dialogue_of(record)[0]
        asr_by_episode[int(entry["no"])] = src.asr_lines(record)
    genre = _genre(entries)
    motifs = _motifs(entries, dialogue_by_episode)
    characters, characters_total = _characters(asr_by_episode, pairs)
    return {
        "schema": src.STORY_SCHEMA,
        "model": src.STORY_MODEL,
        "llm_used": False,
        "title": title,
        "analyzed_episodes": len(entries),
        "total_episodes": len(episodes),
        "genre": genre,
        "motifs": motifs,
        "characters": characters,
        "characters_total": characters_total,
        "characters_truncated": max(0, characters_total - len(characters)),
        "episodes": entries,
        "patterns": _patterns(entries),
        "unknowns": _top_unknowns(entries, genre, motifs),
        "sources": _sources_summary(entries),
        "thresholds": {
            "long_shot_s": src.LONG_SHOT_S,
            "hook_gap_s": src.HOOK_GAP_S,
            "min_speak_seconds": src.MIN_SPEAK_SECONDS,
        },
    }


def fingerprint(
    *,
    title: str,
    episodes: list[dict[str, Any]],
    analyses: dict[str, dict[str, Any]],
    mapping: dict[str, str] | None = None,
) -> str:
    """分析快照哈希：任何一集重分析、台词改动或映射变化都会让它过期。"""
    parts = ["story-v2", title, json.dumps(sorted((mapping or {}).items()), ensure_ascii=False)]
    for episode in sorted(episodes, key=lambda ep: int(ep.get("episode_number") or 0)):
        record = analyses.get(str(episode.get("id"))) or {}
        dialogue, dsrc = src.dialogue_of(record)
        timing, tsrc = src.timing_lines_of(record)
        dialogue_text = "\n".join(
            f"{float(line['start']):.2f}-{float(line['end']):.2f}:{line['text']}"
            for line in dialogue
        )
        digest = hashlib.sha1(dialogue_text.encode("utf-8")).hexdigest()[:12]
        parts.append(
            "|".join(
                [
                    str(episode.get("id")),
                    str(episode.get("episode_number")),
                    f"{src.num(episode.get('duration')) or 0:.2f}",
                    str(record.get("analyzed_at") or ""),
                    str(dsrc or ""),
                    str(len(dialogue)),
                    digest,
                    str(tsrc or ""),
                    str(len(timing)),
                    str(src.genre_of(record) or ""),
                    str(len(src.scenes_of(record))),
                    str(len(src.frames_of(record))),
                    str(len(src.highlights_of(record))),
                    str(len(src.conflicts_of(record))),
                ]
            )
        )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
