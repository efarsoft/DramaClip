"""后台作业与自动编排共用的失败 / 跳过分类。

内容可渲染性原因（空时间轴、缺文案、音色不可用……）沿用 ``api.export`` 的
``REASON_*``；本模块承载跨规划批、自动导出编排以及后续作业同因聚合共用的
「错误严重度」与编排层稳定码，避免各执行点各自按异常消息猜词。

这里的跳过码都是**成本 / 授权策略**，不是内容门禁：用户手动导出任意非 blocker
方案时不受其限制。
"""

from __future__ import annotations

from dramaclip.engines.semantic.llm_client import LlmQuotaExceeded

#: 与本批 / 历史已导出方案同形态高度重叠：自动档在花 TTS / 渲染成本前跳过。
SKIP_DUPLICATE = "duplicate_overlap"

#: 达到本批自动导出条数上限，剩余可导出方案本轮不再提交。
SKIP_BATCH_LIMIT = "batch_limit"

#: 同一方案已有成功导出：自动档不重复渲染（用户仍可在审查页手动重导）。
SKIP_ALREADY_EXPORTED = "already_exported"

#: 自动链因致命错误停止后，尚未尝试的候选记此跳过码（区别于内容拒绝）。
SKIP_STOPPED = "chain_stopped"

#: 自动链整体停止的顶层原因（汇总 ``stop_reason``）：致命错误第一条即停。
STOP_FATAL = "fatal_error"

#: 非致命提交失败连续累积到阈值后熔断暂停（区别于单条致命错误的 ``fatal_error``）。
STOP_FAILURE_CIRCUIT = "failure_circuit"


def is_fatal_job_error(exc: BaseException) -> bool:
    """额度 / 鉴权 / 磁盘类错误重试必然再败：规划停批、自动导出停止提交。

    额度有专门异常类；鉴权与磁盘在底层客户端尚未统一异常类型前用消息子串兜底。
    限流、网络抖动、单条素材不足或候选重叠等都不属于这一类——它们不该让整批中断。
    """
    if isinstance(exc, LlmQuotaExceeded):
        return True
    message = str(exc)
    return _is_fatal_text(message)


def is_fatal_message(message: str) -> bool:
    """作业终态只回传错误文本时（网关轮询 ``jobs.get``）的致命回溯判定。

    与 :func:`is_fatal_job_error` 共用同一组词，不另立口径；额度异常若在落库
    文本里只剩中文描述，可能识别不到——这里保守地只认稳定状态码与磁盘词，漏判
    的后果是按「零方案非致命失败」返回结构化终态，而不是误停一条本可继续的链。
    """
    return _is_fatal_text(str(message or ""))


def _is_fatal_text(message: str) -> bool:
    return (
        "401" in message
        or "403" in message
        or "磁盘" in message
        or "disk" in message.lower()
    )
