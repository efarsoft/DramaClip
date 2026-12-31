"""梗概语义层：给一部剧写一句 `logline` + 一段 `throughline`（0.2.8 B 线唯一新增的生成）。

三条纪律（方案 §13.5，逐条都有代码落点）：

1. **只吃已分析的集**：`build_input` 只从 `payload.episodes`（骨架层只收有分析的集）
   取料，未分析的集连台词和画面都进不去 prompt——不是靠提示词自觉，是根本不给。
2. **集号是结构化的，可以硬判**：`parse` 校验 `basis_episodes ⊆ 已分析集号`，不满足
   整份丢弃；人名与因果中文抽取不可靠，**不假装能校验**，靠输入白名单和低温压住，
   残余风险在页面上用「依据第 N 集」交还读者。
3. **缓存哈希不能复用 `source_hash`**：那个只覆盖分析快照，改映射或提示词口径后旧梗概
   会被当成新鲜；这里另算 `digest`（版本 + 快照 + 已分析集号 + 模型串）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_LOGLINE_CHARS = 80
MAX_THROUGHLINE_CHARS = 500
"""输出长度只约束模型啰嗦，不再用小上限截断跨集因果；事实边界仍由输入白名单约束。"""

MODEL_TAG = "bible-narrative/v4"
"""进 `digest` 的版本串：改提示词口径或输入证据结构就要改它，否则旧梗概会被判成新鲜。"""

_QUOTE_MAX_CHARS = 200


def _clock(value: object) -> str:
    try:
        seconds = max(0.0, float(value))
    except (TypeError, ValueError):
        return ""
    minutes, secs = divmod(int(seconds), 60)
    return f"[{minutes:02d}:{secs:02d}] "


def _dialogue_line(item: object) -> str:
    if isinstance(item, dict):
        text = _clip(item.get("text"), _QUOTE_MAX_CHARS)
        speaker = _clip(item.get("speaker"), 40)
        prefix = f"{speaker}：" if speaker else ""
        return f"{_clock(item.get('start'))}{prefix}{text}".strip()
    return _clip(item, _QUOTE_MAX_CHARS)


def _visual_line(item: object) -> str:
    if not isinstance(item, dict):
        return ""
    parts = [_clock(item.get("t")).strip()]
    for key in ("shot", "scene", "people", "action", "mood"):
        value = _clip(item.get(key), 80)
        if value:
            parts.append(value)
    return " ".join(part for part in parts if part)


SYSTEM_PROMPT = f"""你是短剧总编剧，负责基于完整对白和画面观察梳理一部剧的
「一句话梗概」与「主线脉络」。

输入按集组织：`dialogue` 是带集内时间的 ASR/OCR 对白，可能带已确认人名或
仅在本集有效的「说话人N」话轮编号；`visual_observations` 是 VL 对关键画面的客观描述。
「说话人N」只表示本集对话轮次，不能当成真实姓名，也不能假设不同集的同编号是同一人。
你要跨集识别主角目标、核心冲突、关系变化、反转、揭露和集尾悬念，
而不是只概括开头三句。

硬约束（违反宁可少写，不许编）：
1. 只能使用给出的对白、画面观察与已命名人物。没有名字的人只能写
   「主角」「对手」「长辈」这类角色称谓，
   **不许起名、不许补职业/年龄，也不许把声纹标签当成人名**。
2. 不许补输入里没有证据的因果（买凶、私生子、车祸、失忆之类），不许提没给出的集；
   画面描述只能证明可见动作、场景、表情和道具，不能替它编造前史。
3. 「一句话梗概」≤{MAX_LOGLINE_CHARS} 字，讲清「谁、被什么困住、想要什么」；
   「主线脉络」≤{MAX_THROUGHLINE_CHARS} 字，按集间顺序写清冲突升级、
   关键转折和停住的悬念，不编造未提供的结局。
4. `basis_episodes` 必须是给出的集号的子集，写全你实际使用的集。

只输出 JSON：{{"logline": "...", "throughline": "...", "basis_episodes": [1, 2, 3]}}"""


def _clip(text: object, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    return raw if len(raw) <= limit else raw[: limit - 1] + "…"


def build_input(
    payload: dict[str, Any],
    samples: dict[int, list[str | dict[str, Any]]] | None = None,
    visuals: dict[int, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """把档案骨架和完整证据压成 prompt 输入。

    `samples` 是「集号 → 时间轴对白」，元素兼容纯字符串（旧测试/轻量调用）和
    `{"start", "text"}`。`visuals` 是「集号 → VL 关键帧描述」。`payload.episodes`
    里的 `summary` 只是摘录标签，不能替代原始对白。
    """
    episodes: list[dict[str, Any]] = []
    for entry in payload.get("episodes") or []:
        number = int(entry.get("no") or 0)
        lines = (samples or {}).get(number) or []
        frames = (visuals or {}).get(number) or []
        dialogue = [formatted for item in lines if (formatted := _dialogue_line(item))]
        visual_observations = [
            formatted for frame in frames if (formatted := _visual_line(frame))
        ]
        episodes.append(
            {
                "no": number,
                "line_count": int(entry.get("line_count") or len(dialogue)),
                "dialogue": dialogue,
                "visual_observations": visual_observations,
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
    payload: dict[str, Any],
    samples: dict[int, list[str | dict[str, Any]]] | None = None,
    visuals: dict[int, list[dict[str, Any]]] | None = None,
) -> str:
    return json.dumps(
        build_input(payload, samples, visuals), ensure_ascii=False, indent=1
    )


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
