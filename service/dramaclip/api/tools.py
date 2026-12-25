"""tools 命名空间：不依赖剧空间的独立小工具（文案提取 / 文字转语音 / 语音转文字 / 文案改写）。

定位（业主 2026-10-08 提案、P1/P2 范围 2026-10-13 确认）：引流/日活利器——
无项目上下文可用，单文件进出；产物落 <data>/tools/<job_id>/。
文案提取 = OCR×ASR 融合转写的单文件精简版（硬字幕金标准逻辑直接复用）；
语音转文字 = 同一链路的纯音频变体（无 OCR）；
文字转语音 = TTS 引擎直用（长文，引擎内部切块；音色取当前引擎默认配置）；
文案改写 = LLM 直用（原文复述 / 按文风卡重写两种风格，STYLE_CARD 单一真相源）。
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines import llm_trace
from dramaclip.engines.analysis import fusion, subtitle_ocr
from dramaclip.engines.analysis.models import AsrSegment, OcrSegment
from dramaclip.engines.analysis.pipeline import extract_audio
from dramaclip.engines.narration import scriptwriter
from dramaclip.engines.subtitle.srt import SrtCue, format_srt
from dramaclip.engines.tts import factory
from dramaclip.engines.tts.cache_identity import tools_key
from dramaclip.infra import compute_budget, config
from dramaclip.infra.atomic_file import atomic_write_json, atomic_write_text
from dramaclip.infra.ffmpeg import runner
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_BAD_PARAM = -32002
_TOOL_ROOT = "tools"
_EXTRACT_JOB_TYPE = "tools_extract"
_ASR_JOB_TYPE = "tools_asr"
_TOOL_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_TOOL_KEEP_DAYS = 14
_TOOL_MAX_JOBS = 200
_TOOL_CAPACITY_BYTES = 2 * 1024**3

# 纯音频后缀（命中走纯 ASR、跳过 OCR）；其余按视频处理（OCR + ASR 融合）
_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

# 改写产物审查：与 audit 的元叙述/CTA 检查同口径的通用违例（自由文本适用的最小集）
_META_RE = re.compile(r"第[一二三四五六七八九十\d]+集|画面里|镜头|素材")
_CTA_BANNED_RE = re.compile(r"关注|点赞|收藏|二维码")


def register(router: Router, context: AppContext) -> None:
    router.register("tools.extract_start", lambda params: extract_start(context, params))
    router.register("tools.get_result", lambda params: get_result(context, params))
    router.register("tools.asr_start", lambda params: asr_start(context, params))
    router.register("tools.rewrite", lambda params: rewrite(context, params))
    router.register("tools.tts", lambda params: tts(context, params))
    router.register("tools.usage", lambda _params: tool_output_usage(context.data_dir))
    router.register(
        "tools.cleanup",
        lambda _params: cleanup_tool_outputs(
            context.data_dir, protected_job_ids=set(context.cancel_events)
        ),
    )


def _tool_dir(context: AppContext, job_id: str) -> Path:
    return context.data_dir / _TOOL_ROOT / job_id


def _assert_media(params: dict[str, Any]) -> Path:
    media_path = Path(str(params.get("media_path", "") or params.get("video_path", "")).strip())
    if str(media_path) == "" or not media_path.is_file():
        raise RpcDomainError(_ERR_BAD_PARAM, f"媒体文件不存在: {media_path}")
    return media_path


def _is_audio(media_path: Path) -> bool:
    return media_path.suffix.lower() in _AUDIO_EXTS


def _submit_tool_job(
    context: AppContext,
    job_id: str,
    media_path: Path,
) -> None:
    try:
        context.executor.submit(
            context.notifier.tracked(job_id, _run_extract, context, job_id, media_path)
        )
    except BaseException as exc:
        context.cancel_events.pop(job_id, None)
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, f"工具任务投递失败: {exc}")
        raise


def extract_start(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """对任意视频文件跑「ASR + 硬字幕 OCR → 融合」提取文案（异步作业）。"""
    media_path = _assert_media(params)
    job_id = context.job_store.create(_EXTRACT_JOB_TYPE, ref_id=str(media_path))
    context.cancel_events[job_id] = threading.Event()
    _submit_tool_job(context, job_id, media_path)
    return {"job_id": job_id}


def asr_start(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """语音文件转文字：纯 ASR（无 OCR），异步作业，产物同 data/tools/<job_id>/。"""
    media_path = _assert_media(params)
    if not _is_audio(media_path):
        raise RpcDomainError(
            _ERR_BAD_PARAM,
            f"不是音频文件（支持 mp3/wav/m4a/aac/flac/ogg）: {media_path}",
        )
    job_id = context.job_store.create(_ASR_JOB_TYPE, ref_id=str(media_path))
    context.cancel_events[job_id] = threading.Event()
    _submit_tool_job(context, job_id, media_path)
    return {"job_id": job_id}


def _ocr_switch_on(context: AppContext) -> bool:
    """工具箱跟随剧分析的硬字幕开关（analysis.ocr_enabled，缺省开）。"""
    return str(context.settings.get("analysis.ocr_enabled", "1")) == "1"


def _new_ocr_report(want_ocr: bool, ocr_enabled: bool) -> dict[str, Any]:
    """meta.ocr 初始账：音频/关闭是明确终态；开启的视频由执行体补成结果态。"""
    if not want_ocr:
        status = "skipped_audio"
    elif not ocr_enabled:
        status = "disabled"
    else:
        status = "pending"
    return {
        "enabled": ocr_enabled,
        "status": status,
        "bars": 0,
        "band": None,
        "error_kind": None,
    }


def _resolve_ocr_status(
    ocr_segments: list[OcrSegment],
    ocr_band: tuple[float, float] | None,
    asr_segments: list[AsrSegment],
    fused_segments: list[AsrSegment],
) -> str:
    """融合后的 OCR 贡献账（调用前已排除抽取异常）。

    fusion 在无字幕、字级戳对不上或整集零佐证时**原样返回 ASR 列表对象**，
    只有成功对齐才按字幕条构造新行（见 fusion.fuse 各 return 分支）；
    列表身份未变即字幕时间轴未被采用。
    """
    adopted = bool(ocr_segments) and fused_segments is not asr_segments
    if adopted:
        return "aligned"
    if ocr_band is None and not ocr_segments:
        return "no_subtitle_band"
    return "no_evidence"


def _run_extract(context: AppContext, job_id: str, media_path: Path) -> None:
    """文案提取/语音转文字共用执行体：视频走 OCR 融合，纯音频走纯 ASR。

    OCR 是增强通道而非硬依赖：开关关闭、探不到字幕带、识别异常或融合零佐证都
    产出纯 ASR 文案，并在 meta.ocr 留机器可读状态；OCR 抽取异常不得把整个提取
    作业打失败（与剧分析 _extract_bars 的降级纪律一致）。
    """
    context.job_store.mark_running(job_id)
    out_dir = _tool_dir(context, job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    want_ocr = not _is_audio(media_path)
    ocr_enabled = want_ocr and _ocr_switch_on(context)
    ocr_report = _new_ocr_report(want_ocr, ocr_enabled)
    # P1-11：登记的取消事件要真被消费——各阶段间隙检查 + ffmpeg 杀进程，
    # 结束（含取消/失败）后回收登记，字典不无界增长。
    cancel = context.cancel_events.get(job_id)

    def _raise_if_cancelled() -> None:
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)

    try:
        context.notifier.progress(job_id, 5, "提取音频")
        wav_path = out_dir / f"{media_path.stem}.wav"
        extract_audio(media_path, wav_path, cancel=cancel)
        _raise_if_cancelled()

        context.notifier.progress(job_id, 20, "ASR 转写")
        transcriber = context.analysis_runtime.transcriber()
        language = str(context.settings.get("asr.language") or "zh")
        asr_segments = transcriber.transcribe(wav_path, language=language)
        duration = _media_duration_s(media_path)

        ocr_segments: list[OcrSegment] = []
        ocr_band: tuple[float, float] | None = None
        if ocr_enabled:
            context.notifier.progress(job_id, 50, "识别硬字幕")
            try:
                ocr_segments, ocr_band, _line_rects = subtitle_ocr.extract_subtitles(
                    media_path,
                    out_dir / "ocr",
                    duration_s=duration,
                    cancel=cancel,
                    max_frames=config.get_int(context.settings, "analysis.ocr_max_frames"),
                    max_chars=config.get_int(context.settings, "analysis.ocr_max_chars"),
                    device=str(context.settings.get("analysis.ocr_device", "auto")),
                    workers=compute_budget.ocr_workers(
                        context.settings.get("analysis.ocr_workers")
                    ),
                    compute_sink=lambda report: ocr_report.__setitem__("compute", report),
                )
            except Exception as exc:  # noqa: BLE001 - OCR 失败不阻塞文案主链路
                if (cancel is not None and cancel.is_set()) or bool(
                    getattr(exc, "cancelled", False)
                ):
                    raise
                ocr_report["status"] = "error"
                ocr_report["error_kind"] = type(exc).__name__
                context.notifier.log(
                    "warn",
                    f"OCR 字幕通道失败，已回落纯 ASR（不影响提取）: {exc}",
                )
            else:
                ocr_report["bars"] = len(ocr_segments)
                ocr_report["band"] = (
                    [float(ocr_band[0]), float(ocr_band[1])] if ocr_band is not None else None
                )

        _raise_if_cancelled()
        context.notifier.progress(job_id, 75, "文本融合（ASR × 硬字幕）")
        fused_segments = fusion.fuse(asr_segments, ocr_segments, cancel=cancel)
        if ocr_enabled and ocr_report["status"] != "error":
            ocr_report["status"] = _resolve_ocr_status(
                ocr_segments, ocr_band, asr_segments, fused_segments
            )

        text = "\n".join(
            segment.text.strip() for segment in fused_segments if segment.text.strip()
        )
        srt = format_srt(
            [SrtCue(segment.start, segment.end, segment.text) for segment in fused_segments]
        )
        atomic_write_text(out_dir / "copy.txt", text + "\n", encoding="utf-8")
        atomic_write_text(out_dir / "copy.srt", srt, encoding="utf-8")
        meta = {
            "video_path": str(media_path),
            "txt_path": str(out_dir / "copy.txt"),
            "srt_path": str(out_dir / "copy.srt"),
            "text": text,
            "chars": len(text.replace("\n", "")),
            "duration_s": round(duration, 2),
            "lines": len(fused_segments),
            "ocr": ocr_report,
        }
        atomic_write_json(out_dir / "meta.json", meta, ensure_ascii=False, indent=1)
        context.notifier.progress(job_id, 100, "提取完成")
        context.job_store.mark_completed(job_id)
    except Exception as exc:
        if cancel is not None and cancel.is_set() or bool(getattr(exc, "cancelled", False)):
            context.job_store.mark_cancelled(job_id)
            context.notifier.log("info", "已取消")
        else:
            context.job_store.mark_failed(job_id, f"{type(exc).__name__}: {exc}")
            context.notifier.log("error", f"文案提取失败: {exc}")
    finally:
        context.cancel_events.pop(job_id, None)


def get_result(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    job_id = str(params.get("job_id", ""))
    job = context.job_store.get(job_id)
    if job is None:
        raise RpcDomainError(_ERR_BAD_PARAM, f"未知任务: {job_id}")
    result: dict[str, Any] | None = None
    if job["status"] == "completed":
        meta_path = _tool_dir(context, job_id) / "meta.json"
        if meta_path.is_file():
            result = json.loads(meta_path.read_text(encoding="utf-8"))
    return {"status": job["status"], "error": job.get("error"), "result": result}


_REWRITE_STYLES = ("paraphrase", "card")

_REWRITE_TIMEOUT_S = 180.0  # 整段文案改写：比标题宽一档，比成稿紧一档
_REWRITE_PROMPTS = {
    # 原文复述：换说法不换事实——洗稿场景，忠实优先
    "paraphrase": (
        "把下面这段影视解说文案改写成你自己的说法：事实、顺序、结论一条不改，"
        "换措辞、换句式、换比喻；口语短句，禁书面腔；不得新增文案里没有的信息。\n"
    ),
    # 按文风卡重写：吸收手法重写——按项目沉淀的文风标杆与手法标签来
    "card": (
        "把下面这段影视解说文案按【文风标杆】重写：事实与顺序保持不变，"
        "语感、句式、手法全部对齐标杆（第一句砸具体动作、短句动作链、"
        "却/可/竟/直到转折、具体数字、关键台词直给）；不得新增文案里没有的信息。\n"
        + scriptwriter.STYLE_CARD
    ),
}


def rewrite(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """文案改写：原文复述 / 按文风卡重写两种风格，产出附通用审查标注。"""
    from dramaclip.engines.semantic.llm_client import client_for

    text = str(params.get("text", "")).strip()
    if text == "":
        raise RpcDomainError(_ERR_BAD_PARAM, "要改写的文案不能为空")
    style = str(params.get("style") or "paraphrase")
    if style not in _REWRITE_PROMPTS:
        raise RpcDomainError(_ERR_BAD_PARAM, f"未知改写风格: {style}")
    llm = client_for(context.settings, min_timeout_s=_REWRITE_TIMEOUT_S, site="文案改写")
    system = "你是影视解说文案改写助手。只改写，不创作新剧情；只输出 JSON。"
    user = (
        _REWRITE_PROMPTS[style]
        + f"\n原文：\n{text}\n\n"
        + '只输出 JSON：{"text": "改写后的全文"}'
    )
    llm_trace.set_prompt_key("tools.copy_rewrite")
    raw = llm.chat_json(system, user, temperature=0.75)
    rewritten = str(raw.get("text", "")).strip() if isinstance(raw, dict) else ""
    if rewritten == "":
        raise RpcDomainError(_ERR_BAD_PARAM, "模型未产出改写文本")
    return {"text": rewritten, "style": style, "notes": _generic_notes(rewritten)}


def _generic_notes(text: str) -> list[str]:
    """改写产物的通用审查标注（软提示）：元叙述与违禁引导词，只标注不改写。"""
    notes: list[str] = []
    if _META_RE.search(text):
        notes.append("含「第X集/画面里/镜头/素材」式元叙述，建议改成剧情内说法")
    if _CTA_BANNED_RE.search(text):
        notes.append("含「关注/点赞/收藏/二维码」，导看片转化走挂链接，建议删除")
    return notes


def tts(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """长文文字转语音：当前引擎 + 默认音色，产物落 data/tools/tts/（内容寻址缓存）。"""
    text = str(params.get("text", "")).strip()
    if text == "":
        raise RpcDomainError(_ERR_BAD_PARAM, "文案不能为空")
    engine = factory.canonical_engine(
        str(params.get("engine") or context.settings.get("tts.engine") or "")
    )
    if engine not in factory.supported():
        raise RpcDomainError(_ERR_BAD_PARAM, f"配音引擎「{engine or '未指定'}」未接入合成工厂")
    models_dir = context.data_dir / "models"
    voice, engine = _resolve_choice(context, engine, params, models_dir)
    out_root = context.data_dir / _TOOL_ROOT / "tts"
    out_root.mkdir(parents=True, exist_ok=True)
    api_key = str(context.settings.get("tts.api_key", ""))
    model = str(context.settings.get("tts.model", ""))
    base_url = str(context.settings.get("tts.base_url", ""))
    device = str(context.settings.get("tts.device") or "auto")
    key = _content_key(engine, voice, text, device, model, api_key=api_key, base_url=base_url)
    path, _report = _synthesize(
        engine,
        voice,
        text,
        models_dir,
        out_root,
        key,
        api_key=api_key,
        model=model,
        base_url=base_url,
        device=device,
        data_dir=context.data_dir,
    )
    return {"path": str(path), "engine": engine, "voice": voice, "chars": len(text)}


# —— 音色解析与合成的实现与 api.tts 试听同源（长文工具不复用其 60 字试听上限）——


def _resolve_voice(
    context: AppContext, engine: str, params: dict[str, Any], models_dir: Path
) -> str:
    from dramaclip.api import tts as tts_api

    return tts_api._resolve_voice(context, engine, params, models_dir)


def _resolve_choice(
    context: AppContext, engine: str, params: dict[str, Any], models_dir: Path
) -> tuple[str, str]:
    """(voice, 实际引擎)：与试听共用一条解析链，卡自带引擎时以卡为准。"""
    from dramaclip.api import tts as tts_api

    return tts_api._resolve_choice(context, engine, params, models_dir)


def _synthesize(
    engine: str,
    voice: str,
    text: str,
    models_dir: Path,
    out_dir: Path,
    key: str,
    *,
    api_key: str,
    model: str = "",
    base_url: str = "",
    device: str = "auto",
    data_dir: Path | None = None,
) -> tuple[Path, Any]:
    from dramaclip.api import tts as tts_api

    return tts_api._synthesize(
        engine,
        voice,
        text,
        models_dir,
        out_dir,
        key,
        api_key=api_key,
        model=model,
        base_url=base_url,
        device=device,
        data_dir=data_dir,
    )


def _content_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
) -> str:
    return tools_key(engine, voice, text, device, model, api_key, base_url)


def _media_duration_s(path: Path) -> float:
    from dramaclip.engines.tts import base as tts_base

    return tts_base.audio_duration_s(path)


def _path_bytes(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
        return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())
    except OSError:
        return 0


def _tool_job_dirs(root: Path) -> list[Path]:
    try:
        return [
            entry
            for entry in root.iterdir()
            if entry.is_dir()
            and not entry.is_symlink()
            and _TOOL_JOB_ID_RE.fullmatch(entry.name) is not None
        ]
    except OSError:
        return []


def _tts_files(root: Path) -> list[Path]:
    cache = root / "tts"
    try:
        return [entry for entry in cache.iterdir() if entry.is_file() and not entry.is_symlink()]
    except OSError:
        return []


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def tool_output_usage(data_dir: Path) -> dict[str, Any]:
    """工具产物用量；明确排除 llama.cpp 运行时与未知目录。"""
    root = data_dir / _TOOL_ROOT
    job_dirs = _tool_job_dirs(root)
    files = _tts_files(root)
    total = sum(_path_bytes(path) for path in [*job_dirs, *files])
    return {
        "bytes": total,
        "job_dirs": len(job_dirs),
        "capacity_bytes": _TOOL_CAPACITY_BYTES,
        "over_capacity": total > _TOOL_CAPACITY_BYTES,
    }


def _remove_tool_dir(path: Path) -> bool:
    try:
        shutil.rmtree(path)
        return not path.exists()
    except OSError:
        return False


def cleanup_tool_outputs(
    data_dir: Path,
    *,
    keep_days: int = _TOOL_KEEP_DAYS,
    max_jobs: int = _TOOL_MAX_JOBS,
    max_bytes: int = _TOOL_CAPACITY_BYTES,
    protected_job_ids: set[str] | None = None,
) -> dict[str, Any]:
    """按保留期/条数/大小清理工具产物；绝不碰 llama.cpp 或在跑作业。"""
    import time

    root = data_dir / _TOOL_ROOT
    if not root.is_dir():
        return {
            "removed": 0,
            "freed_bytes": 0,
            "remaining_bytes": 0,
            "capacity_bytes": max_bytes,
            "over_capacity": False,
        }
    protected = protected_job_ids or set()
    cutoff = time.time() - keep_days * 86400
    candidates: list[tuple[Path, float, int]] = []
    for path in _tool_job_dirs(root):
        if path.name in protected:
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        candidates.append((path, mtime, _path_bytes(path)))
    candidates.sort(key=lambda item: item[1])

    removed = 0
    freed = 0
    remaining: list[tuple[Path, float, int]] = []
    for path, mtime, size in candidates:
        if mtime < cutoff and _remove_tool_dir(path):
            removed += 1
            freed += size
        else:
            remaining.append((path, mtime, size))

    for path, _mtime, size in remaining[: max(0, len(remaining) - max_jobs)]:
        if _remove_tool_dir(path):
            removed += 1
            freed += size
    remaining = remaining[max(0, len(remaining) - max_jobs) :]

    total = tool_output_usage(data_dir)["bytes"]
    for path, _mtime, size in remaining:
        if total <= max_bytes:
            break
        if _remove_tool_dir(path):
            removed += 1
            freed += size
            total -= size

    tts = sorted(_tts_files(root), key=_safe_mtime)
    for path in tts:
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime >= cutoff and total <= max_bytes:
            break
        try:
            path.unlink()
            removed += 1
            freed += stat.st_size
            total -= stat.st_size
        except OSError:
            continue
    usage = tool_output_usage(data_dir)
    return {
        "removed": removed,
        "freed_bytes": freed,
        "remaining_bytes": usage["bytes"],
        "capacity_bytes": max_bytes,
        "over_capacity": usage["bytes"] > max_bytes,
    }


def purge_tool_outputs(data_dir: Path, *, keep_days: int = _TOOL_KEEP_DAYS) -> int:
    """启动期兼容入口：返回本次清理的产物数量。"""
    return int(cleanup_tool_outputs(data_dir, keep_days=keep_days)["removed"])
