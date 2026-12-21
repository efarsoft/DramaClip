"""角色名归一（0.2.8 F 线）：先出术语表，再看影响，最后批量落键。

三条纪律，每条都对应一个已发生过的错：

1. **不做正则直改台词**。改名只写 `speaker.mapping` 的称呼键，ASR 原文与字幕文本
   零改动——字幕是证据，改了就没法回头核。
2. **只写「集号|标签」的集内键，不写裸标签键**。裸键是跨集覆盖：第 9 集的「角色A」
   可能是另一个人，写裸键等于把两个人并成一个，而且没人会收到报错。
3. **应用前先给影响**：每条术语给出「哪几集、多少句、会不会覆盖现有名字、会不会把
   同一集的两个标签并成一个人」。看完再点应用，不是点了才知道。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.analysis.speaker_identity import speaker_key
from dramaclip.infra import config
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo

ALIAS_TABLE_KEY = "speaker_alias_table"
SPEAKER_MAPPING_KEY = config.SPEAKER_MAPPING_KEY
_MAPPED_EMPTY = "未标注"
"""没有说话人标注的行（单声道/没跑分离）不参与改名：它们不是「一个人」。"""


def _settings(context: AppContext, project_id: str) -> dict[str, Any]:
    return projects_repo.get_settings(context.conn, project_id)


def _json_dict(raw: object) -> dict[str, str]:
    try:
        parsed = json.loads(str(raw)) if raw else {}
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if str(k).strip() and str(v).strip()}


def read_table(context: AppContext, project_id: str) -> dict[str, str]:
    """当前术语表（先给页面回显，用户改完再应用）。"""
    return _json_dict(_settings(context, project_id).get(ALIAS_TABLE_KEY))


def inventory(context: AppContext, project_id: str) -> list[dict[str, Any]]:
    """全剧出现过的角色标签：集数 + 句数 + 现在的称呼。术语表从这份清单里挑，不靠手打。"""
    mapping = _json_dict(_settings(context, project_id).get(SPEAKER_MAPPING_KEY))
    per_label: dict[str, dict[str, Any]] = {}
    for episode, labels in _scan(context, project_id).items():
        for label, count in labels.items():
            entry = per_label.setdefault(
                label, {"label": label, "episodes": [], "sentences": 0, "names": set()}
            )
            entry["episodes"].append(episode)
            entry["sentences"] += count
            name = mapping.get(speaker_key(episode, label)) or mapping.get(label)
            if name:
                entry["names"].add(str(name))
    out = [
        {
            "label": entry["label"],
            "episodes": sorted(entry["episodes"]),
            "sentences": entry["sentences"],
            "current_names": sorted(entry["names"]),
        }
        for entry in per_label.values()
    ]
    out.sort(key=lambda item: (-int(item["sentences"]), str(item["label"])))
    return out


def _scan(context: AppContext, project_id: str) -> dict[int, dict[str, int]]:
    """集号 → 标签 → 句数（只数真分析过、带说话人的台词）。"""
    out: dict[int, dict[str, int]] = {}
    for episode in episodes_repo.list_by_project(context.conn, project_id):
        number = int(episode.get("episode_number") or 0)
        record = analysis_repo.get(context.conn, str(episode["id"]))
        if record is None:
            continue
        labels = out.setdefault(number, {})
        try:
            segments = json.loads(str(record.get("asr_segments") or "[]"))
        except (TypeError, ValueError):
            continue
        for item in segments if isinstance(segments, list) else []:
            if not isinstance(item, dict):
                continue
            speaker = str(item.get("speaker") or "").strip()
            if not speaker or speaker == _MAPPED_EMPTY:
                continue
            labels[speaker] = labels.get(speaker, 0) + 1
    return {number: labels for number, labels in out.items() if labels}


def preview(context: AppContext, project_id: str, aliases: dict[str, str]) -> dict[str, Any]:
    """影响预览：不落库、不改内存映射。"""
    scan = _scan(context, project_id)
    mapping = _json_dict(_settings(context, project_id).get(SPEAKER_MAPPING_KEY))
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    total = 0
    for alias, name in aliases.items():
        episodes = sorted(number for number, labels in scan.items() if alias in labels)
        sentences = sum(scan[number].get(alias, 0) for number in episodes)
        existing = sorted(
            {
                str(mapping[speaker_key(number, alias)])
                for number in episodes
                if mapping.get(speaker_key(number, alias))
            }
        )
        rows.append(
            {
                "alias": alias,
                "name": name,
                "episodes": episodes,
                "sentences": sentences,
                "overrides": len(existing),
            }
        )
        total += sentences
        if not episodes:
            warnings.append(f"「{alias}」在所有已分析集里都没出现，这条不会生效")
        elif existing and set(existing) != {name}:
            warnings.append(
                f"「{alias}」有 {len(existing)} 集已经叫「{'、'.join(existing)}」，这次会改名"
            )
    warnings.extend(_merge_warnings(scan, aliases))
    return {
        "rows": rows,
        "total_sentences": total,
        "warnings": warnings,
        "inventory": inventory(context, project_id),
    }


def _merge_warnings(scan: dict[int, dict[str, int]], aliases: dict[str, str]) -> list[str]:
    """同一集里两个标签要叫同一个名字 = 把两个人并成一个，必须说出口。"""
    by_name: dict[str, set[str]] = {}
    for alias, name in aliases.items():
        by_name.setdefault(name, set()).add(alias)
    out: list[str] = []
    for name, group in by_name.items():
        if len(group) < 2:
            continue
        for number, labels in sorted(scan.items()):
            hit = sorted(label for label in group if label in labels)
            if len(hit) > 1:
                joined = '」「'.join(hit)
                out.append(
                    f"第 {number} 集里「{joined}」都会叫「{name}」——等于把 {len(hit)} 个人并成一个"
                )
                break
    return out


def _clean(aliases: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for alias, name in aliases.items():
        key = str(alias).strip()
        value = str(name).strip()
        if key and value:
            cleaned[key] = value
    return cleaned


def apply(context: AppContext, project_id: str, aliases: dict[str, str]) -> dict[str, Any]:
    """批量落键：术语表 + 集内称呼键**一次写**（单次 update_settings 即原子）。

    `story_bible` 的过期由哈希现算：映射一变，读档案的一方立刻看到 `stale=true`。
    这里**不重算档案**——重算要么烧一次模型，要么让用户以为称呼已经全剧生效。
    """
    cleaned = _clean(aliases)
    if not cleaned:
        raise ValueError("术语表是空的：至少要有一条「标签 → 名字」")
    scan = _scan(context, project_id)
    mapping = _json_dict(_settings(context, project_id).get(SPEAKER_MAPPING_KEY))
    keys = 0
    episodes: set[int] = set()
    for alias, name in cleaned.items():
        for number, labels in scan.items():
            if alias not in labels:
                continue
            mapping[speaker_key(number, alias)] = name
            keys += 1
            episodes.add(number)
    if keys == 0:
        raise ValueError("这些标签在所有已分析集里都没出现，没有可改的称呼")
    projects_repo.update_settings(
        context.conn,
        project_id,
        {
            SPEAKER_MAPPING_KEY: json.dumps(mapping, ensure_ascii=False),
            ALIAS_TABLE_KEY: json.dumps(cleaned, ensure_ascii=False),
        },
    )
    return {
        "ok": True,
        "keys": keys,
        "episodes": sorted(episodes),
        "names": cleaned,
    }
