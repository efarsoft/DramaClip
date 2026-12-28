"""真机成片回归门禁：真实素材 → 真实编排 → 真实 ffmpeg 渲染 → 实测音轨/时长/冻结帧。

与单元测试的分界线：这里不 mock ffmpeg、不 mock TTS。桩测证明"代码按参数生成命令"，
本脚本证明"命令跑出来的片子真的有声音、响度打到 R128 目标、时长与规划的各段之和
对得上、没有静止画面"，以及"文案确实是编剧模型写的"（逐模式验 `planner`）。

用法：
  .venv/Scripts/python scripts/verify_modes.py --modes full_narration
  .venv/Scripts/python scripts/verify_modes.py --modes all --out D:/tmp/dc-report
  .venv/Scripts/python scripts/verify_modes.py --modes all --write-baseline   # 全绿跑后建立基线

隔离：用 sqlite 备份 API 把 data/data.db 快照进临时目录再跑（源库只读打开），产物写临时
目录，绝不写开发者的真实 data/。副本只带库：`models`/`runtimes` 用目录联接指回真实数据根，
`DRAMACLIP_DATA_DIR` 同时改指副本（TTS 引擎按这个进程级真相找隔离 venv），并补一次
`db.migrate`——副本抄自开发者此刻运行中的库，schema 天生落后 HEAD 一个提交。

基线（同机同素材的渲染管线漂移对比）：门禁断言量的是"这片过没过规格"，基线量的是
"同一素材同一管线，这次跟上次比变了多少"——规格内的慢漂移（响度还达标但比上次差 1 LU）
断言看不见，基线看得见。只收渲染管线指标（LUFS/真峰/均量/冻结/压底残差/天花板削底）；段数、时长、
跨集数随 LLM 编排逐次波动，进基线只会假红。基线文件默认 data/baseline/verify_modes.json
（素材与模型都不入库，基线是同机同素材的产物：换机器、换素材必须重写）。漂移超容差计
失败（退出码 1）；--write-baseline 只落无失败模式（红灯跑不许毒化参照系）。

退出码（两档必须分清，否则运维会把环境问题读成产品崩了）：
  0 = 全部断言通过
  1 = 断言失败：产品或门禁本身有问题，逐条看下面的「失败」清单
  2 = 环境未就绪：缺 ffmpeg/素材/模型、TTS 或 LLM 预检不过、预期表与生产模式清单不一致。
      P-1.5 之后解说文案不再有模板兜底，LLM 没配就是七个解说模式必然全红——那是这一档。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "service"))

from dramaclip.api import export as export_api
from dramaclip.api import narration as narration_api
from dramaclip.api.context import AppContext
from dramaclip.engines.analysis.runtime import AnalysisRuntime
from dramaclip.engines.exporter import encoder, loudness, segment_cache, segment_command
from dramaclip.engines.exporter.signatures import _SIG_VERSION, _sig_path_for
from dramaclip.engines.narration import layout as narration_layout
from dramaclip.engines.narration import mode_templates
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.semantic.llm_client import LlmClient, LlmConfig
from dramaclip.engines.tts.factory import create as create_tts
from dramaclip.infra import config, metrics
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra import secrets as secrets_infra
from dramaclip.infra.storage import db
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest

# 模式清单从生产侧构造：门禁里手抄第二份表迟早漏掉新模式（这张表漏过 highlight_cut）。
ALL_MODES = list(narration_api.SUPPORTED_MODES)

# 各模式的旁白预期，取自 docs/service/02 §3 与各模式 docstring 的设计定义。
# 写成表是为了不再拿"全局最小时长 + 一律要有旁白"去套所有模式——那会造成假失败。
# 键跟着 SUPPORTED_MODES 走，忘登记的新模式不会按默认值悄悄判绿；值只有两条手写判据：
# `none` 由 `expected_copy_source` 反推（零文案必无旁白槽位），`one` 是片头解说的设计定义。
EXPECT_NARRATION = {
    mode: (
        "none"
        if narration_api.expected_copy_source(mode) == "rule"
        else "one" if mode == "intro_narration" else "many"
    )
    for mode in narration_api.SUPPORTED_MODES
}

MIN_MEAN_VOLUME_DB = -70.0  # 近乎静音的判据：旁白整条丢失会落在这里
MAX_FREEZE_S = 2.0  # 任一静止段超过这么久即判失败

# 成片时长与「Σ 各段 Phase A 产物时长」对账的容差（业主立案⑤：上限重定义为规划时长）。
# 不是抄来的 0.1，是真机量的两段漂移之和（bundled ffmpeg 8.1.1，素材「小小球神不好惹」
# `1.mp4`，命令全部由生产 `cut_segment_args` 生成，详见 `_check_duration_reconciliation`）：
#   · concat `-c copy`：3 / 8 / 20 段（narration 与 original 混排）逐次 **0.000s**；
#   · Phase C `loudnorm` 原地重编码：**+0.032s**（20 段那支：音频轨 40.427→40.458，视频轨不动）。
# 三倍余量仍低于最短一段（安全切点下限 `jitter._MIN_SEGMENT_S` 0.45s），丢一段不会被吃掉。
DURATION_RECONCILE_TOL_S = 0.10
# 每段拼接自己带一点零头：真机 2026-12-09 单槽跑实测（8 段，整条 full_narration）
# 逐段「成片区间 − 段产物时长」= +0.008…+0.058s，合计 +0.206s，而 Σ段产物 = 119.994s
# 与规划 119.99s 相等——丢段没发生，多出来的是每段一帧左右的 mux 零头。旧注释写
# 「与段数无关」，那是 20 段那支没量逐段区间的误读；实测随段数线性增长，所以容差按
# 段数建模：`基础 + 每段 × 段数`。0.06 是实测最坏值的三倍余量，仍远小于最短一段。
DURATION_PER_SEGMENT_TOL_S = 0.06

# 设计上"全程压底"的模式：`engines/narration/modes_w8.py::build_full` 给每一段都写
# `audio="ducked"`，所以这个模式的时间轴里不该出现原声直通段。业主立案④的排查项原话是
# "确认 narration 模式下 original 段全部 ducked"——那正是这段判据要钉住的东西。
ALL_DUCKED_MODES = {"full_narration"}

# 语音避让的段级声学判据（业主立案④「解说与原声同音量叠放」）：混音段的实测响度与
# 「旁白过完段级天花板 + 按声明音量压底的原声」两者功率相加的**预测值**之差（下称残差），
# 允许偏离这么多 dB。两侧都是真机量的（素材：小小球神不好惹；TTS=kokoro；full_narration
# 全部 8 段，干音 ≈−25 LUFS、源窗口 −10.8…−5.2 LUFS，正是"原声比解说响 15–20 dB"的难素材）：
#   · 压底按声明生效（volume=0.08）：残差 −0.87 … −0.05 dB；换一版重新生成的 8 段方案
#     独立复跑，落 −0.92 … −0.17 dB（门禁表格里那一列就是它的带符号最大值）；
#   · 压底彻底失效（同一条生产命令，只把 volume=0.08 换成 1.0）：残差 +8.83 … +9.91 dB。
# 阈值取 2.0：两轮合格侧最差 0.92 之上留一倍余量，失效侧最近 8.83 之下还有 6.8 dB。
# 换更响的引擎（indextts2，干音 −13.6 LUFS / 真峰 +0.7 dBTP，被天花板削掉 3.2–3.6 dB）时
# 这个数**不必放宽**：预测吃的是削底之后的干音，八段里量到的三段残差 −0.08/−0.19/−0.22 dB，
# 与 kokoro 带同量级；旧模型漏算那一级时才炸出 −4.62 dB。
# 为什么不用"混音段比干音响多少 dB"当判据：同一批段实测 0.50…2.00 dB，而它的上界完全由
# 素材热度决定（源越响、干音越轻，压底完全正确也能顶过 3 dB）——换个剧就假红。参照物带上
# 源窗口才与素材无关，这也是 `_check_ducking` 要量第三个数的唯一理由。
# 每次跑打出的「压底残差」列是本轮 |残差| 最大那一段的带符号值，逐段数值进 summary.json 的
# `duck_residuals`；要改这个数先看那一列。
DUCK_RESIDUAL_TOL_DB = 2.0

# 编排来源预期：文案真值化（P-1.5）之后，除零文案模式外必须是 LLM 成稿。
# 判据已归位为 `narration_plans.expected_copy_source`（由 _NO_TTS_MODES 派生），
# 「零文案」就是它报 "rule" 的那一档——此处不再留第二份表。

# 响度窗口（LU）：实测 integrated 与目标的允许偏差。这个数是**实测出来的**，不是拍的：
# Task 8 落地（混音求和挂前瞻限幅 + Phase C 真峰有界重试）后，仓里九部真成片重跑一遍，
# integrated 落在 −15.01…−13.94 LUFS（对 −14 目标最大偏离 1.01 LU）、真峰 −3.77…−2.17 dBTP
# （门限 −1.0）。最差 1.01 LU 之上放到 2.5，一是给 dynamic 模式在更热素材上留余量
# （真峰值钳制时 loudnorm 打不满目标，实测残差 0.03–1.09 LU），二是门禁与 Phase C 用的是
# 两套量法（ebur128 vs loudnorm 内部测量，同一部片子实测差 0.2 LU），门禁比生产复核容差
# 2.0 松 0.5，免得量法差把绿片判红。
LOUDNESS_TOLERANCE_LU = 2.5

FFMPEG = str(REPO / "resources" / "ffmpeg" / "ffmpeg.exe")
FFPROBE = str(REPO / "resources" / "ffmpeg" / "ffprobe.exe")

# 渲染命令插桩：记录每段用的音频角色与是否真的带上了旁白输入
CAPTURED: list[dict[str, Any]] = []
_ORIG_CUT_ARGS = encoder.cut_segment_args


def _capturing_cut_args(*args: Any, **kw: Any) -> list[str]:
    result = _ORIG_CUT_ARGS(*args, **kw)
    audio = str(kw.get("audio") or (args[3] if len(args) > 3 else ""))
    tts = kw.get("tts_audio")
    filter_complex = ""
    if "-filter_complex" in result:
        filter_complex = str(result[result.index("-filter_complex") + 1])
    CAPTURED.append({
        "audio": audio,
        "has_tts_input": bool(tts),
        "tts_path": str(tts) if tts else None,
        "mixed": "-filter_complex" in result,
        "cmd_tail": result[-6:],
        # 压底音量、段文件与**源窗口**都在这一段落地：音量证明滤镜真写了 volume=，
        # 段文件是测量对象，源窗口给出"压底之前那层原声有多响"——业主立案④的声学
        # 判据少这三样里的任何一样都立不起来（理由见 `_check_ducking`）。
        # `-i` 在这条命令里出现两次（源、旁白），`index` 取到的第一个就是源。
        "filter_complex": filter_complex,
        "out_path": str(result[-1]),
        "source": str(result[result.index("-i") + 1]),
        "start": float(result[result.index("-ss") + 1]),
        "end": float(result[result.index("-to") + 1]),
    })
    return result


# 只改 `encoder.cut_segment_args` 是不够的：`cut_segment_args` 已经搬到
# `segment_command`，真正的调用方 `segment_cache` 在 import 时就把函数绑进了自己的
# 命名空间——补丁打在 re-export 上，调用方走的是老引用，CAPTURED 恒为空。
# 真机依据（2026-12-05 首跑）：raw_clip 渲出 17 段、插桩只覆盖 0/17，所有基于
# CAPTURED 的判据（压底/源窗口/时长对账）全部空转。
_PATCHED_OWNERS = 0
for _owner in (encoder, segment_command, segment_cache):
    if getattr(_owner, "cut_segment_args", None) is _ORIG_CUT_ARGS:
        _owner.cut_segment_args = _capturing_cut_args  # type: ignore[attr-defined]
        _PATCHED_OWNERS += 1
if _PATCHED_OWNERS == 0:
    raise SystemExit(
        "门禁插桩失效：找不到持有 cut_segment_args 原引用的模块"
        "（encoder/segment_command/segment_cache 都不再导出它）——先修门禁再跑回归"
    )

# Phase C 真峰重试留痕：只报数，**绝不断言**。
# `loudness.normalize_in_place` 复核专因真峰超标时，换更大滤镜余量从原始成片重编**一次**
# （AAC 过冲对所请求的 TP 不单调，任何固定余量都不可能证明够用）；触发那条是 WARNING，
# 重试后过门那条是 INFO。所以"数这个模块的 WARNING 条数"就等于"数重试次数"。
# 为什么不断言：门禁量的是**最终成片**，靠重试过门的片子照样合格，断言它等于要求首遍必过，
# 会把一条合法路径判红。为什么还是要数：限幅器落地后新渲染的片子重试应当近乎为零，
# 频繁出现说明上游又坏了（见计划 Task 8「增补」末条）——这是给 Task 10 看的信息。
# 按级别数、不按文案匹配：文案会漂，级别不会；哪天真加了第二条 WARNING，
# 这个数就变成"响度模块的告警数"，仍然是信息，不会变成假绿。
_LOUDNESS_LOGGER = "dramaclip.engines.exporter.loudness"


class _LoudnessWarnCounter(logging.Handler):
    """挂在 Phase C 的 logger 上数 WARNING 条数（线程安全由 logging.Handler 自己保证）。"""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1


LOUDNESS_WARNS = _LoudnessWarnCounter()


def sh(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False)


def mean_volume_db(video: Path) -> float | None:
    proc = sh([FFMPEG, "-hide_banner", "-i", str(video), "-map", "0:a:0",
               "-af", "volumedetect", "-f", "null", "-"])
    for line in proc.stderr.splitlines():
        if "mean_volume" in line:
            try:
                return float(line.split("mean_volume:")[1].strip().removesuffix(" dB"))
            except ValueError:
                return None
    return None


def ebur128(video: Path, pre_filters: str = "") -> tuple[float | None, float | None]:
    """(integrated LUFS, true peak dBFS)；解析不出返回 (None, None)。

    为什么要另开一测：`volumedetect` 的 mean_volume 只是平均样本幅值，与 R128 的
    integrated 不是一回事（一部压得很响但门控掉的片子可以 mean_volume 合格而 LUFS 偏 10 LU），
    而 Phase C 收口的是 LUFS。`ebur128` 才是 R128 权威量法。两个值取同一次运行：
    每调一遍就要整片解码一次音频，为省一行代码跑两遍是白花一分钟。

    命令形态**照真机改过**（`resources/ffmpeg` 8.1.1-essentials）。计划原稿写的是
    `-filter_complex "ebur128=peak=true"` 配 `-map 0:a:0`，在这个版本上直接失败：
    `-map` 先把 0:a:0 占用掉，滤镜图找不到未使用的输入，ffmpeg 报
    `Cannot find an unused audio input stream to feed the unlabeled input pad
    ebur128:default` 并非零退出，stderr 里没有 Summary —— 于是**每部片子都返回
    (None, None)**，九个模式一起报"门禁本身不可信"。改用简单滤镜链 `-af`
    （与上面 `mean_volume_db` 的 `-af volumedetect` 同形态）。
    `framelog=quiet` 只为压掉逐帧行（同一部片子实测 stderr 544 行 → 42 行），Summary 照打。

    真机 Summary 布局（原样捕获，不是从计划里抄的）：

        [Parsed_ebur128_0 @ 0x...] Summary:

          Integrated loudness:
            I:         -29.4 LUFS
            Threshold: -39.6 LUFS

          Loudness range:
            LRA:         3.9 LU
            ...

          True peak:
            Peak:      -10.5 dBFS

    交叉验证：同一部片子另跑 loudnorm 测量遍，`input_i=-29.59` / `input_tp=-10.49`，
    与 ebur128 的 −29.4 / −10.5 差 0.2 LU、0.01 dB（两套实现的门控与过采样细节不同）——
    量法可信，且这点差就是 LOUDNESS_TOLERANCE_LU 比生产容差松 0.5 的理由之一。

    静音片实测（`anullsrc` 造的 5 s 纯静音）：`I: -70.0 LUFS`、`Peak: -inf dBFS`。
    两个都能被 float() 解析，于是响度窗口那条必然变红（−70 对 −14 差 56 LU），
    真峰那条对静音天然通过——静音由响度窗口和 MIN_MEAN_VOLUME_DB 负责判，不需要特例。

    `pre_filters` 给"量同一份音频过某一级滤镜之后有多响"留口子（压底判据用它单独跑一遍
    段级天花板，见 `_limiter_probe_filters`）：默认的整片量法不带任何前置滤镜，行为不变。
    """
    audio_filter = (
        "ebur128=peak=true:framelog=quiet"
        if not pre_filters else f"{pre_filters},ebur128=peak=true:framelog=quiet"
    )
    proc = sh([FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-map", "0:a:0",
               "-af", audio_filter, "-f", "null", "-"])
    lines = proc.stderr.splitlines()
    integrated: float | None = None
    peak: float | None = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Integrated loudness:"):
            for cand in lines[i + 1:i + 4]:
                if cand.strip().startswith("I:"):
                    try:
                        integrated = float(cand.split("I:")[1].strip().split()[0])
                    except (ValueError, IndexError):
                        pass
        if line.strip().startswith("True peak:"):
            for cand in lines[i + 1:i + 4]:
                if cand.strip().startswith("Peak:"):
                    try:
                        peak = float(cand.split("Peak:")[1].strip().split()[0])
                    except (ValueError, IndexError):
                        pass
    return integrated, peak


def source_window_lufs(video: Path, start: float, end: float) -> float | None:
    """只量源素材某一个区间的 R128（`-vn` 不重编码，几百毫秒一趟）。

    压底判据的第三条腿：不拿"这一段的原声本身有多响"当参照，就没有办法把
    "原声比解说响 20 dB 的素材"和"压底没生效"分开（见 `DUCK_RESIDUAL_TOL_DB`）。
    区间参数与 `cut_segment_args` 同形（`-ss`/`-to` 都在 `-i` 之前，都是输入时间），
    否则量的就不是渲染吃进去的那一段。
    """
    proc = sh([FFMPEG, "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
               "-i", str(video), "-vn", "-af", "ebur128=peak=true:framelog=quiet",
               "-f", "null", "-"])
    for line in proc.stderr.splitlines():
        if line.strip().startswith("I:"):
            try:
                return float(line.split("I:")[1].strip().split()[0])
            except (ValueError, IndexError):
                return None
    return None


def film_segment_windows(film: Path) -> dict[int, tuple[float, float]]:
    """从成片的 `.filmmap.json` 读出「第 N 段在成片里占哪一段」（按 `seq` 键）。

    为什么需要这一层：压底判据要量**混音后的段**，而生产在导出成功后就把 `seg_*.mp4`
    收走了（`export_render._cleanup_export_segments`，只留 `.sig` 与 `.ass`）。真机首跑
    （2026-12-09）的结果是 8 段混音一段都量不到、整行判据作废——判据量的对象在生产路径
    上根本不存在。成片是交付物本身，`filmmap` 又已经记了每段的 `film_start`，按它切窗口
    量同一个东西，还顺带把"拼进去的是不是规划的那几段"一起量了。
    """
    filmmap = film.with_name(f"{film.stem}.filmmap.json")
    if not filmmap.is_file():
        return {}
    try:
        rows = json.loads(filmmap.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(rows, list):
        return {}
    total = probe_duration_s(film)
    ordered = sorted(
        (int(r["seq"]), float(r["film_start"])) for r in rows if "seq" in r and "film_start" in r
    )
    windows: dict[int, tuple[float, float]] = {}
    for index, (seq, start) in enumerate(ordered):
        end = ordered[index + 1][1] if index + 1 < len(ordered) else total
        if end > start:
            windows[seq] = (start, end)
    return windows

def power_sum_db(*levels: float) -> float:
    """若干路声音按功率相加后的响度（dB）。

    混音不是取最大也不是取平均：`amix=normalize=0` 就是把样本相加，所以"这一段应当有多响"
    = 各路先转功率、相加、再转回 dB。压底是否真生效，判的就是这个数和实测的差。
    """
    return 10.0 * math.log10(sum(10.0 ** (level / 10.0) for level in levels))


def _limiter_probe_filters() -> str:
    """探针遍的滤镜串：逐字复用生产的格式统一 + 真峰天花板两级。

    把那条 alimiter 串抄一遍只能证明门禁跟自己一致，证明不了它量的是生产那条链——而
    `limit` / `level=disabled` / `latency=true` 任一项不同都会削出不同的量。
    """
    return f"{encoder._audio_format_filter()},{encoder._peak_ceiling_filter()}"


def _declared_bed_volume(filter_complex: object) -> str | None:
    """从滤镜串里读原声压底写下的那个数（`volume=0.08` / `0.25`）。

    读命令、不读常量：分档之后同一角色会落两档，按「应该是哪一档」去核就变成了自己跟
    自己对齐。这里只做两件事——滤镜里有没有这个数（没落地），这个数在不在允许档内。
    """
    match = re.search(r"volume=(0?\.\d+)", str(filter_complex))
    return None if match is None else match.group(1)


def _atempo_of(filter_complex: object) -> str | None:
    """从生产滤镜串里读 atempo：探针必须和生产用同一个 speed，否则量的是另一段音频。"""
    match = re.search(r"atempo=([\d.]+)", str(filter_complex))
    return None if match is None else match.group(1)


def _voice_chain_of(filter_complex: object) -> str:
    """从生产滤镜串里读人声统一链（E3，含末尾逗号）；关链时为空串。

    链挂在 atempo 与 asplit 之间。探针必须照用生产写下的那一段——手抄一份参数只能
    证明门禁跟自己一致；抄成常量则「生产关链、探针仍压一遍」会把压底残差量成假红。
    """
    match = re.search(r"atempo=[\d.]+,(.*?)asplit=2", str(filter_complex))
    return "" if match is None else match.group(1)


def _sidechain_filter_of(filter_complex: object) -> str:
    """从生产滤镜串里读侧链压缩滤镜（全片解说 ratio 4、其它模式 6）。"""
    match = re.search(r"sidechaincompress=[^;\[\]]+", str(filter_complex))
    return encoder._SIDECHAIN_COMPRESS if match is None else match.group(0)


def _declared_mix_lufs(
    source: Path,
    dry: Path,
    *,
    start: float,
    end: float,
    volume: str,
    filter_complex: object,
) -> float | None:
    """按**声明值**重建整条音频链（不漏任何一级）量出来的响度。

    旧算式 `干音过天花板 + 原声按 20lg v` 少了两级，而这两级都随床的档位变：
    · 侧链——旁白一开口就把床压下去，压深随床有多响而变（8% 时床比旁白低 23 dB，压不压
      对总响度只有 0.2 dB 的事；25% 时低 13.5 dB，压掉的那部分直接进总响度）；
    · `amix` 之后的天花板——床抬响以后混音峰值变高，限幅器给**整段**多削一档，这一级
      只有量混音本身才拿得到，而拿混音预测混音就是自证。
    所以探针改成"照声明把链子重跑一遍"：`volume` / `atempo` 从生产自己的 `filter_complex`
    里读，`aformat` / 侧链 / `amix=normalize=0` / 天花板逐字复用 encoder 的构造。它**不**看
    生产把哪路接进哪路，于是"volume 写了但挂错链路""amix 偷偷归一化"照旧会被实测与探针
    的差抓出来（探针是声明的形状，生产没照做才偏）。
    """
    speed = _atempo_of(filter_complex)
    if speed is None:
        return None
    fmt = encoder._audio_format_filter()
    # 人声链（E3）从生产那段滤镜串里原样取（关链时为空）：见 `_voice_chain_of`。
    chain = _voice_chain_of(filter_complex)
    # 侧链滤镜同样从生产串里原样取（ratio 随模式：全片解说 4、其它 6）。
    sidechain = _sidechain_filter_of(filter_complex)
    # 侧链补静音这一级必须照抄：生产用它把侧链补到段长，`sidechaincompress` 才不会在
    # 旁白说完处收尾、把床一起截短（2026-12-09 尾巴无声的根因）。探针少这一级，量的是
    # 一条比成片短的链，残差会随「旁白比画面短多少」漂。
    out_dur = max((float(end) - float(start)) / float(speed), 0.05)
    graph = (
        f"[0:a]{fmt},volume={volume},atempo={speed}[bg];"
        f"[1:a]{fmt},atempo={speed},{chain}asplit=2[tts][sc0];"
        f"[sc0]apad=whole_dur={out_dur:.3f}[sc];"
        f"[bg][sc]{sidechain}[bed];"
        f"[bed][tts]amix=inputs=2:duration=first:normalize=0,"
        f"{encoder._peak_ceiling_filter()},ebur128=framelog=quiet[a]"
    )
    proc = sh(
        [
            FFMPEG, "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
            "-i", str(source), "-i", str(dry),
            "-filter_complex", graph, "-map", "[a]", "-f", "null", "-",
        ]
    )
    for line in proc.stderr.splitlines():
        if line.strip().startswith("I:"):
            try:
                return float(line.split("I:")[1].strip().split()[0])
            except (ValueError, IndexError):
                return None
    return None


def _fmt(value: Any, digits: int = 1) -> str:
    """表格数值列：没测出来打 `-`，绝不拿 0 冒充测量结果。

    0 dB / 0 LUFS / 0 dBTP 在听感上都是"很响"，把 None 印成 0 等于把"没量到"
    伪装成"量到了且合格"——正是本门禁最不能犯的错（历史上它已经假绿过一次）。
    """
    if value is None:
        return "-"
    return f"{float(value):.{digits}f}"


def _pad(text: str, width: int, align: str = ">") -> str:
    """按**显示宽度**补齐一格，align 取 ">"（右对齐）或 "<"（左对齐）。

    为什么不直接用 f"{text:>width}"：表头是中文，一个 CJK 字符在终端占两列而 len() 只算一列，
    用 len() 补出来的表头会比数据行（纯 ASCII/数字）宽出一截，逐列错开。
    """
    display = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    filler = " " * max(0, width - display)
    return text + filler if align == "<" else filler + text


def max_freeze_s(video: Path) -> float:
    proc = sh([FFMPEG, "-hide_banner", "-i", str(video), "-vf",
               "freezedetect=n=-60dB:d=1.0", "-map", "0:v:0", "-an", "-f", "null", "-"])
    values = [float(line.split("duration:")[1].strip())
              for line in proc.stderr.splitlines() if "freeze_duration" in line]
    return max(values, default=0.0)


def probe_duration_s(video: Path) -> float:
    proc = sh([FFPROBE, "-v", "error", "-show_entries", "format=duration",
               "-of", "json", str(video)])
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except Exception:  # noqa: BLE001 - 探测失败按 0 处理，交给时长断言去判
        return 0.0


def audio_vs_video_s(film: Path) -> float | None:
    """成片音轨比视频轨短多少秒（正数=音轨先结束，尾部没声音）。

    为什么要单独上一列：2026-12-09 单槽那支 `full_narration` 成片，视频到 120.16s、
    音轨只到 117.54s，最后约 2.5s 是空的，而当时所有判据都是绿的——响度、真峰、冻结、
    段数都不管"声音有没有铺到画面末尾"。先记成观测量，等下一支片子量到再决定定数。
    """
    proc = sh([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,duration",
               "-of", "json", str(film)])
    try:
        streams = json.loads(proc.stdout)["streams"]
    except Exception:  # noqa: BLE001 - 量不到就不上账，不给 0 假装正好
        return None
    video = next((float(s["duration"]) for s in streams
                  if s.get("codec_type") == "video" and s.get("duration")), None)
    audio = next((float(s["duration"]) for s in streams
                  if s.get("codec_type") == "audio" and s.get("duration")), None)
    if video is None or audio is None:
        return None
    return round(video - audio, 2)


def segment_recorded_duration(seg_path: Path) -> float:
    """段产物时长：文件还在就现量，被生产清走了就读 sidecar 签名里的 recorded.duration_s。

    生产在导出成功后收走 `seg_*.mp4`（只留 `.sig` 供断点续跑判定），所以
    `signatures._read_sig` 在这里**必然返回 None**——它的判据要求产物非空。门禁要的是
    "当时那份产物有多长"，签名里就记着，直接读，不能借复用判据。
    """
    if seg_path.is_file():
        return probe_duration_s(seg_path)
    sig_path = _sig_path_for(seg_path)
    if not sig_path.is_file():
        return 0.0
    try:
        payload = json.loads(sig_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0.0
    if not isinstance(payload, dict) or payload.get("version") != _SIG_VERSION:
        return 0.0
    recorded = payload.get("recorded")
    if not isinstance(recorded, dict):
        return 0.0
    try:
        return float(recorded.get("duration_s") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def has_audio_stream(video: Path) -> bool:
    proc = sh([FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries",
               "stream=codec_type", "-of", "csv=p=0", str(video)])
    return "audio" in proc.stdout


def build_context(
    data_dir: Path, models_dir: Path, key_dir: Path | None = None
) -> tuple[AppContext, ThreadPoolExecutor]:
    conn = db.connect(data_dir / "data.db")
    # 门禁的代码是 HEAD、库是开发者此刻那份副本，两者的 schema 天生会错开一个提交
    # （桌面端只在 `service_app` 启动时迁移，所以库里可能还停在上一版）。不补这一刀，
    # 新加的列在门禁里恒读不到——被测的功能整条静默旁路，报表照样全绿。
    db.migrate(conn)
    # 隔离副本只带库，密钥文件留在真实数据目录：库里的引擎 api_key 是密文
    # （`enc:v1:…`），连接不绑 codec 时 `config.load` 直接抛
    # 「连接未绑定 secrets.key」——首跑（2026-12-05）就是这么炸在开跑第 30 秒的。
    # create=False：门禁只读，绝不替开发者生成一把解不开旧数据的新钥匙。
    secrets_infra.attach(conn, key_dir or data_dir, create=False)
    settings = config.load(conn)
    store = jobs_mod.JobStore(conn, metrics_path=metrics.metrics_path(data_dir))
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="verify")
    ctx = AppContext(
        conn=conn, settings=settings, notifier=Notifier(lambda _m: None),
        executor=executor, job_store=store,
        analysis_runtime=AnalysisRuntime(settings, models_dir),
        work_dir=data_dir / "cache" / "analysis", data_dir=data_dir,
    )
    return ctx, executor


def wait_job(store: jobs_mod.JobStore, job_id: str, timeout_s: float) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        job = store.get(job_id)
        if job and job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.5)
    return {"status": "timeout", "error": f">{timeout_s}s"}


def _same_drive_temp(prefix: str) -> Path:
    """临时目录必须与仓库同盘。

    跨盘时 os.path.relpath 给不出相对路径，ass 滤镜的盘符冒号转义随之失效
    （实测 ffmpeg 把路径当 original_size 解析而整段渲染失败）。
    """
    for base in (REPO, Path(tempfile.gettempdir())):
        try:
            target = Path(tempfile.mkdtemp(prefix=f"{prefix}_", dir=str(base)))
        except OSError:
            continue
        if target.exists():
            return target
    raise RuntimeError("无法创建临时目录")


def _mode_table_drift() -> list[str]:
    """门禁手上的模式表必须与生产清单逐名对上，返回不一致的说明列表。

    `ALL_MODES`/`EXPECT_NARRATION` 现在由 `SUPPORTED_MODES` 与 `expected_copy_source`
    构造，这道核对对它们是恒等式——留着是因为「改回手抄表」真的发生过，恒等式一旦被手抄
    替掉必须当场红，而不是等下一个新模式漂出去。`pipeline.MODE_LABELS` 是真手抄：忘登记
    标签时 `build_plan` 会抛"模式暂未支持"，但报表得先认得出那一档。宁可开跑前就红，
    也不要一份过期预期表把 Task 10 的出口判据变成假绿。
    """
    authoritative = set(narration_api.SUPPORTED_MODES)
    problems: list[str] = []
    for name, table in (
        ("ALL_MODES", ALL_MODES),
        ("EXPECT_NARRATION", EXPECT_NARRATION),
        # MODE_LABELS 是渲染兼容面：合并退役的模式（highlight_cut）保留标签供旧方案
        # 出片，标签集 ⊇ 入口集是合法态（2026-10-27 审计修复契约），只查缺不查多
        ("pipeline.MODE_LABELS", None),
    ):
        if table is None:
            missing = authoritative - set(narration_pipeline.MODE_LABELS)
            if missing:
                problems.append(
                    f"{name} 与 SUPPORTED_MODES 不一致：缺 {sorted(missing)}"
                )
            continue
        missing = authoritative - set(table)
        extra = set(table) - authoritative
        if missing or extra:
            problems.append(
                f"{name} 与 SUPPORTED_MODES 不一致："
                + (f"缺 {sorted(missing)}" if missing else "")
                + ("、" if missing and extra else "")
                + (f"多出 {sorted(extra)}" if extra else "")
            )
    return problems


def _check_ducking(
    mode: str, captured: list[dict[str, Any]], film: Path | None = None
) -> tuple[list[str], dict[str, Any]]:
    """语音避让（业主立案④「解说与原声同音量叠放」）的段级判据。

    三道一起才成立：
    · 编排道——设计上"全程压底"的模式（`ALL_DUCKED_MODES`）不允许有原声直通段。业主立案④
      的原话形状就是"解说与原声同音量叠放"，而那是 timeline 段标记层面的问题：命令与声学
      两条道都只查"已经混音的段"，一段压根没进混音分支的直通段从它们眼里是漏掉的。
    · 命令道——每个 narration/ducked 段的滤镜串必须带 `volume=<encoder 声明值>`，即"声明的
      音量真的写进了那条命令"。音量常量在 encoder 只定义一次、这里按名字读，所以它抓的是
      滤镜少没少，而不是数值对不对——变异实测把 ducked 音量改成 1.0 时这一道照样绿，
      那种失效只有声学道抓得住。
    · 声学道——每段量四个真数：该段自己的 TTS 干音 N、同一份干音**过完段级天花板**之后的
      N′（`_limiter_probe_filters` 那一遍，只用于把「引擎出厂电平变响」单独上账）、混音
      产物 M、以及按声明（`volume=` / `atempo=` 从生产滤镜里读）把整条音频链重跑一遍的
      E（`_declared_mix_lufs`）。压底按声明生效时 M−E 应当落在 ±`DUCK_RESIDUAL_TOL_DB`
      内；实测与它的差超过容差就是压底没照声明做事。只查命令不够：volume= 写了但挂错链路、
      amix 又偷偷归一化，都是听得见的事故、看不见的红。E 必须过整链、不能拿 N′+原声功率
      相加估：侧链与 amix 之后的天花板都随床的档位变（8% 时合计 0.2 dB，25% 时 3.4 dB）。

    量不到一律算红、不算通过：段文件、干音、源窗口与干音的天花板探针遍都在本次渲染摸得着
    的地方，读不到就是判据覆盖为 0——那正是本门禁历史上「零值空转通过」的形状。探针遍量不到
    尤其不许退回"拿没过限幅的干音算"，那等于把响引擎那一档永远判不出来。

    **混音段从哪量**：只能量**段产物**。成片不行——Phase C 的 `loudnorm` 是整片归一，
    2026-12-09 实测整片被抬高约 3.0 dB（8 段残差齐刷刷 +3.0），而声明链探针量的是归一
    之前的电平，两者差一个整片增益，逐段残差就全成了假红。所以门禁自己把
    `DRAMACLIP_KEEP_EXPORT_SEGMENTS=1` 打开（生产默认仍清段文件），段文件读不到就直接
    判红并说明原因——不许拿成片窗口凑一个看着像结论的数。
    """
    allowed_volumes = {
        "narration": {encoder._NARRATION_BED_VOLUME},
        "ducked": {
            encoder._DUCKED_BED_VOLUME,
            encoder._DIALOGUE_BED_VOLUME,
            encoder._KEY_DIALOGUE_BED_VOLUME,
        },
    }
    failures: list[str] = []
    passthrough = [c for c in captured if c["audio"] == "original"]
    if mode in ALL_DUCKED_MODES and passthrough:
        failures.append(
            f"{mode}: 设计上全程压底，却有 {len(passthrough)}/{len(captured)} 段"
            "原声直通（audio=original，不走混音分支）—— 立案④的残留形状"
        )
    mixed = [c for c in captured if c["mixed"] and c["has_tts_input"]]
    residuals: list[float] = []
    limiter_cuts: list[float] = []
    for record in mixed:
        segment = Path(str(record["out_path"]))
        audio_role = str(record["audio"])
        # 压底音量按段定（有台词的衬底段抬到 25%，判据见 bed_level），所以门禁读**滤镜里
        # 真正写下的那个数**去算预测响度，只拿常量白名单核它有没有落在允许的档上。
        declared = _declared_bed_volume(record["filter_complex"])
        if declared is None:
            failures.append(
                f"{mode}: 段 {segment.name}（角色 {audio_role}）滤镜里没有 volume= —— "
                "压底参数没落地"
            )
            continue
        if audio_role in allowed_volumes and declared not in allowed_volumes[audio_role]:
            failures.append(
                f"{mode}: 段 {segment.name}（角色 {audio_role}）压底音量 {declared} "
                f"不在允许档 {sorted(allowed_volumes[audio_role])} 里 —— 分档判据越界"
            )
        dry = Path(str(record["tts_path"]))
        source = Path(str(record["source"]))
        if not segment.is_file():
            failures.append(
                f"{mode}: 段 {segment.name} 不在盘上 —— 压底判据只能量段产物（成片已过"
                " Phase C 整片归一，绝对电平与声明链不可比）。门禁本应保留段文件，"
                "跑到这里说明保留没生效（DRAMACLIP_KEEP_EXPORT_SEGMENTS）"
            )
            continue
        if not dry.is_file() or not source.is_file():
            failures.append(f"{mode}: 量不到压底（{segment.name} / {dry.name} /"
                            f" {source.name} 有不在的）")
            continue
        voiced, _ = ebur128(segment)
        dry_lufs, _ = ebur128(dry)
        bed_lufs = source_window_lufs(source, float(record["start"]), float(record["end"]))
        if voiced is None or dry_lufs is None or bed_lufs is None:
            failures.append(f"{mode}: {segment.name} 三处响度没量齐（段={voiced}"
                            f" 干音={dry_lufs} 源窗口={bed_lufs}），压底判据本轮不可信")
            continue
        # 干音再过一遍生产天花板：预测混音段响度要用的是限幅**之后**的那一份
        limited_lufs, _ = ebur128(dry, pre_filters=_limiter_probe_filters())
        if limited_lufs is None:
            failures.append(
                f"{mode}: {segment.name} 的干音没过成天花板探针（实测 {limited_lufs}）——"
                "限幅那一级的削底量不出来，不许退回按干音原样预测"
            )
            continue
        limiter_cut = limited_lufs - dry_lufs
        limiter_cuts.append(limiter_cut)
        # 预测值按**声明**把整条音频链重跑一遍：`volume` / `atempo` 从生产自己的
        # `filter_complex` 里读，`aformat` / 侧链 / `amix=normalize=0` / 天花板逐字复用
        # encoder 的构造。旧算式（干音过天花板 + 原声按 20lg v 功率相加）少掉的那两级都
        # 随床的档位变：侧链的压深随床有多响而变；amix 之后的天花板在床抬响以后给整段
        # 多削一档。8% 时两级合计只值 0.2 dB，所以旧算式看起来一直对；抬到 25% 实测残差
        # −3.4 dB，够把每一段有台词的段都判成"压底没生效"。
        expected = _declared_mix_lufs(
            source,
            dry,
            start=float(record["start"]),
            end=float(record["end"]),
            volume=str(declared),
            filter_complex=str(record["filter_complex"]),
        )
        if expected is None:
            failures.append(
                f"{mode}: {segment.name} 的声明链（volume={declared}）没过成探针 —— "
                "整链那一级的响度量不出来，不许退回按干音 + 原声功率相加估计"
            )
            continue
        residuals.append(voiced - expected)
        if abs(residuals[-1]) > DUCK_RESIDUAL_TOL_DB:
            # 不拿方向当诊断写进结论：正残差实测是压底失效（+8.83…+9.91），但负残差还有
            # amix 偷偷归一化、探针与生产滤镜不一致两种形状——都是听得见的事故，区分它们
            # 要看的不是符号而是 `duck_residuals` 逐段值（全体一致 = 命令级问题，个别段
            # 炸开 = 素材级）。这里只负责把"偏离了声明"报出来。
            failures.append(
                f"{mode}: 段 {segment.name}（角色 {audio_role}，压底 {declared}）实测响度与"
                f"「按声明重跑整链」探针差 {residuals[-1]:+.2f} dB（容差 "
                f"±{DUCK_RESIDUAL_TOL_DB} dB）—— 压底没照声明做事"
            )
    if mixed and not residuals:
        failures.append(f"{mode}: {len(mixed)} 段混音一段都没量到 —— 本行压底结论无效")
    worst = max(residuals, key=abs) if residuals else None
    worst_cut = min(limiter_cuts) if limiter_cuts else None
    return failures, {
        "duck_segments": len(mixed),
        "duck_measured": len(residuals),
        "duck_residuals": [round(r, 2) for r in residuals],
        "duck_max_residual_db": None if worst is None else round(worst, 2),
        # 削底幅度单独上账：残差按 N′ 算之后就"应该恒等于零"，引擎出厂电平变响这件事
        # 只剩这一列看得见（#36 的探针读数，基线按 `duck_worst_limiter_db` 跟它的漂移）。
        "duck_limiter_cuts": [round(c, 2) for c in limiter_cuts],
        "duck_worst_limiter_db": None if worst_cut is None else round(worst_cut, 2),
    }


def _check_source_fit(
    mode: str, captured: list[dict[str, Any]]
) -> tuple[list[str], dict[str, Any]]:
    """每段真正下发的源窗口必须落在它自己那份素材里（业主立案③的尾巴）。

    编排层写「源长 + 5s」的预算、回填把段尾改成 `start + 实测音频时长`，两处都可能把
    窗口排出素材末尾。`pipeline` 出方案时拦一道，但那里读的是 plan；这里读的是**渲染
    层收到的那条命令**（`-ss`/`-to` 都在 `-i` 之前，都是源时间），窗口在管道里被谁又
    改过一次，只有这里看得见。

    源长取本次真的拿去切的那个文件，由 ffprobe 现量：库里存的时长可能与被切的文件
    不是同一份（隔离副本、重新转码过的素材）。真机实测：窗口越过 76.86s 的源末尾时
    ffmpeg 退码 0、产物静默变短（见 `pipeline._assert_within_source` 的注释）——渲染层
    不会替我们报错，所以量不到源长一律算红，不算通过。
    """
    # 容差在 `layout` 里（编排与收口共用同一档）；早先挂在 `pipeline` 上，重构搬走后
    # 门禁这一行就一直在 AttributeError 上——本轮首跑才炸出来。
    tol = narration_layout._SOURCE_FIT_TOL_S
    failures: list[str] = []
    durations: dict[str, float] = {}
    checked = 0
    overruns: list[float] = []
    flush_tails = 0
    for record in captured:
        source = Path(str(record["source"]))
        if str(source) not in durations:
            durations[str(source)] = probe_duration_s(source)
        limit = durations[str(source)]
        if limit <= 0:
            failures.append(
                f"{mode}: 量不到源集 {source.name} 的时长 —— 源窗口判据在它上面覆盖为 0，"
                "不能把「查不了」当「没问题」"
            )
            continue
        checked += 1
        overrun = float(record["end"]) - limit
        overruns.append(overrun)
        if overrun > tol:
            failures.append(
                f"{mode}: 段 {Path(str(record['out_path'])).name} 的画面窗口要播到 "
                f"{float(record['end']):.2f}s，源集 {source.name} 只有 {limit:.2f}s"
                f"（越界 {overrun:.2f}s > 容差 {tol}s）—— 旁白会被从中间掐掉"
            )
        elif abs(overrun) <= tol:
            # 段尾正好等于源末尾：尾部收口把这条挪到过这儿（没有这一格，收口是否真的
            # 在生产路径上跑过，从成片里看不出来）
            flush_tails += 1
    if captured and checked == 0:
        failures.append(f"{mode}: {len(captured)} 段没有一段核上源长 —— 本行源窗口结论无效")
    return failures, {
        "source_fit_checked": checked,
        # 最紧那一段离集尾还剩多少秒（负=越界）：不是 0 起算的"最多越界几秒"，
        # 否则一条都没越界的片子也会报 0.0，和"正好贴着末尾"分不清。
        "source_worst_overrun_s": round(max(overruns), 3) if overruns else None,
        "source_flush_tails": flush_tails,
    }


def _check_duration_reconciliation(
    mode: str, captured: list[dict[str, Any]], film_duration_s: float,
    film: Path | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """成片时长必须等于「各段 Phase A 产物时长之和」（业主立案⑤，裁决＝把上限重定义为规划时长）。

    原先这条是 `duration_s > strategy.max_duration_s`——量的是「成片有没有顶穿 300s」。
    那个数从一开始就管不到立案的病灶（成片 16s～4:46 太**短**），而 300s 的预算在编排层
    已经有人管：`modes/__init__.py` 的 `budget = strategy.max_duration_s - intro`，加上
    `test_cross_episode_arrangement` / `test_modes` 两条 `total <= max_duration_s` 单测。
    门禁拿成片去比预算，等于用一把量错对象的尺子——短到十几秒的片子照样绿。

    换成两侧对账之后，容差得是先从真机量出来的数：
      * `concat -c copy` 的累计漂移 = **0.000s**（bundled ffmpeg 8.1.1，真素材 `1.mp4`
        切 3 / 8 / 20 段、narration 与 original 两条分支混排，Σ段产物 vs 成片逐次为零；
        `-avoid_negative_ts make_zero` 正是历史上 195s→416s 双倍累计那次的补丁）；
      * Phase C `loudnorm` 原地重编码 = **+0.032s**（同一支 20 段片：音频轨 40.427→40.458，
        视频轨不变——AAC 预卷的固定零头，与段数无关）。
    取 0.10s：实测最坏的三倍，又远小于最短一段可交付产物（`jitter._MIN_SEGMENT_S`=0.45s
    是安全切点下限，场景合并下限 2.0s），所以"少拼一段"必然落在容差之外而不是被吃掉。

    两个方向分开报：少一截＝段在 concat 阶段丢了；多一截＝上一轮残留的 `seg_*.mp4` 被
    `sorted(work_dir.glob("seg_*.mp4"))` 一起拼了进来（`export_id` 复用时会发生）。
    """
    failures: list[str] = []
    outputs = [Path(str(record["out_path"])) for record in captured]
    # 段文件在导出成功后会被生产清走（`export_render._cleanup_export_segments` 的
    # 长跑稳定性④：成片已交付，seg_*.mp4 留着没用），只留 sidecar `.sig`。签名里
    # `recorded.duration_s` 是渲染当时量的产物时长——真机依据（2026-12-05 首跑）：
    # 只看磁盘，14 段一段都量不到，本行对账恒判无效。所以先看文件、再退签名。
    per_segment: dict[str, float] = {}
    from_sig = 0
    for path in outputs:
        # 按**整条路径**去重，不按文件名：重试会重复下发同一个路径，那是磁盘上的同一个
        # 文件（加一次才对）；而不同目录下的同名产物是两个文件，加两次才对。
        key = str(path)
        if key in per_segment:
            continue
        existed = path.is_file()
        seconds = segment_recorded_duration(path)
        per_segment[key] = seconds
        if seconds > 0 and not existed:
            from_sig += 1
    measured = [seconds for seconds in per_segment.values() if seconds > 0]
    if not measured:
        # 零覆盖必须自己响：没有产物可加时 Σ=0，拿 0 去对账会得出"成片比规划长了整片"
        # 这种看着像结论的假数。
        return [f"{mode}: {len(outputs)} 段没有一段量到产物时长 —— 本行时长对账无效"], {
            "planned_output_s": None, "planned_segments_measured": 0,
            "duration_vs_planned_s": None,
        }
    unmeasured = [Path(name).name for name, seconds in per_segment.items() if seconds <= 0]
    if unmeasured:
        # `probe_duration_s` 探不到就返回 0：那是一条静默少算的加数，会把"量不到"
        # 演成"段在 concat 阶段丢了"——结论看着成立，来源却是坏的。
        return [(f"{mode}: {len(unmeasured)} 段产物量不到时长（{', '.join(unmeasured[:3])}）"
                 "—— Σ 不可信，时长对账无效")], {
            "planned_output_s": None, "planned_segments_measured": len(measured),
            "duration_vs_planned_s": None,
        }
    planned = round(sum(per_segment.values()), 2)
    drift = round(float(film_duration_s) - planned, 2)
    if drift == 0.0:
        # round 会留下 -0.0：这一列印的是带符号数，"-0.00" 读起来像"少了点什么"。
        drift = 0.0
    # 容差按段数建模：基础 0.10 + 每段 0.06（真机逐段区间实测，见常量注释）。段数取**成片
    # 里实际拼进去的段数**——`filmmap` 有就用它，没有才退回产物数；多拼进去的段正是它要多抓的。
    in_film = len(film_segment_windows(film)) if film is not None else 0
    pieces = in_film or len(measured)
    tol = round(DURATION_RECONCILE_TOL_S + DURATION_PER_SEGMENT_TOL_S * pieces, 2)
    if in_film and in_film != len(measured):
        failures.append(
            f"{mode}: 成片里有 {in_film} 段，生产只记了 {len(measured)} 段产物 —— "
            "有段被拼了进来却没走这次的渲染记账（残留的 seg_*.mp4？）"
        )
    if abs(drift) > tol:
        why = ("段在 concat 阶段丢了" if drift < 0
               else "有多出的段被拼了进去（残留的 seg_*.mp4？）")
        failures.append(
            f"{mode}: 成片 {film_duration_s:.2f}s 对不上规划 {planned:.2f}s"
            f"（{len(measured)} 段产物，差 {drift:+.2f}s > 容差 {tol}s"
            f"＝基础 {DURATION_RECONCILE_TOL_S} + {pieces}×{DURATION_PER_SEGMENT_TOL_S}）"
            f" —— {why}"
        )
    return failures, {
        "planned_output_s": planned,
        "planned_segments_measured": len(measured),
        "duration_from_sig": from_sig,
        "duration_tolerance_s": tol,
        "segments_in_film": in_film,
        "duration_vs_planned_s": drift,
    }


# ---- 基线：同机同素材的渲染管线漂移对比（语义见文件头）----
#
# 容差普遍比硬断言紧一档：基线的职责就是抓"还在规格内、但比上次差了"的慢漂移。
# LUFS 取 1.5 LU：同素材连跑实测 integrated 极差 0.6 LU（最后一块 Summary 的波动，
# 见 loudness.py 退路注释），1.5 给足抽样噪声余量；真峰 1.0 dB、均量 2.0 dB、
# 压底残差 1.5 dB 同理留的是测量噪声而非缺陷空间。冻结帧正常恒 0，按增量 0.5s 判。
_BASELINE_VERSION = 1
_BASELINE_FLOAT_METRICS: dict[str, float] = {
    "integrated_lufs": 1.5,
    "true_peak_dbtp": 1.0,
    "mean_volume_db": 2.0,
    "duck_max_residual_db": 1.5,
    # 干音过段级天花板的削底幅度。修好预测模型之后残差恒等于零，「引擎出厂电平变响」
    # 这件事只剩这一列能报漂移（indextts2 真机 −3.6 dB / kokoro ≈0 dB）。容差取 1.5：
    # 比这两个引擎的真实差小，换电平必报；比同一条 ebur128 量法的自复现抖动（≤0.2）大。
    "duck_worst_limiter_db": 1.5,
    # 音轨比画面短多少秒（正数=尾部没声音）。2026-12-09 那支真机成片差 2.62s 却全绿，
    # 容差取 0.5：正常成片实测差在 0.2s 内（raw_clip 0.04 / 单冲突高密版前身 0.22）。
    "audio_vs_video_s": 0.5,
}
_FREEZE_DRIFT_S = 0.5


def default_baseline_path() -> Path:
    return REPO / "data" / "baseline" / "verify_modes.json"


def load_baseline(path: Path) -> dict[str, Any] | None:
    """读基线文件；不存在/损坏/版本不认都按"没有基线"处理（不挡门禁主流程）。"""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"基线文件读不出来，跳过漂移对比：{path}", file=sys.stderr)
        return None
    if not isinstance(data, dict) or data.get("version") != _BASELINE_VERSION:
        print(f"基线版本不认（删掉重写即可）：{path}", file=sys.stderr)
        return None
    modes = data.get("modes")
    return modes if isinstance(modes, dict) else {}


def baseline_media_name(path: Path) -> str:
    """基线是为哪部素材写的（写基线时落的 `media` 字段）；读不到就返回空串。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("media") or "") if isinstance(data, dict) else ""


def diff_baseline(mode: str, rec: dict[str, Any], base: dict[str, Any] | None) -> list[str]:
    """逐指标对比本次读数与基线；任一侧缺测的指标跳过（缺测不冤枉，宁漏勿假红）。"""
    if not base:
        return []
    drifts: list[str] = []
    for key, tolerance in _BASELINE_FLOAT_METRICS.items():
        now, was = rec.get(key), base.get(key)
        if now is None or was is None:
            continue
        if abs(float(now) - float(was)) > tolerance:
            drifts.append(
                f"{mode}: 基线漂移 {key}：{was} → {now}（容差 {tolerance}）"
                "——规格内慢漂移，查上游是否变了（混音参数/素材/编码器）"
            )
    now_freeze, was_freeze = rec.get("max_freeze_s"), base.get("max_freeze_s")
    if (
        now_freeze is not None
        and was_freeze is not None
        and float(now_freeze) - float(was_freeze) > _FREEZE_DRIFT_S
    ):
            drifts.append(
                f"{mode}: 基线漂移 max_freeze_s：{was_freeze} → {now_freeze}"
                f"（增量容差 {_FREEZE_DRIFT_S}s）——出现了上次没有的静止画面"
            )
    return drifts


def write_baseline(path: Path, media_name: str, rows: list[dict[str, Any]]) -> int:
    """把本次（无失败模式的）管线读数并进基线，返回写入的模式数。已有同模式覆盖。"""
    data: dict[str, Any] = {
        "version": _BASELINE_VERSION,
        "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "media": media_name,
        "modes": {},
    }
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("modes"), dict):
                data["modes"] = existing["modes"]
        except (OSError, ValueError):
            pass  # 损坏基线直接重建
    written = 0
    for rec in rows:
        if rec.get("status") != "completed":
            continue
        readings = {
            key: rec[key]
            for key in (*_BASELINE_FLOAT_METRICS, "max_freeze_s")
            if rec.get(key) is not None
        }
        if not readings:
            continue
        data["modes"][str(rec["mode"])] = readings
        written += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return written


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--media",
        required=True,
        help="短剧素材目录（每集一个视频）。不给默认值：素材在哪是每台机器自己的事，"
        "写死一个路径换台机器就成假「环境未就绪」（nightly 由仓库变量注入）",
    )
    ap.add_argument("--modes", default="full_narration", help="逗号分隔，或 all")
    ap.add_argument(
        "--include-templates", action="store_true",
        help="--modes all 时把内置模板卡与未归档用户模板也纳入真机门禁（模板 id 经 API 受理）",
    )
    ap.add_argument("--out", default="")
    ap.add_argument("--job-timeout", type=float, default=1800.0)
    ap.add_argument(
        "--require-cross-episode",
        action="store_true",
        help="每部成片必须真的用到 ≥2 集素材（P-2a 定案做真跨集；默认只记录不判）",
    )
    ap.add_argument(
        "--baseline",
        default=str(default_baseline_path()),
        help="漂移对比基线文件（默认 data/baseline/verify_modes.json）",
    )
    ap.add_argument(
        "--write-baseline",
        action="store_true",
        help="跑完把无失败模式的管线读数写进基线（应取自全绿跑）",
    )
    ap.add_argument(
        "--no-baseline",
        action="store_true",
        help="跳过漂移对比（首次跑还没基线时不必加：无基线文件自动跳过）",
    )
    ap.add_argument(
        "--quality-gate",
        action="store_true",
        help="跑真机门禁前离线快跑质量黄金集（tools/quality_eval.py --check）：量化漂移先于规格门禁被拦，"
        "fail 退 1 不进真机（几秒 vs 15-25 分钟）",
    )
    ap.add_argument(
        "--fixtures",
        default=str(REPO / "service" / "review_fixtures"),
        help="质量黄金集标注样本目录（--quality-gate 消费；缺省 review_fixtures）",
    )
    ap.add_argument(
        "--drop-segments",
        action="store_true",
        help="跑完让生产照常删 seg_*.mp4（默认**保留**：压底判据只能量段产物，成片已过 "
        "Phase C 整片归一，绝对电平与声明链不可比）",
    )
    args = ap.parse_args()

    # 离线质量门禁（B3-13）：量化指标漂移先于真机规格门禁——几秒跑完，
    # 超阈退 1 不进 15-25 分钟真机（同 verify_modes 的「环境问题 vs 产品问题」两档纪律）。
    if args.quality_gate:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "quality_eval", REPO / "service" / "tools" / "quality_eval.py"
        )
        if spec is None or spec.loader is None:
            print("质量门禁不可用：找不到 service/tools/quality_eval.py", file=sys.stderr)
            return 2
        quality_eval = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(quality_eval)
        print(f"质量黄金集门禁：{args.fixtures}（离线快跑，漂移阈值见 tools/quality_eval.py）")
        rc = quality_eval.run_cli(["--fixtures", args.fixtures, "--check"])
        if rc != 0:
            print(
                "质量门禁未过（量化指标漂移超阈值）——先查上游（模型/阈值/夹具）再谈真机规格，"
                "退 1 不进 15-25 分钟真机门禁",
                file=sys.stderr,
            )
            return 1

    modes = ALL_MODES if args.modes == "all" else [m.strip() for m in args.modes.split(",")]
    unknown = [
        mode
        for mode in modes
        if mode not in EXPECT_NARRATION
        and not (args.include_templates and mode.startswith("t_"))
    ]
    if unknown:
        # 陌生模式名以前会走 `.get(mode, "many")` 的默认预期，报表上就是一条从没被任何判据看过的"绿"。
        print(
            f"模式名不存在：{', '.join(unknown)}（可用：{', '.join(ALL_MODES)}）",
            file=sys.stderr,
        )
        return 2
    for exe in (FFMPEG, FFPROBE):
        if not Path(exe).is_file():
            print(f"缺少可执行文件：{exe}（随包 resources/ffmpeg/ 缺失，请重新安装或补齐）", file=sys.stderr)
            return 2
    # 模式表核对排在干活的核对之前（连临时目录都不建）：表都过期了，跑出来的绿是假绿。
    drift = _mode_table_drift()
    if drift:
        for line in drift:
            print(f"门禁不可信：{line}", file=sys.stderr)
        print("先修门禁里的模式清单，再谈产品结论", file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else _same_drive_temp("tmp_dc-verify")
    out_dir.mkdir(parents=True, exist_ok=True)

    src_db = REPO / "data" / "data.db"
    if not src_db.is_file():
        print("缺少 data/data.db，无法复用已完成的分析结果", file=sys.stderr)
        return 2
    work = _same_drive_temp("tmp_dc-verify-data")
    # 快照走 sqlite 备份 API，不再 `copy2` 主库 + `-wal` + `-shm` 三个文件。
    # 真机依据：此刻库里全部内容都在 WAL 里（只复制主文件的副本实测 `projects=0`、
    # `episodes=0`，带上 `-wal` 才看得见），而"这一份到底带没带上 WAL"取决于三个文件
    # 各自的复制瞬时——开发者的桌面应用此刻正在写这个库（WAL 常驻上百 KB）。门禁就在这
    # 上面踩过一次：副本读成空库，然后以「库里没有项目」退出 2，一次十几分钟的回归白跑。
    # 备份 API 是在一把读锁下按页拷出的单个时间点，不存在"两个文件互相矛盾"这种状态；
    # 源以 `mode=ro` 打开，我们连把写回落到开发者真库上的能力都没有。
    src_conn = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
    try:
        src_conn.backup(sqlite3.connect(work / "data.db"))
    finally:
        src_conn.close()
    # 隔离副本光有 data.db 不够：模型和 TTS 运行环境都按 <data_dir>/… 拼路径
    # （`_generate_one` 取 models，`tts_runtime` 取 runtimes/tts-venv），少联一个就是
    # "TTS 静默全批失败"或"运行环境未就绪"。用目录联接（mklink /J）而非符号链接：
    # 后者在 Windows 需要管理员特权。真没装过那一层（例如只用云端 TTS）就跳过，
    # 让预检去说"未就绪"，而不是门禁替它编一个环境问题。
    data_root = (REPO / "data").resolve()
    link = work / "models"
    for subdir in ("models", "runtimes"):
        origin = data_root / subdir
        if not origin.is_dir():
            continue
        target = work / subdir
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(target), str(origin)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        ).returncode == 0
        if not made and not target.exists():
            print(f"无法建立 {subdir} 联接，TTS 读不到模型：{origin} -> {target}", file=sys.stderr)
            return 2
    # 数据根必须同时告诉**进程级**的解析器：TTS 引擎找隔离 venv 走的是
    # `paths.resolve_data_dir()`（读这个环境变量），不是 AppContext 里那个 data_dir。
    # 不设它，上面联好的 runtimes 联接没人读，配了 indextts2/cosyvoice 的机器上
    # 门禁一律判「未装运行环境」而以退出码 2 收场——桌面端启动服务时也设了这个变量。
    os.environ["DRAMACLIP_DATA_DIR"] = str(work)
    # 段产物**默认保留**：压底判据量的是"声明链 vs 实际混音"，两者都必须在 Phase C
    # 整片归一之前。成片已被 loudnorm 抬高整片增益（真机 +3.0 dB），拿成片窗口量出来
    # 的残差是齐刷刷的假红。`--drop-segments` 只是给"我知道这次不查压底"的人开的口子。
    if not args.drop_segments:
        os.environ["DRAMACLIP_KEEP_EXPORT_SEGMENTS"] = "1"

    media = Path(args.media)
    if not media.is_dir():
        print(f"素材目录不存在：{media}", file=sys.stderr)
        return 2

    try:
        ctx, executor = build_context(work, link, data_root)
    except secrets_infra.SecretStorageError as exc:
        # 密钥缺失/损坏是环境问题（运维补 secrets.key），不是产品红。
        print(f"预检失败：{exc}，环境未就绪", file=sys.stderr)
        return 2
    # 预检：先确认 TTS 真能出声，否则后面所有"零旁白"都可能是脚手架问题而不是产品缺陷。
    # 音色按生产侧同一口径取（`tts.voice.<engine>` 优先，兼容只存全局 `tts.voice` 的旧库）：
    # 写死 "zf_001" 只有 kokoro 认——配 indextts2/cosyvoice 的机器上它把参考音频路径该坐的
    # 位子塞了个音色名，环境明明就绪也报退出码 2。
    engine_name = str(ctx.settings.get("tts.engine", "edge"))
    probe_voice = (
        str(ctx.settings.get(f"tts.voice.{engine_name}") or "").strip()
        or str(ctx.settings.get("tts.voice") or "").strip()
    )
    try:
        probe_engine = create_tts(engine_name, link)
        sample = probe_engine.synthesize("预检", probe_voice, work / "preflight.mp3")
        if not sample.is_file() or sample.stat().st_size == 0:
            print("预检失败：TTS 未产出音频，环境未就绪", file=sys.stderr)
            return 2
    except Exception as exc:  # noqa: BLE001 - 预检就是要吞下一切环境问题
        print(f"预检失败：TTS 不可用（{type(exc).__name__}: {exc}），环境未就绪", file=sys.stderr)
        return 2
    print(f"预检通过：TTS={engine_name} 可出声")
    # 预检 LLM（与上面 TTS 预检同构，同为"环境未就绪"= 退出码 2）。
    # P-1.5 之后解说文案只有 LLM 一条路：copywriter 未配置就抛，不再有模板兜底。
    # 少了这道预检，"七个解说模式全红"会被读成产品崩了，而真实原因可能只是没配模型——
    # 那是运维要修的环境问题，不是研发要查的回归。
    llm_config = LlmConfig.from_settings(ctx.settings)
    if not llm_config.configured:
        print("预检失败：LLM 未配置（llm.base_url/llm.model）——"
              "P-1.5 后解说文案不降级，七个解说模式必然全红，先在「引擎」页配置文本模型",
              file=sys.stderr)
        return 2
    try:
        took = LlmClient(llm_config, timeout_s=30.0).ping()
    except Exception as exc:  # noqa: BLE001 - 预检就是要吞下一切环境问题
        print(f"预检失败：LLM 不可达（{type(exc).__name__}: {exc}），环境未就绪",
              file=sys.stderr)
        return 2
    print(f"预检通过：LLM={llm_config.model} 往返 {took:.2f}s")
    if args.include_templates:
        cards = mode_templates.card_ids(ctx.settings)
        if args.modes == "all":
            for card_id in cards:
                if card_id not in modes:
                    modes.append(card_id)
        bad_templates = [m for m in modes if m not in EXPECT_NARRATION and m not in cards]
        if bad_templates:
            print(f"未知模板：{', '.join(bad_templates)}", file=sys.stderr)
            return 2
    # 挂上 Phase C 的告警计数（只报数不断言，理由见 LOUDNESS_WARNS 的定义处）。
    # 渲染跑在本进程的 executor 线程里，模块 logger 是同一个，挂一次即可覆盖全部模式。
    logging.getLogger(_LOUDNESS_LOGGER).addHandler(LOUDNESS_WARNS)
    project = ctx.conn.execute("select id from projects limit 1").fetchone()
    if project is None:
        print("库里没有项目", file=sys.stderr)
        return 2
    project_id = str(project[0])
    done = ctx.conn.execute(
        "select count(*) from episodes where status='done'"
    ).fetchone()[0]
    print(f"项目 {project_id[:8]} · 已分析 {done} 集 · 素材 {media.name} · 隔离副本 {work.name}")
    # 响度规格读设置（与 Phase C 同一个访问器，两边不可能各漂各的），一次解析全程复用。
    loudness_target = loudness.LoudnessTarget.from_settings(ctx.settings)
    print(f"响度规格：目标 {loudness_target.integrated_lufs:.1f} LUFS"
          f" ± {LOUDNESS_TOLERANCE_LU} LU · 真峰门限 "
          f"{loudness_target.true_peak_dbtp + loudness._TP_GATE_MARGIN_DB:.2f} dBTP"
          f"（目标 {loudness_target.true_peak_dbtp:.1f} + "
          f"{loudness._TP_GATE_MARGIN_DB} dB 余量，取自设置页）")
    print(f"待跑模式：{', '.join(modes)}\n")

    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    for mode in modes:
        base_mode = mode_templates.base_of(mode, ctx.settings)
        CAPTURED.clear()
        warns_before = LOUDNESS_WARNS.count
        router = Router()
        narration_api.register(router, ctx)
        export_api.register(router, ctx)
        started = time.time()
        resp = router.dispatch(RpcRequest(id=mode, method="narration.plan_variants",
                                          params={"project_id": project_id, "modes": [mode], "k": 1}))
        if resp.error is not None:
            failures.append(f"{mode}: RPC 失败 {resp.error.message}")
            rows.append({"mode": mode, "status": "rpc-error", "error": resp.error.message})
            continue
        plan_job = wait_job(ctx.job_store, str(resp.result["job_id"]), args.job_timeout)
        if plan_job["status"] != "completed":
            failures.append(f"{mode}: 规划失败（{plan_job['status']} · {plan_job.get('error')}）")
            rows.append({"mode": mode, "status": "plan-error", "error": plan_job.get("error")})
            continue
        plan_row = ctx.conn.execute(
            "SELECT id FROM narration_plans WHERE project_id = ? AND narration_mode = ?"
            " ORDER BY created_at DESC LIMIT 1", (project_id, mode)
        ).fetchone()
        resp = router.dispatch(RpcRequest(id=mode, method="export.submit",
                                          params={"plan_ids": [plan_row[0]]}))
        if resp.error is not None:
            failures.append(f"{mode}: submit 失败 {resp.error.message}")
            rows.append({"mode": mode, "status": "submit-error", "error": resp.error.message})
            continue
        job = wait_job(ctx.job_store, str(resp.result["exports"][0]["job_id"]), args.job_timeout)
        rec: dict[str, Any] = {"mode": mode, "status": job["status"],
                               "elapsed_s": round(time.time() - started, 1),
                               "loudness_retry_hints": LOUDNESS_WARNS.count - warns_before}
        if job["status"] != "completed":
            rec["error"] = job.get("error")
            failures.append(f"{mode}: 任务未完成（{job['status']} · {job.get('error')}）")
            # Phase C 现在会**硬失败**整条导出（LoudnessError）：打不到响度规格的片子不许交付。
            # 这是设计意图，不是门禁要绕开的麻烦——点出来是为了防止下一个人
            # 拿"放宽容差"当修法（放宽只是把超规格的片子放出去）。
            if any(word in str(job.get("error") or "")
                   for word in ("响度", "真峰值", "没有音轨")):
                failures.append(f"{mode}: ↑ 疑似 Phase C 响度硬失败——这是真发现，"
                                "查上游混音/素材热度，不要靠放宽门禁容差绕过")
            rows.append(rec)
            continue

        row = ctx.conn.execute(
            "select output_path, narration_plan_id, narration_mode from export_jobs"
            " where status='completed' order by created_at desc limit 1").fetchone()
        if row is None or not row[0]:
            failures.append(f"{mode}: 没有成品记录")
            rows.append(rec)
            continue
        # 这条查询取的是"最新一条已完成出片记录"，不带模式条件。对不上就说明量到的
        # 是别的模式的片子——那么本行所有实测（含响度与 planner）都在描述错误的对象，
        # 必须当场红，不能拿它下结论。
        if str(row[2]) != mode:
            failures.append(f"{mode}: 取到的成品记录属于 {row[2]}——本行结果不可信，"
                            "先修门禁的成品定位再下结论")
            rows.append(rec)
            continue
        clip = Path(str(row[0]))
        plan_row = ctx.conn.execute("select plan_data from narration_plans where id=?",
                                    (row[1],)).fetchone()
        plan = json.loads(str(plan_row[0])) if plan_row else {}
        timeline = plan.get("timeline", [])
        texts = plan.get("narration_texts", [])
        roles: dict[str, int] = {}
        for seg in timeline:
            role = str(seg.get("audio", "?"))
            roles[role] = roles.get(role, 0) + 1
        tts_ok = sum(1 for t in texts
                     if t.get("audio_path") and Path(str(t["audio_path"])).is_file()
                     and Path(str(t["audio_path"])).stat().st_size > 0)
        # 跨集度只在这一处定义：时间轴上的不重复集数。业主对这条的定案是"不做强制守卫"
        # （不拿它判红），所以默认走记录——但记录也得有个唯一来源，否则"看起来跨集了"这种
        # 印象会被当成事实。真机实测（2026-09-19）：full_narration 8 段跨 2 集、
        # intro_narration 60 段跨 2 集、短片 3 段只用 1 集——开关管的就是最后那种。
        episodes_used = len({str(s.get("episode_id")) for s in timeline
                             if s.get("episode_id")})
        # 量一次取两值：ebur128 每跑一遍就要把整片音频解码一次。
        integrated, true_peak = ebur128(clip)
        rec.update({
            "clip": clip.name, "size_mb": round(clip.stat().st_size / 1e6, 1),
            "duration_s": round(probe_duration_s(clip), 2),
            "has_audio": has_audio_stream(clip),
            "mean_volume_db": mean_volume_db(clip),
            "integrated_lufs": integrated,
            "true_peak_dbtp": true_peak,
            "max_freeze_s": round(max_freeze_s(clip), 2),
            # 音轨有没有铺到画面末尾（正数=尾部没声音）。只有观测、暂不判红：
            # 定数要等第二支真实成片量到再定，先让这一列进 summary 与基线。
            "audio_vs_video_s": audio_vs_video_s(clip),
            "planner": plan.get("planner"),
            "segments": len(timeline),
            "episodes_used": episodes_used,
            "audio_roles": roles,
            "narration_texts": len(texts),
            "tts_files_ok": tts_ok,
            "segments_captured": len(CAPTURED),
            "segments_with_tts": sum(1 for c in CAPTURED if c["has_tts_input"]),
            "segments_mixed": sum(1 for c in CAPTURED if c["mixed"]),
            "tts_files_missing": sum(1 for c in CAPTURED
                                      if c["tts_path"] and not Path(c["tts_path"]).is_file()),
            "tts_files_empty": sum(1 for c in CAPTURED
                                   if c["tts_path"] and Path(c["tts_path"]).is_file()
                                   and Path(c["tts_path"]).stat().st_size == 0),
        })

        # 断言
        # 插桩自身要先可信：抓到 0 段时，下面所有"该有旁白"的断言都会空转通过
        if rec["segments_captured"] != rec["segments"]:
            failures.append(f"{mode}: 插桩只覆盖 {rec['segments_captured']}/{rec['segments']} 段"
                            "——本行结果不可信，先修门禁再下结论")
        if not rec["has_audio"]:
            failures.append(f"{mode}: 成片无音轨")
        # 文案来源：P-1.5 之后解说模式必须是 LLM 成稿，"rule" 说明它还在走模板
        # 或编剧链根本没接上（copywriter 无兜底，接上了就不会退回 rule）。
        # 判据从 expected_copy_source 取——highlight_cut 在此由构造获得 "rule"，
        # 不再靠 .get 默认值兜（手抄表漏登记它的漂移实证）。
        expected_planner = narration_api.expected_copy_source(base_mode)
        if rec["planner"] != expected_planner:
            failures.append(f"{mode}: 文案来源 planner={rec['planner']}，预期 {expected_planner}"
                            "（说明该模式仍在走模板或剧本链没接上）")
        # 响度窗口：Phase C 收口的是整片 R128 integrated，量的是**最终成片**（靠真峰重试
        # 过门的片子照样合格——那是合法路径，不该要求首遍必过）。
        # 目标值读设置而不是写死 −14：这个数进设置页就是为了让用户能改，门禁跟着改。
        got_lufs = rec["integrated_lufs"]
        if got_lufs is None:
            # 没测出来必须响：一条"读得到 None 也算过"的断言就是本门禁历史上那次假绿的形状。
            failures.append(f"{mode}: ebur128 未测出 integrated 响度（门禁本身不可信，先修测量）")
        elif abs(got_lufs - loudness_target.integrated_lufs) > LOUDNESS_TOLERANCE_LU:
            failures.append(
                f"{mode}: 响度 {got_lufs:.1f} LUFS 偏离目标 "
                f"{loudness_target.integrated_lufs:.1f} 超过 {LOUDNESS_TOLERANCE_LU} LU"
            )
        # 真峰值门限与 Phase C 的复核门限同构（目标 + 同一个余量常量，直接从生产模块读，
        # 两边不可能各漂各的）。九部真成片实测 −3.77…−2.17 dBTP 对门限 −1.0，余量 ≥ 1.17 dB；
        # 同一部片子 ebur128 的真峰比 loudnorm 自报低 0.01 dB，量法差不会把绿片判红。
        # 不设"Phase C 之前"的真峰断言：original-only 段带着源素材自身的热度
        # （仓里 raw_clip 实测整片 +2.98 dBTP），限幅器有意不碰它，由 Phase C 的门限与重试负责。
        got_peak = rec["true_peak_dbtp"]
        peak_gate = loudness_target.true_peak_dbtp + loudness._TP_GATE_MARGIN_DB
        if got_peak is None:
            failures.append(f"{mode}: ebur128 未测出真峰值（门禁本身不可信，先修测量）")
        elif got_peak > peak_gate:
            failures.append(
                f"{mode}: 真峰值 {got_peak:.2f} dBTP 超门限 {peak_gate:.2f}"
                f"（目标 {loudness_target.true_peak_dbtp:.1f} dBTP + "
                f"{loudness._TP_GATE_MARGIN_DB} dB 余量）——削顶是听得见的失真，不许交付"
            )
        # mean_volume 保留：它防的是"整条音轨没声"（静音片实测 −70.0 LUFS 也够响度窗口判红，
        # 但两条判据量的是不同东西，多一层保险不亏）。
        if rec["mean_volume_db"] is None or rec["mean_volume_db"] < MIN_MEAN_VOLUME_DB:
            failures.append(f"{mode}: 近乎静音（mean_volume={rec['mean_volume_db']} dB）")
        if rec["duration_s"] <= 0:
            failures.append(f"{mode}: 成片时长为 0")
        # 曾经这里是一条 `duration_s > strategy.max_duration_s`。业主立案⑤的裁决是
        # 「不修，把上限重定义为规划时长」：300s 那条量的是"有没有顶穿预算"，而立案的病灶
        # 是成片短到十几秒——量错对象；预算本身在编排层有人守（modes 的 budget + 两条单测）。
        # 现在量的是"交出来的这一条，是不是规划的那一条"，见 `_check_duration_reconciliation`。
        # 不在此 enforce 最小时长：超短悬念版本就该十几秒、金句流随句数浮动，
        # 每模式的目标区间是产品参数（生产线默认值），门禁不该发明它。
        if rec["max_freeze_s"] >= MAX_FREEZE_S:
            failures.append(f"{mode}: 存在 {rec['max_freeze_s']}s 冻结画面")
        wants_tts = sum(1 for c in CAPTURED if c["audio"] in ("narration", "ducked"))
        expected = EXPECT_NARRATION[base_mode]
        if expected == "none":
            if wants_tts or rec["segments_mixed"]:
                failures.append(f"{mode}: 该模式设计上无旁白，却混入 {wants_tts} 段")
        else:
            planned = sum(v for k, v in roles.items() if k in ("narration", "ducked"))
            floor = 1 if expected == "one" else 2
            if planned < floor:
                failures.append(
                    f"{mode}: 预期至少 {floor} 段旁白，编排里只有 {planned} 段（角色={roles}）"
                )
            elif rec["segments_with_tts"] == 0:
                failures.append(
                    f"{mode}: 应有 {planned} 段旁白，实际混入 0 段 —— "
                    f"TTS 产出 {rec['tts_files_ok']}/{rec['narration_texts']} 个可用音频文件"
                    + ("（TTS 未出声，属环境问题）" if rec["tts_files_ok"] == 0
                       else "（TTS 出了音频却没接到段上，属管道断链）"))
            elif rec["segments_with_tts"] != wants_tts:
                failures.append(f"{mode}: {wants_tts} 段该有旁白，实际 {rec['segments_with_tts']} 段拿到")
        if rec["tts_files_missing"] or rec["tts_files_empty"]:
            failures.append(f"{mode}: 旁白音频文件缺失/为空 "
                            f"(missing={rec['tts_files_missing']}, empty={rec['tts_files_empty']})")
        if args.require_cross_episode and rec["episodes_used"] < 2:
            failures.append(
                f"{mode}: 只用了 {rec['episodes_used']} 集素材，--require-cross-episode "
                "要求成片真的跨集（默认不加这个开关，见上方注释）"
            )
        duck_failures, duck_rec = _check_ducking(base_mode, CAPTURED, clip)
        failures.extend(duck_failures)
        rec.update(duck_rec)
        fit_failures, fit_rec = _check_source_fit(mode, CAPTURED)
        failures.extend(fit_failures)
        rec.update(fit_rec)
        # 立案⑤：成片时长必须等于 Σ 各段 Phase A 产物时长（容差按段数建模，见函数文档）。
        dur_failures, dur_rec = _check_duration_reconciliation(
            mode, CAPTURED, float(rec["duration_s"]), clip)
        failures.extend(dur_failures)
        rec.update(dur_rec)
        rows.append(rec)

    executor.shutdown(wait=True, cancel_futures=True)

    # 基线漂移对比（存在基线才比）：漂移进 failures，与硬断言同一张「失败」清单、
    # 同一个退出码——规格内的慢漂移和规格违规都叫回归，不该分两种待遇。
    baseline_path = Path(args.baseline)
    if args.no_baseline:
        print("\n已按 --no-baseline 跳过漂移对比")
    else:
        baseline_modes = load_baseline(baseline_path)
        if baseline_modes is None:
            print(f"\n无基线（{baseline_path}），跳过漂移对比；"
                  "全绿跑后加 --write-baseline 建立")
        else:
            # 基线是「同机同素材」的参照：`media` 对不上就是在拿别的剧的量判红
            # （2026-12-05 首跑前发现的坑：旧基线是《大明》，参数改成《莞城》后
            #  diff_baseline 只按模式名比指标，会刷一串看着像回归的假红）。
            base_media = baseline_media_name(baseline_path)
            current_media = Path(args.media).name
            if base_media and base_media != current_media:
                print(
                    f"\n基线属于另一部素材（{base_media} ≠ {current_media}），跳过漂移对比；"
                    "换素材后要全绿跑一次并加 --write-baseline 重写同机基线",
                    file=sys.stderr,
                )
            else:
                for rec in rows:
                    if rec.get("status") == "completed":
                        failures.extend(
                            diff_baseline(
                                str(rec["mode"]), rec, baseline_modes.get(str(rec["mode"]))
                            )
                        )
                print(f"\n漂移对比基线：{baseline_path}（{len(baseline_modes)} 个模式）")

    # 列宽只在这一处定义，表头与数据行都从它取值——两边各写一份就迟早对不上。
    columns: list[tuple[str, int, str]] = [
        ("模式", 18, "<"), ("状态", 11, "<"), ("时长s", 8, ">"), ("均量dB", 9, ">"),
        ("LUFS", 8, ">"), ("峰dB", 8, ">"), ("冻结s", 7, ">"), ("来源", 11, ">"),
        ("段", 4, ">"), ("插桩", 5, ">"), ("TTS", 5, ">"), ("带旁白", 7, ">"),
        ("已混音", 7, ">"), ("压底残差", 9, ">"), ("源越界s", 9, ">"), ("对账s", 8, ">"),
        ("跨集", 6, ">"), ("耗时s", 7, ">"),
    ]
    print("".join(_pad(title, width, align) for title, width, align in columns))
    print("-" * sum(width for _, width, _ in columns))
    for r in rows:
        values = [
            str(r["mode"]), str(r["status"]),
            f"{r.get('duration_s', 0)}",
            _fmt(r.get("mean_volume_db")),
            _fmt(r.get("integrated_lufs")),
            _fmt(r.get("true_peak_dbtp"), 2),
            f"{r.get('max_freeze_s', 0)}",
            str(r.get("planner", "-")),
            f"{r.get('segments', 0)}", f"{r.get('segments_captured', 0)}",
            f"{r.get('tts_files_ok', 0)}", f"{r.get('segments_with_tts', 0)}",
            f"{r.get('segments_mixed', 0)}",
            _fmt(r.get("duck_max_residual_db"), 2),
            _fmt(r.get("source_worst_overrun_s"), 2),
            # 这一列的**符号就是结论的方向**（负=少拼了段，正=多拼了残留段），所以打显式的
            # `+`：靠"没有负号即正数"读方向，和隔壁 `_fmt` 的"没量到打 `-`"是两套约定。
            ("-" if r.get("duration_vs_planned_s") is None
             else f"{r['duration_vs_planned_s']:+.2f}"),
            f"{r.get('episodes_used', 0)}",
            f"{r.get('elapsed_s', 0)}",
        ]
        print("".join(
            _pad(value, width, align)
            for value, (_, width, align) in zip(values, columns, strict=True)
        ))
        if r.get("audio_roles"):
            print(f"{'':<29}音频角色：{r['audio_roles']}")
        # 干音过段级天花板的削底幅度：预测吃掉这一级之后，「压底残差」列才与引擎电平无关。
        # 它要单独报数——残差被修成恒等零之后，"引擎交付的干音越来越热"这件事（立案 #36）
        # 在这一列上完全隐形，只有这里看得见它往负方向走。
        if r.get("duck_limiter_cuts"):
            print(f"{'':<29}段级天花板削底：最差 {r.get('duck_worst_limiter_db')} dB（"
                  f"{len(r['duck_limiter_cuts'])}/{r.get('duck_segments', 0)} 段量到）"
                  "——越负＝干音出厂越接近或超过天花板")
        # 源越界那一列是负数=窗口离集尾还留着这么多秒；>0 直接判红。贴源末尾的段数
        # 单独报：它证明回填的尾部收口在生产路径上真的动过（负得越深越说明没走到边界）。
        if r.get("source_flush_tails"):
            print(f"{'':<29}贴着源末尾收口的段：{r['source_flush_tails']} 段"
                  f"（核过 {r.get('source_fit_checked', 0)} 段的窗口）")
        # 立案⑤的对账明细：规划 = Σ 段产物。报数是为了让人判断容差留得宽不宽，
        # 判红由 `_check_duration_reconciliation` 负责。
        if r.get("planned_segments_measured"):
            print(f"{'':<29}成片 {r.get('duration_s')}s vs 规划 "
                  f"{r.get('planned_output_s')}s（{r['planned_segments_measured']} 段产物）"
                  f"，差 {r.get('duration_vs_planned_s')}s")
        # 重试留痕只报数不断言：靠重试过门的片子照样合格（门禁量的是最终成片），
        # 但限幅器落地后新渲染的片子它应当近乎为零，频繁出现说明上游混音又坏了。
        if r.get("loudness_retry_hints"):
            print(f"{'':<29}Phase C 真峰重试留痕：{r['loudness_retry_hints']} 条（信息，不是失败）")

    (out_dir / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    print(f"\n明细：{out_dir / 'summary.json'}")
    if args.write_baseline:
        # 基线只落无失败的模式：失败串以 "<mode>: " 开头，据此归属（脚本内约定，
        # 所有 failures.append 都遵守这个前缀形状）。红灯跑不许毒化参照系。
        failed_modes = {
            f.split(":", 1)[0] for f in failures
        }
        eligible = [r for r in rows if str(r.get("mode")) not in failed_modes]
        written = write_baseline(baseline_path, Path(args.media).name, eligible)
        print(f"基线已写入：{baseline_path}（本次 {written} 个无失败模式；"
              "已有同模式读数被覆盖）")
    if failures:
        print("\n失败：")
        for f in failures:
            print(f"  ✗ {f}")
        return 1
    print("\n全部断言通过。")
    return 0


if __name__ == "__main__":
    # 必须重定向到文件也能跑：Windows 上重定向后的 stdout 用 ANSI 代码页（本机实测 gbk），
    # 打印失败清单里那个 "✗" 会直接 UnicodeEncodeError——退出码是 1，但那是**崩溃**的 1，
    # 不是"断言失败"的 1，而且运维最想看的失败那一行根本没进日志。
    # 下面这行 setdefault 救不了本进程（解释器启动时编码就定了），只影响子进程；
    # 真正的修法是进程内 reconfigure。
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            # line_buffering：九模式跑 15-25 分钟，重定向到文件时默认是块缓冲，
            # 运维盯着日志会一直看不到进度，直到进程退出才一次性倒出来。
            _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.exit(main())
