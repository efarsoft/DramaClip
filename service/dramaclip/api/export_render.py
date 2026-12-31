"""导出渲染编排：ExportRun → render_export（剪辑→字幕→编码→自检→封面）。

自 api/export.py 拆出（拆分专项）：渲染编排是 export RPC 外壳下的真实业务——
`_run_export`（留在 export.py）投递 ExportRun，render_export 跑完它。拆出后
export.py 回归 RPC 外壳（submit/retry/list/delete/publish_report），本模块
承载渲染执行体与它的全部依赖。

与 export.py 的依赖单向：本模块**延迟导入** export._selfcheck_one（render_export
尾部调用，函数体内 import 防环）；export.py 模块级导入本模块的 render_export /
_needs_voice / _ensure_voiced / _ensure_titles / _cleanup_export_segments。渲染输入
（ExportRun、画布、TTS/词界、源路径、成片对照边车）在 `render_inputs.py`。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from dramaclip.api.context import AppContext
from dramaclip.api.export_audit import (
    _audit_audio_coverage,
    _audit_duration,
    _emit_note,
    _log_clock_audit,
    _note_degraded,
    _probe_silence_quality,
)
from dramaclip.api.export_covers import _cover_title
from dramaclip.api.export_metrics import render_stats_sink
from dramaclip.api.render_inputs import (
    ExportRun,
    _output_size,
    _write_film_map,
    tts_audio_by_segment,
)
from dramaclip.api.subtitle_prepare import SubtitlePreparer
from dramaclip.api.voice_prep import (  # noqa: F401 - re-export 供 api/export.py 打桩直呼
    _VOICE_NEEDED_ENGINES as _VOICE_NEEDED_ENGINES,
)
from dramaclip.api.voice_prep import (
    _ensure_clone_voice as _ensure_clone_voice,
)
from dramaclip.api.voice_prep import (
    _ensure_titles as _ensure_titles,
)
from dramaclip.api.voice_prep import (
    _ensure_voiced as _ensure_voiced,
)
from dramaclip.api.voice_prep import (
    _needs_voice as _needs_voice,
)
from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.bgm import library as bgm_library
from dramaclip.engines.bgm import selector as bgm_selector
from dramaclip.engines.exporter import (
    ai_label,
    aigc_metadata,
    drama_name_layer,
    encoder,
    loudness,
    voice_chain,
)
from dramaclip.engines.narration import mode_templates, raw_variants
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.semantic import llm_budget
from dramaclip.engines.sfx import assets as sfx_assets
from dramaclip.engines.subtitle.srt import SrtCue, format_srt
from dramaclip.infra import compute, compute_budget, config
from dramaclip.infra.ffmpeg import probe
from dramaclip.infra.paths import outputs_root
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import bgm as bgm_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import RpcDomainError

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 常量与工具
# ---------------------------------------------------------------------------


def _safe_filename(name: str) -> str:
    """项目名 → 安全文件名段（去除路径/非法字符）。"""
    forbidden = "\\/:*?\"<>|"
    cleaned = "".join(ch for ch in name.strip() if ch not in forbidden)
    return cleaned.replace(" ", "_")[:40] or "project"


def _engine_mode(card_id: str, context: AppContext, plan_data: PlanData | None = None) -> str:
    """模板 id → 引擎身份：优先读方案冻结快照，旧方案回退按卡片 id 解析。"""
    if plan_data is not None:
        return mode_templates.resolve_plan(
            plan_data, context.settings, fallback_id=card_id
        ).base
    return mode_templates.base_of(card_id, context.settings)


# 渲染遍 AIGC 守卫（retry/排队竞态同拒）：见 render_export 入口
_ERR_AIGC_CONFIG = -32411
_AIGC_MISSING_PRODUCER_MSG = (
    "AIGC 隐式标识已开启但未填写服务提供者编码：请在设置「出片」分区填写"
    "（全国人工智能生成合成内容标识服务平台注册获取），或关闭隐式标识开关"
)


def _vl_dominant_mood(context: AppContext, plan_data: PlanData) -> str | None:
    """VL 画面轨 mood 众数 → BGM 情绪键；无数据/映射不足半数返回 None（不硬校准）。"""
    moods: list[str] = []
    for eid in sorted({str(seg.episode_id) for seg in plan_data.timeline}):
        raw = analysis_repo.get_visual_track(context.conn, eid)
        if not raw:
            continue
        try:
            vt = json.loads(str(raw))
        except (json.JSONDecodeError, TypeError):
            continue
        for frame in vt.get("frames") or []:
            mood = str(frame.get("mood") or "").strip()
            if mood:
                moods.append(mood)
    if len(moods) < 3:
        return None
    mood_map = bgm_selector.VL_MOOD_TO_BGM
    mapped = [m for m in moods if m in mood_map]
    if len(mapped) < len(moods) / 2:
        return None
    from collections import Counter
    return Counter(mapped).most_common(1)[0][0]


def _library_tracks(context: AppContext) -> list[bgm_library.BgmTrack] | None:
    """曲库 → 曲目清单；读不了返回 None（留痕降级，不挡导出）。"""
    try:
        rows = bgm_repo.list_all(context.conn)
    except Exception as exc:  # noqa: BLE001 - 曲库读不了不挡导出
        _note_degraded(context, "BGM 曲库读取", "本条成片不铺 BGM 床", exc)
        return None
    return [bgm_library.track_from_row(row) for row in rows]


def _select_single(
    context: AppContext,
    plan_data: PlanData,
    tracks: list[bgm_library.BgmTrack],
    *,
    allow_mode_off: bool = False,
) -> Path | None:
    """整片一床（旧行为）：主导情绪 → 选曲 → 文件在盘检查 → 留痕。"""
    # BGM 情绪校准（T2 VL 主线）：VL 画面轨 mood 众数覆盖台词情绪——观众看到
    # 什么就配什么。无画面数据回退台词情绪。
    vl_mood_emotion = _vl_dominant_mood(context, plan_data)
    track = bgm_selector.select_bgm(
        plan_data,
        tracks,
        emotion_override=vl_mood_emotion,
        allow_mode_off=allow_mode_off,
    )
    if track is None:
        return None
    if not track.file.is_file():
        _note_degraded(
            context, "BGM 曲目文件缺失", "本条成片不铺 BGM 床（请重扫素材库）", None
        )
        return None
    bpm = f"{track.bpm:.0f}bpm" if track.bpm is not None else "bpm未测"
    _emit_note(
        context, "info", f"BGM 床：{track.file.name}（{track.emotion}，{bpm}，音量 15%）"
    )
    return track.file


def _pick_bgm_track(
    context: AppContext, plan_data: PlanData, *, allow_mode_off: bool = False
) -> Path | None:
    """BGM 床选曲（C 项接线层唯一入口）：设置/曲库两层门禁（模式门禁在 selector 内）。

    返回 None 的所有情形都是合法态＝现状出片：设置关、表读不了、库空、该模式
    不该铺（raw_clip/dialogue_narration 源片自带 BGM）、情绪无曲且 default 也无、
    曲目文件已不在盘上。「无曲可用＝逐字节一致」是 selector 的硬验收，这里不猜。
    """
    if not config.get_bool(context.settings, "export.bgm"):
        return None
    tracks = _library_tracks(context)
    if not tracks:
        return None
    return _select_single(context, plan_data, tracks, allow_mode_off=allow_mode_off)


def _bed_cues(
    context: AppContext, plan_data: PlanData, tracks: list[bgm_library.BgmTrack]
) -> list[cue_mod.BedCue] | None:
    """按段情绪切床（E1）：返回 None＝仍按单曲出（只有一个 cue 时就是这样）。

    单一情绪的计划不走 cue 路径：那一条 cue 等于旧「一片一床」，走 single 能
    保证 0.2.7 的成片逐字节不变，也省一次拼床。
    """
    bed_cues = cue_mod.build_cues(plan_data)
    if len(bed_cues) <= 1:
        return None
    bed_cues = cue_mod.attach_tracks(bed_cues, tracks)
    # 登记在库、文件却不在盘上：该 cue 按「无曲」处理（留空），不拿坏路径去拼床
    missing = [cue for cue in bed_cues if cue.track is not None and not cue.track.is_file()]
    if missing:
        _note_degraded(
            context,
            "BGM 曲目文件缺失",
            f"{len(missing)} 段改用留空（请重扫素材库）",
            None,
        )
        bed_cues = [
            cue_mod.BedCue(
                start=cue.start, end=cue.end, emotion=cue.emotion,
                first=cue.first, last=cue.last, track=None,
            )
            if cue.track is not None and not cue.track.is_file()
            else cue
            for cue in bed_cues
        ]
    playable = [cue for cue in bed_cues if cue.track is not None]
    if not playable:
        _note_degraded(
            context, "BGM 情绪无曲目", "本条成片不铺 BGM 床（该情绪与 default 都无曲）", None
        )
        return None
    silent = len(bed_cues) - len(playable)
    shape = "、".join(
        f"{cue.emotion}{'' if cue.track is not None else '（静音）'}" for cue in bed_cues
    )
    _emit_note(
        context,
        "info",
        f"BGM 床：按情绪分 {len(bed_cues)} 段（{shape}）"
        + (f"，{silent} 段无曲留空" if silent else ""),
    )
    return bed_cues


def _plan_bgm(
    context: AppContext, plan_data: PlanData, *, allow_mode_off: bool = False
) -> tuple[Path | None, list[cue_mod.BedCue] | None]:
    """选床：(单曲, None) 或 (None, cue 表)；两者都 None ＝本条不铺 BGM。

    ``allow_mode_off``：出片模板卡显式带了 BGM 参数（raw_clip 高光混剪卡）时越过
    模式门禁；设置开关与曲库门禁不变。
    """
    if not config.get_bool(context.settings, "export.bgm"):
        return None, None
    if not allow_mode_off and not bgm_selector.should_add_bgm(plan_data.mode):
        return None, None
    tracks = _library_tracks(context)
    if not tracks:
        return None, None
    if bgm_selector.bed_mode(context.settings) != "single":
        bed_cues = _bed_cues(context, plan_data, tracks)
        if bed_cues is not None:
            return None, bed_cues
    return _select_single(context, plan_data, tracks, allow_mode_off=allow_mode_off), None


def _plan_sfx(context: AppContext) -> bool:
    """转场音效开关（E2）：设置关 / 素材缺 → False，且缺素材时明说缺什么。

    素材是随包自带的（`resources/sfx/`，`tools/make_sfx.py` 合成）；用户把它删了
    就是缺，这里**绝不拿别的文件顶替**——整条不配音效，并在回执里点明。
    """
    if not config.get_bool(context.settings, "audio.sfx.enabled"):
        return False
    missing = sfx_assets.missing_kinds()
    if missing:
        _note_degraded(
            context,
            "转场音效素材缺失",
            f"缺 {'、'.join(missing)} 类素材：本条不加音效（重跑 tools/make_sfx.py 可补）",
            None,
        )
        return False
    _emit_note(context, "info", "转场音效：开场、金句/CTA、情绪切换点各一声")
    return True


# ---------------------------------------------------------------------------
# 渲染核心
# ---------------------------------------------------------------------------


def render_export(
    context: AppContext,
    run: ExportRun,
    *,
    report: Callable[[float, str], None],
    job_id: str | None = None,
) -> Path:
    """渲染核心：剪辑→字幕→编码→写成品记录（失败抛异常，不管理 job）。
    """
    # 渲染遍自守提供者编码（审查 Important#1）：retry 不经 submit、排队期间编码也可能
    # 被清空——凡开启而编码空，构造 aigc_stamp 之前硬失败，绝不静默交付法定无效标。
    if aigc_metadata.missing_producer(context.settings):
        raise RpcDomainError(_ERR_AIGC_CONFIG, _AIGC_MISSING_PRODUCER_MSG)
    export_id = run.export_id
    project_id = run.project_id
    plan_row = run.plan_row
    plan_data = run.plan_data
    cancel_event = run.cancel_event

    output_root = outputs_root(
        context.data_dir, context.settings.get("export.output_dir")
    ) / project_id
    output_root.mkdir(parents=True, exist_ok=True)
    project = projects_repo.get(context.conn, project_id)
    project_name = str(project["name"]) if project else project_id[:8]
    safe_name = _safe_filename(project_name)
    # 文件名里的模式段写引擎身份（变体 id 是一串无意义的号，用户在输出目录里认不出）
    card_id = str(plan_row["narration_mode"] or "")
    resolved = mode_templates.resolve_plan(plan_data, context.settings, fallback_id=card_id)
    mode_tag = resolved.base
    raw_subtitles = raw_variants.allows_subtitle(resolved.params)
    raw_bgm = raw_variants.allows_bgm(resolved.params)
    raw_flavor = raw_variants.flavor_of(resolved.params, resolved.promo_tasks)
    out_path = output_root / f"{safe_name}_{mode_tag}_{export_id[:6]}.mp4"

    episode_paths = {
        str(ep["id"]): str(ep["source_path"])
        for ep in episodes_repo.list_by_project(context.conn, project_id)
    }
    tts_segments = tts_audio_by_segment(plan_data)
    # 字幕烧录开关（subtitle.burn，默认开）：关=成片不含生成的台词/旁白字幕；
    # 原声窗的原片台词字幕（provider）不归它管，照常烧。
    burn_narration = config.get_bool(context.settings, "subtitle.burn")
    # 画布跟随首个源集画幅（16:9 进→16:9 出，不裁不拉；settings 尺寸只当上限盒）。
    # ASS 的 PlayRes/字号/拆行上限与编码器 out_size 必须同一画布——两边各算一份
    # 就是「字幕超出屏幕」的新产房。
    out_size = encoder.resolve_canvas(episode_paths, _output_size(context.settings))
    subtitle_prep = SubtitlePreparer(
        context, plan_data, export_id, out_size,
        card_id=card_id, variant_flavor=raw_flavor,
    )

    # 输出编码：auto=硬编探测（黑帧实编验证，NVENC/QSV/VT 按平台候选），失败/关闭回退 libx264
    codec_setting = str(context.settings.get("export.encoder", "auto") or "auto").lower()
    if codec_setting == "auto":
        # A4：auto 用硬编探测选中的编码器（NVENC/QSV/VideoToolbox 按平台候选序），
        # 全不可用回 libx264。硬编某段真编失败时段级自动回退 libx264（encoder 内），
        # 签名不齐的 concat 自动整体重编码——「导出到 90% 崩」由回退链兜住。
        video_codec = encoder.pick_hw_encoder() or "libx264"
    else:
        video_codec = codec_setting
    # 算力回执：导出成功才落库（失败没有「这次用了什么」的终态可言）；
    # export_jobs 与 jobs 两处同写，界面读哪张表都不会各说各话。
    reports: list[compute.ComputeReport] = []
    # 拼接清单上的实测偏移（成片逐句时间轴的刻度来源）；成功轮只会到一份，取最后一条
    offsets_emitted: list[Sequence[dict[str, float | int | str]]] = []
    # 人声统一链（E3）：默认开、可在设置页关；账落在日志一行——回执表是算力回执，
    # 塞一个音频开关进去会让前端「本次实际：CPU」那一栏说谎。
    chain_on = voice_chain.enabled(context.settings)
    _LOGGER.info("%s", voice_chain.describe(context.settings))
    # BGM 床：单曲与「按情绪分段」二选一（E1）；两者都空＝本条不铺床
    bgm_track, bgm_cues = _plan_bgm(context, plan_data, allow_mode_off=raw_bgm)
    # 转场音效（E2）：默认关；三条门禁（设置/素材/成片位置）都在 _plan_sfx 与
    # finalize 内，这里只传一个布尔
    sfx_on = _plan_sfx(context)
    # 渲染核心全本地 ffmpeg：预算冻结计时（只计等云端响应的时间）
    with llm_budget.paused():
        encoder.export_plan(
            plan_data,
            episode_paths,
            out_path,
            context.work_dir / "export" / export_id,
            video_codec=video_codec,
            parallel=compute_budget.export_parallel(
                context.settings.get("export.segment_parallel")
            ),
            x264_preset=(
                context.settings.get("export.x264_preset", "").strip().lower() or "medium"
            ),
            jitter_enabled=config.get_bool(context.settings, "export.dedup_jitter"),
            voice_chain=chain_on,
            tts_audio_by_segment=tts_segments or None,
            cancel=cancel_event,
            on_progress=report,
            subtitle_burner=(
                subtitle_prep.burn_subtitle
                if (plan_data.mode != "raw_clip" or raw_subtitles)
                and burn_narration
                and raw_flavor != "quote_card"
                else None
            ),
            original_subtitle_provider=(
                subtitle_prep.dialogue_subtitle
                if plan_data.mode != "raw_clip" or raw_subtitles
                else None
            ),
            dialogue_zones=subtitle_prep.dialogue_zones,
            subtitle_bands=subtitle_prep.subtitle_bands,
            subtitle_erase_rects=subtitle_prep.subtitle_line_rects,
            subtitle_erase_windows=subtitle_prep.subtitle_erase_windows,
            out_size=out_size,
            loudness_target=loudness.LoudnessTarget.from_settings(context.settings),
            # AI 生成标注（业主裁决 2026-10-15：用户开关、默认关闭；键名由 ai_label 模块单持）
            burn_ai_label=ai_label.enabled(context.settings),
            # 剧名常驻层（业主裁决 2026-11-09：默认关、用户可开）：剧名取项目名。
            burn_drama_name=(
                project_name if drama_name_layer.enabled(context.settings) else None
            ),
            compute_sink=reports.append,
            stats_sink=render_stats_sink(context.data_dir),
            encoder_requested=codec_setting,
            segment_offsets_sink=offsets_emitted.append,
            # BGM 床（C 项接线）：设置/模式/曲库三层门禁在 _pick_bgm 内，任一层不过
            # 返回 None＝现状出片。混音失败在 encoder 层向上抛，这里降级留痕不挡导出。
            bgm_track=bgm_track,
            bgm_cues=bgm_cues,
            bgm_cache_dir=context.data_dir / "bgm_bed",
            sfx_enabled=sfx_on,
            # AIGC 隐式标识（业主裁决 2026-11-09：默认关、用户可开）：内容编号用 export_id，
            # 与回流账同一标识符；编码非空由本函数入口的渲染遍守卫保证（retry/排队竞态同拒）。
            aigc_stamp=(
                (aigc_metadata.producer_code(context.settings), export_id)
                if aigc_metadata.enabled(context.settings)
                else None
            ),
        )
    # 清洗在前、编码在后：读账的人按时间顺序看（规格 §3.5）
    receipt = [*run.voice_reports, *(item.to_dict() for item in reports)]
    exports_repo.set_compute(context.conn, export_id, receipt)
    if job_id is not None:
        context.job_store.set_compute(job_id, receipt)
    _log_clock_audit(context, subtitle_prep.clock_stats)
    exports_repo.mark_completed(context.conn, export_id, str(out_path))
    film_map = list(offsets_emitted[-1]) if offsets_emitted else None
    _write_film_srt(
        context, out_path, subtitle_prep.burned_lines,
        {int(rec["seq"]): float(rec["film_start"]) for rec in film_map}
        if film_map
        else None,
    )
    _write_film_map(context, out_path, film_map)
    try:
        media = probe.probe(out_path)
        exports_repo.set_meta(
            context.conn, export_id, duration_s=media.duration_s, size_bytes=out_path.stat().st_size
        )
        _audit_duration(context, plan_data, media.duration_s)
        # 音轨覆盖：silencedetect 看不见「音轨提前结束」，这一项补那个盲区
        _audit_audio_coverage(context, media.audio_vs_video_s)
    except (ValueError, OSError) as exc:
        # 元信息回填/时长审计失败不影响导出成功——但"没回填、没核对"必须写进账面
        _note_degraded(context, "成片元信息回填与时长审计", "库里没有实测时长，事后核对也没做", exc)
    # 成片静默体检（W6）：零文案模式跳过；解说模式无声开场/结尾、中段死气段留痕
    # （_probe_silence_quality 自带 try-except，不会抛出）
    _probe_silence_quality(
        context, str(out_path), str(plan_row["narration_mode"] or ""), plan_data=plan_data,
    )
    # 四项自检（09-10 #29：导出期产出字段）：增强项绝不挡导出，留 NULL 也要留痕
    try:
        from dramaclip.api.export import _selfcheck_one  # noqa: PLC0415 - 延迟导入防环
        _selfcheck_one(context, export_id)
    except Exception as exc:  # noqa: BLE001 - 自检失败不许把已拼好的片拖成失败
        _note_degraded(context, "导出期四项自检", "成绩单留 NULL，可在成片列表重测", exc)
    try:
        from dramaclip.api.export import (  # type: ignore[attr-defined]
            _extract_cover,  # noqa: PLC0415 - 延迟导入防环
        )
        _extract_cover(
            context,
            export_id,
            out_path,
            title=_cover_title(context, plan_row),
            plan_data=plan_data,
            episode_paths=episode_paths,
            out_size=out_size,
        )  # 封面失败不影响导出成功（源截帧→成片截帧的降级链在 _extract_cover 内）
    except (OSError, ValueError) as exc:
        _note_degraded(context, "封面截帧", "本条成片没有封面（列表用占位图）", exc)
    try:
        from dramaclip.api import publish_archive  # noqa: PLC0415 - 延迟导入防环

        publish_archive.archive_pack(
            context,
            export_id=export_id,
            plan_id=str(plan_row["id"]),
            project_id=project_id,
            output_path=str(out_path),
        )
    except Exception as exc:  # noqa: BLE001 - 发布物料归档失败不挡导出成功
        _note_degraded(context, "发布物料归档", "成片旁没有发布物料边车", exc)
    return out_path


def _write_film_srt(
    context: AppContext,
    out_path: Path,
    burned_lines: dict[int, list[tuple[float, float, str]]],
    offsets: dict[int, float] | None,
) -> None:
    """成片同名 `.srt`：段内相对字幕时刻 + Phase B 实测段偏移＝成片刻度。

    偏移来自渲染层拼接清单的实测段长，不是 `timeline[].start/end` 声明窗口——后者不含
    抖动切点与保护区外扩，用它凑出来的时间轴整条错位，跳到的是别的句子（比没有更坏，
    且看不出来）。所以量不到就**不落盘**，只记一条允许型降级。
    不烧字幕的模式（raw_clip）本来没有逐句可核对：空账不是降级。
    """
    rows = [
        (index, start, end, text)
        for index in sorted(burned_lines)
        for (start, end, text) in burned_lines[index]
    ]
    if not rows:
        return
    if offsets is None or any(row[0] not in offsets for row in rows):
        _note_degraded(context, "成片逐句时间轴", "出片页点不开逐句核对，只有视频本身")
        return
    try:
        out_path.with_suffix(".srt").write_text(
            format_srt(
                [
                    SrtCue(offsets[index] + start, offsets[index] + end, text)
                    for index, start, end, text in rows
                ]
            ),
            encoding="utf-8",
        )
    except OSError as exc:
        _note_degraded(context, "成片逐句时间轴", "出片页点不开逐句核对（旁挂文件没写成）", exc)


def _cleanup_export_segments(context: AppContext, export_id: str) -> None:
    """导出成功后收走段文件（长跑稳定性④）：seg_*.mp4 + concat.txt 占大头，
    留着没有复用价值（成片已交付、sig 签名供断点续跑判定保留）。
    清理失败不挡成功——磁盘上多留几 GB 比误报导出失败好。

    `DRAMACLIP_KEEP_EXPORT_SEGMENTS=1` 时不删：只有段产物能回答"这一段的音频为什么
    比画面短"（2026-12-09 那支成片音轨比视频短 2.6s，段文件已被收走，无从下刀）。
    """
    import os as _os
    import shutil as _shutil

    if _os.environ.get("DRAMACLIP_KEEP_EXPORT_SEGMENTS") in ("1", "true", "yes"):
        context.notifier.log("info", "已按 DRAMACLIP_KEEP_EXPORT_SEGMENTS 保留段文件")
        return
    work = context.work_dir / "export" / export_id
    try:
        if not work.is_dir():
            return
        removed = 0
        freed = 0
        for item in work.iterdir():
            if item.name.startswith("seg_") and item.suffix == ".mp4":
                freed += item.stat().st_size
                item.unlink(missing_ok=True)
                removed += 1
            elif item.name.endswith(".concat.txt"):
                item.unlink(missing_ok=True)
        # bgm/loudness 中间件目录也一并收
        for subdir in ("bgm", "loudnorm"):
            child = work / subdir
            if child.is_dir():
                _shutil.rmtree(child, ignore_errors=True)
        if removed > 0:
            context.notifier.log(
                "info", f"导出工作目录清理：收走 {removed} 个段文件（{freed // 1024 // 1024}MB）"
            )
    except OSError:
        pass  # 清理是增强不是义务

