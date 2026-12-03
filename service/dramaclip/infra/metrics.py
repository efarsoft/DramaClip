"""结构化运行指标（P5-2）：JSONL 追加、按事件汇总，不进用户可见文案。

为什么不是又一套日志：``backend.log`` 是人读的，阶段耗时/队列等待/缓存命中散落在
不同 INFO 行里，做趋势只能靠人翻；这里只记**可聚合的标量**（毫秒、布尔、枚举、
阶段名），不落视频名、台词、绝对路径——指标文件要能被随手贴给同事做诊断，不能
变成第二份隐私账。

写入纪律：任何异常都吞掉并留 WARNING。指标是傍观者，不能因为磁盘满/权限错把
分析或导出任务带崩（与 ``JobStore`` 的推送失败同一条边界）。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)
_LOCK = threading.Lock()

#: 单文件上限。超过就轮转到 ``metrics.YYYYmmdd-HHMMSS.jsonl``，只留最近几份——
#: 指标是趋势材料，不是审计账，没有无限保留的理由。
_MAX_BYTES = 10 * 1024 * 1024
_KEEP_ROTATED = 3


def metrics_path(data_dir: Path) -> Path:
    """数据目录下的唯一指标路径（调用方不要各自拼）。"""
    return Path(data_dir) / "logs" / "metrics.jsonl"


def _jsonable(value: Any) -> Any:
    """只接受可 JSON 化的标量/容器；其余按 ``str``（长度截断）兜底。

    传进来的字段由代码侧常量与计时值组成，正常不会走到 str 兜底；留着是为了
    以后有人顺手塞了个枚举/Path 时不至于把整条记录写坏。
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value[:200] if isinstance(value, str) else value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)[:200]


def record_path(path: Path | None, event: str, **fields: Any) -> None:
    """向指定 JSONL 追加一条事件；``path=None``（测试/未装配指标）时静默跳过。"""
    if path is None:
        return
    payload = {
        "ts": int(time.time() * 1000),
        "event": event,
        **_jsonable(fields),
    }
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        _LOGGER.warning("metrics write failed: %s", path, exc_info=True)


def record(data_dir: Path, event: str, **fields: Any) -> None:
    """数据目录版入口：大多数调用点手上只有 ``AppContext.data_dir``。"""
    record_path(metrics_path(data_dir), event, **fields)


def span_totals(spans: list[tuple[str, float]]) -> dict[str, float]:
    """``StageClock.spans`` → 同名阶段合并后的秒数（保留 3 位小数）。

    同名阶段出现多次是合法的（逐集循环里每集各跑一次），合并后才是「这个阶段一共
    花了多久」；不合并的话趋势汇总还得在消费端再写一遍归并逻辑。
    """
    totals: dict[str, float] = {}
    for name, seconds in spans:
        totals[name] = totals.get(name, 0.0) + float(seconds)
    return {name: round(seconds, 3) for name, seconds in totals.items()}


def rotate(data_dir: Path, *, max_bytes: int = _MAX_BYTES, keep: int = _KEEP_ROTATED) -> int:
    """启动时轮转过大指标文件，返回移走的份数（0 = 没动）。

    只做「改名 + 清旧」，不压缩：JSONL 本来就适合 gzip，但引入压缩会让排查时
    多一步解压；保留最近 3 份已足够覆盖一次问题窗口。
    """
    path = metrics_path(data_dir)
    try:
        if not path.is_file() or path.stat().st_size < max_bytes:
            return 0
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rotated = path.with_name(f"metrics.{stamp}.jsonl")
        path.replace(rotated)
        siblings = sorted(path.parent.glob("metrics.*.jsonl"))
        for old in siblings[:-keep] if keep > 0 else siblings:
            old.unlink(missing_ok=True)
        return 1
    except OSError:
        _LOGGER.warning("metrics rotate failed", exc_info=True)
        return 0
