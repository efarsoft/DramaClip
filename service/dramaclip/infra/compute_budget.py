"""全局算力预算：TTS 并行度的唯一决策点（一个进程一份预算，不再各模块自拍）。

为什么需要这一层：2026-12-05 真机 metrics 实锤导出 2606s 里有 98% 花在配音，
而配音是 `for segment` 纯串行——单段 RTF 11.4（10.46s 音频跑 119.7s），一台
8C/16T 机器上只有一个 worker 进程按 line 协议一段一段吃。并行度一放开，第二
个问题立刻出现：N 个 worker 各自抢满 16 线程，总吞吐反而比串行更差。所以
「开几个」必须由一个地方按 CPU 核数与可用内存算，再分给各引擎，而不是散在
各处写死。

口径：
- `hardware.tts_parallel`：>0 为显式槽位上限；0/空/非法 = 自动。**出厂默认是 1（串行）**，
  自动档只给明确想要并行的人用。
- 自动 = min(4, CPU//4, 可用内存扣掉系统预留后能容纳的槽位数)，本地克隆系（每 worker
  常驻一整份模型）比云端（每槽仅一条 HTTP 连接）保守得多。
- 小内存机器（<12GB）对本地克隆系恒为 1：两个模型同时常驻会把系统压进交换区，
  「并行更快」在换页面前不成立。
- 内存要**扣预留再除**：机器不是只跑配音，浏览器/剪辑软件还要活；一块 64GB 的机器
  空闲 26GB 时并不等于能塞 4 个 10GB 模型。
"""

from __future__ import annotations

import os

#: 需要常驻模型进程的本地克隆系引擎：一个槽位 = 一个 worker 进程 = 一份模型内存
_LOCAL_CLONE_ENGINES = frozenset({"audiocpp"})

#: 无本地模型常驻、主要等待 HTTP 的 TTS 引擎；可使用独立的云端并发设置。
_CLOUD_TTS_ENGINES = frozenset({"edge", "cosyvoice_cloud", "openai_compat"})

_MAX_TTS_WORKERS = 4
#: 每个本地克隆 worker 的常驻估算：audio.cpp 克隆模型（6~10GB）再加运行开销；
#: 上限取大值 10.5GB，避免按小模型估算导致多 worker 同时冷启把内存挤爆。
_LOCAL_WORKER_RAM_GB = 10.5
#: 云端/轻量引擎每槽只占一条连接，内存不是约束
_CLOUD_WORKER_RAM_GB = 0.2
#: 本地克隆系每个 worker 的推理线程组：4 线程 × 4 worker 正好吃满 16 线程
_THREADS_PER_LOCAL_WORKER = 4
_THREADS_PER_CLOUD_WORKER = 2
_SMALL_RAM_GB = 12.0
#: 系统预留：至少 8GB，且不少于总内存的 1/4——留给人机共用的其他软件，不是留给配音。
_SYSTEM_RESERVE_MIN_GB = 8.0
_SYSTEM_RESERVE_SHARE = 0.25


def cpu_count() -> int:
    return os.cpu_count() or 1


def llama_threads() -> int:
    """llama-server / audio.cpp 服务端线程数：半核夹在 2~8（两种原生运行时同口径）。"""
    return min(8, max(2, cpu_count() // 2))


#: 三类可由设置覆盖的并发档上限。
_MAX_OCR_WORKERS = 4
_MAX_ANALYSIS_SLOTS = 4
_MAX_EXPORT_PARALLEL = 4
#: 导出段级并发的历史固定值（export_plan 的 parallel 默认 2）。自动档不随核数漂移：
#: 软编每段线程由 encode_threads 按并发数均分，硬件编码还受 session/显存上限约束。
_DEFAULT_EXPORT_PARALLEL = 2


def _slot_setting(setting: str | int | None, *, auto: int, maximum: int) -> int:
    """解析并发档位：None 沿用调用方自动值；空/0/非法=自动；显式值夹在 [1, maximum]。"""
    if setting is None:
        return auto
    try:
        value = int(str(setting).strip() or "0")
    except (ValueError, TypeError):
        value = 0
    if value <= 0:
        return auto
    return max(1, min(value, maximum))


def ocr_workers(setting: str | int | None = None) -> int:
    """字幕 OCR 帧识别并发：自动每 4 核 1 个 worker、1~4（每个 ORT 会话还会自开线程）。"""
    auto = max(1, min(_MAX_OCR_WORKERS, cpu_count() // 4))
    return _slot_setting(setting, auto=auto, maximum=_MAX_OCR_WORKERS)


def analysis_slots(setting: str | int | None = None) -> int:
    """同时运行的分析作业数：自动 8 核起 2 槽（每作业内含转写/OCR/视觉多个线程组）。

    手动档放宽到 4（多核 + 云端 ASR 等本地资源不打满的形态）；该槽位只闸**作业之间**，
    单部剧内多集仍按顺序跑（全剧热词必须先汇总），不由此值变成集间并行。
    """
    auto = max(1, min(2, cpu_count() // 8))
    return _slot_setting(setting, auto=auto, maximum=_MAX_ANALYSIS_SLOTS)


def export_parallel(setting: str | int | None = None) -> int:
    """单条导出内部的段级并行：自动维持历史值 2，显式档夹在 1~4。"""
    return _slot_setting(
        setting, auto=_DEFAULT_EXPORT_PARALLEL, maximum=_MAX_EXPORT_PARALLEL
    )


def encode_threads(parallel: int) -> int:
    """软件编码（libx264）每段 ffmpeg 的线程数：核数按并发段数均分，至少 2。"""
    return max(2, cpu_count() // max(1, parallel))


def _ram_gb() -> tuple[float, float]:
    """(总内存, 可用内存)；探测不到给 (0, 0)——调用方按「不限」处理，不装死。"""
    try:
        from dramaclip.infra import machine

        specs = machine.specs()
        return float(specs.get("ram_total_gb") or 0.0), float(specs.get("ram_free_gb") or 0.0)
    except Exception:  # noqa: BLE001 - 内存探测失败不该挡住配音
        return 0.0, 0.0


def is_local_clone_engine(engine_name: str) -> bool:
    """未配置/auto 按本地克隆系算：未知落点的内存风险要按最坏情况留余量。"""
    name = (engine_name or "").strip()
    if not name or name == "auto":
        return True
    return name in _LOCAL_CLONE_ENGINES


def is_cloud_tts_engine(engine_name: str) -> bool:
    """已确认是 HTTP 合成、不占用本地模型内存的 TTS 引擎。

    ``auto`` 可能回退到本地克隆引擎，因此这里刻意返回 False；并发槽位必须在引擎
    实际解析为具体云端实现后才能放宽。
    """
    return str(engine_name or "").strip() in _CLOUD_TTS_ENGINES


def resolve_tts_workers(settings: dict[str, str] | None, engine_name: str) -> int:
    """按引擎形态选择对应并发设置并计算槽位。

    本地/未知/auto 沿用 ``hardware.tts_parallel`` 的保守默认 1；明确的云端引擎使用
    ``hardware.cloud_tts_parallel``，缺省 0（按云端轻量连接自动计算）。
    """
    values = settings or {}
    name = str(engine_name or "").strip()
    if is_cloud_tts_engine(name):
        raw = values.get("hardware.cloud_tts_parallel", "0")
    else:
        raw = values.get("hardware.tts_parallel", "1")
    return tts_workers(raw, name)


def threads_per_worker(engine_name: str) -> int:
    return (
        _THREADS_PER_LOCAL_WORKER
        if is_local_clone_engine(engine_name)
        else _THREADS_PER_CLOUD_WORKER
    )


def auto_tts_workers(engine_name: str) -> int:
    """自动档：核数、内存两道闸取小，外加上限 4。

    `by_ram` 用的是「空闲扣掉系统预留」而不是空闲本身：机器不是只跑配音。这台 64GB
    机器空闲 25.9GB、预留 16GB，剩 9.9GB 连一个 10.5GB 的槽都放不下 → 自动档给 1，
    与「宁可慢、不许把系统压进交换区」的立场一致。
    """
    local = is_local_clone_engine(engine_name)
    per_worker_gb = _LOCAL_WORKER_RAM_GB if local else _CLOUD_WORKER_RAM_GB
    total_gb, free_gb = _ram_gb()
    if local and total_gb and total_gb < _SMALL_RAM_GB:
        return 1
    by_cpu = max(1, cpu_count() // threads_per_worker(engine_name))
    if free_gb <= 0:
        by_ram = _MAX_TTS_WORKERS
    else:
        reserve_gb = max(_SYSTEM_RESERVE_MIN_GB, total_gb * _SYSTEM_RESERVE_SHARE)
        by_ram = max(1, int((free_gb - reserve_gb) // per_worker_gb))
    return max(1, min(_MAX_TTS_WORKERS, by_cpu, by_ram))


def tts_workers(setting: str, engine_name: str) -> int:
    """解析 TTS 并发设置：0/空/非法 = 按引擎形态自动，其余按 [1, 4] 夹取。"""
    raw = str(setting or "").strip()
    try:
        configured = int(raw or "0")
    except ValueError:
        configured = 0
    if configured <= 0:
        return auto_tts_workers(engine_name)
    return max(1, min(configured, _MAX_TTS_WORKERS))


def budget_label(engine_name: str, workers: int) -> str:
    """一行可读的预算快照，进日志让「为什么只开 1 个」当场可查。"""
    total_gb, free_gb = _ram_gb()
    return (
        f"算力预算: engine={engine_name or 'auto'} tts_slots={workers} "
        f"cpu={cpu_count()} threads_per_slot={threads_per_worker(engine_name)} "
        f"ram_total={total_gb:.1f}GB ram_free={free_gb:.1f}GB"
    )
