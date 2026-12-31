"""单段切割命令拼装（原 encoder 的 Phase A 命令构造）。

把「滤镜链 + ffmpeg 参数序」收在这里：编码编排（`encoder._export_plan_once`）
只决定每段用哪些输入，不再在一处堆 200 行参数。对外仍从
`encoder.cut_segment_args` 暴露，旧调用面与测试桩不变。
"""

from __future__ import annotations

import os
import random

from dramaclip.engines.dedup import params as dedup_params
from dramaclip.engines.exporter.bed_level import (  # noqa: F401 - 转出口，调用方按名字读
    _DIALOGUE_BED_VOLUME,
    _DUCKED_BED_VOLUME,
    _KEY_DIALOGUE_BED_VOLUME,
    _NARRATION_BED_VOLUME,
)
from dramaclip.engines.exporter.film_assembly import _COLOR_ARGS, _SEGMENT_SAMPLE_RATE
from dramaclip.engines.exporter.hw_encoders import _codec_thread_args, _video_codec_params
from dramaclip.engines.exporter.voice_chain import chain_filter as _voice_chain_filter
from dramaclip.engines.subtitle import caption_font
from dramaclip.infra import config

# 画幅数值不在这里定义（docs/04 §5.2）：源是 infra.config，settings 默认值读的是同一个常量。
_DEFAULT_OUT_SIZE = (config.EXPORT_WIDTH, config.EXPORT_HEIGHT)

# 帧率跟随源失败时的回退；与 encoder.resolve_output_fps 同源。
_FALLBACK_FPS = 30.0

# 段级真峰天花板（dBFS）：每段交付音频过这道限幅，混音与原声直通两分支都算。
# 演进 -3.0 → -9.0（2026-09-12）：_audio_format_filter 强制 stereo 改变 AAC 编码
# 模式后采样间过冲变大，-3.0 不再成立；-9.0 实测各分支段真峰稳在 0 dBTP 之下。
# 边界：进仓已削平的源限得住电平但压不回过冲（削得越深漏得越多），出口保证仍由
# Phase C 真峰门限+有界重试负责（loudness.py）。对照实验记录见本文件的 git 历史。
_SEGMENT_PEAK_CEILING_DBFS = -9.0

# 段级音频格式逐字统一（48k/stereo，挂在音频链头一级）：amix 会把 mono 旁白与
# stereo 原声协商成 mono 下混，布局换点还会让 ebur128 出两块 Summary 且响度读数
# 不复现（实测整片漂 ~1.2 LU）。aformat 挂头+限幅器收尾是三方案实测最优（挂尾
# 段真峰高 0.4 dB 破 0）；音量常量被真机门禁按名字读，只在 `bed_level` 定义一次。
_SEGMENT_CHANNEL_LAYOUT = "stereo"

# 压底音量在这里只做转发：值定义在 `bed_level`（旁白段 10% / 衬底段 8% / 有台词的衬底段
# 30% / 全片解说关键段 38%），判据与理由也留在那边，真机门禁与 encoder 一直按名字从这里读。
#
# 旁白开口时再压原声：threshold 0.05 ≈ -26 dBFS，安静 TTS 不触发（静音旁白的避让深度
# 仍等于 volume= 声明值，见 test_duck_depth_is_acoustically_real）。限幅器仍收尾。
#
# 侧链压缩比：默认 6；全片解说降到 4——关键段原声抬到 38%，ratio 6 会在旁白
# 开口时把它压回去，听感等于没抬。attack/release 保持不变。
_DEFAULT_SIDECHAIN_RATIO = 6
_FULL_NARRATION_SIDECHAIN_RATIO = 4
_SIDECHAIN_COMPRESS = "sidechaincompress=threshold=0.05:ratio=6:attack=20:release=250"


def _sidechain_filter(ratio: int = _DEFAULT_SIDECHAIN_RATIO) -> str:
    """归一化后的侧链压缩滤镜串；ratio=6 时与历史串逐字节一致。"""
    return (
        "sidechaincompress=threshold=0.05:"
        f"ratio={ratio}:attack=20:release=250"
    )

#: 片尾收黑与收声时长（秒）：0.6s 给结尾一个明确的落点，短于 0.3s 的收黑在快节奏片里像硬切。
_TAIL_FADE_S = 0.60


def _legacy_bed_volume(audio: str) -> str:
    """调用方没传档位时按角色的旧口径（旁白 10% / 衬底 8%）。"""
    return _NARRATION_BED_VOLUME if audio == "narration" else _DUCKED_BED_VOLUME


def _audio_format_filter() -> str:
    """段级音频格式滤镜串——两条分支（含 amix 的两路输入）共用的**唯一**一处构造。
    """
    return (
        f"aformat=sample_rates={_SEGMENT_SAMPLE_RATE}"
        f":channel_layouts={_SEGMENT_CHANNEL_LAYOUT}"
    )


def _peak_ceiling_filter() -> str:
    """段级天花板滤镜串——两条分支共用的**唯一**一处构造。
    """
    return (
        f"alimiter=limit={10 ** (_SEGMENT_PEAK_CEILING_DBFS / 20):.4f}"
        f":level=disabled:latency=true"
    )


def _video_fade_s(transition: str) -> float:
    """转场词表只有 cut/fade/black；flash 已在编排层停赋（transitions.assign_transitions），
    未知值一律按 cut 处理，不是静默吞掉——将来加转场必须先来这里登记时长。"""
    if transition == "fade":
        return 0.18
    if transition == "black":
        return 0.30
    return 0.0


def _audio_fade_s(transition: str) -> float:
    if transition == "fade":
        return 0.18
    if transition == "black":
        return 0.30
    return 0.10


def _clamp_fades(duration: float, fade_in: float, fade_out: float) -> tuple[float, float]:
    duration = max(duration, 0.05)
    total = fade_in + fade_out
    if total <= 0 or total <= duration - 0.02:
        return max(fade_in, 0.0), max(fade_out, 0.0)
    scale = max(duration - 0.02, 0.0) / total
    return fade_in * scale, fade_out * scale


def _xfade_filters(kind: str, duration: float, fade_in: float, fade_out: float) -> list[str]:
    """kind: fade（画面）或 afade（声音）。两端时长钳在段长以内。

    刻意**不是** ffmpeg 的 `xfade` 溶解滤镜。两阶段架构（Phase A 逐段独立编码、
    Phase B concat 流复制）下相邻段从不同时存在于一个进程里，做真溶解就得把整条
    时间轴塞进一个 filter_complex：重叠吃时长、字幕/混音/限幅全部要按新时间轴重排，
    逐段并行与台词保护区切点也一并报废。成对淡（出段淡黑 + 入段淡入）观感上是
    一次短促的「换气」，音频另有 afade 交叉，硬切已除；溶解的叠影收益不值这个重构。

    声音的淡入淡出走等功率曲线（`curve=qsin`，sin(k·π/2)）：人耳对响度的感知接近
    功率而非线性幅度，线性三角淡听起来中段偏凹、起落两头突兀；qsin 让功率随时间
    更均匀地起落。画面 fade 默认线性不改（亮度线性变化观感自然）。
    """
    fade_in, fade_out = _clamp_fades(duration, fade_in, fade_out)
    curve = ":curve=qsin" if kind == "afade" else ""
    parts: list[str] = []
    if fade_in > 0.001:
        parts.append(f"{kind}=t=in:st=0:d={fade_in:.3f}{curve}")
    if fade_out > 0.001:
        start = max(duration - fade_out, 0.0)
        parts.append(f"{kind}=t=out:st={start:.3f}:d={fade_out:.3f}{curve}")
    return parts


def seam_fades(
    transition: str,
    *,
    is_first: bool,
    is_last: bool,
    next_transition: str | None,
    audio_change_in: bool,
    audio_change_out: bool,
) -> tuple[float, float, float, float]:
    """返回 (video_in, video_out, afade_in, afade_out)。片头钩子不淡入，片尾 0.60s 收黑。"""
    video_in = 0.0 if is_first else _video_fade_s(transition)
    video_out = _TAIL_FADE_S if is_last else _video_fade_s(next_transition or "cut")
    audio_in = 0.0 if is_first else _audio_fade_s(transition)
    audio_out = _TAIL_FADE_S if is_last else _audio_fade_s(next_transition or "cut")
    if audio_change_in:
        audio_in = max(audio_in, 0.15)
    if audio_change_out:
        audio_out = max(audio_out, 0.15)
    return video_in, video_out, audio_in, audio_out


# 擦除时间窗的收口常量：短于 50ms 的一闪不值得挂 delogo（它在邻帧间做插值，
# 闪一帧只会让补丁边缘抖）；间隙 ≤200ms 的两段并成一段——同一句台词的 OCR 条
# 在采样边界上常被劈成两条，enable 碎片化不改变画面却增加解析成本。
_ERASE_SPAN_MIN_S = 0.05
_ERASE_SPAN_MERGE_S = 0.20

# 行框可用性形状闸（单一真相源）：调用端「剔完是否回退整带」与滤镜循环内
# 「逐框跳过」必须用同一把尺，两边永不漂移。
_ERASE_RECT_H_MIN = 0.01
_ERASE_RECT_H_MAX = 0.16


def _usable_erase_rect(rect: tuple[float, float]) -> bool:
    """这条框像不像值得擦的矩形：过矮是退化框，超高是满幅文字背景误检。

    超高（>16% 画布高 ≈ 台词行最高 9% 的近两倍）是片头字幕墙/竖排题字聚合，
    不是台词行——擦它等于糊大半个屏幕（2026-10-09 真机 16:9 源反馈）。
    """
    top = min(max(float(rect[0]), 0.0), 1.0)
    bottom = min(max(float(rect[1]), 0.0), 1.0)
    return _ERASE_RECT_H_MIN < bottom - top <= _ERASE_RECT_H_MAX


def _usable_erase_rects(
    rects: list[tuple[float, float]] | None,
) -> list[tuple[float, float]] | None:
    """行框集中过形状闸：剔完非空原样回，剔空返回 None——调用端据此回退整带。

    真机 2026-11-13 成片体检 277s：两行字幕被 OCR 合成一条超高框，是行框集中
    唯一条目——上游「列表非空」不触发整带回退、滤镜循环内逐框剔除后又全跳，
    结果零 delogo、原字幕带内完整裸奔。闸必须在整带回退判定**之前**生效。
    """
    usable = [rect for rect in (rects or []) if _usable_erase_rect(rect)]
    return usable or None


def _erase_enable_suffix(
    windows: list[tuple[float, float]] | None, start: float, end: float
) -> tuple[str, bool]:
    """台词驻留窗（源绝对秒）→ delogo 的 `:enable=` 片段 + 这段到底擦不擦。

    源字幕是间歇出现的，而 delogo 默认整段挂着——没字的画面上糊一块动过的补丁，
    就是业主反馈的「大幅遮盖画面」（2026-10-09 裁决③：擦除按台词时间窗开合）。

    时间基（易错）：滤镜链里 delogo 排在 `setpts=PTS/speed` **之前**，它看到的 t
    是「裁剪后、变速前」= 源时间 − 段起点，dedup 微变速不参与折算。

    返回 `(后缀, 有交集)`：
    - 窗缺失/空 → `("", True)`：不收窄，整段擦（OCR 未跑时与现状逐字节一致，
      宁多擦不漏擦——漏擦等于源台词留在屏上，是可见缺陷）；
    - 夹到段内后无一段有效 → `("", False)`：这段画面里一帧台词都没有，矩形整框跳过；
    - 单扇窗本就盖住整段 → `("", True)`：不加无意义的 enable 文本。
    """
    if not windows:
        return "", True
    clip = max(end - start, 0.0)
    clipped = sorted(
        (max(w_start - start, 0.0), min(w_end - start, clip))
        for w_start, w_end in windows
        if w_end - w_start > 0.0
    )
    spans: list[tuple[float, float]] = []
    for lo, hi in clipped:
        if hi - lo <= _ERASE_SPAN_MIN_S:
            continue
        if spans and lo <= spans[-1][1] + _ERASE_SPAN_MERGE_S:
            spans[-1] = (spans[-1][0], max(spans[-1][1], hi))
        else:
            spans.append((lo, hi))
    if not spans:
        return "", False
    if len(spans) == 1 and spans[0][0] <= 0.001 and spans[0][1] >= clip - 0.001:
        return "", True
    terms = "+".join(f"between(t,{lo:.3f},{hi:.3f})" for lo, hi in spans)
    return f":enable='{terms}'", True


def _mix_audio_args(
    *,
    audio: str,
    bed_volume: str | None,
    voice_chain: bool,
    speed: float,
    tail_active: bool,
    tts_audio: str,
    tts_idx: int,
    out_dur: float,
    audio_fade: str,
    vgraph: str,
    sidechain_ratio: int = _DEFAULT_SIDECHAIN_RATIO,
) -> list[str]:
    """旁白/压底段的音频半边：TTS 主音 + 原声压底 + 侧链 + 求和。

    从 `cut_segment_args` 提出来的（0.2.8 E3 加人声链后主函数越过 286 行棘轮）：
    这一支只回答「声音怎么混」，画面那半边与编码参数留在原地。

    淡入淡出只挂在原声床上（`audio_fade` 在侧链之前），旁白轨不随之衰减：接缝处
    淡的是原声床而不是整段混音，旁白首尾音节保持清晰；限幅器仍收在求和之后。
    """
    # 档位由调用方按段判好传进（`bed_level`：旁白 10%、衬底无台词 8% / 有台词 30% /
    # 全片解说关键段 38%），没传就按角色旧口径。
    # normalize=0 必须显式给：ffmpeg 的 amix 默认把每路除以输入数（此处各砍 6dB），
    # 那样上面的 bg_volume 声明值与实际听感差一倍，响度无人负责。最终响度由 Phase C 统一收口。
    #
    # 求和之后必须挂限幅器：normalize=0 也把 amix 那 6 dB 的意外余量一起去掉了，
    # 旁白 + 原声可以直接冲过 0 dBFS。滤镜选型与 `level=disabled` / `latency=true`
    # 为什么不可省，见 `_peak_ceiling_filter`；实测数字见 test_mix。
    # 音量真机门禁逐段核对滤镜里真的写了 volume= 并按它算"这段应当有多响"去量实测：写成
    # 字面量的话，改了这里只有成片听得出差别，那是业主立案④「解说与原声同音量」的形状。
    bg_volume = bed_volume or _legacy_bed_volume(audio)
    # 人声链（E3）与 asplit 之间的逗号由这里一次给全：关链时不留空档、也不多一个逗号
    tts_chain = f"{_voice_chain_filter()}," if voice_chain else ""
    fade = f",{audio_fade}" if audio_fade else ""
    bed_graph = (
        f"[0:a]{_audio_format_filter()},volume={bg_volume},atempo={speed}{fade}[bg];"
        if not tail_active
        else (
            # 尾接：压底的原声来自两个源，先各自压低变速、再拼成一条床。
            # 两段用同一档压底（`bed_volume` 由调用方按本段判好）——集界处换档
            # 会在拼缝听到一次音量跳变，比「尾集该 8% 却给了 10%」明显得多。
            f"[0:a]{_audio_format_filter()},volume={bg_volume},atempo={speed}[bg0];"
            f"[1:a]{_audio_format_filter()},volume={bg_volume},atempo={speed}[bg1];"
            f"[bg0][bg1]concat=n=2:v=0:a=1{fade}[bg];"
        )
    )
    return [
        "-i",
        tts_audio,
        "-filter_complex",
        vgraph
        # 两路输入都先过 `_audio_format_filter()`：amix 的格式协商在"一路 mono 一路
        # stereo"时会选 mono，把原声**下混**掉（实测数字与该选 stereo 的理由见常量注释）。
        # 两路都钉成 stereo 之后 amix 无需协商，求和保持 stereo。
        + bed_graph
        # 侧链这一路必须**补齐到段长**再进 sidechaincompress：它按侧链结束时刻收尾，
        # 旁白比画面短时（真机 8 段实测短 0.15～0.74s）会把压底后的原声一起截断，
        # 于是整段音频比画面短、成片尾巴没声音（2026-12-09：160.3s 的片子音轨只到
        # 157.76s，累积 2.54s 空画面）。`apad` 补的是静音，侧链静音不触发压缩，
        # 听觉上等于「旁白说完后床恢复原样」——那正是想要的行为。
        #
        # 人声链（E3）挂在 atempo **之后**：压缩的 attack/release 是真实时间常数，
        # 挂在变速前会让 1.04 倍的段实际包络变慢；而且 asplit 之后两路（进 amix 的
        # 旁白与当侧链的副本）必须听到同一处理，否则躲床深度的判据与实际听感分家。
        + f"[{tts_idx}:a]{_audio_format_filter()},atempo={speed},{tts_chain}asplit=2[tts][sc0];"
        + f"[sc0]apad=whole_dur={out_dur:.3f}[sc];"
        + f"[bg][sc]{_sidechain_filter(sidechain_ratio)}[bed];"
        + "[bed][tts]amix=inputs=2:duration=first:normalize=0,"
        + f"{_peak_ceiling_filter()}[a]",
        "-map",
        "[v]",
        "-map",
        "[a]",
    ]


def cut_segment_args(
    source: str,
    out_path: str,
    *,
    start: float,
    end: float,
    audio: str,
    tts_audio: str | None,
    rng: random.Random,
    transition: str = "cut",
    ass_path: str | None = None,
    out_size: tuple[int, int] = _DEFAULT_OUT_SIZE,
    video_codec: str = "libx264",
    fade_in_s: float | None = None,
    fade_out_s: float | None = None,
    afade_in_s: float | None = None,
    afade_out_s: float | None = None,
    erase_rects: list[tuple[float, float]] | None = None,
    erase_windows: list[tuple[float, float]] | None = None,
    ai_label_vf: str | None = None,
    drama_name_vf: str | None = None,
    fps: float = _FALLBACK_FPS,
    jitter_enabled: bool = False,
    bed_volume: str | None = None,
    voice_chain: bool = True,
    tail: tuple[str, float, float] | None = None,
    tail_erase_windows: list[tuple[float, float]] | None = None,
    parallel: int = 2,
    x264_preset: str = "medium",
    sidechain_ratio: int = _DEFAULT_SIDECHAIN_RATIO,
) -> list[str]:
    """构建单段切割命令（Phase A）。

    画布语义（业主裁决「16:9 就是 16:9，不要拉伸到 9:16」）：等比缩放进画布
    （force_original_aspect_ratio=decrease），不足处补黑——内容完整、比例忠实，
    不再覆盖裁切也不再要人脸裁窗（那是把横屏源塞竖屏画布的旧形状）。

    `erase_rects`：源硬字幕**逐行**归一化 (top, bottom)——delogo 涂抹擦除
    （2026-10-06 业主裁决「直接覆盖原始字幕」推翻 90004e4；2026-10-07 追加
    「只擦检测到的文字行」——矩形贴行不贴带，行间空隙与带边缘画面保留）。
    每个矩形按 dedup 微缩放后的内容区折算成画布坐标（pad 居中的偏移计入），
    且必须紧贴 pad 之后：缩放与居中 pad 定了内容在画布里的实际位置，后面
    eq/fade 不改几何。横屏源被补黑时行比例相对源画面高、落在画布中部——与
    ASS 带内压位共用同一假设（核心素材是 9:16 原生短剧，画布与源同比例）。

    `erase_windows`：该集台词在屏上的驻留窗（源绝对秒，OCR 通道产物）。给了它
    就把 delogo 用 `enable` 收成「只在有字的那几秒挂」——整段涂抹会在无字画面上
    留一块动过的补丁（2026-10-09 业主裁决③）。逐行框的时间窗没有单独落库
    （OCR 条按帧拼接整行文本，`OcrSegment` 只有 start/end/text/conf），所以窗是
    **整带级**的：多行台词时，某行不在屏上的那几秒照样被同扇窗盖住擦——比整段
    挂着的旧行为窄，比逐行精确粗，取中间值是有意的（要逐行窗须先改生产者）。
    """
    out_w, out_h = out_size
    # 微扰动默认关（export.dedup_jitter，2026-11-18 业主裁决）：关=恒等参数走原滤镜链
    # （eq 1.0/0.0、setpts=/1.0、scale=画布尺寸均零效果），同输入渲染确定；开关状态进段签名
    # （见 _export_plan_once），扰动抽样值不入——每次渲染本就不同，复用=接受上次抽样。
    dedup = (
        dedup_params.generate(rng) if jitter_enabled else dedup_params.neutral()
    )
    # 跨集尾接（S5）：本段画面在本集只够 `main_end`，剩下的从尾集 `tail_start` 起取。
    # 一段仍编成一段、旁白只有一条，声音不在集界处断——这是不拆两段共享
    # narration_id 的全部理由（拆开会在拼缝各挂一次淡入淡出）。
    tail_source, tail_start, tail_end = "", 0.0, 0.0
    main_end = end
    if tail is not None:
        tail_source, tail_start, tail_end = tail
        tail_span = max(tail_end - tail_start, 0.0)
        main_end = max(end - tail_span, start + 0.05)
    speed = dedup.speed_factor
    scaled_w = int(out_w * dedup.scale_factor) // 2 * 2
    scaled_h = int(out_h * dedup.scale_factor) // 2 * 2
    out_dur = max((end - start) / speed, 0.05)
    vin = _video_fade_s(transition) if fade_in_s is None else fade_in_s
    vout = _video_fade_s(transition) if fade_out_s is None else fade_out_s
    ain = _audio_fade_s(transition) if afade_in_s is None else afade_in_s
    aout = _audio_fade_s(transition) if afade_out_s is None else afade_out_s
    # 音频收尾链：成对 afade + 限幅器（限幅器必须是进 AAC 前的最后一级，见混音分支注释）
    audio_fade = ",".join(_xfade_filters("afade", out_dur, ain, aout))
    audio_tail = ",".join(part for part in (audio_fade, _peak_ceiling_filter()) if part)

    enable_suffix, has_subtitle = _erase_enable_suffix(erase_windows, start, main_end)

    def _band(suffix: str, has: bool) -> list[str]:
        """本段（或尾段）的擦除矩形：同一套几何，只有 `enable=` 时间窗按各自起点折。"""
        out: list[str] = []
        for rect_top, rect_bottom in (erase_rects or []) if has else []:
            top = min(max(float(rect_top), 0.0), 1.0)
            bottom = min(max(float(rect_bottom), 0.0), 1.0)
            if not _usable_erase_rect((rect_top, rect_bottom)):
                # 形状闸与调用端回退共用同一把尺（_usable_erase_rect）；剔空兜底
                # 在调用端（_usable_erase_rects 剔完返回 None → 回退整带）。
                continue
            content_x = max(1, round((out_w - scaled_w) / 2))
            content_y = max(1, round((out_h - scaled_h) / 2))
            delogo_y = min(max(1, content_y + round(top * scaled_h)), out_h - 2)
            delogo_h = min(max(2, round((bottom - top) * scaled_h)), out_h - delogo_y - 1)
            delogo_w = max(2, scaled_w - 2 * content_x)
            out.append(
                f"delogo=x={content_x}:y={delogo_y}:w={delogo_w}:h={delogo_h}{suffix}"
            )
        return out

    band_filter = _band(enable_suffix, has_subtitle)

    # 像素比必须在这里钉平：`scale` 保留输入 SAR，非方形源的段会带着它编进成片
    # ——存储尺寸对、显示比例错，播放器横向拉伸，烧进去的 ASS（PlayRes 出画尺寸）
    # 跟着变形。且它逐段漂移（末级 scale 目标跟着微缩放取整变），Phase B 又是
    # `-c copy`，一条片子里换几何完全静默。实测与量法见 test_pixel_geometry。
    #
    # 跨集尾接时几何链要在**两段各自**跑一遍（两个源各自缩放/pad/擦除），
    # 拼完再统一上淡入淡出、字幕、标注——顺序被打散就有一半画面没擦字幕。
    geometry = [
        f"scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=decrease",
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black",
        # delogo 紧贴 pad：矩形在「缩放后内容 + 居中 pad」的画布坐标系里折算，
        # 计入微缩放的居中偏移（见 band_filter 注释）
        f"eq=contrast={dedup.contrast}:brightness={dedup.brightness}",
        "setsar=1",
        f"setpts=PTS/{speed}",
    ]
    filters = [*geometry[:2], *band_filter, *geometry[2:]]
    if tail is not None:
        tail_enable, tail_has = _erase_enable_suffix(
            tail_erase_windows, tail_start, tail_end
        )
        tail_filters = [
            *geometry[:2],
            *_band(tail_enable, tail_has),
            *geometry[2:],
        ]
    else:
        tail_filters = []
    filters.extend(_xfade_filters("fade", out_dur, vin, vout))
    if ass_path:
        filters.append(
            f"ass={_escape_filter_path(ass_path)}"
            f":{caption_font.fontsdir_option(caption_font.caption_font())}"
        )
    if drama_name_vf:
        # 剧名层在 AI 标注之前挂（左上/右上各占一角，顺序稳定供单测钉形状）。
        filters.append(drama_name_vf)
    if ai_label_vf:
        # AI 标注在每段烧一次：Phase B 流复制拼接，硬编成果不再整片重编。
        # 失败即该段失败，交给现有段级回退/整片统一重跑——不允许无标注成片。
        filters.append(ai_label_vf)

    args = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-to",
        f"{main_end:.3f}",
        "-i",
        source,
    ]
    if tail is not None:
        # 第二个输入：尾集的那一小段画面（尾接的起止由编排层按真实集长算好）。
        args += ["-ss", f"{tail_start:.3f}", "-to", f"{tail_end:.3f}", "-i", tail_source]
    tts_idx = 2 if tail is not None else 1
    if tail is None:
        vgraph = f"[0:v]{','.join(filters)}[v];"
    else:
        # 两段各自缩放/补边/擦字幕，再拼成一条连续画面；淡入淡出、字幕、标注
        # 挂在拼完之后（挂在拼之前会只作用于前一半）。
        vgraph = (
            f"[0:v]{','.join(filters)}[v0];"
            f"[1:v]{','.join(tail_filters)}[v1];"
            "[v0][v1]concat=n=2:v=1:a=0[v];"
        )
    if audio in ("narration", "ducked") and tts_audio:
        # 混音半边在 `_mix_audio_args`（档位口径与限幅理由都在那边）
        args += _mix_audio_args(
            audio=audio,
            bed_volume=bed_volume,
            voice_chain=voice_chain,
            speed=speed,
            tail_active=tail is not None,
            tts_audio=tts_audio,
            tts_idx=tts_idx,
            out_dur=out_dur,
            audio_fade=audio_fade,
            vgraph=vgraph,
            sidechain_ratio=sidechain_ratio,
        )
    else:
        # 原声直通段：以前这里只有 atempo，源素材自己的热度原样进成片（真机实测
        # `intro_narration_c3eb30` 整片 +3.38 dBTP / `ultra_short_hook_2c9b87` +1.88 dBTP，
        # 九部里就这两部带 original 段，也就只有这两部超门限）。
        #
        # 限幅器挂在 atempo **之后**，即"进 AAC 前的最后一级"：alimiter 的 `limit` 只约束
        # 它**自己的输出**，后面再接重采样会重新长出采样间过冲，天花板就被下游悄悄作废。
        # 诚实记账：实测这三档素材上"先限后变"反而低 0.06–0.65 dB（平顶源 -1.52 vs -0.87），
        # 那是素材巧合、不是可依赖的保证；而"限幅器收尾"是有语义的——atempo 在前与
        # **只挂限幅器**逐档同值（-0.87 / +0.37 / -2.31 vs -0.87 / +0.37 / -2.32），
        # 说明前置的微变速不扰动天花板。混音分支同理（amix → 限幅器 → 编码器）。
        # 顺序被 test_mix 与 test_encoder 双向钉住，翻转即红。
        if tail is None:
            args += [
                "-vf",
                ",".join(filters),
                # 格式统一挂头、限幅器收尾：`_audio_format_filter()` 放在 atempo 之前，
                # 保证 alimiter 仍是"进 AAC 前的最后一级"（挂尾实测把段真峰从 -0.3 抬到
                # +0.1 dBTP，见常量注释）。这一级也让 **mono 源集**的直通段落到 stereo，
                # 布局统一不再取决于素材。
                "-af",
                f"{_audio_format_filter()},atempo={speed},{audio_tail}",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
            ]
        else:
            # 尾接的原声段：两个源的画面与声音都各自过链，再各拼一条，最后统一限幅。
            args += [
                "-filter_complex",
                vgraph
                + f"[0:a]{_audio_format_filter()},atempo={speed}[a0];"
                + f"[1:a]{_audio_format_filter()},atempo={speed}[a1];"
                + f"[a0][a1]concat=n=2:v=0:a=1,{audio_tail}[a]",
                "-map",
                "[v]",
                "-map",
                "[a]",
            ]
    args += [
        "-c:v",
        video_codec,
        *_video_codec_params(video_codec, x264_preset),
        *_codec_thread_args(video_codec, parallel),
        *_COLOR_ARGS,
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        # 帧率跟源（resolve_output_fps 批内一致）：恒 30 对 25/24fps 源靠补帧/
        # 丢帧凑数，摇移镜头顿挫；混合批次以首集为准，探测失败回退 30=旧行为
        "-r",
        f"{fps:g}",
        # 像素格式钉 8bit 4:2:0：10-bit 源会编出 High 10 profile，部分平台/
        # 播放器不收；显式落 yuv420p 也让全批段签名在这一维恒一致
        "-pix_fmt",
        "yuv420p",
        # 音频采样率统一 48k：TTS（24k）与源素材（48k）混流后 concat 流复制
        # 以首段采样率解读全部包，采样率不一致会把时长/语速翻倍或减半。
        # 与 `_audio_format_filter()` 里的 `sample_rates` 同源读一个常量：滤镜侧钉 48k
        # 是为了让段与段布局/采样率逐字相同，输出侧这个 `-ar` 是同一件事的封装层保险。
        "-ar",
        str(_SEGMENT_SAMPLE_RATE),
        "-map_metadata",
        "-1",
        # AAC priming 会写出负起点/编辑列表，concat demuxer 流复制时音频时长
        # 被逐段双倍累计（真机实证：195s 计划渲染出 416s 成片）——归零时间戳
        "-avoid_negative_ts",
        "make_zero",
        out_path,
    ]
    return args


def _escape_filter_path(path: str) -> str:
    """ass 滤镜路径处理：优先相对路径（规避盘符冒号的转义地狱），绝对路径双转义保底。

    盘符判断**看路径本身，不靠 OS 抛错**：POSIX 上 ``os.path.relpath("C:/data/x.ass")``
    不抛 ValueError，而是原样把这个字符串当相对路径返回——冒号于是没被转义，交出去的
    ``C:/data/x.ass`` 会被 ffmpeg 在冒号处切开当选项值。此前只在 Windows 上跑过，这个
    分支的差异没露过面（2026-12-10 Linux runner 用命令快照实锤：同一份代码算出另一个
    哈希）。所以先按「是不是 Windows 盘符路径」判死，再决定要不要算相对路径。
    """

    normalized = path.replace("\\", "/")
    if ":" not in normalized:
        return normalized.replace("'", r"\'")
    relative = ""
    drive, _rest = os.path.splitdrive(normalized)
    # 相对路径只在「Windows 盘符路径 + 与当前工作目录同盘」时成立：跨盘 relpath 抛
    # ValueError，POSIX 上则根本不认盘符（原样把 `C:/…` 当相对路径返回）。
    if drive and os.name == "nt":
        try:
            candidate = os.path.relpath(normalized).replace("\\", "/")
        except ValueError:
            candidate = ""
        if candidate and not candidate.startswith(".."):
            relative = candidate
    if relative:
        return relative.replace("'", r"\'")
    return normalized.replace(":", r"\\:").replace("'", r"\'")
