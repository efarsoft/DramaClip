"""选题 evidence 的 grounding：精确优先，轻微 ASR 差异回填转写原句。"""

from __future__ import annotations

import difflib
import re

_PUNCT_RE = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")
_TRANSCRIPT_PREFIX_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}\s+(?:\[[^\]]+\]\s+)?")


def _norm(text: str) -> str:
    return _PUNCT_RE.sub("", text)


def _similarity(query: str, candidate: str) -> float:
    """短句相似度；候选比引文长时滑窗比较，避免时间戳/说话人前缀稀释比分。"""
    if len(candidate) <= len(query) + 4:
        return difflib.SequenceMatcher(None, query, candidate).ratio()
    best = 0.0
    for size in {max(len(query) - 2, 1), len(query), len(query) + 2}:
        for start in range(0, len(candidate) - size + 1):
            score = difflib.SequenceMatcher(None, query, candidate[start:start + size]).ratio()
            best = max(best, score)
    return best


def normalize(text: str) -> str:
    """去标点/空白后的纯文本：故事线引文与台词段对拍点定位用。"""
    return _norm(text)


def ground_evidence(quote: str, transcript: str, threshold: float = 0.88) -> str | None:
    """返回转写出处；找不到足够接近的句子时返回 None。

    仍不允许换事件、换人物或编造目标；只是容忍一两个同音字/虚词差异。模糊命中时
    返回转写原句，不保留模型改写后的「证据」。``threshold`` 为滑窗相似度放行线，
    由选题证据档位/用户自定义覆盖（默认 0.88 与历史行为一致）。
    """
    query = _norm(quote)
    transcript_norm = _norm(transcript)
    if query and query in transcript_norm:
        return quote.strip()
    if len(query) < 8:
        return None
    best_text = ""
    best_score = 0.0
    for line in transcript.splitlines():
        match = _TRANSCRIPT_PREFIX_RE.match(line)
        if match is None:
            continue
        candidate = line[match.end():].strip()
        candidate_norm = _norm(candidate)
        if len(candidate_norm) < 8:
            continue
        score = _similarity(query, candidate_norm)
        if score > best_score:
            best_text, best_score = candidate, score
    if best_score >= threshold:
        return best_text
    return None
