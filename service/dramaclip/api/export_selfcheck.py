"""成片四项自检的批量入口：补测资格、作业投递与逐条计量。

自 export.py 拆出（2026-12-03）：自检批处理是独立职责，且整片解码的
作业化路径与导出提交/检索无耦合。export.py 只保留 `selfcheck_batch`
的 re-export，旧调用面不变。
"""

from __future__ import annotations

import contextlib
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.export_audit import _note_degraded
from dramaclip.infra.storage.repos import exports as exports_repo


def selfcheck_batch(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """历史成片补测四项自检（幂等，job 化）：默认只处理已完成且从未自检的记录。

    与 ensure_covers 的同步形状不同：四项度量要整片解码（合并一遍也是秒到分钟
    级），同步 RPC 会卡住界面，所以走作业池由抽屉呈现进度。显式给 export_ids
    则重测指定条目（已有成绩单也覆盖重跑）。
    """
    raw_ids = params.get("export_ids")
    limit = max(min(int(params.get("limit", 200)), 500), 1)
    if isinstance(raw_ids, list) and raw_ids:
        wanted = list(dict.fromkeys(str(item) for item in raw_ids))
        targets = [
            export_id
            for export_id in wanted
            if _selfcheck_target(context, export_id)
        ]
    else:
        missing_rows = exports_repo.list_missing_selfcheck(context.conn, limit)
        targets = [str(row["id"]) for row in missing_rows]
    if not targets:
        return {"ok": True, "job_id": None, "queued": 0}
    job_id = context.job_store.create("export_selfcheck")
    archive_after_pass = isinstance(raw_ids, list) and bool(raw_ids)
    try:
        context.executor.submit(
            context.notifier.tracked(
                job_id,
                _run_selfcheck_batch,
                context,
                job_id,
                targets,
                archive_after_pass,
            )
        )
    except BaseException as exc:
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, f"自检任务投递失败: {exc}")
        raise
    return {"ok": True, "job_id": job_id, "queued": len(targets)}


def _selfcheck_target(context: AppContext, export_id: str) -> bool:
    """指定重测的资格：行在、已完成、有产物路径（盘上文件由 _selfcheck_one 再验）。"""
    row = exports_repo.get(context.conn, export_id)
    return bool(
        row is not None
        and row["status"] == exports_repo.STATUS_COMPLETED
        and row["output_path"]
    )


def _archive_passed_pack(context: AppContext, export_id: str) -> None:
    """人工指定重测并转绿后补齐发布边车；失败只降级，不影响自检作业。"""
    row = exports_repo.get(context.conn, export_id)
    if row is None or str(row.get("selfcheck_state") or "") != "passed":
        return
    output_path = str(row.get("output_path") or "").strip()
    if not output_path:
        return
    try:
        from dramaclip.api import publish_archive  # noqa: PLC0415

        publish_archive.archive_pack(
            context,
            export_id=export_id,
            plan_id=str(row.get("narration_plan_id") or ""),
            project_id=str(row.get("project_id") or ""),
            output_path=output_path,
            generate_ai_covers=False,
        )
    except Exception as exc:  # noqa: BLE001 - 发布边车是增强项，不能把已完成自检标失败
        _note_degraded(context, f"自检通过后归档发布物料（{export_id}）", "发布边车未生成", exc)


def _run_selfcheck_batch(
    context: AppContext,
    job_id: str,
    export_ids: list[str],
    archive_after_pass: bool = False,
) -> None:
    """作业体：逐条自检，单条失败不断批（那条保持 NULL 灰），进度按条报。"""
    # 延迟导入：export.py 顶部 re-export selfcheck_batch，直接顶部互引会成环；
    # 同时保住测试对 export_api._selfcheck_one 的打桩面。
    from dramaclip.api.export import _selfcheck_one  # noqa: PLC0415

    context.job_store.mark_running(job_id)
    total = len(export_ids)
    checked = 0
    try:
        for index, export_id in enumerate(export_ids, start=1):
            context.job_store.set_progress(
                job_id, round((index - 1) / total * 100, 1), f"成片自检 {index}/{total}"
            )
            try:
                if _selfcheck_one(context, export_id):
                    checked += 1
                    if archive_after_pass:
                        _archive_passed_pack(context, export_id)
            except Exception as exc:  # noqa: BLE001 - 单条量不了不断整批，但要点名是哪条
                _note_degraded(
                    context, f"成片自检（第 {index}/{total} 条 {export_id}）",
                    "该行成绩单留 NULL（徽章灰）", exc,
                )
        context.job_store.mark_completed(job_id)
        context.notifier.log("info", f"成片自检完成：{checked}/{total} 条拿到成绩单")
    except Exception as exc:
        context.job_store.mark_failed(job_id, str(exc))
        context.notifier.log("error", f"成片自检批次失败: {exc}")
