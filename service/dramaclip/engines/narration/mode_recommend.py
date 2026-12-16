"""AI 模式推荐（出片中心阶段①）：按题材与高光推 3 个模式，随项目缓存。

推荐一次算好存进项目设置（`CACHE_KEY` 键），进页面秒出；「重新推荐」显式刷新。
LLM 未配置/失败/返回不合法时回退静态三件套——推荐纯按内容适配、不强制掺
「无需文案」保底位（模型稳定性由用户选型保障，业主裁决 2026-09-29）。不足三个
时按通用序补位并如实标注，保证预选框始终有三个可勾项。

数据边界（2026-11-28 解耦）：本模块不再 import storage.repos——调用方（api 层）
把剧集清单与分析记录读好递进来，这里只出纯逻辑与要写回的缓存载荷；DB 读写
的活儿归 api/narration 的 RPC 处理器。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from typing import Any

from dramaclip.engines.llm_trace import set_prompt_key
from dramaclip.engines.narration import mode_meta
from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES
from dramaclip.engines.narration.pipeline import RETIRED_MODES
from dramaclip.engines.semantic.llm_client import LlmUnavailable, client_for, is_configured

_LOGGER = logging.getLogger(__name__)

_RECOMMEND_COUNT = 3
CACHE_KEY = "mode_recommendation"
_RECOMMEND_TIMEOUT_S = 60.0
#: LLM 缺位时的静态组合与补位顺序：叙事强 → 节奏快 → 门槛最低，通用可用的次序。
_FALLBACK_ORDER = ["dialogue_narration", "cross_narration", "raw_clip"]

#: 可供应模式（下线模式不进推荐面：进菜单=LLM 可选=出片页自动勾上=撞「模式暂未支持」，
# 2026-11-12 真机实锤——已下线的高光混剪曾从全量标签表混进推荐并被缓存）。
# 标签表已随完全清除同步瘦身，这层过滤是给「下次下线」与历史缓存兜底的。
def _offerable(settings: dict[str, str]) -> dict[str, str]:
    """当前真能推荐的卡：内置 + 未归档变体，剔除软下架与退役模式。

    菜单不能再是模块级静态表：用户隐藏基础模式会连它的变体一起藏，归档变体
    也要立刻从推荐面消失；变体则与内置卡同权进入菜单。
    """
    return {
        card.mode: card.label
        for card in mode_meta.merged_cards(settings)
        if not card.hidden and card.mode not in RETIRED_MODES
    }


def _system(offerable: dict[str, str]) -> str:
    menu = "\n".join(f"- {mode}: {label}" for mode, label in offerable.items())
    return (
        "你是短剧推广出片顾问。根据剧集的题材与高光信息，从模式菜单里挑出最"
        f"适合推广的 {_RECOMMEND_COUNT} 个模式，只输出 JSON："
        '{"modes": [{"mode": "模式id", "reason": "一句话理由，不超过15字，必须引用'
        '剧集内容依据（题材/反转/冲突密度），不许空泛"}]}。\n模式菜单：\n' + menu
    )


def _fallback_order(offerable: dict[str, str]) -> list[str]:
    """补位顺序：通用三件套 → 其余内置 → 变体；全程跳过不可用卡。"""
    order = [mode for mode in _FALLBACK_ORDER if mode in offerable]
    order.extend(mode for mode in SUPPORTED_MODES if mode in offerable and mode not in order)
    order.extend(mode for mode in offerable if mode not in order)
    return order


def recommend(
    cache_raw: Any,
    episodes: list[dict[str, Any]],
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    settings: dict[str, str],
    *,
    refresh: bool,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """纯函数核心：返回 (给前端的结果, 要写回项目设置的缓存载荷；无变化为 None)。

    有缓存且未要求刷新直接回（载荷 None = 不写）；老缓存可能带着退役模式
    （推荐菜单曾按全量标签表生成）：读到就净化——剔除、按通用序补回三个、
    返回净化结果并要求写回（不写回等于每次读都当坏缓存处理）。
    """
    offerable = _offerable(settings)
    cache_hit = not refresh and isinstance(cache_raw, dict) and cache_raw.get("modes")
    if cache_hit:
        raw_modes = cache_raw.get("modes")
        kept = _drop_retired(raw_modes, offerable)
        if len(kept) == len(raw_modes if isinstance(raw_modes, list) else []):
            return cache_raw, None
        purified = {
            **cache_raw,
            "modes": _fallback(kept, "已剔除不可用模式", offerable),
        }
        return purified, purified
    result = _compute(episodes, analysis_by_id, settings)
    return result, result


def _compute(
    episodes: list[dict[str, Any]],
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    settings: dict[str, str],
) -> dict[str, Any]:
    genre, reasons = _content_facts([str(ep["id"]) for ep in episodes], analysis_by_id)
    modes = _ask_llm(settings, genre, reasons)
    return {"modes": modes, "genre": genre, "at": int(time.time() * 1000)}


def _content_facts(
    episode_ids: list[str],
    analysis_by_id: Mapping[str, dict[str, Any] | None],
) -> tuple[str, list[str]]:
    """从各集分析记录里取推荐依据：题材（首个非空）+ 高光理由（跨集聚合，最多 6 条）。"""
    genre = ""
    reasons: list[str] = []
    for episode_id in episode_ids:
        record = analysis_by_id.get(episode_id)
        if record is None:
            continue
        if genre == "" and record["genre"]:
            genre = str(record["genre"])
        try:
            highlights = json.loads(record["highlights"] or "[]")
        except json.JSONDecodeError:
            continue
        for item in highlights[:2]:
            reason = str(item.get("reason") or "").strip()
            if reason and reason not in reasons:
                reasons.append(reason)
        if genre != "" and len(reasons) >= 6:
            break
    return genre, reasons[:6]


def _ask_llm(settings: dict[str, str], genre: str, reasons: list[str]) -> list[dict[str, str]]:
    offerable = _offerable(settings)
    if not is_configured(settings):
        return _fallback([], "LLM 未配置", offerable)
    facts = [f"题材：{genre}"] if genre else []
    facts.extend(f"- {reason}" for reason in reasons)
    if len(facts) <= 1:
        facts.append("-（高光理由缺失，仅凭题材判断）")
    client = client_for(settings, min_timeout_s=_RECOMMEND_TIMEOUT_S)
    try:
        set_prompt_key("narration.mode_recommend")
        raw = client.chat_json(_system(offerable), "\n".join(facts))
    except LlmUnavailable as exc:
        return _fallback([], f"LLM 不可用（{exc}）", offerable)
    except Exception as exc:  # noqa: BLE001 - 返回不合法也是回退，不是异常
        # 异常类名不许进用户文案（「补位（返回不合法（ValidationError））」是内部话术），
        # 但回退本身必须落日志：静默换静态三件套等于推荐结果凭空变了却无人负责。
        _LOGGER.warning(
            "AI 模式推荐返回不合法，改用静态三件套：%s: %s", type(exc).__name__, str(exc)[:200]
        )
        return _fallback([], "AI 返回格式不合法", offerable)
    picked = _validate(raw, offerable)
    if not picked:
        return _fallback([], "AI 推荐结果不在模式菜单内，已换为通用推荐", offerable)
    return _pad(picked, offerable)


def _validate(raw: Any, offerable: dict[str, str]) -> list[dict[str, str]]:
    """筛出菜单内的合法模式（去重）；mode 兼容 id 或中文标签（LLM 偶尔
    返回「剧情解说」这类中文名而非 id，能唯一映射回可供应 id 就不整条丢弃）——
    已下线、已隐藏、已归档的 id 和标签都映射不上，天然被这条滤掉。
    """
    out: list[dict[str, str]] = []
    label_to_id = {label: mode for mode, label in offerable.items()}
    if not isinstance(raw, dict):
        return out
    for item in raw.get("modes") or []:
        if not isinstance(item, dict):
            continue
        mode = str(item.get("mode") or "").strip()
        mode = label_to_id.get(mode, mode)
        if mode not in offerable or any(p["mode"] == mode for p in out):
            continue
        reason = str(item.get("reason") or "").strip()[:40] or offerable[mode]
        out.append({"mode": mode, "reason": reason})
    return out[:_RECOMMEND_COUNT]


def _drop_retired(items: Any, offerable: dict[str, str]) -> list[dict[str, str]]:
    """缓存里的不可用模式剔除；形状不是列表或全被剔空都返回空表（交补位）。"""
    out: list[dict[str, str]] = []
    if not isinstance(items, list):
        return out
    for item in items:
        if isinstance(item, dict) and str(item.get("mode") or "") in offerable:
            out.append(
                {"mode": str(item["mode"]), "reason": str(item.get("reason") or "")[:40]}
            )
    return out


def _fallback(
    picked: list[dict[str, str]], reason: str, offerable: dict[str, str]
) -> list[dict[str, str]]:
    """静态兜底：保留 LLM 给出的合法项，按通用序补足三个，补位如实标注。"""
    out = list(picked)
    for mode in _fallback_order(offerable):
        if len(out) >= _RECOMMEND_COUNT:
            break
        if any(p["mode"] == mode for p in out):
            continue
        out.append({"mode": mode, "reason": f"补位（{reason}）"})
    return out[:_RECOMMEND_COUNT]


def _pad(picked: list[dict[str, str]], offerable: dict[str, str]) -> list[dict[str, str]]:
    return _fallback(picked, "LLM 只给出部分", offerable)
