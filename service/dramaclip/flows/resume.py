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
"""

from __future__ import annotations

import logging
from typing import Any

from dramaclip.infra.storage.repos import exports as exports_repo

logger = logging.getLogger(__name__)

#: 启动清扫写下的唯一中断原因（与 exports_repo.reset_stale_pending 同源）
INTERRUPT_ERROR = "服务中断"
#: 一次启动最多续跑条数：半坏状态（盘满/引擎坏）不该连环把机器打满
MAX_RESUME_PER_START = 3


def interrupted_export_ids(conn: Any, limit: int = MAX_RESUME_PER_START) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM export_jobs WHERE status = ? AND error = ?"
        " ORDER BY created_at ASC LIMIT ?",
        (exports_repo.STATUS_FAILED, INTERRUPT_ERROR, limit),
    ).fetchall()
    return [str(row[0]) for row in rows]


def resume_interrupted_exports(
    context: Any, *, limit: int = MAX_RESUME_PER_START
) -> dict[str, Any]:
    """把中断的导出逐条重新入队；返回 {resumed: [...], skipped: [...]}。

    走 `api.export.retry` 而不是自己拼 `_submit_export`：重试本来就是「同一份
    记录覆盖写」的既有语义（守卫、CAS 复位、投递失败回滚都在那里），续跑没有
    任何理由另造一条并行路径。
    """
    from dramaclip.api import export as export_api
    from dramaclip.transport.rpc import RpcDomainError

    resumed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    for export_id in interrupted_export_ids(context.conn, limit=limit):
        try:
            result = export_api.retry(context, {"export_id": export_id})
        except RpcDomainError as exc:
            reason = str(getattr(exc, "message", exc))
            skipped.append({"export_id": export_id, "reason": reason})
            # 原因写回记录：不清就是每次启动都重试一条注定失败的活
            exports_repo.mark_failed(
                context.conn, export_id, f"自动续跑未开始：{reason}"
            )
            logger.warning("[resume] 导出 %s 无法续跑：%s", export_id, reason)
        except Exception as exc:  # noqa: BLE001 - 单条续跑失败不许拖垮启动
            skipped.append({"export_id": export_id, "reason": f"{type(exc).__name__}: {exc}"})
            logger.warning("[resume] 导出 %s 续跑异常：%s", export_id, exc)
        else:
            resumed.append({"export_id": export_id, "job_id": str(result.get("job_id", ""))})
            logger.info("[resume] 中断导出 %s 已自动重新入队", export_id)
    if resumed:
        context.notifier.log(
            "info",
            f"断点续跑：{len(resumed)} 条被中断的导出已自动重新入队"
            "（旁白走缓存、已渲片段复用，只补没做完的部分）",
        )
    return {"resumed": resumed, "skipped": skipped}
