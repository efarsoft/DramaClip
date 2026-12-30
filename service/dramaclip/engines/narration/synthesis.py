"""TTS 配音执行族：契约校验 + 内容寻址缓存 + 引擎池 + hook 槽位对齐。

自 narration/pipeline.py 拆出（拆分专项 B）：规划/吸附/回填布局留在 pipeline，
本模块承载「文案 → 音频」的执行侧——引擎解析纪律（显式不回退）、两层缓存、
hook 槽位策略机都在这里。测试对 create_tts 的打桩统一打本模块。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast

from dramaclip.engines.narration import modes
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.pronunciation import apply_pronunciation
from dramaclip.engines.narration.tts_telemetry import (
    SegmentFailureTracer,
)
from dramaclip.engines.narration.tts_telemetry import (
    record_segment as record_tts_segment,
)
from dramaclip.engines.tts import base as tts_base
from dramaclip.engines.tts import cloud_voices, level_fix, voice_chain
from dramaclip.engines.tts.cache_identity import (
    narration_audio_digest,
    narration_cache_key,
    service_identity,
)
from dramaclip.engines.tts.factory import canonical_engine
from dramaclip.engines.tts.factory import create as create_tts
from dramaclip.infra import atomic_file, run_ledger
from dramaclip.infra.compute import ComputeReport
from dramaclip.infra.ffmpeg import runner as ffmpeg_runner

logger = logging.getLogger(__name__)


def _usable(path: Path) -> bool:
    """非空文件才算数：0 字节占位残留（历史脏产物）不是缓存命中。"""
    return path.is_file() and path.stat().st_size > 0


def _assert_voiceable(plan: PlanData) -> None:
    """配音前的上游契约校验：文案非空、每个旁白段都按 id 配到文案。
    """
    for item in plan.narration_texts:
        if not item.text.strip():
            raise RuntimeError(
                f"旁白 {item.id} 文案为空——编剧链未执行，这条方案不该往下走配音"
            )
    voiced_ids = {item.id for item in plan.narration_texts}
    for segment in plan.timeline:
        # ducked（全片解说全程压底旁白）与 narration 同权：两者都必须配到文案
        if segment.audio not in ("narration", "ducked"):
            continue
        if segment.narration_id not in voiced_ids:
            raise RuntimeError(
                f"编排自相矛盾：旁白段 {segment.episode_id}@{segment.start} "
                f"的 narration_id={segment.narration_id!r} 在文案表里不存在"
            )


def _engine_identity(
    api_key: str, model: str, base_url: str = "", device: str = "auto"
) -> str:
    """导出缓存身份：与试听/长文工具共用同一套不可逆身份判据。"""
    return service_identity(api_key, model, base_url, device)


def _content_addressed_audio(
    work_dir: Path,
    slot_id: str,
    text: str,
    voice: str,
    engine: str,
    speed: str = "",
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> Path:
    """音频文件名内容寻址：文本/音色/引擎/语速/身份/情绪/音色卡全部进哈希。"""
    digest = narration_audio_digest(text, voice, engine, speed, identity, emo, profile)
    return work_dir / f"{slot_id}-{digest}.mp3"


# ---- A5 内容寻址合成缓存 -----------------------------------------------
# key = sha256(text|engine|voice|speed[|identity])。identity 由统一 TTS 缓存身份
# 模块生成：云端 key/model/base_url 与显式 device 都进身份；默认本地 auto 为空，
# 保持历史缓存键逐字节兼容。
_CACHE_MAX_BYTES = 2 * 1024**3  # 2GB 容量上限（治理是 best-effort，永不 raise）


def _cues_sidecar(audio_path: Path) -> Path:
    """词界 cue sidecar 约定路径：与音频同目录同名，扩展名前加 .cues.json。

    有词界的引擎（edge stream 协议）合成时顺带写出；无词界引擎不产出——
    解说字幕计时按「有 cue 用真实词时、无 cue 字符比例」分档消费。
    """
    return audio_path.with_name(audio_path.stem + ".cues.json")


def _cache_key(
    text: str,
    engine_name: str,
    voice: str,
    speed: str,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> str:
    """key = sha256(text|engine|voice|speed[|emo][|profile]|fmt[|identity])。

    identity 是统一 TTS 缓存身份模块生成的不可逆摘要：换账号/轮换密钥/换模型/
    换兼容端点/换显式设备都会进入新命名空间。默认本地 auto 为空，键与历史逐字节
    一致；敏感配置只进哈希前驱，不进文件名或日志。profile 是音色卡身份（id8@fp8），
    只在项目绑了卡时非空——换卡必须重合成，没绑卡的历史音频照旧命中。
    """
    return narration_cache_key(text, engine_name, voice, speed, identity, emo, profile)


def _cache_entry_for(
    cache_dir: Path,
    text: str,
    engine_name: str,
    voice: str,
    speed: str,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> Path | None:
    """命中返回缓存文件路径，未命中返回 None。任何探测异常都当未命中。"""
    try:
        key = _cache_key(text, engine_name, voice, speed, identity, emo, profile)
        for candidate in cache_dir.glob(f"{key}.*"):
            # <key>.cues.json 也落在这个通配里：它是词界边车不是音频，命中它会把
            # JSON 当配音拷走（Windows 目录按字母序，.cues.json 还排在 .mp3 前面）
            if candidate.name.endswith(".cues.json"):
                continue
            if _usable(candidate):
                return candidate
    except OSError:
        pass
    return None


# ---- 旧配音补词界 ----------------------------------------------------------
#: 会落下词界 cue 的引擎。它们在此之前的缓存/落位没有 .cues.json（那时合成还没
#: 要词界），命中后补一次，解说字幕的真实词时才有得用。
_CUE_ENGINES = frozenset({"edge"})
#: 补词界时新旧音频时长差超过这个数就不认新词时：服务换过发声，词时对不上旧音频。
_CUE_REFRESH_TOL_S = 0.05
#: 补词界失败后的冷静期。没网的机器上引擎要把重试跑完（十几秒）才肯回退，一份
#: 方案几十段就是十几分钟——失败一次先歇一会儿，期间照旧用旧音频。
_CUE_REFRESH_COOLDOWN_S = 600.0
_cue_refresh_after = 0.0


def _needs_cues(engine_name: str, audio_path: Path) -> bool:
    """这笔已有的配音要不要补词界：会落词界的引擎、没有边车、不在冷静期。"""
    return (
        engine_name in _CUE_ENGINES
        and not _cues_sidecar(audio_path).is_file()
        and time.monotonic() >= _cue_refresh_after
    )


def _same_audio_length(first: Path, second: Path) -> bool:
    try:
        return abs(tts_base.audio_duration_s(first) - tts_base.audio_duration_s(second)) <= (
            _CUE_REFRESH_TOL_S
        )
    except Exception:  # noqa: BLE001 - 量不出时长就不认新词时
        return False


def _adopt_cues(cues: Path, fresh: Path, final_path: Path) -> None:
    """把新合成给出的词界记到旧音频名下。

    新旧时长对不上就不认（服务换过发声，词时对不上旧音频）；引擎没给词界也如实
    留个空边车。两种情况都留边车——它同时是「补过了」的记号，缺边车的旧配音才会
    触发补词界，不留就会每次建方案都重合成一遍。
    """
    if cues.is_file() and _same_audio_length(fresh, final_path):
        os.replace(cues, _cues_sidecar(final_path))
    else:
        _cues_sidecar(final_path).write_text("[]", encoding="utf-8")


def _refresh_cues(
    engine: tts_base.TtsEngine,
    engine_name: str,
    text: str,
    voice: str,
    speed: str,
    final_path: Path,
    cache_dir: Path,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> bool:
    """旧配音补词界：同文同音色重合成一次，只取它的 .cues.json，音频原件不动。

    实测同一段文字两次合成词时逐词相同，补来的词时配得上旧音频；音频不换，是因为
    既有方案的时间轴是按它量的。新旧时长对不上就不认。合成失败（没网、服务不可达）
    留着旧音频照常往下走——字幕回退按字数比例，不挡出片。

    返回这次有没有真合成：补词界是真的调了引擎，算力回执要如实记。
    """
    global _cue_refresh_after
    staging = final_path.with_name(f"{final_path.stem}.{uuid.uuid4().hex}{final_path.suffix}")
    try:
        produced = _engine_synthesize(engine, text, voice, staging, emo)
    except Exception as exc:  # noqa: BLE001 - 补词界是增益，失败不挡出片
        _cue_refresh_after = time.monotonic() + _CUE_REFRESH_COOLDOWN_S
        logger.warning("旧配音补词界失败，保留原音频（字幕按字数比例计时）: %s", exc)
        return False
    cues = _cues_sidecar(produced)
    try:
        try:
            _adopt_cues(cues, produced, final_path)
            key = _cache_key(text, engine_name, voice, speed, identity, emo, profile)
            if _usable(cache_dir / f"{key}{final_path.suffix}"):
                atomic_file.atomic_copy(_cues_sidecar(final_path), cache_dir / f"{key}.cues.json")
        except OSError as exc:
            logger.debug("补词界落盘失败（忽略）: %s", exc)
    finally:
        if produced != staging:
            produced.unlink(missing_ok=True)
        staging.unlink(missing_ok=True)
        _cues_sidecar(staging).unlink(missing_ok=True)
        if produced != staging:
            _cues_sidecar(produced).unlink(missing_ok=True)
    return True


def _store_in_cache(
    source: Path,
    cache_dir: Path,
    text: str,
    engine_name: str,
    voice: str,
    speed: str,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> None:
    """合成成功后写入缓存条目；失败静默放弃（缓存是加速层，不是正确性层）。"""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        key = _cache_key(text, engine_name, voice, speed, identity, emo, profile)
        atomic_file.atomic_copy(source, cache_dir / f"{key}{source.suffix}")
        cues = _cues_sidecar(source)
        if cues.is_file():
            atomic_file.atomic_copy(cues, cache_dir / f"{key}.cues.json")
    except OSError as exc:
        logger.debug("TTS 缓存写入失败（忽略）: %s", exc)


def _evict_cache(cache_dir: Path, max_bytes: int) -> None:
    """超上限按 mtime 淘汰最旧文件至上限内。best-effort：任何失败都不 raise。"""
    try:
        entries = [
            (p.stat().st_mtime, p.stat().st_size, p)
            for p in cache_dir.iterdir()
            if p.is_file()
        ]
    except OSError:
        return
    total = sum(size for _mtime, size, _p in entries)
    if total <= max_bytes:
        return
    for _mtime, size, path in sorted(entries, key=lambda item: item[0]):
        if total <= max_bytes:
            break
        try:
            path.unlink()
            total -= size
        except OSError as exc:  # 占用/只读/已消失：跳过这一条，继续淘汰别的
            logger.debug("TTS 缓存淘汰失败（忽略）: %s", exc)


# ---- B1 引擎解析：显式不回退，auto 才回退且留痕 ---------------------------
# auto 链首是 edge：与历史默认 settings.get("tts.engine", "edge") 行为一致。
_AUTO_CHAIN = ("edge", "audiocpp")

# 双人槽位（modes_p2 的 A/B）硬编码的 Edge 音色名 → 角色档。克隆引擎下按角色档
# 读 `tts.voice.<引擎>.a` / `.b` 的第二条参考音：一个人的音色配两个角色，观众听到
# 的是「自己跟自己对话」，那是模式设计上就废掉了，不是音质问题。
_DUAL_SLOT_BY_EDGE_VOICE = {
    "zh-CN-YunxiNeural": "a",
    "zh-CN-XiaoyiNeural": "b",
}

LogFn = Callable[[str, str], None]


def _is_auto(engine_setting: str) -> bool:
    return engine_setting.strip().lower() in ("", "auto")


def _emit(log: LogFn | None, message: str, level: str = "info") -> None:
    (logger.warning if level == "warn" else logger.info)("%s", message)
    if log is not None:
        log(level, message)


# ---- W8·TTS 忠实度防线（事前 flatten + 死穴扫描，报告不是门禁） ----------------
# 生成式 TTS 有三类已知翻车：冒号引语的说话人标签被吞/引语被拿去变声演绎/舞台
# 指令（括号注释）被念出来。防线分两层：
# 1. flatten：口播侧把「某人：「台词」」压成叙述流（只动标点不换词），字幕层
#    仍烧原文，两边不打架；缓存键吃 flatten 后文本，同段不重复付费。
# 2. 死穴扫描：括号舞台指令 flatten 不了（删了丢信息），影子模式 warn 留痕，
#    不拦片、不改写——诚实留痕 vs 替用户做决定（reference_qc 同款边界）。
_SPEECH_QUOTE_RE = re.compile(r"([：:])\s*([「『\"“‘])([^」』\"”’]{1,60}?)([」』\"”’])")
_STAGE_DIRECTION_RE = re.compile(r"[（(][^（）()]{1,10}[)）]")


def flatten_speech_text(text: str) -> str:
    """口播文本压引语：冒号→逗号、去引号；只动标点不换字词。"""
    flattened: str = _SPEECH_QUOTE_RE.sub(r"，\3", text)
    return flattened


def _warn_stage_directions(item_id: str, text: str, log: LogFn | None) -> None:
    """括号舞台指令影子扫描：TTS 大概率把它念出来，warn 留痕不拦片。"""
    hits = _STAGE_DIRECTION_RE.findall(text)
    if hits:
        _emit(log, f"旁白 {item_id} 疑似舞台指令 {hits}——TTS 可能照念，建议改写为叙述", "warn")


class _EmotiveSynthesize(Protocol):
    """声明了 supports_emotion 的引擎：synthesize 比基类契约多收一个 `emo` 关键字。"""

    def synthesize(self, text: str, voice: str, out_path: Path, *, emo: str = "") -> Path: ...


def _engine_synthesize(
    engine: tts_base.TtsEngine, text: str, voice: str, out_path: Path, emo: str
) -> Path:
    """带情绪的引擎调用：只有引擎自己声明 supports_emotion 才传 `emo`。

    不声明的引擎照原样调——给它塞未知关键字是 TypeError，而「情绪传不进去」
    不该让整段配音失败（情绪是增强，不是义务）。
    """
    if emo:
        report = engine.capabilities() if hasattr(engine, "capabilities") else None
        if report is not None and getattr(report, "supports_emotion", False):
            return cast("_EmotiveSynthesize", engine).synthesize(text, voice, out_path, emo=emo)
    return engine.synthesize(text, voice, out_path)

def _note_source(on_source: Callable[[str], None] | None, source: str) -> None:
    if on_source is not None:
        on_source(source)


def _synthesize_into(
    engine: tts_base.TtsEngine,
    engine_name: str,
    text: str,
    voice: str,
    speed: str,
    final_path: Path,
    cache_dir: Path,
    identity: str = "",
    emo: str = "",
    profile: str = "",
    on_source: Callable[[str], None] | None = None,
) -> bool:
    """缓存优先 + 暂存落位：命中即复用，未命中先写临时名、成功后原子搬进最终路径。

    两层缓存判据：
    1. 目标路径已存在且非空 → 直接跳过（既有判据，内容寻址文件名兜住参数变化）；
    2. 内容寻址缓存 `cache_dir/sha256(text|engine|voice|speed).<ext>` 命中 →
       copy 落位（改一句只重合成一段，未改的段落不二次付费）；
    3. 都未命中 → 真合成，成功后写入缓存再原子落位。
    命中那两条若落位的配音缺词界边车（引擎会落词界而边车不在），补合成一次只取
    `.cues.json`，音频不动（见 `_refresh_cues`）。

    返回值只回答一件事：这次有没有真推理。算力回执只能来自真推理——
    缓存命中时设备根本没碰过，替它编一份就是假账。
    """
    if _usable(final_path):
        # 已有的配音缺词界（那之前合成还没要词界）：补一次，音频原件不动
        refreshed = _needs_cues(engine_name, final_path) and _refresh_cues(
            engine, engine_name, text, voice, speed, final_path, cache_dir, identity, emo, profile
        )
        _note_source(on_source, "workdir")
        return refreshed
    cache_entry = _cache_entry_for(
        cache_dir, text, engine_name, voice, speed, identity, emo, profile
    )
    if cache_entry is not None:
        tmp = final_path.with_name(f"{final_path.stem}.{uuid.uuid4().hex}{final_path.suffix}")
        try:
            shutil.copyfile(cache_entry, tmp)
            os.replace(tmp, final_path)
            cache_cues = cache_dir / (
                f"{_cache_key(text, engine_name, voice, speed, identity, emo, profile)}.cues.json"
            )
            if cache_cues.is_file():
                atomic_file.atomic_copy(cache_cues, _cues_sidecar(final_path))
        finally:
            tmp.unlink(missing_ok=True)
        refreshed = _needs_cues(engine_name, final_path) and _refresh_cues(
            engine, engine_name, text, voice, speed, final_path, cache_dir, identity, emo, profile
        )
        _note_source(on_source, "cache")
        return refreshed
    # uuid 插进主干、保留最终扩展名：soundfile/edge 都靠扩展名推断音频格式，
    # 以 .part 结尾会让 sf.write 直接抛 TypeError。
    staging = final_path.with_name(f"{final_path.stem}.{uuid.uuid4().hex}{final_path.suffix}")
    produced = staging
    try:
        # 以引擎返回的路径为准：云端引擎按 out_path 的扩展名决定落盘格式，
        # 要 .mp3 它就在旁边写一个 .wav 并返回那条——只认 staging 会让每段
        # 配音都在缓存/落位那一步扑空（出片必败）。
        produced = _engine_synthesize(engine, text, voice, staging, emo)
        _store_in_cache(
            produced, cache_dir, text, engine_name, voice, speed, identity, emo, profile
        )
        os.replace(produced, final_path)
        produced_cues = _cues_sidecar(produced)
        if produced_cues.is_file():
            os.replace(produced_cues, _cues_sidecar(final_path))
    finally:
        staging.unlink(missing_ok=True)
        if produced != staging:
            produced.unlink(missing_ok=True)  # 成功时已被搬走，这里只收失败残留
        _cues_sidecar(staging).unlink(missing_ok=True)
        if produced != staging:
            _cues_sidecar(produced).unlink(missing_ok=True)
    _note_source(on_source, "new")
    return True


# ---- 批次二：hook 槽位对齐策略机 ------------------------------------------
# DramaClip「时长服从故事」：narration 段长=实测音频时长，全片只有一个硬槽位——
# intro_narration 首段（narration_id=intro-1），编排层 `_fit_duration(intro_first)`
# 把它钳到 `modes._INTRO_MAX_S`。策略机只约束这一个槽位，其余段（含剧本驱动的
# n0 钩子，长度=实测音频，没有槽位）绝不变速。这是 hook 节奏优化（封面级增强），
# 不是正确性门禁：任何 ffmpeg 失败都保留原音频 + warn，绝不 raise。
_HOOK_SLOT_ID = modes._INTRO_SLOT_ID
_HOOK_SLOT_MAX_S = modes._INTRO_MAX_S
_RETIME_MAX_RATIO = 1.5  # 超过 1.5 倍拒绝自动变速：atempo 拉太狠听感会坏（业主质量线）
_SLOT_FIT_TOL_S = 0.05  # 复测收口容差：atempo=ratio 的产物理应≈槽位，留浮点/编码栅格余量


def _align_to_hook_slot(
    item_id: str, audio_path: Path, duration: float, log: LogFn | None
) -> tuple[Path, float]:
    """hook 槽位对齐：实测 vs 槽位上限，ratio 分档决策，每档都经 log 回调留痕。

    - ratio ≤ 1.0：不动（decision=keep）；
    - 1.0 < ratio ≤ 1.5：一次 ffmpeg atempo（变速不变调）压进槽位，复测定去留；
    - ratio > 1.5：拒绝自动变速（decision=reject），warn 带实测/槽位/ratio，
      让人知道该改文案或换音色。

    变速产物落 `目标路径-atempo.后缀`（work_dir 内的派生文件），**不回写内容寻址
    目标、也不进缓存**：缓存 key=sha256(text|engine|voice|speed) 没有变速维度，
    变速产物一旦入缓存就是同 key 不同字节，破坏「命中即等价重合成」的契约。
    原始干音仍是缓存里的那份，改文案重合成时策略机会对新实测重新决策。
    """
    if item_id != _HOOK_SLOT_ID:
        return audio_path, duration  # 非槽位段：时长服从故事，禁止任何 atempo
    ratio = duration / _HOOK_SLOT_MAX_S
    head = (
        f"旁白 {item_id} hook 槽位对齐: 实测={duration:.2f}s"
        f" 槽位={_HOOK_SLOT_MAX_S:.2f}s ratio={ratio:.2f}"
    )
    if ratio <= 1.0:
        _emit(log, f"{head} decision=keep（槽位内，不动）")
        return audio_path, duration
    if ratio > _RETIME_MAX_RATIO:
        _emit(
            log,
            f"{head} decision=reject —— 超 {_RETIME_MAX_RATIO} 倍拒绝自动变速"
            "（听感优先），请改短文案或换音色",
            level="warn",
        )
        return audio_path, duration
    derived = audio_path.with_name(f"{audio_path.stem}-atempo{audio_path.suffix}")
    try:
        # atempo ∈ [0.5, 100]，本档 ratio ≤ 1.5 恒在范围内，单 filter 一次变速即可
        ffmpeg_runner.run(
            [
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(audio_path),
                "-filter:a",
                f"atempo={ratio:.6f}",
                str(derived),
            ]
        )
        retimed = tts_base.audio_duration_s(derived)
        if not _usable(derived) or retimed <= 0:
            raise RuntimeError(f"变速产物不可用（复测 {retimed}s）")
    except Exception as exc:  # noqa: BLE001 - 节奏优化失败不拦方案，诚实 warn 后保留原音频
        derived.unlink(missing_ok=True)
        _emit(
            log,
            f"{head} decision=atempo_failed —— atempo 变速失败"
            f"（{type(exc).__name__}: {exc}），保留原音频",
            level="warn",
        )
        return audio_path, duration
    if retimed <= _HOOK_SLOT_MAX_S + _SLOT_FIT_TOL_S:
        _emit(
            log,
            f"{head} decision=atempo atempo={ratio:.6f} 变速后={retimed:.2f}s（已入槽）",
        )
        return derived, retimed
    # 1.15 < ratio ≤ 1.5 档也可能落到这里（atempo 实际压缩不足）：接受变短了的
    # 产物但必须 warn——静默超槽等于把问题藏给下游渲染。
    _emit(
        log,
        f"{head} decision=retime_overrun atempo={ratio:.6f} 变速后={retimed:.2f}s"
        f" 仍超槽位 {_HOOK_SLOT_MAX_S:.2f}s，接受现状",
        level="warn",
    )
    return derived, retimed


class _EnginePool:
    """一次配音任务的引擎解析与逐段合成。

    显式引擎（`tts.engine` 是具体名字）：只此一个，构造失败当场抛（未知引擎的
    ValueError 原样透传），合成失败原样抛——绝不静默换引擎（JJYB 纪律：克隆
    音色失败落到 edge 默认音 = 人设声音变了还查不出来）。
    auto/未配置：按 _AUTO_CHAIN 顺序试，构造或合成失败就带着原因试下一个，
    每段成功后把 engine_requested/engine_used/fallback_used/fallback_reason
    写进溯源日志（log 回调 + 模块级 logger 双写）。
    """

    def __init__(
        self,
        setting: str,
        models_dir: Path | None,
        log: LogFn | None,
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        device: str = "auto",
        data_dir: Path | None = None,
        worker_slot: int = 0,
        profile: dict[str, Any] | None = None,
        pronunciation: dict[str, str] | None = None,
    ) -> None:
        self._setting = setting
        self._pronunciation = dict(pronunciation or {})
        self._worker_slot = max(0, int(worker_slot))
        self._worker_slots = 1
        self._explicit = not _is_auto(setting)
        self._requested = setting.strip() if self._explicit else "auto"
        self._names: tuple[str, ...] = (
            (self._requested,) if self._explicit else _AUTO_CHAIN
        )
        self._models_dir = models_dir
        self._log = log
        self._api_key = api_key
        self._model = model
        # 兼容端点 TTS（openai_compat）的服务地址：与 api_key 同为服务身份要素
        self._base_url = base_url
        self._device = device
        self._data_dir = data_dir
        self._instances: dict[str, tts_base.TtsEngine] = {}
        # 只记真实推理过的引擎；同一引擎多段合成去重成一条。
        self._reports: dict[str, ComputeReport] = {}
        # 统一 TTS 身份进内容寻址缓存键；默认本地 auto 为空，保持历史键不变。
        self._identity = _engine_identity(api_key, model, base_url=base_url, device=device)
        # 项目绑定的音色卡：解析顺序里排在「角色档之后、引擎默认之前」，身份进缓存键。
        self._profile = profile
        self._profile_tag = (
            voice_chain.tag_of(profile) if profile is not None else ""
        )
        if self._explicit:
            # 显式引擎构造失败必须当场炸（未知引擎名 = 配置错误，不许当 auto 兜走）
            self._instances[self._requested] = self._bind_slot(
                create_tts(
                    self._requested,
                    models_dir,
                    api_key=api_key,
                    model=model,
                    base_url=base_url,
                    device=device,
                    data_dir=data_dir,
                )
            )

    def _bind_slot(self, engine: tts_base.TtsEngine) -> tts_base.TtsEngine:
        """把引擎实例绑到本池的 worker 槽位（本地克隆引擎据此各起一个常驻进程）。

        `_EnginePool` 一个实例只服务一个并发槽位、只在一个线程里被驱动，所以
        「实例 ↔ 槽位」的绑定是常量关系；云端/无状态引擎没有这个方法，忽略即可。
        槽位总数一并转达：本地克隆 worker 要据此把 torch 线程按槽位数平分，
        否则 N 个进程各吃满全部核，并行只换来互相踩踏。
        """
        bind = getattr(engine, "use_worker_slot", None)
        if callable(bind):
            bind(self._worker_slot)
        layout = getattr(engine, "plan_worker_layout", None)
        if callable(layout):
            layout(self._worker_slots)
        return engine

    def set_worker_layout(self, slots: int) -> None:
        """本批总共开几个槽位；对已建实例立即生效（首次合成时才 spawn worker）。"""
        self._worker_slots = max(1, int(slots))
        for engine in list(self._instances.values()):
            self._bind_slot(engine)

    def _remember(self, engine: tts_base.TtsEngine) -> None:
        report = engine.compute() if hasattr(engine, "compute") else None
        if report is not None:
            self._reports[report.component] = report

    def compute_reports(self) -> list[ComputeReport]:
        return list(self._reports.values())

    def release_engines(self) -> None:
        """收走本池引擎的常驻 worker（并行槽位用完即还内存）。

        并行池是「一次导出内」的临时账：导出结束还挂着 N-1 个各吃数 GB 的 worker
        进程，等于把并行收益换成常驻内存。失败只留 logger——收尸失败不该让一条
        已经合成完的方案反咬成失败。
        """
        for engine in list(self._instances.values()):
            release = getattr(engine, "release_worker", None)
            if not callable(release):
                continue
            try:
                release()
            except Exception as exc:  # noqa: BLE001 - 收尸是 best-effort
                logger.warning("释放 TTS worker 失败: %s", exc)
        self._instances.clear()

    @property
    def label(self) -> str:
        return self._requested

    def voice_for(self, settings: dict[str, str]) -> str:
        """默认音色统一走 voice_chain（绑卡、引擎键、旧全局键与隔离规则）。"""
        choice = voice_chain.resolve(
            engine=self._setting.strip() or "auto",
            settings=settings,
            profile=self._profile,
            data_dir=self._data_dir,
        )
        return choice.voice

    def voice_for_item(self, item: Any, settings: dict[str, str]) -> str:
        """一段该用哪个音色：段级优先，克隆系再按「角色档」找第二条参考音。

        S6 最小集：双人对谈/内心独白的 A、B 两个角色在克隆引擎下各自读
        `tts.voice.<引擎>.a` / `.b`（真存在的参考音频）。没配就静默回落到主参考音
        ——**同一个人配两个人**听感上是错，但比整段合成失败好；这条回落会在
        `voice_pairs_unconfigured()` 里记一次，出片日志能看见。
        """
        voice = str(getattr(item, "voice", "") or "")
        if self._requested == "audiocpp":
            slot = _DUAL_SLOT_BY_EDGE_VOICE.get(voice)
            if slot:
                configured = (settings.get(f"tts.voice.{self._setting}.{slot}") or "").strip()
                if configured and Path(configured).is_file():
                    return configured
                return self.voice_for(settings)
            if voice and Path(voice).is_file():
                return voice
            return self.voice_for(settings)
        model = str(settings.get("tts.model") or getattr(self, "_model", "") or "")
        if voice and self.accepts_voice(voice, model):
            return voice
        return self.voice_for(settings)

    def voice_pairs_unconfigured(
        self, items: list[Any], settings: dict[str, str]
    ) -> bool:
        """双人槽位要用两个音色、但克隆引擎只配了一个参考音时返回 True（供留痕）。"""
        if self._requested != "audiocpp":
            return False
        used = {
            _DUAL_SLOT_BY_EDGE_VOICE.get(str(getattr(item, "voice", "") or ""))
            for item in items
        }
        used.discard(None)
        if len(used) < 2:
            return False
        configured = {
            slot
            for slot in used
            if Path(
                (settings.get(f"tts.voice.{self._setting}.{slot}") or "").strip()
            ).is_file()
        }
        return len(configured) < 2

    def accepts_voice(self, voice: str, model: str = "") -> bool:
        """段级音色是否属于当前引擎/模型；不合法时由调用方回退引擎默认解析。"""
        engine = canonical_engine(self._requested)
        if engine == "audiocpp":
            return bool(voice) and Path(voice).is_file()
        if engine == "cosyvoice_cloud":
            return not (
                cloud_voices.is_foreign_voice_for_engine(engine, voice)
                or cloud_voices.is_generation_mismatch(model or self._model, voice)
            )
        if engine in cloud_voices.CLOUD_TTS_ENGINES:
            return not cloud_voices.is_foreign_voice_for_engine(engine, voice)
        return True

    def synthesize_item(
        self,
        item_id: str,
        text: str,
        voice: str,
        speed: str,
        work_dir: Path,
        cache_dir: Path,
        *,
        normalize_level: bool = True,
        emo: str = "",
    ) -> Path:
        """合成一段，返回落位后的音频路径；全链失败抛 RuntimeError（逐因带出）。

        `normalize_level=False` 只给草稿音用：干音电平契约是出片混音的前提（旁白要
        压到参考响度再和 BGM 混），草稿音只进耳机不进成片，为它跑一遍 loudnorm
        每次要 2~3 秒，正好把「即时出声」拖成「等半分钟」。
        """
        _warn_stage_directions(item_id, text, self._log)
        speech_text = apply_pronunciation(flatten_speech_text(text), self._pronunciation)
        reasons: list[str] = []
        started = time.perf_counter()
        source: dict[str, str] = {}
        failures = SegmentFailureTracer(
            self._data_dir, requested=self._requested,
            chars=len(speech_text), started=started,
        )

        def _remember_source(value: str) -> None:
            source["name"] = value

        for name in self._names:
            engine = self._instances.get(name)
            if engine is None:
                try:
                    engine = create_tts(
                        name,
                        self._models_dir,
                        api_key=self._api_key,
                        model=self._model,
                        base_url=self._base_url,
                        device=self._device,
                        data_dir=self._data_dir,
                    )
                except Exception as exc:  # noqa: BLE001 - auto 链跳过构造不了的引擎
                    failures.note(exc)
                    reasons.append(f"{name}: 构造失败 {type(exc).__name__}: {exc}")
                    continue
                engine = self._bind_slot(engine)
                self._instances[name] = engine
            target = _content_addressed_audio(
                work_dir,
                item_id,
                speech_text,
                voice,
                name,
                speed,
                self._identity,
                emo,
                self._profile_tag,
            )
            try:
                synthesized = _synthesize_into(
                    engine,
                    name,
                    speech_text,
                    voice,
                    speed,
                    target,
                    cache_dir,
                    self._identity,
                    emo,
                    self._profile_tag,
                    on_source=_remember_source,
                )
            except Exception as exc:
                failures.note(exc)
                if self._explicit:
                    # 跑挂了也要记账：否则界面上「就绪」会一直挂着上次成功的时间
                    run_ledger.record(
                        self._data_dir, name, ok=False, note=f"{type(exc).__name__}: {exc}"
                    )
                    failures.emit(engine=name)
                    raise  # 显式引擎：原因原样上抛，由调用方带 item_id 包装，绝不换引擎
                reasons.append(f"{name}: {type(exc).__name__}: {exc}")
                continue
            if synthesized:
                self._remember(engine)
                # 真合成成功才算「这件资产推得出声」，缓存命中不记（那是文件在，不是跑得动）
                run_ledger.record(self._data_dir, name, ok=True)
            fallback_used = bool(reasons)
            _emit(
                self._log,
                f"旁白 {item_id} 语音合成: engine_requested={self._requested}"
                f" engine_used={name} fallback_used={fallback_used}"
                f" fallback_reason={'; '.join(reasons)}",
            )
            # 干音电平契约收在唯一的落位出口：`_synthesize_into` 三条路里只有真合成经过
            # 引擎，缓存命中与工作目录复用那两条的带外干音也得进带。失败只上屏，不判死。
            if normalize_level:
                report = level_fix.normalize_dry_level(target)
                _emit(
                    self._log,
                    f"旁白 {item_id} {report.log_line()}",
                    "warn" if (not report.measured or report.note) else "info",
                )
            record_tts_segment(
                self._data_dir, engine=name, chars=len(speech_text),
                wall_s=time.perf_counter() - started, source=source.get("name", "unknown"),
                inferred=synthesized, normalized=normalize_level,
            )
            return target
        failures.emit(engine=self._requested, error_kind="all_engines_failed")
        raise RuntimeError(f"auto 回退链全员失败: {'; '.join(reasons)}")
