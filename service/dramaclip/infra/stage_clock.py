"""阶段耗时记账：分析这类多段长流程的归因仪表。

为什么要有它：真机批次跑完只能看到「每集约 N 分钟」，归因不到转写/OCR/视觉/
语义各自占多少——优化无从下手。StageClock 用 ``with`` 包住每个阶段，最后
``summary()`` 出一行人读账面进日志面板与 backend.log。

只记账不改行为：阶段内抛异常照常上抛（耗时照记），取消/失败路径由调用方
既有的日志兜底，不额外发薄账。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class _StageNode:
    """运行中的阶段树节点；子阶段只用于明细展示，不参与顶层去重求和。"""

    name: str
    seconds: float = 0.0
    children: list[_StageNode] = field(default_factory=list)


class StageClock:
    """按出现顺序记各阶段秒数；``summary()`` 出单行人读账面。

    ``clock`` 可注入（测试用假时钟做确定性断言）；同名阶段出现多次就记多条，
    汇总时不合并——先后各跑一次的同一个阶段，账面上就该是两笔。
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.spans: list[tuple[str, float]] = []
        self._roots: list[_StageNode] = []
        self._stack: list[_StageNode] = []

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = self._clock()
        node = _StageNode(name)
        if self._stack:
            self._stack[-1].children.append(node)
        else:
            self._roots.append(node)
        self._stack.append(node)
        try:
            yield
        finally:
            seconds = max(0.0, self._clock() - started)
            node.seconds = seconds
            self._stack.pop()
            self.spans.append((name, seconds))

    def record(self, name: str, seconds: float) -> None:
        """直接补记一笔已知耗时（用于被调方内部已自行计时的子阶段）。

        与 ``stage`` 退出时记账等价：同名多笔合法，汇总时由
        ``metrics.span_totals`` 合并。若补记发生在某个父 ``stage`` 内，它会被
        标记为子阶段；顶层求和只取父阶段墙钟，避免父子重复相加。
        """
        seconds = max(0.0, float(seconds))
        node = _StageNode(name, seconds)
        if self._stack:
            self._stack[-1].children.append(node)
        else:
            self._roots.append(node)
        self.spans.append((name, seconds))

    @property
    def top_level_spans(self) -> list[tuple[str, float]]:
        """互不包含的顶层阶段；父阶段耗时已覆盖其内部子阶段。"""
        return [(node.name, node.seconds) for node in self._roots]

    @property
    def top_level_seconds(self) -> float:
        """顶层阶段墙钟之和；顺序阶段下不会把父阶段与子阶段重复求和。"""
        return sum(seconds for _, seconds in self.top_level_spans)

    @staticmethod
    def _format_duration(name: str, seconds: float) -> str:
        if seconds >= 60:
            return f"{name} {seconds / 60:.1f}m"
        return f"{name} {seconds:.0f}s"

    def _format_node(self, node: _StageNode) -> str:
        text = self._format_duration(node.name, node.seconds)
        if node.children:
            children = "，".join(self._format_node(child) for child in node.children)
            text = f"{text}（{children}）"
        return text

    def summary(self) -> str:
        """「转写 3.2m（ASR 3.0m） / 语义 58s」——分钟起进位，秒级不凑零头。"""
        return " / ".join(self._format_node(node) for node in self._roots)
