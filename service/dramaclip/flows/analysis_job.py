"""analysis 批处理执行族：全剧 OCR/热词挖掘、逐集调度与失败回收。

单集执行已抽到 `flows/analysis_episode.py`（P3 第二刀）；本模块只保留“整批怎么
跑完”：挖掘阶段、逐集调用、全失败/取消/恢复收口。源签名判据在
`flows/analysis_signatures.py`，兼容重导出仍留在本模块供旧导入路径使用。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.analysis import hotwords as hotwords_engine
from dramaclip.engines.analysis import runtime, subtitle_ocr
from dramaclip.engines.analysis.models import OcrSegment
from dramaclip.engines.vision import runtime as vision_engine
from dramaclip.flows import analysis_signatures, speaker_identity_flow
from dramaclip.flows.analysis_episode import _analyze_one, _dumps, _extract_bars
from dramaclip.infra import metrics
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _cached_mining(
    context: AppContext, episode: dict[str, Any], *, ocr_enabled: bool
) -> tuple[list[OcrSegment], tuple[float, float], list[tuple[float, float]] | None] | None:
    """跨轮复用：源视频在分析后未变 + 已有字幕条产物 → 直接复用，不重挖。

    判据：视频 mtime ≤ analyzed_at（分析晚于素材改动）。ocr_channel 不参与——
    缓存的是 OCR 输出本身，通道开关只影响新鲜度与下次签名，不影响已有产物。
    引擎代际也参与：存量条目缺 engine 标记或代际不符（引擎升级过）一律不复用，
    否则换代后新引擎永远跑不起来、读数质量提升被缓存吞掉（真机 EP1 实证）。
    """
    if not ocr_enabled:
        return None
    row = analysis_repo.get(context.conn, str(episode["id"]))
    if row is None or not row["ocr_segments"] or not row["subtitle_band"]:
        return None
    try:
        stat = Path(str(episode["source_path"])).stat()
    except OSError:
        return None
    if stat.st_mtime_ns > int(row["analyzed_at"]) * 1_000_000:
        return None
    try:
        bars = [OcrSegment.model_validate(b) for b in json.loads(row["ocr_segments"])]
        if not bars or any(bar.engine != subtitle_ocr.ENGINE_TAG for bar in bars):
            return None
        parsed = json.loads(row["subtitle_band"])
        # 两种落库格式都认：新 = {"band": [...], "lines": [[t,b],...]}；旧 = [t, b]
        if isinstance(parsed, dict):
            band = (float(parsed["band"][0]), float(parsed["band"][1]))
            lines = [(float(t), float(b)) for t, b in parsed.get("lines") or []]
        else:
            band = (float(parsed[0]), float(parsed[1]))
            lines = None
        return bars, band, lines or None
    except (ValueError, TypeError, KeyError):
        return None


def _mine_hotwords(
    context: AppContext,
    targets: list[dict[str, Any]],
    cancel_event: threading.Event,
    on_episode: Callable[[int, int], None] | None = None,
    *,
    ocr_enabled: bool = True,
    project_id: str,
) -> tuple[
    dict[str, list[OcrSegment]],
    dict[str, tuple[float, float]],
    dict[str, list[tuple[float, float]]],
    str,
]:
    """阶段 A：全剧 OCR 抽取（落库）→ 挖掘全剧热词表；字幕带与逐行框按集回传。

    人工热词（asr.hotwords_extra）是**剧级**输入（2026-11-12 业主裁决改项目级）：
    只读本项目的 projects.settings——此前它是全局设置，一部剧点的人名会喂进
    下一部剧的转写引导（真机：明朝人名混进现代言情剧的热词表）。
    """
    extra = str(
        projects_repo.get_settings(context.conn, project_id).get("asr.hotwords_extra") or ""
    )
    wall_started = time.monotonic()
    bars_by_episode: dict[str, list[OcrSegment]] = {}
    bands_by_episode: dict[str, tuple[float, float]] = {}
    lines_by_episode: dict[str, list[tuple[float, float]]] = {}
    if context.settings.get("analysis.ocr_enabled", "1") != "1":
        metrics.record(
            context.data_dir, "analysis_mining", episodes=len(targets), cache_hits=0,
            ocr_enabled=False, wall_s=0.0, extract_wall_s=0.0,
        )
        return (
            bars_by_episode,
            bands_by_episode,
            lines_by_episode,
            hotwords_engine.merge_extra("", extra),
        )
    cache_hits = 0
    # 仅累计 cache miss 的真实 OCR 抽取墙钟：命中跨轮产物（读库/校验）不计，
    # 这样 extract_wall_s / wall_s 才能区分「OCR 推理」与「缓存读取+热词挖掘」。
    extract_wall_s = 0.0
    for index, episode in enumerate(targets):
        if cancel_event.is_set():
            break
        episode_id = str(episode["id"])
        cached = _cached_mining(context, episode, ocr_enabled=ocr_enabled)
        bars: list[OcrSegment] | None
        band: tuple[float, float] | None
        lines: list[tuple[float, float]] | None
        if cached is not None:
            cache_hits += 1
            bars, band, lines = cached
        else:
            extract_started = time.monotonic()
            bars, band, lines = _extract_bars(context, episode)
            extract_wall_s += time.monotonic() - extract_started
        if on_episode is not None:
            on_episode(index + 1, len(targets))
        if band is not None:
            # 带是源片属性：即使本集没抽出字幕条（bars 为空）也记下来，逐集分析时落库
            bands_by_episode[episode_id] = band
            if lines:
                lines_by_episode[episode_id] = lines
        if not bars:
            continue
        bars_by_episode[episode_id] = bars
        analysis_repo.save_ocr_snapshot(
            context.conn, episode_id, _dumps([b.model_dump() for b in bars])
        )
    # 人工热词在最前：挖掘表是 OCR 派生的，会漏生僻人名也会把 OCR 错字当热词——
    # 业主点名（剧级 asr.hotwords_extra）是最强信号。
    hotwords = hotwords_engine.merge_extra(
        hotwords_engine.mine([b for bars in bars_by_episode.values() for b in bars]),
        extra,
    )
    if hotwords:
        context.notifier.log("info", f"全剧热词表：{hotwords}")
    metrics.record(
        context.data_dir,
        "analysis_mining",
        episodes=len(targets),
        cache_hits=cache_hits,
        ocr_enabled=True,
        wall_s=round(time.monotonic() - wall_started, 3),
        extract_wall_s=round(extract_wall_s, 3),
    )
    return bars_by_episode, bands_by_episode, lines_by_episode, hotwords


def _note_hotword_support(context: AppContext, hotwords: str, job_id: str) -> None:
    """转写引擎吃不下热词时，在任务日志里说一次（只说一次，不逐集刷屏）。

    热词是剧级输入：字幕挖掘加人工点名，正常每轮都有产出。SenseVoice 这类没有
    热词通道的引擎收到热词是明确拒绝（引擎契约：宁可报错不悄悄丢），管线因此
    不再把热词传给它——但「你点的专名没用于转写」必须让用户知道，否则只会以为
    热词没生效是模型的问题。
    """
    if not hotwords.strip():
        return
    try:
        transcriber = context.analysis_runtime.transcriber()
    except Exception:  # noqa: BLE001 - 引擎建不起来由逐集分析照旧报错，这里不抢跑
        return
    if getattr(transcriber, "supports_hotwords", True):
        return
    context.notifier.log(
        "warn",
        f"当前转写引擎（{transcriber.name}）不支持热词：热词表 {len(hotwords.split())} 个"
        "没有用于转写（仍用于转写精炼），专名可能识别偏差；要热词生效请换 "
        "Paraformer 或 Whisper",
        job_id=job_id,
    )


def _restore_unprocessed(context: AppContext, targets: list[dict[str, Any]]) -> None:
    """把没真正处理到的目标集从 analyzing 回滚为入队前状态。

    start() 建单时整批标了 analyzing；取消/致命失败后没轮到的集不能滞留在
    analyzing（界面会误示仍在处理）。处理过的集已被置为 done/failed，不受影响；
    进程崩溃没走到这里的残留，由下次启动的 reset_stale_analyzing 清扫。
    """
    for episode in targets:
        episode_id = str(episode["id"])
        row = episodes_repo.get(context.conn, episode_id)
        if row is not None and row["status"] == "analyzing":
            episodes_repo.set_status(context.conn, episode_id, str(episode["status"]))


def _open_job(
    context: AppContext, job_id: str, project_id: str
) -> Any:
    """起跑前置：置 running、置项目状态、开视觉会话，并把降级如实播报。

    视觉会话建不起来必须出声：此前这里静默返回 None，日志只显示「画面理解 0s」，
    整库 frames 全空也无人察觉（2026-12-08 事故，开发态/安装版两个数据目录不共享
    是当时的根因）。诊断与 open_session 共用同一个 `_local_pieces()`，保证说得出
    到底缺哪件文件，不让人误以为要去重下模型。
    """
    if vision_engine.quality_spec(context.settings) is None:
        # 档位=off 是用户选择不是故障：不建会话、不进诊断分档，info 一次说清代价。
        context.notifier.log(
            "info",
            "画面理解档位为关闭：本轮分析跳过画面理解（frames 为空，"
            "封面最优帧与开场画面分不可用）",
            job_id=job_id,
        )
        return None
    vision = vision_engine.open_session(
        context.data_dir, context.data_dir / "models", context.settings
    )
    if vision is not None:
        context.notifier.log(
            "info",
            f"视觉轨启用（{vision.model_id}）：逐集画面理解将随分析进行",
            job_id=job_id,
        )
    elif vision_engine.enabled(context.settings):
        why = vision_engine.diagnose_missing(
            context.data_dir, context.data_dir / "models", context.settings
        ) or "视觉会话创建失败（配置与文件看似齐全，看服务日志）"
        context.notifier.log(
            "warn",
            f"画面理解未启用：{why}；本轮分析照常进行，但产物没有画面语义（frames 为空）",
            job_id=job_id,
        )
    return vision


def _generate_narrative_draft(
    context: AppContext,
    job_id: str,
    project_id: str,
    *,
    stage: str,
) -> None:
    """生成梗概草稿；未配置模型/缓存新鲜/生成失败都不影响分析主链路。"""
    try:
        from dramaclip.flows import overview_flow

        draft = overview_flow.generate_narrative(context, project_id)
    except Exception as exc:  # noqa: BLE001 - 梗概是增强项，不能判分析失败
        context.notifier.log("warn", f"{stage}梗概草稿未生成：{exc}", job_id=job_id)
        return

    state = draft.get("state")
    if state == "ready":
        context.notifier.log(
            "info",
            f"{stage}梗概草稿已生成（声纹转写与命名完成后自动升级）",
            job_id=job_id,
        )
    elif state == "failed":
        context.notifier.log(
            "warn",
            f"{stage}梗概草稿未生成：{draft.get('failure') or '模型返回不可用'}",
            job_id=job_id,
        )


def _generate_ocr_story_draft(
    context: AppContext,
    job_id: str,
    project_id: str,
    cancel_event: threading.Event,
    bars_by_episode: dict[str, list[OcrSegment]],
) -> None:
    """全剧硬字幕先到位时，先出一版无说话人归属的故事线与梗概草稿。

    这是增强项：草稿失败不能挡住后面的逐集 ASR；ASR 收尾会用完整台词与命名再生成。
    """
    if cancel_event.is_set() or not bars_by_episode:
        return
    context.job_store.set_progress(job_id, 30.0, "字幕剧情草稿")
    context.notifier.progress(job_id, 30.0, "字幕剧情草稿")
    try:
        from dramaclip.flows import storyline_flow

        draft = storyline_flow.generate(context, project_id)
        if draft.get("state") == "ready":
            context.notifier.log(
                "info",
                "字幕故事线草稿已生成"
                f"（依据 {len(draft.get('basis_episodes') or [])} 集，"
                "声纹转写与命名完成后自动升级）",
                job_id=job_id,
            )
    except Exception as exc:  # noqa: BLE001 - OCR 草稿不影响逐集分析主链路
        context.notifier.log("warn", f"字幕故事线草稿未生成：{exc}", job_id=job_id)

    if not cancel_event.is_set():
        _generate_narrative_draft(context, job_id, project_id, stage="字幕")


def _finalize_identity_and_storyline(
    context: AppContext,
    job_id: str,
    project_id: str,
    cancel_event: threading.Event,
) -> None:
    """分析成功收尾：声纹人物 → 命名自动沉淀 → 故事线候选。

    三步都是增强项，各自失败只留 warn，不把已成功的分析判红。命名采纳会重建
    故事档案，必须排在故事线生成之前，新名字才进得了这一轮候选。
    """
    context.job_store.set_progress(job_id, 99.0, "识别人物（跨集对齐与命名）")
    context.notifier.progress(job_id, 99.0, "识别人物（跨集对齐与命名）")
    try:
        speaker_identity_flow.rebuild(
            context, project_id, job_id=job_id, cancel=cancel_event, only_missing=True
        )
    except Exception as exc:  # noqa: BLE001 - 增强项失败不影响分析结论
        context.notifier.log("warn", f"人物识别未完成：{exc}", job_id=job_id)

    if context.settings.get("analysis.auto_naming", "1") == "1":
        context.job_store.set_progress(job_id, 99.2, "命名角色并沉淀档案")
        try:
            from dramaclip.flows import character_resolve_flow

            settle = character_resolve_flow.auto_settle(
                context,
                project_id,
                run_ai=context.settings.get("analysis.auto_character_ai", "1") == "1",
            )
            if settle.get("auto_adopted"):
                context.notifier.log(
                    "info",
                    f"自动命名 {settle['auto_adopted']} 个角色标签"
                    f"（{settle.get('pending', 0)} 项待确认）",
                    job_id=job_id,
                )
        except Exception as exc:  # noqa: BLE001 - 命名是增强项，不影响分析完成
            context.notifier.log("warn", f"角色自动命名未完成：{exc}", job_id=job_id)

    context.job_store.set_progress(job_id, 99.5, "沉淀故事线候选")
    context.notifier.progress(job_id, 99.5, "沉淀故事线候选")
    try:
        from dramaclip.flows import storyline_flow

        storyline_flow.generate(context, project_id)
    except Exception as exc:  # noqa: BLE001 - 增强项失败不影响分析结论
        context.notifier.log("warn", f"故事线候选未生成：{exc}", job_id=job_id)

    context.job_store.set_progress(job_id, 99.7, "生成剧情梗概")
    context.notifier.progress(job_id, 99.7, "生成剧情梗概")
    _generate_narrative_draft(context, job_id, project_id, stage="转写后")


def _run_job(
    context: AppContext,
    job_id: str,
    project_id: str,
    targets: list[dict[str, Any]],
    cancel_event: threading.Event,
    *,
    resume_strict: bool = False,
) -> None:
    """执行池任务：全剧 OCR→热词→逐集分析，单集失败不中断其余。

    ``resume_strict``：用户点名选集的重析（已 done 的集不可续跑，必须重转写）。
    """
    vision = None
    total = len(targets)
    failures = 0
    try:
        # mark_running 之后的每一步都在 try 内：任务体里任何异常都必须落进
        # mark_failed——pre-try 窗口的异常曾让任务永久停在 running（项目卡
        # analyzing、集卡 analyzing，只能重启服务清扫）。
        context.job_store.mark_running(job_id)
        projects_repo.set_status(context.conn, project_id, "analyzing")
        vision = _open_job(context, job_id, project_id)
        language = runtime.language(context.settings)
        split_vocals = runtime.separate_vocals(
            context.settings, projects_repo.get_settings(context.conn, project_id)
        )
        if context.settings.get(
            "analysis.ocr_enabled", "1"
        ) == "1" and not analysis_signatures._ocr_channel_available(context):
            # 降级打标：OCR 通道缺失 → 本轮产物是纯 ASR 降级版（无硬字幕融合）。
            # ocr_channel 参与源签名，装好 rapidocr 后签名失配自动强制重算。
            context.notifier.log(
                "warn",
                "OCR 字幕通道不可用（rapidocr 未安装），分析产物为纯 ASR 降级版；"
                "依赖就绪后相关集将自动重新分析",
                job_id=job_id,
            )

        # 挖掘阶段逐集播报：任务标签/进度通知可见（此前整批分析前几分钟毫无动静）
        # 挖掘阶段计入总进度前 30%：OCR 逐集要数分钟，恒 0% 会被当成卡死（业主实测反馈）
        def mining_report(done: int, count: int) -> None:
            percent = round(done / count * 30, 1) if count else 0.0
            message = f"全剧字幕热词挖掘 {done}/{count} 集"
            context.job_store.set_progress(job_id, percent, message)
            context.notifier.progress(job_id, percent, message)

        _mining_started = time.monotonic()
        bars_by_episode, bands_by_episode, lines_by_episode, hotwords = _mine_hotwords(
            context, targets, cancel_event, on_episode=mining_report, project_id=project_id
        )
        context.notifier.log(
            "info",
            f"全剧挖掘（字幕OCR/热词）耗时 {time.monotonic() - _mining_started:.0f}s",
            job_id=job_id,
        )
        _note_hotword_support(context, hotwords, job_id)
        _generate_ocr_story_draft(
            context, job_id, project_id, cancel_event, bars_by_episode
        )
        # 精炼熔断计数（稳定收尾批）：连续 2 集调用失败后跳过 LLM 精炼
        refine_state = {"failures": 0, "tripped": False}
        for index, episode in enumerate(targets):
            if cancel_event.is_set():
                context.job_store.mark_cancelled(job_id)
                return
            episode_id = str(episode["id"])
            bars = bars_by_episode.get(episode_id)
            if not _analyze_one(
                context,
                job_id,
                episode,
                index,
                total,
                language,
                cancel_event,
                vision=vision,
                refine_state=refine_state,
                ocr_bars=bars,
                ocr_lines=lines_by_episode.get(episode_id),
                ocr_band=bands_by_episode.get(episode_id),
                hotwords=hotwords,
                resume_strict=resume_strict,
                separate_vocals=split_vocals,
            ):
                failures += 1
        if failures == total:
            # 全军覆没不是「完成」：错误码级配置错（未知引擎/缺 Key/运行环境缺）
            # 会让每集以同样的方式倒下，逐集明细已由 append_detail 聚在 error 列。
            detail = ""
            job = context.job_store.get(job_id)
            if job is not None:
                detail = str(job.get("error") or "")
            context.job_store.mark_failed(
                job_id,
                f"全部 {total} 集分析失败" + (f"：{detail}" if detail else ""),
            )
        else:
            _finalize_identity_and_storyline(context, job_id, project_id, cancel_event)
            context.job_store.mark_completed(job_id)
    except Exception as exc:  # 引擎级致命错误（如模型加载失败）
        context.job_store.mark_failed(job_id, f"分析任务失败: {exc}")
        context.notifier.log("error", f"分析任务失败: {exc}")
    finally:
        if vision is not None:
            vision.close()
        _restore_unprocessed(context, targets)
        context.cancel_events.pop(job_id, None)
        projects_repo.set_status(context.conn, project_id, "ready")
        if failures:
            context.notifier.log("warn", f"分析完成，{failures}/{total} 集失败")
