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
_LOCAL_CLONE_ENGINES = frozenset({"indextts2", "cosyvoice", "audiocpp"})

_MAX_TTS_WORKERS = 4
#: 每个本地克隆 worker 的常驻估算：取引擎卡上 IndexTTS-2.5 的模型体积 10.22GB 再加
#: 运行开销。旧值 6.0 是 2026-12 初的粗估，比模型本身还小 4.2GB——真机后果：64GB
#: 机器空闲 25.9GB 时算出 4 槽，4 个 worker 同时冷启把内存挤爆，某个 worker 600s
#: 没回就绪被看门狗杀掉（「IndexTTS worker 就绪握手超时」）。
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
    """解析 `hardware.tts_parallel`：0/空/非法 = 自动，其余按 [1, 4] 夹取。"""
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
