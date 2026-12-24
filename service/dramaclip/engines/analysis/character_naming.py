"""集内角色命名建议：只产**带证据的候选名**，不直接写 ``speaker.mapping``。

与 :mod:`speaker_identity` 的分工：

- ``speaker_identity`` 解决「一句话里有没有像名字的词」（自报/呼语词法、全剧强名）；
- 本模块解决「这个名字该绑给**哪个集内说话人标签**」。

最关键的反例（2026-12 真机《错位的全家福》）：呼语里的名字是**受话人**——
「子瑶，你别走」是说话人在喊子瑶，绝不能把「子瑶」安在喊人的当前标签上；
只有紧随其后开口回应的另一个标签，才是高概率被称呼者。自报（「我是顾晏辰」）
则相反，命名的就是当前说话人。

两层裁决，避免单句误报（「你听我解释」的「解释」也会命中软自报形态）：

1. :func:`episode_votes` 只做归属与计数，保留原句证据；
2. :func:`project_naming_suggestions` 用全剧 :func:`strong_names` 过滤掉证据不足
   的名字，再按归属票数与置信门槛选名。

输出全部是建议（``high`` / ``medium``），是否落为正式映射由用户确认或后续
跨集实体层决定；本模块不假设不同集的同一个 ``S01`` 是同一个人——跨集同一角色
靠「多集采纳为同一规范名」或后续实体解析完成。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.analysis.speaker_identity import (
    _vocatives,
    self_names,
    speaker_key,
    strong_names,
)

#: 呼语之后多久内出现的异标签回应算「应答承接」。短剧对话切换通常在数秒内；
#: 超过这个窗更可能是另起话头，宁可不归属（建议阶段也不硬猜）。
REPLY_WINDOW_S = 8.0

#: 每类证据最多保留几条原句，供前端核对，不把整集台词塞进建议。
_EVIDENCE_LIMIT = 3

#: 证据权重：自报家门比一次呼语应答更硬。
_SELF_WEIGHT = 2
_VOCATIVE_WEIGHT = 1

#: 归属置信门槛（在 strong_names 全剧可信度之上，再要求归属本身有重复证据）。
_HIGH_SELF = 2
_HIGH_VOCATIVE = 3
_MEDIUM_VOCATIVE = 2


def _clean_segments(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """丢掉没有说话人/文本/合法时间的段，按开始时间升序（不修改入参）。"""
    out: list[dict[str, Any]] = []
    for item in segments:
        if not isinstance(item, dict):
            continue
        speaker = str(item.get("speaker") or "").strip()
        text = str(item.get("text") or "").strip()
        if not speaker or not text:
            continue
        raw_start = item.get("start")
        raw_end = item.get("end")
        if raw_start is None or raw_end is None:
            continue
        try:
            start = float(raw_start)
            end = float(raw_end)
        except (TypeError, ValueError):
            continue
        if end < start:
            continue
        out.append({"speaker": speaker, "text": text, "start": start, "end": end})
    out.sort(key=lambda line: line["start"])
    return out


def _first_reply(
    lines: list[dict[str, Any]], index: int, window_s: float
) -> dict[str, Any] | None:
    """呼语所在段之后，第一个**不同说话人**的回应段。

    喊人者中间继续说的段（同一标签）跳过；超过应答窗仍没等到异标签开口，
    返回 None——没有回应证据就不猜受话人。
    """
    caller = lines[index]["speaker"]
    deadline = lines[index]["end"] + window_s
    for later in lines[index + 1 :]:
        if later["start"] > deadline:
            return None
        if later["speaker"] != caller:
            return later
    return None


def _new_candidate() -> dict[str, Any]:
    return {
        "self_reports": 0,
        "vocative_replies": 0,
        "score": 0,
        "evidence": [],
    }


def _add_evidence(bucket: dict[str, Any], kind: str, text: str, at: float) -> None:
    evidence = bucket["evidence"]
    if len(evidence) >= _EVIDENCE_LIMIT:
        return
    clipped = text if len(text) <= 80 else text[:80] + "…"
    if any(item["text"] == clipped for item in evidence):
        return
    evidence.append({"kind": kind, "text": clipped, "at": round(at, 2)})


def episode_votes(
    episode_number: int, segments: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """一集的原始归属投票：``speaker_key -> {label, candidates: {名字: 计数}}``。

    不做名字可信度裁决（全剧口径在 :func:`project_naming_suggestions`），便于
    单集复用与测试归属逻辑本身。
    """
    lines = _clean_segments(segments)
    votes: dict[str, dict[str, Any]] = {}

    def bucket(label: str, name: str) -> dict[str, Any]:
        key = speaker_key(episode_number, label)
        entry = votes.setdefault(key, {"label": label, "candidates": {}})
        candidates: dict[str, Any] = entry["candidates"]
        found: dict[str, Any] = candidates.setdefault(name, _new_candidate())
        return found

    for index, line in enumerate(lines):
        speaker = line["speaker"]
        text = line["text"]

        # 自报：名字属于当前说话人。
        for name in self_names([text]):
            candidate = bucket(speaker, name)
            candidate["self_reports"] += 1
            candidate["score"] += _SELF_WEIGHT
            _add_evidence(candidate, "self_report", text, line["start"])

        # 呼语应答：名字属于「之后回应的人」，不是喊人的当前标签。
        reply = _first_reply(lines, index, REPLY_WINDOW_S)
        if reply is not None:
            for name in _vocatives(text):
                candidate = bucket(reply["speaker"], name)
                candidate["vocative_replies"] += 1
                candidate["score"] += _VOCATIVE_WEIGHT
                _add_evidence(candidate, "vocative_reply", text, line["start"])

    return votes


def _confidence(self_hits: int, vocative_hits: int) -> str | None:
    """归属置信门槛：单次呼语应答/孤证不足以落建议。"""
    if (
        self_hits >= _HIGH_SELF
        or vocative_hits >= _HIGH_VOCATIVE
        or (self_hits >= 1 and vocative_hits >= 1)
    ):
        return "high"
    if self_hits >= 1 or vocative_hits >= _MEDIUM_VOCATIVE:
        return "medium"
    return None


def project_naming_suggestions(
    per_episode: list[tuple[int, list[dict[str, Any]]]],
) -> dict[str, dict[str, Any]]:
    """全剧命名建议：归属投票 + 全剧强名校验 + 每标签选最高票名。

    键自带集号（``集|标签``），不做跨集标签合并；同名由下游映射聚合为同一角色。
    """
    ordered = sorted(per_episode, key=lambda item: item[0])

    all_texts: list[str] = []
    merged: dict[str, dict[str, Any]] = {}
    for episode_number, segments in ordered:
        for line in segments:
            if isinstance(line, dict):
                text = str(line.get("text") or "").strip()
                if text:
                    all_texts.append(text)
        for key, entry in episode_votes(episode_number, segments).items():
            merged[key] = {
                "episode_number": episode_number,
                "label": entry["label"],
                "candidates": entry["candidates"],
            }

    # 复用已验证的全剧强名口径：挡掉「解释/心甘情愿」这类谓语误报，
    # 也要求称呼/自报在全剧有足够重复证据。
    strong = strong_names([{"texts": all_texts}])

    result: dict[str, dict[str, Any]] = {}
    for key, entry in merged.items():
        ranked = sorted(
            entry["candidates"].items(),
            key=lambda item: (-item[1]["score"], item[0]),
        )
        winner_name, winner = ranked[0]
        # 并列最高分：歧义，不替用户选。
        if len(ranked) > 1 and ranked[1][1]["score"] == winner["score"]:
            continue
        if winner_name not in strong:
            continue
        confidence = _confidence(winner["self_reports"], winner["vocative_replies"])
        if confidence is None:
            continue
        result[key] = {
            "episode_number": entry["episode_number"],
            "label": entry["label"],
            "name": winner_name,
            "confidence": confidence,
            "score": winner["score"],
            "self_reports": winner["self_reports"],
            "vocative_replies": winner["vocative_replies"],
            "evidence": winner["evidence"],
        }
    return result
