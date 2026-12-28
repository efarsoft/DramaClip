"""OCR 人物线索抽取：只收集“字幕怎么称呼/标注谁”，不做 speaker 归属。

OCR 时间轴没有声纹标签，不能产出 ``集|Sxx -> 角色名`` 映射；但烧录字幕里仍有两类
可回溯证据：

1. 行首显式标签，如「嫂子：你来了」——比词频强，但仍可能是字幕格式或 OCR 误读；
2. 反复出现的称谓，如「经理」「周大强」中的已知亲属/身份词——只能说明剧里存在
   这个称呼，不能说明这句话由谁说出。

输出保留集号、时间和原句，供概览展示与后续 ASR/声纹对齐使用。任何消费方都不得
把这里的 ``name`` 直接写进 ``speaker.mapping``。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from dramaclip.engines.analysis import hotwords

#: 未知行首标签（不是已知称谓）至少出现次数；单次“结果：…”可能是普通句首误判。
_MIN_PREFIX_COUNT = 2
#: 句中称谓至少出现次数；单次出现可能是 OCR 噪声或无关背景词。
_MIN_ADDRESS_COUNT = 2
#: 每个人物线索最多保留多少条原句证据。
_MAX_EVIDENCE = 3
#: 证据原句截断长度，避免档案 payload 被长字幕条撑大。
_QUOTE_LIMIT = 80


def _quote(text: str) -> str:
    compact = " ".join(str(text or "").split())
    return compact if len(compact) <= _QUOTE_LIMIT else compact[: _QUOTE_LIMIT - 1] + "…"


def _evidence(number: int, line: dict[str, Any], kind: str) -> dict[str, Any]:
    try:
        start = round(float(line.get("start") or 0.0), 2)
        end = round(float(line.get("end") or start), 2)
    except (TypeError, ValueError):
        start, end = 0.0, 0.0
    return {
        "episode": number,
        "start": start,
        "end": end,
        "kind": kind,
        "text": _quote(str(line.get("text") or "")),
    }


def _add(
    buckets: dict[str, dict[str, Any]],
    *,
    name: str,
    number: int,
    line: dict[str, Any],
    kind: str,
) -> None:
    name = name.strip()
    if not name:
        return
    bucket = buckets[name]
    bucket["name"] = name
    bucket["count"] += 1
    bucket["episodes"].add(number)
    evidence = bucket["evidence"]
    quote = str(line.get("text") or "")
    if (
        quote
        and len(evidence) < _MAX_EVIDENCE
        and not any(item["text"] == _quote(quote) for item in evidence)
    ):
        evidence.append(_evidence(number, line, kind))
    if kind == "subtitle_prefix":
        bucket["prefix_count"] += 1


def extract_project_clues(
    per_episode: list[tuple[int, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    """把多集 OCR 台词聚合成人物线索；调用方应只传 ``source == "ocr"`` 的行。"""
    buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "name": "",
            "count": 0,
            "prefix_count": 0,
            "episodes": set(),
            "evidence": [],
        }
    )

    terms = hotwords.appellation_terms()
    for number, lines in per_episode:
        for line in lines:
            if line.get("source") != "ocr" or line.get("attributed") is not False:
                continue
            text = str(line.get("text") or "")
            if not text.strip():
                continue

            prefix = hotwords.speaker_prefix(text)
            if prefix is not None:
                _add(
                    buckets,
                    name=prefix,
                    number=number,
                    line=line,
                    kind="subtitle_prefix",
                )

            for term in terms:
                # 行首标签本身已作为更强证据，避免同一句把“嫂子：…”再算一次称谓命中。
                if term == prefix or term not in text:
                    continue
                _add(
                    buckets,
                    name=term,
                    number=number,
                    line=line,
                    kind="appellation_frequency",
                )

    clues: list[dict[str, Any]] = []
    for bucket in buckets.values():
        name = str(bucket["name"])
        prefix_count = int(bucket["prefix_count"])
        address_count = int(bucket["count"]) - prefix_count
        known_appellation = hotwords.is_appellation(name)

        if prefix_count > 0:
            # 已知称谓的显式行首标签一次即可作为线索；未知标签需跨条复现以压句首误判。
            if not known_appellation and prefix_count < _MIN_PREFIX_COUNT:
                continue
            basis = "subtitle_prefix"
            confidence = "medium" if known_appellation else "weak"
        else:
            if address_count < _MIN_ADDRESS_COUNT:
                continue
            basis = "appellation_frequency"
            confidence = "weak"

        episodes = sorted(int(number) for number in bucket["episodes"])
        evidence = sorted(
            bucket["evidence"], key=lambda item: (item["episode"], item["start"])
        )[:_MAX_EVIDENCE]
        fallback_episode = episodes[0] if episodes else 0
        first = evidence[0] if evidence else {"episode": fallback_episode, "start": 0.0}
        clues.append(
            {
                "name": name,
                "basis": basis,
                "confidence": confidence,
                "speaker_binding": False,
                "count": int(bucket["count"]),
                "episodes": episodes,
                "first_seen": f"第{first['episode']}集 {float(first['start']):.1f}s",
                "evidence": evidence,
            }
        )

    clues.sort(
        key=lambda item: (
            0 if item["basis"] == "subtitle_prefix" else 1,
            -int(item["count"]),
            -len(item["episodes"]),
            str(item["name"]),
        )
    )
    return clues[:12]
