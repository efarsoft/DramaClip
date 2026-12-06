"""配音剩余时长估算：只吃本作业的实测，不用机型表。

产品口径（2026-12-06 业主裁决）：ETA 不得把单机实测值当全体机型的默认。所以
这里不存任何「某卡约几分钟」的表，只用本作业自己已经完成的段：每段记
(字数, 墙钟秒)，取最近 N 段的**每字秒数中位数**，再乘剩余字数。

两处刻意剔除，都是实测踩出来的：
- **首段**丢样本：墙钟含模型加载/worker 冷启（M4000 实测 34 s，纯推理只要
  12–15 s），算进中位数会把 ETA 直接吹大一倍以上。
- **瞬时返回**丢样本：音频命中 ``work_dir/tts/cache`` 时墙钟是读盘时间（几十
  毫秒），每字秒数趋近 0，会把 ETA 压成「马上好」。低于 ``_MIN_SAMPLE_S`` 的
  一律不进窗。

口径选「每字秒数」而不是「每秒音频的 RTF」：剩余字数本来就是已知量，按字折算
不必再猜语速；段长不均时长段自然权重更高，正是想要的。
"""

from __future__ import annotations

import statistics
import threading
import time
from collections.abc import Callable
from typing import Any

_MIN_SAMPLE_S = 0.5  # 低于此墙钟视为缓存命中/瞬时返回：不进样本窗
_WINDOW = 5  # 最近 5 段取中位数：跟得上机器状态变化，又不被单段抖动带偏
_ETA_CEILING_S = 4 * 3600.0  # 超过 4 小时视为估算失效：宁可不显示，不给荒谬承诺


class EtaTracker:
    """按段喂样本、按剩余字数出估算；线程安全（并行槽位会并发 record）。"""

    def __init__(self, *, window: int = _WINDOW) -> None:
        self._window = max(1, int(window))
        self._lock = threading.Lock()
        self._samples: list[float] = []
        self._warmed = False
        self._remaining_chars = 0

    def start(self, total_chars: int) -> None:
        """开跑前重置：剩余字数从头计，旧样本不许跨作业串用。"""
        with self._lock:
            self._remaining_chars = max(0, int(total_chars))
            self._samples.clear()
            self._warmed = False

    def record(self, *, chars: int, wall_s: float) -> None:
        """记一段的完成：无论是否采样本，剩余字数都要扣。"""
        with self._lock:
            self._remaining_chars = max(0, self._remaining_chars - max(0, int(chars)))
            if wall_s < _MIN_SAMPLE_S or chars <= 0:
                return
            if not self._warmed:
                self._warmed = True  # 首段含冷启，只用于开窗
                return
            self._samples.append(wall_s / chars)
            del self._samples[: -self._window]

    def eta_s(self) -> float | None:
        """剩余秒数；样本还不足或结果离谱时返回 None（调用方不显示 ETA）。"""
        with self._lock:
            if not self._samples:
                return None
            seconds = statistics.median(self._samples) * self._remaining_chars
        if seconds <= 0:
            return 0.0
        if seconds > _ETA_CEILING_S:
            return None
        return seconds


def with_eta(
    work: Callable[[Any, Any], Any],
    *,
    tracker: EtaTracker,
    on_eta: Callable[[float | None], None] | None,
    chars_of: Callable[[Any], int],
) -> Callable[[Any, Any], Any]:
    """把槽位的执行单元包成「跑一段 → 记样本 → 报估算」。

    放在这里而不是 pipeline 里：剔除规则与估算口径都在本模块，包装器的时序
    语义（何时算样本、何时报 None）跟着一起走，改一处不会漏另一处。
    """

    def run(item: Any, pool: Any) -> Any:
        started = time.perf_counter()
        result = work(item, pool)
        tracker.record(chars=chars_of(item), wall_s=time.perf_counter() - started)
        if on_eta is not None:
            on_eta(tracker.eta_s())
        return result

    return run


def format_eta(seconds: float | None) -> str:
    """人读时长；不给假精度——低于 90 秒取 10 秒档，超过取整分钟。"""
    if seconds is None or seconds <= 0:
        return ""
    if seconds < 90:
        return f"约剩 {max(10, int(round(seconds / 10.0)) * 10)} 秒"
    minutes = int(round(seconds / 60.0))
    if minutes < 60:
        return f"约剩 {minutes} 分钟"
    return f"约剩 {minutes / 60:.1f} 小时"
