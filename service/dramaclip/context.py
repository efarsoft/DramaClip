"""装配层共享上下文（依赖注入容器）。

为什么住在包根而不是 `api/`：`flows` 也该拿它。原先它挂在 `api.context`，
于是 flows 反向 import api——8 个模块因此把 api 的整个依赖闭包拖进流程层，
`api/agent_gateway` 这类工具面代码只是「恰好被 api 引用」就也跟着进来了
（2026-12-09 审查 §4-P1-2）。

搬到这里之后方向恢复为 `transport → api → flows → engines → infra`：
本模块依赖 transport 与 engines 是合理的（它本身就是把它们装配到一起的那一层）。

`AgentGateway` 只在 TYPE_CHECKING 下引入：它是 api 侧的工具面，流程层不该因为它
被拉进 api 闭包；运行时字段默认 None，由装配层（service_app）注入。
"""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from dramaclip.engines.analysis.runtime import AnalysisRuntime
from dramaclip.infra import config, jobs
from dramaclip.transport.notify import Notifier

if TYPE_CHECKING:
    from dramaclip.api.agent_gateway import AgentGateway


@dataclass
class AppContext:
    """build_router 与各命名空间共享的运行时依赖。"""

    conn: sqlite3.Connection
    settings: config.Settings
    notifier: Notifier
    executor: ThreadPoolExecutor
    job_store: jobs.JobStore
    analysis_runtime: AnalysisRuntime
    work_dir: Path  # 分析/中间产物缓存目录（<data>/cache/analysis）
    data_dir: Path  # 数据根：outputs/ models/ logs/ covers/ 的唯一锚点
    cancel_events: dict[str, threading.Event] = field(default_factory=dict)
    # Agent 网关（agent_gateway.* 设置键驱动，settings.update 后热生效）；测试 harness 可缺省
    gateway: AgentGateway | None = None


def llm_trace_dir(context: AppContext) -> Path:
    """LLM 往返留痕锚点：<data>/logs/llm，八处调用点共用一个目录，别再各拼各的。"""
    return Path(context.data_dir) / "logs" / "llm"
