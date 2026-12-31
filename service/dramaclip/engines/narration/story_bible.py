"""剧集档案 StoryBible：从已有分析产出一份可核验的骨架，不让模型起名。

设计取舍（2026-12-08 业主裁决「具体的你规划和实施吧」后的定为）：

- **名字只来自人**。声纹聚簇的标签（角色A/B）跨集不是同一个人——`casting.py` 已写明同一
  标签会混进几个人的台词，所以默认按「集号+标签」分人；只有人工映射（`speaker.mapping`）
  把两集标成同一个名字时才合并。没映射就降级成代称，不猜职业、不猜关系。
- **每句话都是原句**。角色的 `evidence` 直接取 ASR 的 text，`first_seen` 取该标签第一次
  开口的真实秒数；编造的具体感（「沈修远买凶」那一类）在这里没有入口。
- **爆点落在真时间轴上**。`climax_at` 取该集 `highlights` 最高分的 start，没有高光就退到
  `conflict_scores` 最高分的场景中点；两者都没有就不给（null），不拿时长比例糊一个。
- **不编 logline / throughline / 关系**。这三个要概括和判断，骨架层留 null，等有 LLM 的
  一层去填，并在填的时候自己承担引用责任。
- **episodes.summary 是台词摘录不是摘要**，`summary_kind="quotes"` 显式标出来，下游要显示
  时不会把「原句」当「概括」用。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from dramaclip.engines.analysis import character_clues as character_clues_engine
from dramaclip.engines.analysis.speaker_identity import speaker_name_of

#: 档案版本：骨架层（非 LLM）。换生成方式必须换这个串，缓存与「已过期」判断都认它。
STORY_BIBLE_MODEL = "skeleton-v1"

#: 每集最多保留的爆点候选数（只用于让下游看到备选，第一个才是 climax_at）。
_MAX_CLIMAX_ALT = 3
#: 每个角色最多留几条原句证据。
_MAX_EVIDENCE = 3
#: 摘录单句截断长度：长句进档案只为了让下游认出「谁在说什么」。
_QUOTE_LIMIT = 40
#: 一句话都没说的标签不立角色（纯度极低的簇会落在这里）。
_MIN_SPEAK_SECONDS = 1.0


def _parse(value: Any) -> list[dict[str, Any]]:
    """JSON 列 → 列表；坏数据一律空表（档案缺一块，好过带脏数据往下走）。"""
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _timed_text(item: dict[str, Any]) -> tuple[float, float, str] | None:
    try:
        start = float(item["start"])
        end = float(item["end"])
    except (KeyError, TypeError, ValueError):
        return None
    text = str(item.get("text") or "").strip()
    if not text or end <= start:
        return None
    return start, end, text


def _asr_lines(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """ASR 台词行：有声纹/说话人标签，可进入人物桶。"""
    if not record:
        return []
    out: list[dict[str, Any]] = []
    for item in _parse(record.get("asr_segments")):
        parsed = _timed_text(item)
        if parsed is None:
            continue
        start, end, text = parsed
        speaker = str(item.get("speaker") or "").strip() or "未标注"
        out.append(
            {
                "start": start,
                "end": end,
                "text": text,
                "speaker": speaker,
                "source": "asr",
                "attributed": True,
            }
        )
    out.sort(key=lambda line: line["start"])
    return out


def _ocr_lines(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """硬字幕 OCR 行：只有时间与文本，不能伪造说话人。"""
    if not record:
        return []
    out: list[dict[str, Any]] = []
    for item in _parse(record.get("ocr_segments")):
        parsed = _timed_text(item)
        if parsed is None:
            continue
        start, end, text = parsed
        out.append(
            {
                "start": start,
                "end": end,
                "text": text,
                "speaker": "",
                "source": "ocr",
                "attributed": False,
            }
        )
    out.sort(key=lambda line: line["start"])
    return out


def _lines_of(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """ASR 优先；转写尚未完成时回退到跨集挖掘阶段已落库的 OCR 字幕。"""
    return _asr_lines(record) or _ocr_lines(record)


def _dialogue_source(record: dict[str, Any] | None, lines: list[dict[str, Any]]) -> str | None:
    if any(line.get("source") == "asr" for line in lines):
        return "asr"
    if any(line.get("source") == "ocr" for line in lines):
        return "ocr"
    if record and _parse(record.get("ocr_segments")):
        return "ocr"
    if record and _parse(record.get("asr_segments")):
        return "asr"
    return None


def opening_quotes(record: dict[str, Any] | None, limit: int = 3) -> list[str]:
    """一集的开头几句**真台词**：卡片摘要等轻量场景使用。"""
    return [str(line["text"]) for line in _lines_of(record)[:limit]]


def dialogue_evidence(
    record: dict[str, Any] | None,
    mapping: dict[str, str] | None = None,
    episode_number: int | None = None,
) -> list[dict[str, Any]]:
    """梗概/剧情理解使用的完整时间轴台词。

    已映射说话人给规范名；未映射声纹标签只转换成本集话轮编号，避免把
    ``角色A`` 这类临时标签误当成跨集人物身份。OCR 字幕没有说话人时不带 speaker。
    """
    aliases: dict[str, str] = {}
    result: list[dict[str, Any]] = []
    for line in _lines_of(record):
        item: dict[str, Any] = {
            "start": float(line["start"]),
            "end": float(line["end"]),
            "text": str(line["text"]),
        }
        raw_speaker = str(line.get("speaker") or "").strip()
        attributed = line.get("attributed", True) is not False
        if raw_speaker and attributed:
            canonical = None
            if mapping is not None and episode_number is not None:
                canonical = speaker_name_of(mapping, episode_number, raw_speaker)
            if canonical:
                item["speaker"] = canonical
            else:
                if raw_speaker not in aliases:
                    aliases[raw_speaker] = f"说话人{len(aliases) + 1}"
                item["speaker"] = aliases[raw_speaker]
        result.append(item)
    return result


def has_dialogue(record: dict[str, Any] | None) -> bool:
    """是否有可用于剧情归纳的 ASR 或 OCR 文本。"""
    return bool(_lines_of(record))


def has_asr_dialogue(record: dict[str, Any] | None) -> bool:
    """是否确有 ASR 台词段。

    OCR 提前落库时会按数据库非空约束写入 ``asr_segments='[]'``，因此不能只判断
    原始字符串是否非空，必须解析后看是否存在有效段。
    """
    return bool(_asr_lines(record))


def _named(speaker: str, episode_number: int, mapping: dict[str, str]) -> str | None:
    """人工映射：先查带集号键，再回落裸标签（与其他消费点同一口径）。"""
    return speaker_name_of(mapping, episode_number, speaker)


def _climax(record: dict[str, Any] | None) -> tuple[float | None, list[float]]:
    """该集的爆点秒数：高光最高分 > 冲突分最高场景中点 > 无。"""
    highlights = sorted(
        (
            item
            for item in _parse((record or {}).get("highlights"))
            if isinstance(item.get("start"), (int, float))
        ),
        key=lambda item: -float(item.get("score") or 0),
    )
    if highlights:
        alts = [round(float(item["start"]), 3) for item in highlights[:_MAX_CLIMAX_ALT]]
        return alts[0], alts
    scenes = [
        item
        for item in _parse((record or {}).get("conflict_scores"))
        if isinstance(item.get("start"), (int, float)) and isinstance(item.get("end"), (int, float))
    ]
    if not scenes:
        return None, []
    best = max(scenes, key=lambda item: float(item.get("score") or 0))
    middle = (float(best["start"]) + float(best["end"])) / 2
    return round(middle, 3), []


def _cast(lines: list[dict[str, Any]]) -> list[str]:
    """本集说话人，按开口秒数降序（说话多的人通常是这一集的主角）。"""
    seconds: dict[str, float] = {}
    for line in lines:
        speaker = str(line.get("speaker") or "").strip()
        if not speaker or line.get("attributed") is False:
            continue
        seconds[speaker] = seconds.get(speaker, 0.0) + (line["end"] - line["start"])
    ranked = sorted(seconds.items(), key=lambda kv: -kv[1])
    return [name for name, value in ranked if value >= _MIN_SPEAK_SECONDS]


def _episode_entry(
    number: int, lines: list[dict[str, Any]], record: dict[str, Any] | None
) -> dict[str, Any]:
    climax, alts = _climax(record)
    quote = "" if not lines else lines[0]["text"][:_QUOTE_LIMIT]
    source = _dialogue_source(record, lines)
    cast = _cast(lines)
    if source == "ocr":
        head = f"{len(lines)} 条字幕（OCR 草稿，尚无说话人分离）"
    else:
        head = f"{len(lines)} 句台词，{len(cast)} 个说话人"
    return {
        "no": number,
        "summary": head + (f"；开头：「{quote}」" if quote else ""),
        "summary_kind": "quotes",
        "dialogue_source": source,
        "cast": cast,
        "climax_at": climax,
        "climax_alts": alts,
        "line_count": len(lines),
    }


def _characters(
    per_episode: list[tuple[int, list[dict[str, Any]]]], mapping: dict[str, str]
) -> list[dict[str, Any]]:
    """按「映射名」或「集号+标签」分人；只收真开过口的。"""
    bucket: dict[str, dict[str, Any]] = {}
    for number, lines in per_episode:
        for line in lines:
            if line.get("attributed") is False or not str(line.get("speaker") or "").strip():
                continue
            name = _named(line["speaker"], number, mapping)
            key = f"name:{name}" if name else f"label:{number}:{line['speaker']}"
            entry = bucket.setdefault(
                key,
                {
                    "canonical": name or f"{line['speaker']}（第{number}集）",
                    "named": bool(name),
                    "labels": [],
                    "episodes": [],
                    "seconds": 0.0,
                    "first_seen": None,
                    "evidence": [],
                },
            )
            if line["speaker"] not in entry["labels"]:
                entry["labels"].append(line["speaker"])
            if number not in entry["episodes"]:
                entry["episodes"].append(number)
            entry["seconds"] += line["end"] - line["start"]
            seen = f"第{number}集 {line['start']:.1f}s"
            if entry["first_seen"] is None:
                entry["first_seen"] = seen
            if len(entry["evidence"]) < _MAX_EVIDENCE and line["text"] not in entry["evidence"]:
                entry["evidence"].append(line["text"])
    out = []
    for entry in bucket.values():
        if entry["seconds"] < _MIN_SPEAK_SECONDS:
            continue
        entry["seconds"] = round(entry["seconds"], 2)
        entry["episodes"].sort()
        out.append(entry)
    out.sort(key=lambda item: -item["seconds"])
    return out


def build(
    *,
    title: str,
    episodes: list[dict[str, Any]],
    analyses: dict[str, dict[str, Any]],
    mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    """组装档案。`episodes` 要带 id 与 episode_number；`analyses` 以 episode id 为键。"""
    pairs = mapping or {}
    per_episode: list[tuple[int, list[dict[str, Any]]]] = []
    ocr_per_episode: list[tuple[int, list[dict[str, Any]]]] = []
    entries: list[dict[str, Any]] = []
    for episode in sorted(episodes, key=lambda ep: int(ep.get("episode_number") or 0)):
        number = int(episode.get("episode_number") or 0)
        record = analyses.get(str(episode.get("id")))
        lines = _lines_of(record)
        ocr_lines = _ocr_lines(record)
        per_episode.append((number, lines))
        ocr_per_episode.append((number, ocr_lines))
        if lines or record:
            entries.append(_episode_entry(number, lines, record))
    characters = _characters(per_episode, pairs)
    sources = {
        str(entry["dialogue_source"])
        for entry in entries
        if entry.get("dialogue_source")
    }
    if sources == {"ocr"}:
        dialogue_basis = "ocr_draft"
    elif sources == {"asr"}:
        dialogue_basis = "asr"
    elif sources:
        dialogue_basis = "mixed"
    else:
        dialogue_basis = None
    character_clues = character_clues_engine.extract_project_clues(ocr_per_episode)
    return {
        "title": title,
        "logline": None,
        "characters": characters,
        "character_clues": character_clues,
        "episodes": entries,
        "throughline": None,
        "model": STORY_BIBLE_MODEL,
        "dialogue_basis": dialogue_basis,
        "analyzed_episodes": len(entries),
        "total_episodes": len(episodes),
    }


def fingerprint(
    *,
    title: str,
    episodes: list[dict[str, Any]],
    analyses: dict[str, dict[str, Any]],
    mapping: dict[str, str] | None = None,
) -> str:
    """参与生成的分析快照哈希：任何一集重分析、映射改动都会变。

    只取「会让档案不一样」的量（分析时间、台词条数与末句时间、爆点与冲突的场景数），
    不取整份 JSON——否则字幕样式之类的无关字段一动，全项目档案集体过期。
    """
    parts = ["v3", title, json.dumps(sorted((mapping or {}).items()), ensure_ascii=False)]
    for episode in sorted(episodes, key=lambda ep: int(ep.get("episode_number") or 0)):
        record = analyses.get(str(episode.get("id"))) or {}
        lines = _lines_of(record)
        ocr_text = "\n".join(str(line.get("text") or "") for line in _ocr_lines(record))
        ocr_digest = hashlib.sha1(ocr_text.encode("utf-8")).hexdigest()[:12]
        parts.append(
            "|".join(
                [
                    str(episode.get("id")),
                    str(episode.get("episode_number")),
                    str(record.get("analyzed_at") or ""),
                    str(_dialogue_source(record, lines) or ""),
                    str(len(lines)),
                    f"{lines[-1]['end']:.2f}" if lines else "",
                    ocr_digest,
                    str(len(_parse(record.get("highlights")))),
                    str(len(_parse(record.get("conflict_scores")))),
                ]
            )
        )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
