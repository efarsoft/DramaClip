"""草稿配音：调方案阶段用「快引擎」即时出音，定稿出片仍走 `tts.engine`。

## 为什么单独一条链
audio.cpp 克隆模型在 CPU 档单段仍比云端慢，改一句文案听效果不想等分钟级。
edge 逐句流式合成、单段零点几秒出声；audio.cpp 预置音色在无网时做本地兜底。
判断文案顺不顺、断句对不对、节奏赶不赶，不需要克隆音色的音质。

所以草稿链的定位只有一条：**只在调方案时出声，绝不冒充成片音**。
- 产物落在 `work_dir`（调用方给 `context.work_dir / "draft-tts"`），与出片
  `work_dir/tts` 的产物和 `cache` 完全隔离：内容寻址键虽然含引擎名，但把草稿
  音写进出片目录等于让一次「缓存命中」把草稿嗓子当成片嗓子用上；
- 链上只放快引擎（`edge` → `audiocpp`），**永不回落克隆模型**——回落到慢模型
  等于把「等分钟级」披上草稿的外衣，比报错更糟；
- 不做干音电平规整（`normalize_level=False`）：loudnorm 每次 2~3 秒，那是出片
  混音的前提，不是草稿音的前提——真机上它一项就占了草稿总耗时的八成；
- 云端引擎（edge）逐段是网络等待，多线程并发不抢算力；本地 audio.cpp 吃 CPU，
  并发只会互相踩踏，所以并发度按引擎给，不是一律开满；
- 逐段失败只记日志不抛，一段都没出声才抛：草稿是加速层，不是正确性层。

## 引擎与音色的取值
`tts.draft_engine`：空/auto = 按 `edge` → `audiocpp` 顺序试；写具体名字 = 只此一个，
构造失败当场报（与 `_EnginePool` 的显式引擎纪律一致：静默换引擎会让人以为
「草稿音就是成片音」，而音色完全不是一把嗓子）。
音色取 `tts.voice.<草稿引擎>` → `tts.voice`；段级 `item.voice` 只在它对这个引擎
**有意义**时采用——出片槽位里硬编码的是 Edge 音色名，克隆音色则是参考音频文件
路径，拿文件路径当 Edge 音色名会直接合成失败。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from dramaclip.engines.narration import synthesis
from dramaclip.engines.narration.models import NarrationText, PlanData
from dramaclip.engines.narration.pronunciation import lexicon_from_settings
from dramaclip.engines.tts import base as tts_base
from dramaclip.engines.tts import emotion
from dramaclip.engines.tts.factory import model_for_settings as model_for_tts_settings

LogFn = Callable[[str, str], None]
BuildPool = Callable[[str], Any]

# 草稿链：只放逐句流式、秒级出声的引擎；克隆模型故意缺席（见模块头）。
DRAFT_CHAIN: tuple[str, ...] = ("edge", "audiocpp")
DRAFT_ENGINE_SETTING = "tts.draft_engine"
# 单引擎并发度：云端逐段是网络等待，4 路就够；本地引擎吃满 CPU，恒 1 路。
DRAFT_PARALLEL: dict[str, int] = {"edge": 4}


def _is_auto(setting: str) -> bool:
    return setting.strip().lower() in ("", "auto")


def draft_engine_chain(settings: dict[str, str]) -> tuple[tuple[str, ...], bool]:
    """(要试的引擎序列, 是否显式指定)。显式指定时只试这一个，不替人换嗓子。"""
    setting = str(settings.get(DRAFT_ENGINE_SETTING) or "").strip()
    if _is_auto(setting):
        return (DRAFT_CHAIN, False)
    return ((setting,), True)


def draft_workers(engine: str, total: int) -> int:
    return max(1, min(DRAFT_PARALLEL.get(engine, 1), total))


def _draft_voice(engine: str, item: NarrationText, pool: Any, settings: dict[str, str]) -> str:
    """段级音色优先，但只在这个引擎认得它时优先。"""
    fallback = str(pool.voice_for(settings))
    if not item.voice:
        return fallback
    if engine == "edge":
        return item.voice if item.voice.startswith("zh-") else fallback
    return fallback


def _synth_one(
    engine: str,
    item: NarrationText,
    pool: Any,
    settings: dict[str, str],
    work_dir: Path,
    cache_dir: Path,
    log: LogFn | None,
) -> dict[str, Any] | None:
    """合成一段草稿音；单段失败只留痕返回 None（草稿是加速层，不是正确性层）。"""
    voice = _draft_voice(engine, item, pool, settings)
    try:
        audio_path = pool.synthesize_item(
            item.id,
            item.text,
            voice,
            str(settings.get("tts.speed", "") or ""),
            work_dir,
            cache_dir,
            normalize_level=False,
            emo=emotion.for_item(item),
        )
        duration = tts_base.audio_duration_s(audio_path)
    except Exception as exc:  # noqa: BLE001 - 单段失败不拦整条草稿
        synthesis._emit(
            log, f"草稿音 {item.id} 失败（engine={engine}）: {type(exc).__name__}: {exc}", "warn"
        )
        return None
    if not duration or duration <= 0:
        synthesis._emit(log, f"草稿音 {item.id} 时长无效（{duration}s）", "warn")
        return None
    return {
        "narration_id": item.id,
        "path": str(audio_path),
        "duration_s": round(float(duration), 3),
        "engine": engine,
        "voice": voice,
        "text": item.text,
    }


def _synthesize_with(
    engine: str,
    items: list[NarrationText],
    build_pool: BuildPool,
    settings: dict[str, str],
    work_dir: Path,
    log: LogFn | None,
) -> list[dict[str, Any]]:
    """一个引擎跑完全部段；一台池只归一个线程用（引擎实例不跨线程共享）。"""
    cache_dir = work_dir / "cache"
    workers = draft_workers(engine, len(items))
    if workers == 1:
        pool = build_pool(engine)
        clicked = [
            one
            for item in items
            if (one := _synth_one(engine, item, pool, settings, work_dir, cache_dir, log))
            is not None
        ]
        return clicked
    local = threading.local()

    def pool_here() -> Any:
        existing = getattr(local, "pool", None)
        if existing is not None:
            return existing
        local.pool = build_pool(engine)
        return local.pool

    with ThreadPoolExecutor(max_workers=workers) as pool_exec:
        produced = list(
            pool_exec.map(
                lambda item: _synth_one(
                    engine, item, pool_here(), settings, work_dir, cache_dir, log
                ),
                items,
            )
        )
    return [one for one in produced if one is not None]


def synthesize_draft_audio(
    plan: PlanData,
    settings: dict[str, str],
    work_dir: Path,
    models_dir: Path | None = None,
    *,
    data_dir: Path | None = None,
    log: LogFn | None = None,
    only_ids: list[str] | None = None,
    pool_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """给一条方案的旁白逐段出草稿音，返回 {engine, items, total_s}。

    `items` 每项 {narration_id, path, duration_s, engine, voice, text}；`only_ids`
    给了就只做那几段（单句试听走这条，省得每次点一句都重跑整条）。
    所有引擎都出声失败才抛 RuntimeError（原因逐因带出），部分成功照常返回。
    """
    if not plan.narration_texts:
        return {"engine": "", "items": [], "total_s": 0.0}
    wanted = set(only_ids or [])
    items = [item for item in plan.narration_texts if not wanted or item.id in wanted]
    if not items:
        return {"engine": "", "items": [], "total_s": 0.0}
    chain, explicit = draft_engine_chain(settings)
    factory: Callable[..., Any] = pool_factory or synthesis._EnginePool
    started = time.perf_counter()
    reasons: list[str] = []

    def build(name: str) -> Any:
        return factory(
            name,
            models_dir,
            log,
            api_key=settings.get("tts.api_key", ""),
            model=model_for_tts_settings(settings),
            base_url=settings.get("tts.base_url", ""),
            device=str(settings.get("tts.device") or "auto"),
            data_dir=data_dir,
            pronunciation=lexicon_from_settings(settings),
        )

    for name in chain:
        try:
            produced = _synthesize_with(name, items, build, settings, Path(work_dir), log)
        except Exception as exc:  # noqa: BLE001 - 构造失败按链继续；显式引擎必炸
            if explicit:
                raise RuntimeError(
                    f"草稿引擎 {name} 不可用: {type(exc).__name__}: {exc}"
                ) from exc
            reasons.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        if produced:
            if len(produced) < len(items):
                synthesis._emit(
                    log,
                    f"草稿音部分完成: {len(produced)}/{len(items)} 段（engine={name}）",
                    "warn",
                )
            synthesis._emit(
                log,
                f"草稿音就绪: {len(produced)} 段 engine={name}"
                f" 用时 {time.perf_counter() - started:.1f}s",
            )
            return {
                "engine": name,
                "items": produced,
                "total_s": round(time.perf_counter() - started, 2),
            }
        reasons.append(f"{name}: 全部段落合成失败")
    raise RuntimeError(f"草稿配音失败，快引擎全不可用: {'; '.join(reasons)}")
