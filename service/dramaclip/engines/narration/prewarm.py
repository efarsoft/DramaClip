"""后台预合成（C1 预热）：把一条方案的旁白音频先备好，导出时直接命中。

自 `narration/pipeline.py` 拆出（0.2.8 W6）：pipeline 已顶到文件行棘轮，
而预热本身与导出只有一处共享状态——`_EnginePool` + 内容寻址产物路径。

纪律与导出必须逐条对齐，否则预热就是白跑：同一个 `_EnginePool`、同一个
`work_dir`（调用方传 `context.work_dir / "tts"`）、同一段 id/文本/音色/语速/
情绪/音色卡——`synthesize_item` 的产物路径是内容寻址的，导出时要么直接命中
产物文件，要么命中 `tts/cache`，真引擎一次都不调。settings 必须与导出时同源
（项目覆盖 + 全局默认）；缓存键含统一 TTS 身份与音色卡身份，配置漂移会进入
新命名空间，不会串用旧音频。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.pronunciation import lexicon_from_settings
from dramaclip.engines.narration.synthesis import (
    _CACHE_MAX_BYTES,
    LogFn,
    _emit,
    _EnginePool,
    _evict_cache,
)
from dramaclip.engines.tts import emotion
from dramaclip.engines.tts.factory import model_for_settings as model_for_tts_settings


def presynthesize_plan_audio(
    plan: PlanData,
    settings: dict[str, str],
    work_dir: Path,
    models_dir: Path | None = None,
    *,
    data_dir: Path | None = None,
    log: LogFn | None = None,
    cancel: threading.Event | None = None,
    pause_when: Callable[[], bool] | None = None,
    profile: dict[str, Any] | None = None,
) -> tuple[int, int]:
    """后台预热一条方案的配音缓存（C1 预合成）——返回 (已备段数, 总段数)。

    与 `synthesize_narration_texts` 的纪律差异：
    - 失败**只记日志不抛**——预合成的定位是「抢跑可省的时间」，任何失败都不许
      把一个成功的规划作业反咬成失败；导出时该段照常真合成并走原有的失败上报。
    - 取消**静默返回**不抛——作业层按返回值落「部分完成」话术，不制造 cancelled
      噪声；方案仍可正常出片。
    - `pause_when` 逐段让位检查（导出开跑即停）：入队时的「不与渲染抢资源」只
      挡得住入队瞬间，导出可能在预热中途发起——本地克隆系引擎是单 worker 进程，
      预热继续占着就会把导出关键路径逐段往后顶（CPU 档单段 2~3 分钟）。返回值
      不区分停因，调用方按现场判「让位/取消/部分失败」。
    - 不做时长回填与越界判定——那是导出语义（需要 source_durations），预热只
      负责把音频备好。
    """
    if not plan.narration_texts:
        return (0, 0)
    pool = _EnginePool(
        settings.get("tts.engine", ""),
        models_dir,
        log,
        api_key=settings.get("tts.api_key", ""),
        model=model_for_tts_settings(settings),
        base_url=settings.get("tts.base_url", ""),
        device=str(settings.get("tts.device") or "auto"),
        data_dir=data_dir,
        profile=profile,
        pronunciation=lexicon_from_settings(settings),
    )
    speed = str(settings.get("tts.speed", "") or "")
    cache_dir = work_dir / "cache"
    total = len(plan.narration_texts)
    warmed = 0
    for item in plan.narration_texts:
        if cancel is not None and cancel.is_set():
            break
        if pause_when is not None and pause_when():
            break
        voice = pool.voice_for_item(item, settings)
        try:
            pool.synthesize_item(
                item.id,
                item.text,
                voice,
                speed,
                work_dir,
                cache_dir,
                emo=emotion.for_item(item),
            )
        except Exception as exc:  # noqa: BLE001 - 预热失败只留痕：导出时会真合成并按原语义上报
            _emit(
                log,
                f"预合成 {item.id} 失败（engine={pool.label}）: "
                f"{type(exc).__name__}: {exc}——出片时将照常真合成",
                "warn",
            )
            continue
        warmed += 1
        _emit(log, f"预合成 {item.id} 就绪 ({warmed}/{total})")
    _evict_cache(cache_dir, _CACHE_MAX_BYTES)
    return (warmed, total)
