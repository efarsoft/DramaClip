"""故事理解的数据源解析：从 episode_analysis 现有列读取证据原料。

口径（spec 第 1 节）：
- 对白文本优先 OCR 字幕条（原作者分句节奏），没有则回退 ASR 段的融合文本；
- 时间轴优先 ASR 段（逐句真时间），没有 ASR 时回退 OCR 驻留区间；
- 场景切分 / visual_track 帧证据分别解析，缺则留空、不硬估；
- 坏 JSON / 倒挂 / 零时长一律跳过，不让脏行进入统计。

本模块只做宽容解析与纯计算，不触 DB、不调模型。
"""

from __future__ import annotations

import json
from typing import Any

#: 理解层版本：换抽取/合并口径必须换这个串（缓存、过期判断与报告登记头都认它）。
STORY_SCHEMA = "story-understanding-v1"
STORY_MODEL = "evidence-v1"

#: 长镜阈值（秒）：报告里每个长镜占比都带这个阈值，供复核。
LONG_SHOT_S = 4.0
#: 末句后留白达到该秒数时才把「停帧留白」列为候选（阈值随报告输出）。
HOOK_GAP_S = 1.2
#: 一句话都没说过的最低开口秒数（与 story_bible 同口径）。
MIN_SPEAK_SECONDS = 1.0


def parse_json(raw: Any, fallback: Any) -> Any:
    """宽容解析 JSON 列：坏数据返回 fallback，不 raise。"""
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (list, dict)):
        return raw
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return fallback
    return parsed


def dict_items(raw: Any) -> list[dict[str, Any]]:
    """JSON 列 → 只含 dict 的列表（坏数据一律空表）。"""
    parsed = parse_json(raw, [])
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


def num(value: Any) -> float | None:
    """数值化；bool / 非数值 / NaN 一律 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def round3(value: float | None) -> float | None:
    return None if value is None else round(float(value), 3)


def clean_text(value: Any) -> str:
    return str(value or "").strip()


def char_count(text: str) -> int:
    """发声字数：只计字母/数字/汉字，标点与空白不算语速。"""
    return sum(1 for ch in text if ch.isalnum())


def _timed_lines(raw: Any, *, source: str, attributed: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in dict_items(raw):
        start = num(item.get("start"))
        end = num(item.get("end"))
        text = clean_text(item.get("text"))
        if start is None or end is None or end <= start or not text:
            continue
        speaker = clean_text(item.get("speaker")) if attributed else ""
        out.append(
            {
                "start": start,
                "end": end,
                "text": text,
                "source": source,
                "speaker": speaker,
                "attributed": attributed,
            }
        )
    out.sort(key=lambda line: line["start"])
    return out


def asr_lines(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """ASR 台词段：带说话人标签、时间轴唯一真相。"""
    return _timed_lines((record or {}).get("asr_segments"), source="asr", attributed=True)


def ocr_lines(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """OCR 字幕条：文本优先（硬字幕为视觉金标准），但没有说话人归属。"""
    return _timed_lines((record or {}).get("ocr_segments"), source="ocr", attributed=False)


def dialogue_of(record: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str | None]:
    """对白行：OCR 优先（原作者分句节奏），没有有效 OCR 行时回退 ASR。"""
    ocr = ocr_lines(record)
    if ocr:
        return ocr, "ocr"
    asr = asr_lines(record)
    if asr:
        return asr, "asr"
    return [], None


def timing_lines_of(record: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str | None]:
    """时间轴行：ASR 优先（时间轴唯一真相），没有 ASR 时回退 OCR。"""
    asr = asr_lines(record)
    if asr:
        return asr, "asr"
    ocr = ocr_lines(record)
    if ocr:
        return ocr, "ocr"
    return [], None


def scenes_of(record: dict[str, Any] | None) -> list[dict[str, float]]:
    """场景/镜头切分：只留有效区间，按起点升序。"""
    out: list[dict[str, float]] = []
    for item in dict_items((record or {}).get("scene_data")):
        start = num(item.get("start"))
        end = num(item.get("end"))
        if start is None or end is None or end <= start:
            continue
        out.append({"start": start, "end": end})
    out.sort(key=lambda scene: scene["start"])
    return out


def frames_of(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """visual_track 帧证据：保留有 t 的帧，其余描述字段原样带出。"""
    parsed = parse_json((record or {}).get("visual_track"), {})
    if not isinstance(parsed, dict):
        return []
    frames = parsed.get("frames")
    if not isinstance(frames, list):
        return []
    out: list[dict[str, Any]] = []
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        t = num(frame.get("t"))
        if t is None:
            continue
        item = dict(frame)
        item["t"] = t
        out.append(item)
    out.sort(key=lambda frame: float(frame["t"]))
    return out


def highlights_of(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """语义层高光：保留有效区间，按分数降序。"""
    out: list[dict[str, Any]] = []
    for item in dict_items((record or {}).get("highlights")):
        start = num(item.get("start"))
        end = num(item.get("end"))
        score = num(item.get("score"))
        if start is None or end is None or end <= start or score is None:
            continue
        out.append(
            {
                "start": start,
                "end": end,
                "score": score,
                "reason": clean_text(item.get("reason")),
            }
        )
    out.sort(key=lambda item: -float(item["score"]))
    return out


def conflicts_of(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """语义层冲突分：保留有效区间，按分数降序。"""
    out: list[dict[str, Any]] = []
    for item in dict_items((record or {}).get("conflict_scores")):
        start = num(item.get("start"))
        end = num(item.get("end"))
        score = num(item.get("score"))
        if start is None or end is None or end <= start or score is None:
            continue
        scene_index = item.get("scene_index")
        out.append(
            {
                "scene_index": int(scene_index) if isinstance(scene_index, (int, float)) else None,
                "start": start,
                "end": end,
                "score": score,
                "reason": clean_text(item.get("reason")),
            }
        )
    out.sort(key=lambda item: -float(item["score"]))
    return out


def genre_of(record: dict[str, Any] | None) -> str | None:
    return clean_text((record or {}).get("genre")) or None


def union_seconds(spans: list[tuple[float, float]]) -> float:
    """合并重叠区间的总时长（秒）。"""
    ordered = sorted((max(0.0, start), end) for start, end in spans if end > start)
    total = 0.0
    cur_start: float | None = None
    cur_end: float | None = None
    for start, end in ordered:
        if cur_start is None or cur_end is None:
            cur_start, cur_end = start, end
            continue
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
    if cur_start is not None and cur_end is not None:
        total += cur_end - cur_start
    return total


def nearest_line(
    lines: list[dict[str, Any]], t: float, *, window_s: float = 3.0
) -> dict[str, Any] | None:
    """离时刻 t 最近的台词行；优先覆盖 t 的行，超过窗口不硬配。"""
    best: dict[str, Any] | None = None
    best_dist = window_s
    for line in lines:
        if line["start"] <= t <= line["end"]:
            return line
        dist = line["start"] - t if t < line["start"] else t - line["end"]
        if dist <= best_dist:
            best, best_dist = line, dist
    return best


def nearest_frame(
    frames: list[dict[str, Any]], t: float, *, window_s: float = 5.0
) -> dict[str, Any] | None:
    """离时刻 t 最近的画面帧；超过窗口返回 None（不拿远帧冒充证据）。"""
    best: dict[str, Any] | None = None
    best_dist = window_s
    for frame in frames:
        dist = abs(float(frame["t"]) - t)
        if dist <= best_dist:
            best, best_dist = frame, dist
    return best
