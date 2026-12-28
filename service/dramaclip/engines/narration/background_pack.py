"""背景资料包：用户提供的授权外部事实源（有效增量自检与写稿共用）。

数据住 ``projects.settings["background_pack"]``：允许存 JSON 字符串、对象
``{"items": [...]}`` 或条目数组。每条必须带 id / type / title / content / source /
rights；``rights=study_reference`` 只用于对比分析与找角度，不能作为外部事实引用。
读取路径一律宽松清洗（坏条目丢弃），写入路径（API 校验）严格报错。
"""

from __future__ import annotations

import json
import re
from typing import Any

SETTINGS_KEY = "background_pack"
PACK_TYPES = frozenset({"industry", "genre", "real_world", "other"})
RIGHTS = frozenset({"user_supplied", "licensed", "study_reference"})
CITABLE_RIGHTS = frozenset({"user_supplied", "licensed"})
MAX_ITEMS = 50
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_TITLE_MAX = 120
_CONTENT_MAX = 4000
_SOURCE_MAX = 300
_BLOCK_ITEMS = 8


def _raw_items(raw: Any) -> list[Any]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, dict):
        items = raw.get("items")
        return list(items) if isinstance(items, list) else []
    if isinstance(raw, list):
        return list(raw)
    return []


def _clean_item(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    item_id = str(raw.get("id") or "").strip()
    kind = str(raw.get("type") or "").strip()
    title = str(raw.get("title") or "").strip()[:_TITLE_MAX]
    content = str(raw.get("content") or "").strip()[:_CONTENT_MAX]
    source = str(raw.get("source") or "").strip()[:_SOURCE_MAX]
    rights = str(raw.get("rights") or "user_supplied").strip()
    if not _ID_RE.match(item_id) or kind not in PACK_TYPES or not title or not content:
        return None
    if not source or rights not in RIGHTS:
        return None
    return {
        "id": item_id,
        "type": kind,
        "title": title,
        "content": content,
        "source": source,
        "rights": rights,
    }


def parse_pack(raw: Any) -> list[dict[str, str]]:
    """宽松读：逐条清洗、去重 id、超出上限截断；坏条目跳过，不掀整包。"""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_item in _raw_items(raw):
        item = _clean_item(raw_item)
        if item is None or item["id"] in seen:
            continue
        seen.add(item["id"])
        out.append(item)
        if len(out) >= MAX_ITEMS:
            break
    return out


def validate_pack(raw: Any) -> list[dict[str, str]]:
    """严格校验（写入入口用）：任何一条不合法都抛 ValueError，附可定位原因。"""
    raw_items = _raw_items(raw)
    if len(raw_items) > MAX_ITEMS:
        raise ValueError(f"背景资料最多 {MAX_ITEMS} 条")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw_item in enumerate(raw_items, start=1):
        if not isinstance(raw_item, dict):
            raise ValueError(f"第 {index} 条必须是对象")
        item_id = str(raw_item.get("id") or "").strip()
        if not _ID_RE.match(item_id):
            raise ValueError(f"第 {index} 条 id 不合法：{item_id!r}（字母/数字/下划线/短横线）")
        if item_id in seen:
            raise ValueError(f"第 {index} 条 id 重复：{item_id}")
        kind = str(raw_item.get("type") or "").strip()
        if kind not in PACK_TYPES:
            allowed = "/".join(sorted(PACK_TYPES))
            raise ValueError(f"第 {index} 条 type 不合法：{kind!r}（{allowed}）")
        rights = str(raw_item.get("rights") or "user_supplied").strip()
        if rights not in RIGHTS:
            allowed = "/".join(sorted(RIGHTS))
            raise ValueError(f"第 {index} 条 rights 不合法：{rights!r}（{allowed}）")
        for field in ("title", "content", "source"):
            if not str(raw_item.get(field) or "").strip():
                raise ValueError(f"第 {index} 条缺少 {field}")
        item = _clean_item({**raw_item, "id": item_id, "type": kind, "rights": rights})
        if item is None:
            raise ValueError(f"第 {index} 条字段超限或不合法")
        seen.add(item_id)
        out.append(item)
    return out


def citable_ids(items: list[dict[str, str]]) -> set[str]:
    """可作为外部事实依据引用的资料 id（study_reference 不可当事实依据）。"""
    return {item["id"] for item in items if item["rights"] in CITABLE_RIGHTS}


def all_ids(items: list[dict[str, str]]) -> set[str]:
    return {item["id"] for item in items}


def _score(item: dict[str, str], terms: set[str]) -> int:
    text = f"{item['title']} {item['content']}"
    return sum(1 for term in terms if term and term in text)


def pack_block(items: list[dict[str, str]], query: str = "", limit: int = _BLOCK_ITEMS) -> str:
    """背景资料进提示词的受控片段：按与 query 的字面重合挑前 N 条，标明 id 与授权档。"""
    if not items:
        return ""
    parts = re.split(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?]+", query)
    terms = {part for part in parts if len(part) >= 2}
    ranked = sorted(range(len(items)), key=lambda index: (-_score(items[index], terms), index))
    picked = [items[index] for index in ranked[: max(1, limit)]]
    lines = [
        "【背景资料包（唯一允许引用的外部事实源；引用时必须写资料 id）】\n"
        "授权档说明：user_supplied / licensed 可作为外部事实依据；"
        "study_reference 只用于对比分析与找角度，不得把原文台词、真实剧名或独有桥段直接搬进文案。"
    ]
    for item in picked:
        lines.append(
            f"- {item['id']} [{item['type']} · {item['rights']}] {item['title']}："
            f"{item['content']}（来源：{item['source']}）"
        )
    return "\n".join(lines)
