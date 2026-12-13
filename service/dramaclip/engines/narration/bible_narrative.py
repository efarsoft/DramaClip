"""梗概语义层：给一部剧写一句 `logline` + 一段 `throughline`（0.2.8 B 线唯一新增的生成）。

三条纪律（方案 §13.5，逐条都有代码落点）：

1. **只吃已分析的集**：`build_input` 只从 `payload.episodes`（骨架层只收有分析的集）
   取料，未分析的集连台词都进不去 prompt——不是靠提示词自觉，是根本不给。
2. **集号是结构化的，可以硬判**：`parse` 校验 `basis_episodes ⊆ 已分析集号`，不满足
   整份丢弃；人名与因果（「买凶」「私生子」这类）中文抽取不可靠，**不假装能校验**，
   靠输入白名单 + 字数上限 + 低温压住，残余风险在页面上用「依据第 N 集」交还读者。
3. **缓存哈希不能复用 `source_hash`**：那个只覆盖分析快照，改映射后旧梗概会被当成
   新鲜；这里另算 `digest`（快照 + 已分析集号 + 模型串）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_LOGLINE_CHARS = 40
MAX_THROUGHLINE_CHARS = 120
"""字数上限是「不许编」的物理约束：40 字塞不下一个完整因果，120 字塞不下两集剧情。"""

MODEL_TAG = "bible-narrative/v1"
"""进 `digest` 的版本串：改提示词口径就要改它，否则旧梗概会被判成新鲜。"""

_QUOTES_PER_EPISODE = 3
_QUOTE_MAX_CHARS = 40

SYSTEM_PROMPT = """你是短剧剪辑师，负责给一部剧写「一句话梗概」和「主线一句话」。

硬约束（违反宁可少写，不许编）：
1. 只能使用给出的台词与人物名。没有名字的人只能写「主角」「对手」「长辈」这类角色称谓，
   **不许起名、不许给职业、不许给年龄**。
2. 不许补输入里没有的因果（买凶、私生子、车祸、失忆之类），不许提没给出的集。
3. 「一句话梗概」≤40 字，讲清「谁、被什么困住、想要什么」；
   「主线」≤120 字，只讲已给集里能看见的走向，不写结局。
4. `basis_episodes` 必须是给出的集号的子集，写全你用到的集。

只输出 JSON：{"logline": "...", "throughline": "...", "basis_episodes": [1, 2, 3]}"""


def _clip(text: object, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    return raw if len(raw) <= limit else raw[: limit - 1] + "…"


def build_input(
    payload: dict[str, Any], samples: dict[int, list[str]] | None = None
) -> dict[str, Any]:
    """把档案骨架压成 prompt 输入：每集三句原句 + 爆点秒数；只有有名字的人才进。

    `samples` 是「集号 → 开头几句真台词」，由调用方从分析快照取（`payload.episodes`
    里的 `summary` 是「N 句台词，M 个说话人；开头：『…』」这种摘录标签，不是原句，
    直接喂模型等于让它拿标签当概括——方案 §13.7-2 点名的坑）。
    """
    episodes: list[dict[str, Any]] = []
    for entry in payload.get("episodes") or []:
        number = int(entry.get("no") or 0)
        quotes = (samples or {}).get(number) or []
        episodes.append(
            {
                "no": number,
                "line_count": int(entry.get("line_count") or 0),
                "opening": [_clip(q, _QUOTE_MAX_CHARS) for q in quotes[:_QUOTES_PER_EPISODE]],
                "climax_at": entry.get("climax_at"),
            }
        )
    cast = [
        {"name": str(item.get("canonical")), "episodes": list(item.get("episodes") or [])}
        for item in (payload.get("characters") or [])
        if item.get("named") is True
    ]
    return {"title": str(payload.get("title") or ""), "episodes": episodes, "characters": cast}


def build_user_prompt(
    payload: dict[str, Any], samples: dict[int, list[str]] | None = None
) -> str:
    return json.dumps(build_input(payload, samples), ensure_ascii=False, indent=1)


def analyzed_numbers(payload: dict[str, Any]) -> list[int]:
    return sorted(int(entry.get("no") or 0) for entry in payload.get("episodes") or [])


def parse(raw: object, *, analyzed: set[int]) -> dict[str, Any] | None:
    """校验并收敛模型输出；集号越界或两个字段都空 → `None`（整份丢弃，不是修补）。

    只硬判集号：人名/因果不可靠，假装能校验等于给编造盖章。字数靠 `_clip` 兜底——
    模型写长不是「编」，是啰嗦，截断比丢弃诚实。
    """
    if not isinstance(raw, dict):
        return None
    basis = raw.get("basis_episodes")
    if not isinstance(basis, list):
        return None
    try:
        numbers = sorted({int(item) for item in basis})
    except (TypeError, ValueError):
        return None
    if not numbers or not analyzed or not set(numbers) <= analyzed:
        return None
    logline = _clip(raw.get("logline"), MAX_LOGLINE_CHARS)
    throughline = _clip(raw.get("throughline"), MAX_THROUGHLINE_CHARS)
    if not logline and not throughline:
        return None
    return {
        "logline": logline or None,
        "throughline": throughline or None,
        "basis_episodes": numbers,
    }


def digest(source_hash: str, analyzed: list[int], model: str) -> str:
    """梗概新鲜度：分析快照 + 参与集号 + 模型串，三者任一变化即过期。"""
    seed = "|".join([MODEL_TAG, source_hash, model, ",".join(str(n) for n in analyzed)])
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()
