"""配音容量预检、收短重写与音色审计回调。

付费 TTS 前的估算容量预检复用 TTS 后的同一套布局与收短校验，只替换文案、不合成
音频；实测放不下时的收短重合成循环也在这里，估算不准时由它兜底。两处都通过
``_validated_fit_rewrite`` 过同款长度与零容忍出口，语音审计回调把逐段实际使用的
引擎/音色记给调用方，失败不影响出片主链。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.narration import feasibility
from dramaclip.engines.narration.models import (
    PAUSE_BREATH_MIN_GAP_S,
    PAUSE_BREATH_S,
    PlanData,
)
from dramaclip.engines.narration.pace import MIN_CHAR_BUDGET, estimate_duration
from dramaclip.engines.narration.scene_selection import layout_after_tts
from dramaclip.engines.narration.synthesis import (
    LogFn,
    _align_to_hook_slot,
    _emit,
    _EnginePool,
)
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.narration.voice_slots import _dual_slot_for_voice
from dramaclip.engines.tts import base as tts_base
from dramaclip.engines.tts import emotion


def _fit_target_chars(gap_s: float, cps: float) -> int:
    """按可用空隙、呼吸扣减和实测/估算语速算收短目标字数。"""
    breath = PAUSE_BREATH_S if gap_s >= PAUSE_BREATH_MIN_GAP_S else 0.0
    return max(MIN_CHAR_BUDGET, int((gap_s - breath) * cps))


def _validated_fit_rewrite(
    slot: str,
    original: str,
    candidate: str | None,
    target_chars: int,
    log: LogFn | None,
) -> tuple[str | None, str]:
    """校验收短稿；返回 (正文, 原因)，原因 ok 时正文可用于替换/重合成。"""
    if not candidate or candidate.strip() == original.strip():
        return None, "same"
    new_text = candidate.strip()
    if len(new_text) > target_chars:
        _emit(
            log,
            f"旁白 {slot} 收短稿 {len(new_text)} 字仍超目标 ≤{target_chars}，"
            "弃用重写结果（免白付一轮 TTS）",
            "warn",
        )
        return None, "long"

    # 收短产出过全链同款两道零容忍出口：数字中文化与元叙述硬闸。
    new_text = repair_narration(new_text)
    from dramaclip.engines.narration.audit import (  # noqa: PLC0415 - 防 import 环
        _METANARRATIVE_RE,
    )

    if _METANARRATIVE_RE.search(new_text):
        _emit(log, f"旁白 {slot} 收短稿含元叙述字眼，弃用重写结果", "warn")
        return None, "invalid"
    return new_text, "ok"


def _prefit_estimated_capacity(
    plan: PlanData,
    source_durations: dict[str, float],
    rewrite_for_fit: Callable[[str, int], str | None] | None,
    scene_cuts: dict[str, list[float]] | None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None,
    log: LogFn | None,
    chars_per_second: float,
) -> dict[str, int]:
    """付费 TTS 前的估算容量预检（仅游标语义时间轴）。

    选景池/交叉模式会在实测音频后重新挑窗，不能用估算时长提前砍稿；双人/独白等
    模式主要靠游标让位，规划窗和集尾余量已能暴露明显超长稿。这里复用 TTS 后的同一
    套布局与收短校验，只替换文案、不合成音频；估算不准时仍由实测 fit 循环兜底。
    """
    stats = {"rounds": 0, "rewritten": 0, "accepted": 0, "rejected_same": 0,
             "rejected_long": 0, "rejected_invalid": 0, "rewrite_fail": 0}
    if rewrite_for_fit is None or plan.mode not in feasibility.WINDOW_PACE_MODES:
        return stats

    items = {item.id: item for item in plan.narration_texts}
    for _ in range(2):
        estimated = {
            item.id: (
                "",
                item.text,
                estimate_duration(item.text, chars_per_second),
            )
            for item in items.values()
            if item.text.strip()
        }
        try:
            _timeline, unplaced = layout_after_tts(
                plan, estimated, source_durations, None, scene_cuts, dialogue_spans
            )
        except Exception as exc:  # noqa: BLE001 - 预检只是增强，不能阻断正式 TTS
            _emit(log, f"配音前容量估算跳过（{type(exc).__name__}: {exc}）", "info")
            break
        if not unplaced:
            break

        stats["rounds"] += 1
        progressed = False
        for entry in unplaced:
            slot = str(entry["slot"])
            gap_s = max(0.0, float(entry["gap_s"]))
            item = items.get(slot)
            if item is None or not item.text.strip():
                continue
            original = item.text.strip()
            target_chars = _fit_target_chars(gap_s, chars_per_second)
            if len(original) <= target_chars:
                continue
            try:
                candidate = rewrite_for_fit(original, target_chars)
            except Exception as exc:  # noqa: BLE001 - 单段失败留给实测 fit 兜底
                stats["rewrite_fail"] += 1
                _emit(log, f"旁白 {slot} 配音前收短失败（{type(exc).__name__}: {exc}）", "warn")
                continue

            stats["rewritten"] += 1
            new_text, reason = _validated_fit_rewrite(
                slot, original, candidate, target_chars, log
            )
            if new_text is None:
                if reason == "same":
                    stats["rejected_same"] += 1
                elif reason == "long":
                    stats["rejected_long"] += 1
                else:
                    stats["rejected_invalid"] += 1
                continue

            item.text = new_text
            stats["accepted"] += 1
            progressed = True
            _emit(
                log,
                f"旁白 {slot} 估算时长超出约 {gap_s:.1f}s 画面空隙，"
                f"配音前已收短至 {len(new_text)} 字（目标 ≤{target_chars}）",
            )
        if not progressed:
            break
    return stats


def _rewrite_and_resynth(
    unplaced: list[dict[str, Any]],
    voiced: dict[str, tuple[str, str, float]],
    plan: PlanData,
    pool: _EnginePool,
    settings: dict[str, str],
    speed: str,
    work_dir: Path,
    cache_dir: Path,
    rewrite_for_fit: Callable[[str, int], str | None],
    log: LogFn | None,
    audit_sink: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, int]:
    """对放不下的段做一轮定向收短＋重新合成；返回本轮统计（accepted=0 即无进展）。

    目标字数按本段实测语速推（字/秒 × 空隙秒），不另设语速常量。收短结果
    必须过长度验收（≤目标字数，#16）：删两三个字的「伪收短」重合成后大概率
    仍放不下，白付一轮 TTS+回排。重写或重合成单段失败都只留痕跳过（该段走
    弃段路径），绝不牵连整条方案。
    """
    stats = {"rewritten": 0, "accepted": 0, "rejected_same": 0, "rejected_long": 0,
             "resynth_fail": 0}
    items = {item.id: item for item in plan.narration_texts}
    for entry in unplaced:
        slot = str(entry["slot"])
        text = str(entry["text"])
        duration = float(entry["duration"])
        gap_s = float(entry["gap_s"])
        cps = len(text) / duration if duration > 0 else 4.0
        target_chars = _fit_target_chars(gap_s, cps)
        try:
            candidate = rewrite_for_fit(text, target_chars)
        except Exception as exc:  # noqa: BLE001 - LLM 失败不致命：该段回退弃段路径
            _emit(log, f"旁白 {slot} 收短重写失败（{type(exc).__name__}: {exc}）", "warn")
            continue
        if not candidate or candidate.strip() == text.strip():
            stats["rejected_same"] += 1
            continue
        stats["rewritten"] += 1
        new_text, invalid_reason = _validated_fit_rewrite(
            slot, text, candidate, target_chars, log
        )
        if new_text is None:
            if invalid_reason == "long":
                stats["rejected_long"] += 1
            continue
        item = items.get(slot)
        voice = (
            pool.voice_for_item(item, settings)
            if item is not None
            else pool.voice_for(settings)
        )
        try:
            audio_path = pool.synthesize_item(
                slot,
                new_text,
                voice,
                speed,
                work_dir,
                cache_dir,
                emo=emotion.for_item(item),
                on_audited=_voice_audit_callback(
                    audit_sink,
                    slot=slot,
                    role=str(getattr(item, "role", "") or ""),
                    mode=plan.mode,
                    voice_slot=_dual_slot_for_voice(getattr(item, "voice", "")),
                    resynth=True,
                ),
            )
            new_dur = tts_base.audio_duration_s(audio_path)
        except Exception as exc:  # noqa: BLE001 - 重合成失败不致命：该段回退弃段路径
            stats["resynth_fail"] += 1
            _emit(log, f"旁白 {slot} 收短后重新合成失败（{exc}），保留原音频", "warn")
            continue
        if not new_dur or new_dur <= 0:
            stats["resynth_fail"] += 1
            continue
        audio_path, new_dur = _align_to_hook_slot(slot, audio_path, float(new_dur), log)
        voiced[slot] = (str(audio_path), new_text, float(new_dur))
        stats["accepted"] += 1
        _emit(
            log,
            f"旁白 {slot} 实测 {duration:.2f}s 超出 {gap_s:.2f}s 空隙，已收短至 "
            f"{len(new_text)} 字（目标 ≤{target_chars}）重新合成，实测 {float(new_dur):.2f}s",
        )
    return stats


def _voice_audit_callback(
    sink: Callable[[dict[str, Any]], None] | None,
    *,
    slot: str,
    role: str,
    mode: str,
    voice_slot: str = "",
    resynth: bool = False,
) -> Callable[[dict[str, Any]], None] | None:
    if sink is None:
        return None

    def append(event: dict[str, Any]) -> None:
        sink({
            **event,
            "slot": slot,
            "role": role,
            "voice_slot": voice_slot,
            "mode": mode,
            "resynth": resynth,
        })

    return append
