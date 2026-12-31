"""双人 A/B 音色槽位解析、同源警告与合成音色审计。

本地克隆引擎的 A/B 槽位是参考音频路径；云端引擎的 A/B 槽位是服务商音色 ID，
已知百炼模型代际未显式配置时给一对默认男女声。无法区分时回落主音色并给出
同源警告，不硬拦合成。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.tts import cloud_voices
from dramaclip.engines.tts.factory import canonical_engine

logger = logging.getLogger(__name__)

# 双人槽位（modes_p2 的 A/B）硬编码的 Edge 音色名 → 角色档。克隆引擎下按角色档
# 读 `tts.voice.<引擎>.a` / `.b` 的第二条参考音：一个人的音色配两个角色，观众听到
# 的是「自己跟自己对话」，那是模式设计上就废掉了，不是音质问题。
_DUAL_SLOT_BY_EDGE_VOICE = {
    "zh-CN-YunxiNeural": "a",
    "zh-CN-XiaoyiNeural": "b",
}

_DUAL_CLOUD_ENGINES = frozenset(cloud_voices.CLOUD_TTS_ENGINES)


def _dual_slot_for_voice(voice: Any) -> str:
    """方案生成期写入的 Edge 占位音色名 → 双人 A/B 槽位。"""
    return _DUAL_SLOT_BY_EDGE_VOICE.get(str(voice or "").strip(), "")


def _voice_path(value: Any, data_dir: Path | None = None) -> Path | None:
    text = str(value or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if (
        not path.is_absolute()
        and data_dir is not None
        and (path.suffix or "/" in text or "\\" in text)
    ):
        path = Path(data_dir) / path
    try:
        return path.resolve(strict=False)
    except OSError:
        return path


def _voice_identity(value: Any, data_dir: Path | None = None) -> str:
    """比较两把嗓子是否同源；预置音色按名字比，参考音按解析后的路径比。"""
    text = str(value or "").strip()
    if not text:
        return ""
    path = _voice_path(text, data_dir)
    looks_like_file = bool(Path(text).suffix or "/" in text or "\\" in text)
    if looks_like_file or (path is not None and path.exists()):
        return os.path.normcase(str(path))
    return text.lower()


def _is_voice_file(value: Any, data_dir: Path | None = None) -> bool:
    path = _voice_path(value, data_dir)
    return path is not None and path.is_file()


def _dual_slot_identity(
    *,
    engine: str,
    slot: str,
    item: Any,
    settings: dict[str, Any],
    model: str,
    default_voice: str,
    data_dir: Path | None,
) -> tuple[str, bool]:
    """返回 A/B 槽位最终音色身份，以及它是否来自显式槽位配置。"""
    configured = str(settings.get(f"tts.voice.{engine}.{slot}") or "").strip()
    item_voice = str(getattr(item, "voice", "") or "").strip()

    if engine == "audiocpp":
        if _is_voice_file(configured, data_dir):
            return configured, True
        if _is_voice_file(item_voice, data_dir):
            return item_voice, True
        return default_voice, False

    if engine in _DUAL_CLOUD_ENGINES:
        return (
            cloud_voices.resolve_dual_slot_voice(
                engine, model, slot, configured, default_voice
            ),
            bool(configured),
        )

    # Edge 的方案占位名本身就是两个不同系统音色；其它未知引擎不做槽位猜测。
    return item_voice or default_voice, bool(item_voice)


def dual_voice_conflict_warning(
    items: list[Any] | None,
    settings: dict[str, Any] | None = None,
    *,
    engine: str,
    default_voice: str = "",
    data_dir: Path | None = None,
) -> str | None:
    """检查双人 A/B 是否会落到同一把嗓子；无法安全推断时不报警。"""
    engine = canonical_engine(engine)
    if engine not in {"audiocpp", "edge", *_DUAL_CLOUD_ENGINES}:
        return None
    settings = settings or {}
    model = str(settings.get("tts.model") or "")

    first_by_slot: dict[str, Any] = {}
    for item in items or []:
        slot = _dual_slot_for_voice(getattr(item, "voice", ""))
        if slot and slot not in first_by_slot:
            first_by_slot[slot] = item
    if "a" not in first_by_slot or "b" not in first_by_slot:
        return None

    identities: dict[str, str] = {}
    explicit_slots: set[str] = set()
    for slot in ("a", "b"):
        voice, explicit = _dual_slot_identity(
            engine=engine,
            slot=slot,
            item=first_by_slot[slot],
            settings=settings,
            model=model,
            default_voice=default_voice,
            data_dir=data_dir,
        )
        identities[slot] = _voice_identity(voice, data_dir)
        if explicit:
            explicit_slots.add(slot)

    if identities["a"] and identities["b"] and identities["a"] != identities["b"]:
        return None

    if engine == "audiocpp":
        if explicit_slots == {"a", "b"}:
            detail = "A/B 配置的是同一条参考音"
        else:
            detail = "A/B 没有各自独立的参考音，未单独配置的角色会回落到同一把主音色"
        action = "为 A/B 选择不同参考音"
    else:
        if explicit_slots == {"a", "b"}:
            detail = "A/B 配置的是同一个云端音色"
        else:
            detail = "A/B 没有各自独立的云端音色，未单独配置的角色会回落到同一把主音色"
        action = "为 A/B 选择不同音色"
    return (
        "双人对谈需要两把可区分的嗓子；当前"
        f"{detail}，成片会像同一个人自问自答。"
        f"请在语音设置中{action}后重新合成。"
    )


def resolve_item_voice(
    *,
    engine: str,
    voice: str,
    model: str,
    settings: dict[str, Any],
    default_voice: Callable[[], str],
    accepts_voice: Callable[[str, str], bool],
) -> str:
    """一段该用哪个音色：段级优先，双人 A/B 再按角色槽位解析。"""
    slot = _dual_slot_for_voice(voice)
    if engine == "audiocpp":
        if slot:
            configured = str(settings.get(f"tts.voice.{engine}.{slot}") or "").strip()
            if configured and Path(configured).is_file():
                return configured
            return default_voice()
        if voice and Path(voice).is_file():
            return voice
        return default_voice()

    if slot and engine in _DUAL_CLOUD_ENGINES:
        configured = str(settings.get(f"tts.voice.{engine}.{slot}") or "").strip()
        return cloud_voices.resolve_dual_slot_voice(
            engine,
            model,
            slot,
            configured,
            default_voice(),
        )

    if voice and accepts_voice(voice, model):
        return voice
    return default_voice()


def pool_dual_voice_warning(
    *,
    engine: str,
    items: list[Any],
    settings: dict[str, Any],
    default_voice: Callable[[], str],
    data_dir: Path | None,
) -> str | None:
    """双人 A/B 缺独立音色或实际同源时返回警告；否则 None。"""
    engine = canonical_engine(engine)
    if engine not in {"audiocpp", "edge", *_DUAL_CLOUD_ENGINES}:
        return None
    try:
        fallback = default_voice()
    except Exception:  # noqa: BLE001 - 解析失败交给逐段合成报准确错误，预检不抢异常
        fallback = ""
    return dual_voice_conflict_warning(
        items,
        settings,
        engine=engine,
        default_voice=fallback,
        data_dir=data_dir,
    )


def audit_voice_ref(engine: str, voice: str) -> str:
    """落库审计用音色引用：云端 ID 原样保留，本地参考音只存文件名。"""
    value = str(voice or "").strip()
    if engine == "audiocpp" and value:
        try:
            if Path(value).suffix:
                return Path(value).name[:160]
        except (TypeError, ValueError):
            return "local_reference"
    return value[:160]


def emit_voice_audit(
    on_audited: Callable[[dict[str, Any]], None] | None,
    item_id: str,
    engine: str,
    requested: str,
    voice: str,
    model: str,
    source: dict[str, str],
    fallback: bool,
) -> None:
    """把一次成功合成的引擎/音色摘要交给审计回调；旁路失败不影响出片。"""
    if on_audited is None:
        return
    try:
        on_audited({
            "engine": engine,
            "requested_engine": requested,
            "voice": audit_voice_ref(engine, voice),
            "model": model,
            "source": source.get("name", "unknown"),
            "fallback": bool(fallback),
        })
    except Exception:  # noqa: BLE001 - 审计旁路不能影响出片主链
        logger.debug("TTS 音色审计回调失败：%s", item_id, exc_info=True)
