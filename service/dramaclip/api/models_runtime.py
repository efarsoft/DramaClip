"""模型运行时资产的安装/状态接口：llama.cpp 与 audio.cpp。"""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import first_active_job, launch_threaded_job
from dramaclip.api.model_errors import _ERR_IMPORT_PARAM, _ERR_MODEL_STATE
from dramaclip.transport.rpc import RpcDomainError


def llama_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """视觉推理运行时（llama.cpp）安装状态。"""
    from dramaclip.infra.model_manager import llama_assets

    return {
        "installed": llama_assets.installed(context.data_dir),
        "exe": str(llama_assets.server_exe(context.data_dir)),
        **llama_assets.marker_state(context.data_dir),
    }


def llama_install(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """一键下载 llama.cpp 视觉推理运行时。"""
    from dramaclip.infra.model_manager import llama_assets

    if llama_assets.installed(context.data_dir):
        raise RpcDomainError(_ERR_MODEL_STATE, "llama.cpp 运行时已就绪")
    active = first_active_job(context, "llama_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        result = llama_assets.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return (
            f"llama.cpp 视觉运行时安装完成（{result['variant']}，{result['tag']}）："
            f"{result.get('variant_reason', '')}"
        )

    job_id = launch_threaded_job(
        context,
        job_type="llama_runtime",
        ref_id="llama-runtime",
        thread_prefix="llama-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def audiocpp_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """语音运行时（audio.cpp）安装状态。"""
    from dramaclip.infra.model_manager import audio_assets

    return {
        "installed": audio_assets.installed(context.data_dir),
        "exe": str(audio_assets.server_exe(context.data_dir)),
        **audio_assets.marker_state(context.data_dir),
    }


def audiocpp_install(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """一键下载 audio.cpp 语音推理运行时（按显卡选变体，作业模式有进度可取消）。"""
    from dramaclip.infra.model_manager import audio_assets

    if audio_assets.installed(context.data_dir):
        raise RpcDomainError(_ERR_MODEL_STATE, "audio.cpp 运行时已就绪")
    active = first_active_job(context, "audiocpp_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        result = audio_assets.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return (
            f"audio.cpp 语音运行时安装完成（{result['variant']}，{result['tag']}）："
            f"{result.get('variant_reason', '')}"
        )

    job_id = launch_threaded_job(
        context,
        job_type="audiocpp_runtime",
        ref_id="audiocpp-runtime",
        thread_prefix="audiocpp-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def runtime_import_local(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """从本地离线包导入 audio.cpp / llama.cpp 运行时（同步校验 + 解压安装）。"""
    from dramaclip.infra.model_manager import runtime_manifest

    component = str(params.get("component") or "").strip()
    if component not in runtime_manifest.COMPONENTS:
        raise RpcDomainError(
            _ERR_IMPORT_PARAM,
            f"未知运行时组件：{component or '(空)'}（可选：{'、'.join(runtime_manifest.COMPONENTS)}）",
        )
    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise RpcDomainError(_ERR_IMPORT_PARAM, "请选择本地离线包目录或归档文件")
    variant = str(params.get("variant") or "").strip()
    if not variant:
        variant = runtime_manifest.variant_for_machine(component)
    try:
        return runtime_manifest.install_local(
            context.data_dir,
            component=component,
            variant=variant,
            source=Path(raw_path),
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_IMPORT_PARAM, str(exc)) from exc


def _failure_with_origin(exc: Exception) -> str:
    """异常消息带上最内层业务帧（文件:行 函数名）。"""
    frames = [
        f for f in traceback.extract_tb(exc.__traceback__)
        if "dramaclip" in Path(f.filename).as_posix().lower()
    ]
    if not frames:
        return str(exc)
    last = frames[-1]
    return f"{exc}（出处：{Path(last.filename).name}:{last.lineno} {last.name}）"