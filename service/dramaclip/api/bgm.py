"""bgm.* RPC 域：曲库生成（ACE-Step 本地）/重扫/清单。

生成是引擎中心的显式动作（业主钦定的离线批量入库形态）：一次任务生成
N 情绪 × M 首，产物 wav 由 ffmpeg 转 ogg 落曲库情绪子目录，测时长/bpm 后
upsert 进 bgm_tracks——导出选曲链（selector/_pick_bgm_track）零改动消费。
导出侧「空曲库 = 现状逐字节一致」语义不受本域影响（本域只增不改）。
"""

from __future__ import annotations

import contextlib
import shutil
import threading
from pathlib import Path
from typing import Any

from dramaclip.engines.bgm import library as bgm_library
from dramaclip.engines.music import audiocpp_music
from dramaclip.engines.music import generator as music_generator
from dramaclip.engines.music.audiocpp_music import AudiocppMusicEngine
from dramaclip.engines.music.cloud import FunMusicEngine
from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg
from dramaclip.infra.storage.repos import bgm as bgm_repo

_LICENSE = "MIT·本地生成"
_ATTRIBUTION = "ACE-Step v1.5"
_SOURCE_URL = "https://github.com/ace-step/ACE-Step-1.5"
_CLOUD_LICENSE = "Fun-Music·云端生成"
_CLOUD_ATTRIBUTION = "阿里百炼 Fun-Music"
_CLOUD_SOURCE_URL = "https://help.aliyun.com/zh/model-studio/fun-music"
_EMOTIONS = ("default", "anger", "triumph", "suspense", "sadness")


class BgmCancelled(RuntimeError):
    """BGM 生成/转码在可中断边界收到取消。"""


def _bgm_dir(context: Any) -> Path:
    # 曲库随 context 注入的数据目录走（P2-5）：测试/自定义 context 不再读到
    # 全局真实曲库；生产注入的就是 resolve_data_dir()，路径不变
    bgm_dir: Path = context.data_dir / "bgm"
    return bgm_dir


def _engine(
    context: Any, precision: str = audiocpp_music.DEFAULT_PRECISION
) -> AudiocppMusicEngine | FunMusicEngine:
    """生成引擎：云端配置启用时走 Fun-Music，否则固定走 audio.cpp ACE-Step。

    `bgm.engine` 是 engine_configs.music_cloud 域的镜像键（启用即写、切回本地
    即还原）。云端密钥只在本进程内传给引擎，不进 job payload / 日志。
    """
    if str(context.settings.get("bgm.engine", "acestep")) == "music_cloud":
        return FunMusicEngine(
            api_key=str(context.settings.get("bgm.api_key", "")),
            model=str(context.settings.get("bgm.model", "")),
            base_url=str(context.settings.get("bgm.base_url", "")),
        )
    models_dir = context.data_dir / "models"
    return AudiocppMusicEngine(
        models_dir,
        data_dir=context.data_dir,
        precision=audiocpp_music.normalize_precision(precision),
    )


def _next_index(directory: Path, prefix: str) -> int:
    """曲库文件自增序号：只认指定前缀的自家产物。

    本地是 acestep_<emotion>_NN.ogg，云端是 funmusic_<emotion>_NN.ogg；
    两套前缀互不抢号，也不会把手工投放文件算进去。
    """
    highest = 0
    if directory.is_dir():
        for f in directory.iterdir():
            stem = f.stem.lower()
            if stem.startswith(prefix) and stem[len(prefix):].isdigit():
                highest = max(highest, int(stem[len(prefix):]))
    return highest + 1


def _transcode_to_library(
    context: Any,
    wav_path: Path,
    emotion: str,
    prefix: str,
    cancel: threading.Event | None = None,
) -> tuple[Path, float, float | None]:
    """音频 → ogg 落曲库情绪子目录，返回 (落位, 时长, bpm)。源文件转完即删。"""
    directory = _bgm_dir(context) / emotion
    directory.mkdir(parents=True, exist_ok=True)
    index = _next_index(directory, prefix)
    dest = directory / f"{prefix}{index:02d}.ogg"
    try:
        result = subprocess_run_ffmpeg(wav_path, dest, cancel)
    except BgmCancelled:
        dest.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise
    if not dest.is_file() or dest.stat().st_size == 0:
        # 半截 ogg 不许留在曲库目录：重扫会跳过但试听会 403/静音，当场清掉
        dest.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 转码失败：{result}")
    wav_path.unlink(missing_ok=True)
    duration, bpm = bgm_library.measure_track(dest)
    return dest, duration, bpm


def subprocess_run_ffmpeg(
    wav_path: Path, dest: Path, cancel: threading.Event | None = None
) -> str:
    """wav→ogg 转码；取消时杀进程并清半成品，返回非零退出诊断。"""
    import subprocess

    if cancel is not None and cancel.is_set():
        raise BgmCancelled("BGM 转码已取消")
    proc = subprocess.Popen(  # noqa: S603 - 固定二进制受控参数
        [
            resolve_ffmpeg(), "-y", "-i", str(wav_path),
            "-c:a", "libvorbis", "-q:a", "6", str(dest),
        ],
        # ffmpeg 写的是 UTF-8：显式解码，不跟着系统 locale（中文 Windows=GBK）走
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        while True:
            if cancel is not None and cancel.is_set():
                with contextlib.suppress(OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    proc.wait(timeout=1)
                raise BgmCancelled("BGM 转码已取消")
            try:
                _stdout, stderr = proc.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
    return (stderr or "")[-300:] if proc.returncode != 0 else ""


def _generate_worker(context: Any, job_id: str, payload: dict[str, Any]) -> None:
    """任务线程体：逐首生成→转码→入库。单首失败留痕继续，全失败才判任务失败。"""
    emotions = [str(e) for e in payload.get("emotions") or []]
    per_emotion = max(1, min(int(payload.get("per_emotion") or 1), 5))
    duration_s = float(payload.get("duration_s") or 120)
    caption = str(payload.get("caption") or "").strip() or None
    precision = audiocpp_music.normalize_precision(payload.get("precision"))
    engine = _engine(context, precision)
    cloud = engine.is_cloud
    license = _CLOUD_LICENSE if cloud else _LICENSE
    attribution = _CLOUD_ATTRIBUTION if cloud else _ATTRIBUTION
    source_url = _CLOUD_SOURCE_URL if cloud else _SOURCE_URL
    total = len(emotions) * per_emotion
    done = 0
    failures: list[str] = []
    cancel = context.cancel_events.get(job_id, threading.Event())
    try:
        # 取消检查提到引擎构造之前：已取消的任务不该再加载 18GB 权重才退出
        if cancel.is_set():
            context.job_store.mark_cancelled(job_id)
            context.cancel_events.pop(job_id, None)
            return
        for emotion in emotions:
            request = music_generator.build_request(emotion, duration_s, caption)
            for _ in range(per_emotion):
                if cancel.is_set():
                    # 取消落 cancelled 不落 failed：失败账留给真失败——终态语义
                    # 与 jobs/analysis 域一致（P2-5 取消回执统一）
                    context.job_store.mark_cancelled(job_id)
                    context.cancel_events.pop(job_id, None)
                    return
                try:
                    work = context.work_dir / "bgm-gen"
                    work.mkdir(parents=True, exist_ok=True)
                    context.notifier.log(
                        "info",
                        "BGM 单曲合成不可中断，取消将在本曲结束后生效；转码阶段可立即中止",
                    )
                    wav = engine.synthesize(request, work)
                    if cancel.is_set():
                        wav.unlink(missing_ok=True)
                        raise BgmCancelled("BGM 合成已取消")
                    prefix = f"{'funmusic' if cloud else 'acestep'}_{emotion}_"
                    dest, duration, bpm = _transcode_to_library(
                        context, wav, emotion, prefix, cancel
                    )
                    if cancel.is_set():
                        dest.unlink(missing_ok=True)
                        raise BgmCancelled("BGM 转码已取消")
                    bgm_repo.upsert_track(
                        context.conn,
                        file_path=str(dest),
                        emotion=emotion,
                        duration_s=duration,
                        bpm=bpm,
                        license=license,
                        attribution=attribution,
                        source_url=source_url,
                    )
                    context.notifier.log(
                        "info",
                        f"BGM 生成入库：{dest.name}（{emotion}，{duration:.0f}s，"
                        f"bpm {bpm if bpm is not None else '—'}）",
                    )
                except BgmCancelled:
                    context.job_store.mark_cancelled(job_id)
                    context.notifier.log("info", "BGM 生成已取消")
                    return
                except Exception as exc:  # noqa: BLE001 - 单首失败留痕继续
                    if cancel.is_set():
                        context.job_store.mark_cancelled(job_id)
                        context.notifier.log("info", "BGM 生成已取消")
                        return
                    failures.append(f"{emotion}: {type(exc).__name__}: {exc}")
                    context.notifier.log("warn", f"BGM 生成失败（{emotion}）：{exc}")
                done += 1
                context.notifier.log(
                    "info", f"BGM 生成进度 {done}/{total}",
                )
        if done and len(failures) == done:
            detail = ""
            job = context.job_store.get(job_id)
            if job is not None:
                detail = str(job.get("error") or "")
            context.job_store.mark_failed(
                job_id, f"全部 {total} 首生成失败" + (f"：{detail}" if detail else "")
            )
        else:
            if failures:
                context.notifier.log("warn", f"BGM 生成部分失败（{len(failures)}/{done}）")
            context.job_store.mark_completed(job_id)
    except BgmCancelled:
        context.job_store.mark_cancelled(job_id)
        context.notifier.log("info", "BGM 生成已取消")
    except Exception as exc:  # noqa: BLE001 - 任务体任何意外都必须落终态，不留 running
        if cancel.is_set():
            context.job_store.mark_cancelled(job_id)
            context.notifier.log("info", "BGM 生成已取消")
        else:
            context.job_store.mark_failed(job_id, f"BGM 生成任务失败: {exc}")
            context.notifier.log("error", f"BGM 生成任务失败: {exc}")
    finally:
        context.cancel_events.pop(job_id, None)


def register(router: Any, context: Any) -> None:
    def bgm_generate(params: dict[str, Any]) -> dict[str, Any]:
        emotions = [str(e) for e in (params.get("emotions") or []) if str(e) in _EMOTIONS]
        if not emotions:
            raise ValueError(f"emotions 必须是 {_EMOTIONS} 的非空子集")
        duration_s = int(params.get("duration_s") or 120)
        if duration_s not in music_generator.DURATION_CHOICES:
            raise ValueError(f"duration_s 只支持 {music_generator.DURATION_CHOICES}")
        try:
            precision = audiocpp_music.normalize_precision(params.get("precision"))
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        engine = _engine(context, precision)
        available, reason = engine.is_available()
        if not available:
            raise ValueError(reason)
        active = [
            j for j in context.job_store.list_recent(limit=50, active_only=True)
            if j.get("type") == "bgm_generate"
        ]
        if active:
            raise ValueError(
                "已有 BGM 生成任务进行中，请等待完成后再发起（并发写同一目录会互相覆盖）"
            )
        job_id = context.job_store.create("bgm_generate", ref_id=",".join(emotions))
        context.job_store.mark_running(job_id)
        context.cancel_events[job_id] = threading.Event()
        context.notifier.log(
            "info",
            f"BGM 生成任务开始：{len(emotions)} 情绪 × "
            f"{max(1, min(int(params.get('per_emotion') or 1), 5))} 首，{duration_s}s 档",
        )
        threading.Thread(
            target=_generate_worker,
            args=(context, job_id, dict(params, emotions=emotions, precision=precision)),
            name="bgm-generate",
            daemon=True,
        ).start()
        return {"job_id": job_id}

    def bgm_rescan(_params: dict[str, Any]) -> dict[str, Any]:
        """全库重扫入库（生成曲之外的素材交接通道：手工投放/业主整理曲一并收编）。"""
        existing = {row["file_path"]: row for row in bgm_repo.list_all(context.conn)}
        result = bgm_library.scan_library(_bgm_dir(context))
        for track in result.tracks:
            path = str(track.file)
            prior = existing.get(path)
            # 重扫只补机器测得出的时长/BPM；生成来源（MIT / 云端）和手写授权
            # 不是扫描能重建的，manifest 没写就用库里原值，别把来源洗成空。
            license = track.license or (str(prior["license"]) if prior else "")
            attribution = track.attribution or (str(prior["attribution"]) if prior else "")
            source_url = track.source_url or (str(prior["source_url"]) if prior else "")
            bgm_repo.upsert_track(
                context.conn,
                file_path=path,
                emotion=track.emotion,
                duration_s=track.duration_s,
                bpm=track.bpm,
                license=license,
                attribution=attribution,
                source_url=source_url,
            )
        return {
            "tracks": len(result.tracks),
            "skipped": [
                {"file": str(path), "reason": reason} for path, reason in result.skipped
            ],
        }

    def bgm_import(params: dict[str, Any]) -> dict[str, Any]:
        """把外部音频文件/文件夹复制进 ``bgm/<emotion>/`` 并测量入库。

        复制而非移动（源文件保留）；命名沿用手工投放口径 ``<emotion>_NN.<ext>``
        自增续号，不抢 ACE-Step/云端前缀。单首坏文件测量失败则清掉副本并留痕，
        不影响其余文件。版权字段留空，与直接投放后重扫一致（出处待补 manifest）。
        """
        emotion = str(params.get("emotion") or "default")
        if emotion not in _EMOTIONS:
            raise ValueError(f"emotion 必须是 {_EMOTIONS} 之一")
        raw_paths = params.get("paths")
        if (
            not isinstance(raw_paths, list)
            or not raw_paths
            or not all(isinstance(item, str) and item.strip() for item in raw_paths)
        ):
            raise ValueError("paths 必须是非空的文件/目录路径数组")

        bgm_dir = _bgm_dir(context)
        sources = bgm_library.expand_import_sources([str(p) for p in raw_paths], bgm_dir)
        skipped: list[dict[str, str]] = [
            {"source": source, "reason": reason} for source, reason in sources.skipped
        ]
        imported: list[dict[str, Any]] = []
        if not sources.files:
            return {"emotion": emotion, "imported": imported, "skipped": skipped, "total": 0}

        directory = bgm_dir / emotion
        directory.mkdir(parents=True, exist_ok=True)
        for src in sources.files:
            try:
                index = _next_index(directory, f"{emotion}_")
                dest = directory / f"{emotion}_{index:02d}{src.suffix.lower()}"
                if dest.exists():
                    skipped.append({"source": str(src), "reason": f"目标已存在：{dest.name}"})
                    continue
                shutil.copy2(src, dest)
                try:
                    duration, bpm = bgm_library.measure_track(dest)
                except Exception as exc:  # noqa: BLE001 - 坏文件清副本留痕，不炸整批
                    dest.unlink(missing_ok=True)
                    skipped.append({
                        "source": str(src),
                        "reason": f"时长测量失败，未入库：{type(exc).__name__}: {exc}",
                    })
                    continue
                bgm_repo.upsert_track(
                    context.conn,
                    file_path=str(dest),
                    emotion=emotion,
                    duration_s=duration,
                    bpm=bpm,
                    license="",
                    attribution="",
                    source_url="",
                )
                imported.append({
                    "file": str(dest),
                    "name": dest.name,
                    "duration_s": duration,
                    "bpm": bpm,
                })
            except Exception as exc:  # noqa: BLE001 - 单首复制失败留痕继续
                skipped.append({
                    "source": str(src),
                    "reason": f"复制失败：{type(exc).__name__}: {exc}",
                })
        return {
            "emotion": emotion,
            "imported": imported,
            "skipped": skipped,
            "total": len(imported),
        }

    def bgm_library_list(_params: dict[str, Any]) -> dict[str, Any]:
        rows = bgm_repo.list_all(context.conn)
        groups = [
            {
                "emotion": emotion,
                "count": sum(1 for r in rows if r["emotion"] == emotion),
                "total_s": round(
                    sum(float(r["duration_s"] or 0) for r in rows if r["emotion"] == emotion), 1
                ),
            }
            for emotion in _EMOTIONS
        ]
        return {"groups": groups, "tracks": rows}

    def bgm_runtime_status(_params: dict[str, Any]) -> dict[str, Any]:
        from dramaclip.infra.model_manager import audio_assets

        return {
            "installed": audio_assets.installed(context.data_dir),
            "dir": str(audio_assets.tool_dir(context.data_dir)),
            "torch_variant": "audio.cpp",
        }

    router.register("bgm.generate", bgm_generate)
    router.register("bgm.rescan", bgm_rescan)
    router.register("bgm.import", bgm_import)
    router.register("bgm.library", bgm_library_list)
    router.register("bgm.runtime_status", bgm_runtime_status)
