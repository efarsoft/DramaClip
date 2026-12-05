"""models 命名空间的本地资产导入向导与登记本操作。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import launch_threaded_job
from dramaclip.api.model_errors import _ERR_IMPORT_PARAM, _ERR_MODEL_STATE
from dramaclip.infra.model_manager import importer, registry
from dramaclip.transport.rpc import RpcDomainError


def import_inspect(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """向导第 ② 步：识别目录与缺口，只读不落盘。"""
    source = _source_param(params)
    try:
        return importer.inspect(context.data_dir / "models", source)
    except ValueError as exc:
        raise RpcDomainError(_ERR_MODEL_STATE, str(exc)) from exc


def import_commit(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """向导第 ③ 步：GB 级复制走作业；复制半途不提供可撤销的假取消。"""
    source = _source_param(params)
    models_dir = context.data_dir / "models"

    def _progress(done: int, total: int) -> None:
        percent = 100.0 if total <= 0 else round(done * 100.0 / total, 1)
        message = f"落位 {importer.human_bytes(done)} / {importer.human_bytes(total)}"
        context.job_store.set_progress(job_id, percent, message)
        context.notifier.progress(job_id, percent, message)

    def _run(job_id: str, _cancel_event: threading.Event) -> str:
        result = importer.commit(
            models_dir,
            source,
            mode=str(params.get("mode") or ""),
            on_conflict=str(params.get("on_conflict") or ""),
            allow_incomplete=bool(params.get("allow_incomplete") or False),
            external_kind=str(params.get("external_kind") or ""),
            label=str(params.get("label") or ""),
            on_progress=_progress,
        )
        return f"{result['mode']} 落位完成：{result['path']}" + (
            "（体检不通过，已按不完整导入登记）" if result["incomplete"] else ""
        )

    def _invalidate() -> None:
        registry.invalidate_model_caches(models_dir)

    job_id = launch_threaded_job(
        context,
        job_type="model_import",
        ref_id=source.name,
        thread_prefix=f"import-{source.name}",
        cancellable=False,
        work=_run,
        on_settled=_invalidate,
    )
    return {"job_id": job_id}


def import_records(context: AppContext) -> dict[str, Any]:
    """登记本全文：来源标记与外部资产都在同一形状里。"""
    models_dir = context.data_dir / "models"
    return {"records": importer.records(models_dir), "error": importer.records_error(models_dir)}


def import_forget(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """撤销外部登记；库内真实资产必须走 models.delete。"""
    models_dir = context.data_dir / "models"
    stored = str(_source_param(params, "请指明要撤销哪一条登记"))
    record = next(
        (item for item in importer.records(models_dir) if str(item.get("path") or "") == stored),
        None,
    )
    if record is None:
        raise RpcDomainError(_ERR_MODEL_STATE, f"登记本里没有这条路径: {stored}")
    if _inside(models_dir, stored):
        raise RpcDomainError(
            _ERR_MODEL_STATE,
            f"{stored} 在模型库内，是已落位的资产；请用「移除」处置而不是撤销登记",
        )
    importer.forget(models_dir, Path(stored))
    registry.invalidate_model_caches(models_dir)
    return {"ok": True, "path": stored}


def _source_param(params: dict[str, Any], hint: str = "请先选择要导入的模型目录") -> Path:
    raw = str(params.get("path") or "").strip()
    if not raw:
        raise RpcDomainError(_ERR_IMPORT_PARAM, f"缺少 path：{hint}")
    return Path(raw)


def _attach_imports(
    items: list[dict[str, Any]], records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """把本地导入登记挂到清单行上；清单外登记仍由 import_records 提供。"""
    for item in items:
        item["imported"] = None
    claimed: set[int] = set()
    for item in items:
        index = _pick_record(records, claimed, str(item["model_id"]), item.get("path"))
        if index is not None:
            claimed.add(index)
            item["imported"] = records[index]
    return items


def _pick_record(
    records: list[dict[str, Any]], claimed: set[int], model_id: str, installed: Any
) -> int | None:
    candidates = [
        index
        for index, record in enumerate(records)
        if index not in claimed and record.get("model_id") == model_id
    ]
    for index in candidates:
        if _matches_installed(str(records[index].get("path") or ""), installed):
            return index
    return candidates[0] if candidates else None


def _matches_installed(recorded: str, installed: Any) -> bool:
    """登记路径是否为当前安装目录或其缓存根。"""
    if not recorded or not installed:
        return False
    stored, landed = Path(recorded), Path(str(installed))
    return stored == landed or stored in landed.parents


def _inside(models_dir: Path, path: str) -> bool:
    """登记路径是否真在模型库内；库外路径只能撤销登记。"""
    if not path:
        return False
    try:
        target = Path(path).resolve()
    except OSError:
        return False
    return models_dir.resolve() in target.parents
