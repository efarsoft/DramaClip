"""LLM 全篇角色消解：把跨集对白交给模型做实体/称谓/别名判断。

与 :mod:`character_naming` 的分工：

- 规则引擎只认「自报」「呼语后应答」这类**局部硬证据**，在快剪短剧（每集 1 分钟、
  呼语稀疏、大量「爸/妈/顾总」称谓）上常常零产出；
- 本模块把带「集号|标签」的全篇对话发给模型，让它结合上下文判断称谓对应谁、
  跨集标签是否同一规范名。模型输出**仍是待确认建议**，不直接写映射。

本模块只负责 Prompt 构造、模型返回的严格校验与多来源候选融合；网络调用在
``flows.character_resolve_flow``，便于单测打桩、不在引擎里连网。
"""

from __future__ import annotations

import re
from typing import Any

#: 送入模型的单集台词上限与单行字数：短剧单集很短，封顶是为异常长集兜底 token。
_MAX_LINES_PER_EPISODE = 120
_MAX_LINE_CHARS = 60
_MAX_EPISODES = 200

CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1}

#: 模型偶尔把编号/代词/叙述提示当名字，这些一律不接受为命名建议。
_BLOCKED_NAMES = {
    "旁白", "画外音", "未知", "未命名", "众人", "群众", "路人", "角色", "说话人",
    "我", "你", "他", "她", "它", "我们", "你们", "他们", "她们", "自己", "对方",
    "男人", "女人", "男孩", "女孩", "老人", "小孩", "声音",
}

_KEY_RE = re.compile(r"^\d+\|.+$")
_SPEAKER_PREFIX_RE = re.compile(r"^[sS]\d+")
_SENTENCE_PUNCT_RE = re.compile(r"[，。！？；,.!?;]")
_HAS_WORD_RE = re.compile(r"[一-龥A-Za-z]")
_PRONOUN_RE = re.compile(r"[我你他她]")
#: 出现这些对白句式词，基本可断定模型把一句台词误当成了名字。
_SENTENCE_WORDS = (
    "怎么", "什么", "为什么", "怎样", "不听", "解释", "知道", "告诉", "看看",
    "不要", "不能", "可以", "就是", "这个", "那个", "我们", "你们", "他们",
)
#: 中文人名/称谓通常很短；含间隔号的译名允许更长。
_MAX_CJK_NAME_LEN = 6


SYSTEM_PROMPT = (
    "你是短剧角色身份消解专家。输入是按集排列的对白，"
    "每行行首是「集号|说话人标签」，例如 `1|S02`。\n"
    "这些 S01/S02 是声纹分离的集内临时标签，不同集的同一标签不保证是同一人。\n\n"
    "请结合全篇剧情、称呼与应答关系，判断每个标签对应的角色名：\n"
    "1. 角色自报姓名（如“我是顾晏辰”）命名当前说话人；"
    "呼语里的名字（如“子瑶你别走”）属于之后回应的人，不是喊人的人。\n"
    "2. 称谓要结合上下文归并到具体角色：如“爸/妈/顾总/赵秘书”，"
    "能确定全名就输出全名；不能确定时输出稳定称谓（如“母亲”“顾总”），"
    "不要保留 S0x 编号。\n"
    "3. 同一角色在多集、多个标签下应使用同一个规范名（优先全名）；"
    "别名、昵称、称谓指向同一人时规范名保持一致。同一集内若证据表明确为声纹拆分，"
    "多个标签也可使用同一规范名；但证据不足时不要把明显不同立场的对话方强行合并。\n"
    "4. 证据不足、无法判断的标签不要输出，low 置信也会被丢弃；"
    "绝不允许编造输入中没有依据的姓名。\n"
    "5. name 必须是 1~12 字的人名或称谓，"
    "不能是一句话、代词、编号或“旁白/未知”。\n\n"
    "只输出一个 JSON 对象，不要输出解释性散文，结构：\n"
    "{\n"
    '  "characters": [\n'
    '    {"speaker_key": "1|S02", "name": "顾子瑶",'
    ' "confidence": "high|medium|low",\n'
    '     "aliases": ["子瑶"], "reason": "一句话依据，不超过40字"}\n'
    "  ]\n"
    "}\n"
    "speaker_key 必须原样取自输入行首，不得虚构集号或标签。"
)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def build_user_prompt(
    per_episode: list[tuple[int, list[dict[str, Any]]]],
    *,
    rule_hints: dict[str, str] | None = None,
    known_mapping: dict[str, str] | None = None,
    aliases: dict[str, str] | None = None,
) -> str:
    """把跨集对白压成紧凑文本；规则线索与已归一角色名作为参考。"""
    blocks: list[str] = []
    for number, segments in sorted(per_episode)[:_MAX_EPISODES]:
        lines: list[str] = []
        for item in segments[:_MAX_LINES_PER_EPISODE]:
            speaker = str(item.get("speaker") or "").strip()
            text = str(item.get("text") or "").strip()
            if not speaker or not text:
                continue
            lines.append(f"{number}|{speaker}：{_clip(text, _MAX_LINE_CHARS)}")
        if lines:
            blocks.append(f"第 {number} 集\n" + "\n".join(lines))

    hint_sections: list[str] = []
    if rule_hints:
        hint_lines = [f"- {key} → {name}" for key, name in sorted(rule_hints.items())]
        if hint_lines:
            hint_sections.append(
                "规则引擎从自报/呼语应答得到的线索（可参考，仍需结合全篇判断）：\n"
                + "\n".join(hint_lines[:80])
            )

    if known_mapping:
        known_lines = [
            f"- {key} → {name}" for key, name in sorted(known_mapping.items()) if "|" in key
        ]
        if known_lines:
            hint_sections.append(
                "已采纳的集内角色映射；没有更强反证时必须沿用同一规范名：\n"
                + "\n".join(known_lines[:120])
            )

    if aliases:
        alias_lines = [f"- {alias} = {canonical}" for alias, canonical in sorted(aliases.items())]
        if alias_lines:
            hint_sections.append(
                "已知全局称谓/别名归一；这些称呼指向同一规范角色：\n"
                + "\n".join(alias_lines[:120])
            )

    hint_text = "".join("\n\n" + section for section in hint_sections)
    return "对白如下：\n\n" + "\n\n".join(blocks) + hint_text


def valid_speaker_keys(
    per_episode: list[tuple[int, list[dict[str, Any]]]],
) -> set[str]:
    """输入中真实出现过的 ``集|标签`` 集合，用于拒绝模型幻觉键。"""
    keys: set[str] = set()
    for number, segments in per_episode:
        for item in segments:
            speaker = str(item.get("speaker") or "").strip()
            if speaker:
                keys.add(f"{number}|{speaker}")
    return keys


def clean_name(raw: object) -> str | None:
    """返回可接受的人名/称谓；句子、编号、代词、纯标点一律 None。"""
    name = " ".join(str(raw or "").split()).strip("\"'“”‘’「」【】[]()（） ")
    if not name or len(name) > 12:
        return None
    if name in _BLOCKED_NAMES:
        return None
    if _SPEAKER_PREFIX_RE.match(name) or name.isdigit():
        return None
    if _SENTENCE_PUNCT_RE.search(name):
        return None
    if not _HAS_WORD_RE.search(name):
        return None
    # 中文短名/称谓上限 6 字（含间隔号的译名放宽到 12）；拉丁名按总长 12。
    if "·" not in name and re.search(r"[一-龥]", name) and len(name) > _MAX_CJK_NAME_LEN:
        return None
    if any(word in name for word in _SENTENCE_WORDS):
        return None
    if len(name) >= 3 and _PRONOUN_RE.search(name):
        return None
    return name


def _confidence(raw: object) -> str:
    value = str(raw or "").strip().lower()
    if value in CONFIDENCE_RANK:
        return value
    if value in ("高", "高可信", "确定"):
        return "high"
    if value in ("中", "中可信", "可能"):
        return "medium"
    return "low"


def _extract_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for field in ("characters", "results", "data", "items"):
            candidate = raw.get(field)
            if isinstance(candidate, list):
                return [item for item in candidate if isinstance(item, dict)]
    return []


def parse_suggestions(
    raw: Any,
    valid_keys: set[str],
    *,
    min_confidence: str = "medium",
) -> list[dict[str, Any]]:
    """校验模型输出为建议行（尚未含 episode_id）。

    非法 speaker_key / 非法名字 / 低于置信门槛的条目逐条丢弃，不因为一条坏输出
    丢掉整份结果。返回行带 ``source='llm'`` 与一条可展示依据。
    """
    floor = CONFIDENCE_RANK.get(min_confidence, 2)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in _extract_list(raw):
        key = str(item.get("speaker_key") or item.get("key") or "").strip()
        if not _KEY_RE.match(key) or key not in valid_keys or key in seen:
            continue
        name = clean_name(item.get("name"))
        if name is None:
            continue
        confidence = _confidence(item.get("confidence"))
        if CONFIDENCE_RANK[confidence] < floor:
            continue

        episode_text, label = key.split("|", 1)
        reason = _clip(str(item.get("reason") or ""), 80)
        raw_aliases = item.get("aliases")
        aliases: list[str] = []
        if isinstance(raw_aliases, list):
            for raw_alias in raw_aliases:
                alias = clean_name(raw_alias)
                if alias and alias != name and alias not in aliases:
                    aliases.append(alias)
        evidence_text = reason
        if not evidence_text and aliases:
            evidence_text = "AI 全篇推断，别名：" + "、".join(aliases[:4])
        if not evidence_text:
            evidence_text = "AI 结合全篇对话推断"

        seen.add(key)
        out.append(
            {
                "episode_number": int(episode_text),
                "speaker_key": key,
                "label": label,
                "name": name,
                "confidence": confidence,
                "score": CONFIDENCE_RANK[confidence],
                "self_reports": 0,
                "vocative_replies": 0,
                "evidence": [{"kind": "llm", "text": evidence_text, "at": 0}],
                "aliases": aliases[:6],
                "source": "llm",
            }
        )
    return out


def merge_candidates(
    rule_rows: list[dict[str, Any]],
    llm_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """同一 ``集|标签`` 融合规则与 LLM 候选，每键保留一条。

    排序：置信档位为主；同档时规则的自报/呼语原句是可回溯硬证据，优先于模型推断。
    规则引擎在本剧常零产出，因此 LLM 主要负责补规则没覆盖的键；只有两边都给了
    同一键且结论不同时，这个优先级才生效。
    """

    def rank(row: dict[str, Any]) -> tuple[int, int]:
        confidence = CONFIDENCE_RANK.get(str(row.get("confidence")), 0)
        source_bonus = 1 if str(row.get("source")) == "rule" else 0
        return confidence, source_bonus

    best: dict[str, dict[str, Any]] = {}
    for row in [*rule_rows, *llm_rows]:
        key = str(row["speaker_key"])
        incumbent = best.get(key)
        if incumbent is None or rank(row) > rank(incumbent):
            best[key] = row
    return list(best.values())
