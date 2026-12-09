"""启动续跑（job 级 checkpoint）：被中断的导出自动重新入队。

为什么只做导出、不做分析：导出是**幂等且已付费**的活——旁白音频在内容寻址缓存
里、渲好的片段有 `.sig`，重跑的边际成本只是 CPU；分析每集要过 ASR（云端要钱），
自动重跑等于替用户花钱，所以分析保持「复位到 pending、由用户点」。

判据只看一件事：`status=failed` 且 `error='服务中断'`。这是启动清扫
（`exports_repo.reset_stale_pending`）唯一会写的那个原因，用户主动失败/取消的
记录带的是自己的错误文案，绝不会被这里顺手复活——「别替用户重跑他放弃的活」
是这个函数的第一纪律。

续跑失败的（方案被删、音色失效、不可渲染）不反复试：把真原因写回记录的 error，
下次启动自然不再命中同一判据，问题留在详情页可见，而不是每天偷偷重试一次。

同一条导出也不无限续：每次启动都续、每次都又被中断（这条活本身把服务带走，
或用户每次都等不及强杀），是崩溃循环不是断点续跑。累计被打断到
`MAX_INTERRUPTIONS_PER_EXPORT` 次就停手并说明原因，交给用户确认机器稳定后手动重试。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from dramaclip.infra.storage.repos import exports as exports_repo

#: 续跑动作：给 export_id，返回 {"job_id": ...}；拒绝续跑时抛异常（带 ``message``
#: 的当业务域原因原样展示，其余按技术异常连类型一起展示）。
#:
#: 传进来而不是在流程层调 ``api.export.retry``：重试的守卫/CAS 复位/投递回滚
#: 确实只有一份答案，但那份答案住在 api——流程层反向 import 它等于把 api 的整个
#: 依赖闭包拖进启动链（2026-12-09 审查 §4-P1-2）。装配层（service_app）知道两边，
#: 由它把这件事接起来，方向就恢复成 api → flows。
ExportRetry = Callable[[str], dict[str, Any]]

logger = logging.getLogger(__name__)

#: 启动清扫写下的唯一中断原因（与 exports_repo.reset_stale_pending 同源）
INTERRUPT_ERROR = "服务中断"
#: 一次启动最多续跑条数：半坏状态（盘满/引擎坏）不该连环把机器打满
MAX_RESUME_PER_START = 3
#: 同一条导出累计被中断这么多次后不再自动续跑（前两次仍照常续）
MAX_INTERRUPTIONS_PER_EXPORT = 3


def interruption_count(conn: Any, export_id: str) -> int:
    """这条导出被「服务中断」打断过几次。

    账本是 jobs 表：每次运行一条 export 任务记录，启动清扫把被打断的那条写成
    failed + 同一句「服务中断」。任务中心「清除已完成」会清账——那是用户的显式
    动作，清完重新计数。
    """
    row = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE type = 'export' AND ref_id = ?"
        " AND status = 'failed' AND error = ?",
        (export_id, INTERRUPT_ERROR),
    ).fetchone()
    return int(row[0]) if row else 0


def interrupted_export_ids(conn: Any, limit: int = MAX_RESUME_PER_START) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM export_jobs WHERE status = ? AND error = ?"
        " ORDER BY created_at ASC LIMIT ?",
        (exports_repo.STATUS_FAILED, INTERRUPT_ERROR, limit),
    ).fetchall()
    return [str(row[0]) for row in rows]


def resume_interrupted_exports(
    context: Any, *, retry_export: ExportRetry, limit: int = MAX_RESUME_PER_START
) -> dict[str, Any]:
    """把中断的导出逐条重新入队；返回 {resumed: [...], skipped: [...]}。

    续跑本身不另造一条渲染路径：``retry_export`` 由装配层注入成既有重试语义
    （同一份记录覆盖写，守卫/CAS 复位/投递失败回滚都在那边）。本层只负责
    「哪些该续、续几次就停、失败原因怎么写回」。
    """
    resumed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    exhausted: list[str] = []
    for export_id in interrupted_export_ids(context.conn, limit=limit):
        interruptions = interruption_count(context.conn, export_id)
        if interruptions >= MAX_INTERRUPTIONS_PER_EXPORT:
            reason = f"已 {interruptions} 次被服务中断打断，不再自动续跑"
            exhausted.append(export_id)
            skipped.append({"export_id": export_id, "reason": reason})
            # 原因写回记录：换掉「服务中断」，下次启动不再命中续跑判据
            exports_repo.mark_failed(
                context.conn,
                export_id,
                f"自动续跑已停止：{reason}。确认机器稳定后可在成片详情手动重试",
            )
            logger.warning("[resume] 导出 %s %s", export_id, reason)
            continue
        try:
            result = retry_export(export_id)
        except Exception as exc:  # noqa: BLE001 - 单条续跑失败不许拖垮启动
            # 带 message 的是业务域拒绝（方案被删、音色失效、已被抢先重试）：
            # 那是给用户看的原因，原样展示；其余是技术异常，连类型一起落，便于排查。
            domain_reason = getattr(exc, "message", None)
            if domain_reason:
                reason = str(domain_reason)
                # 原因写回记录：不清就是每次启动都重试一条注定失败的活
                exports_repo.mark_failed(
                    context.conn, export_id, f"自动续跑未开始：{reason}"
                )
                logger.warning("[resume] 导出 %s 无法续跑：%s", export_id, reason)
            else:
                reason = f"{type(exc).__name__}: {exc}"
                logger.warning("[resume] 导出 %s 续跑异常：%s", export_id, exc)
            skipped.append({"export_id": export_id, "reason": reason})
        else:
            resumed.append({"export_id": export_id, "job_id": str(result.get("job_id", ""))})
            logger.info("[resume] 中断导出 %s 已自动重新入队", export_id)
    if resumed:
        context.notifier.log(
            "info",
            f"断点续跑：{len(resumed)} 条被中断的导出已自动重新入队"
            "（旁白走缓存、已渲片段复用，只补没做完的部分）",
        )
    if exhausted:
        context.notifier.log(
            "warn",
            f"断点续跑：{len(exhausted)} 条导出已多次被服务中断打断，不再自动续跑"
            "（确认机器稳定后在成片详情手动重试）",
        )
    return {"resumed": resumed, "skipped": skipped}
