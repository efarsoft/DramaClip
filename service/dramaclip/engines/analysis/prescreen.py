"""阶段一：轻量预筛（原案 3附）：纯 FFmpeg/既有信号，不用 GPU/模型。

耗时不是原案的「每集 1-3s」：实测（2026-12-07，本机合成 120s/720p 一集）7.1s，
其中镜头检测（PySceneDetect 逐帧解码）6.0s 占 85%；业主机实测 43 集十几分钟。
长剧的预筛是一段以分钟计的等待——放行集紧随其后的精转会把这些集的镜头检测
原样再跑一遍。
"""

from __future__ import annotations

import subprocess  # noqa: S404 - 参数为受控列表
from pathlib import Path

from dramaclip.engines.analysis import audio_analyzer, scene_detector
from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg

# 原案 3附.4 权重
_W_SCENE = 30.0
_W_VOICE = 25.0
_W_ENERGY = 25.0
_W_MOTION = 20.0

_YDIF_SAMPLE_FPS = 2  # 运动采样降帧（只省算子不省解码：仍逐帧解码，实测约占单集 15%）


def motion_intensity(video_path: Path) -> float:
    """帧间差分均值（signalstats YDIF），归一化 0-1。解码降帧到 2fps 提速。"""
    args = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"fps={_YDIF_SAMPLE_FPS},signalstats,metadata=print:file=-",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(  # noqa: S603
        [resolve_ffmpeg(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    values: list[float] = []
    for line in result.stdout.splitlines():
        if "lavfi.signalstats.YDIF=" in line:
            try:
                values.append(float(line.split("YDIF=")[1].strip()))
            except ValueError:
                continue
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return max(0.0, min(mean / 8.0, 1.0))  # YDIF≈8 视为高强度


def prescreen_episode(
    video_path: Path,
    wav_path: Path,
) -> dict[str, float]:
    """预筛单集，返回四项信号 + prescreen_score（0-100）。调用方负责落库。

    只打分、不裁定：谁能进精转由调度层按集序连续取前 N 集决定——按分数挑集会在
    长剧里放出第 2/7/19/31 集这种断档组合，剧情连续性直接崩（业主裁定 2026-12-05）。
    分数仍有用：界面上标注「高分」集，供人自己判断要不要「全部精转」补齐。
    """
    from dramaclip.engines.analysis import pipeline as analysis_pipeline

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    analysis_pipeline.extract_audio(video_path, wav_path)

    zones_source = wav_path
    features = audio_analyzer.analyze_audio(zones_source)
    speech_ratio = 1.0 - features.silence_ratio
    peaks = _energy_peak_density(features.energy_curve, features.silence_ratio)

    cuts = scene_detector.detect_scenes(video_path)
    duration = features.energy_curve[-1][0] if features.energy_curve else 0.0
    cuts_per_min = (len(cuts) / duration * 60.0) if duration > 0 else 0.0
    scene_density = min(cuts_per_min / 30.0, 1.0)  # 每分钟 30 切 ≈ 满格

    motion = motion_intensity(video_path)
    energy_density = min(peaks, 1.0)

    score = (
        _W_SCENE * scene_density
        + _W_VOICE * speech_ratio
        + _W_ENERGY * energy_density
        + _W_MOTION * motion
    )
    return {
        "audio_peak_density": round(energy_density, 4),
        "scene_cut_density": round(scene_density, 4),
        "voice_activity_ratio": round(speech_ratio, 4),
        "motion_intensity": round(motion, 4),
        "prescreen_score": round(score, 1),
    }


def _energy_peak_density(curve: list[list[float]], silence_ratio: float) -> float:
    """能量曲线的局部峰值密度（峰/点），按静音比补偿。"""
    if len(curve) < 3:
        return 0.0
    values = [value for _t, value in curve]
    peaks = sum(
        1
        for index in range(1, len(values) - 1)
        if values[index] > values[index - 1] and values[index] >= values[index + 1]
    )
    density = peaks / (len(values) - 2)
    return density * (1.0 - silence_ratio)
