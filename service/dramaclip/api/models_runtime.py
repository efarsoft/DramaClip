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


def _recommended_variant(component: str) -> str:
    """按已缓存显卡快照给出本机最合适的运行时变体；未就绪或探测失败返回空串。

    status 查询走非阻塞缓存，不能为了推荐变体再跑一次最长 20 秒的同步探测。
    """
    from dramaclip.infra import gpu
    from dramaclip.infra.model_manager import runtime_manifest

    try:
        snapshot = gpu.snapshot()
        if not snapshot.get("ready"):
            return ""
        raw = snapshot.get("adapters") or []
        adapters = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
        module = runtime_manifest._module(component)  # noqa: SLF001 - 与安装共用同一张变体表
        return str(
            module.variant_for(
                adapters,
                str(snapshot.get("max_cuda_version") or ""),
                str(snapshot.get("compute_cap") or ""),
            )
        )
    except Exception:  # noqa: BLE001 - 状态查询不能因显卡探测失败而整体报错
        return ""


def llama_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """视觉推理运行时（llama.cpp）安装状态。"""
    from dramaclip.infra.model_manager import llama_assets

    return {
        "installed": llama_assets.installed(context.data_dir),
        "exe": str(llama_assets.server_exe(context.data_dir)),
        "recommended_variant": _recommended_variant("llama.cpp"),
        **llama_assets.marker_state(context.data_dir),
    }


def _needs_variant_change(state: dict[str, Any], desired: str) -> bool:
    """已装变体与推荐变体不一致时需要重装（内置 CPU 基础版升级 / 换档 / 驱动变化）。

    无安装标记（手动放置）不算：无法判断它是什么档，不覆盖。
    """
    installed_variant = str(state.get("variant") or "")
    return bool(installed_variant and desired and installed_variant != desired)


def llama_install(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """一键下载 llama.cpp 视觉推理运行时（可从内置 CPU 基础版升级到显卡变体）。"""
    from dramaclip.infra.model_manager import llama_assets, runtime_manifest

    state = llama_assets.marker_state(context.data_dir)
    desired = runtime_manifest.variant_for_machine("llama.cpp")
    installed = llama_assets.installed(context.data_dir)
    if installed and not _needs_variant_change(state, desired):
        raise RpcDomainError(_ERR_MODEL_STATE, "视觉运行时已就绪")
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
            f"视觉运行时安装完成（{result['variant']}，{result['tag']}）："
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
        "recommended_variant": _recommended_variant("audio.cpp"),
        **audio_assets.marker_state(context.data_dir),
    }


def audiocpp_install(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """下载/切换 audio.cpp 语音运行时变体。

    缺省按显卡自动选档；``params.variant`` 可显式指定（如 GPU 变体在本机崩溃时
    改装官方 ``cpu`` 兼容版）。已装同一变体时不重复下载，换档才重装。
    """
    from dramaclip.infra.model_manager import audio_assets, runtime_manifest

    raw_variant = str((params or {}).get("variant") or "").strip()
    if raw_variant:
        valid_variants = audio_assets.variants()
        if raw_variant not in valid_variants:
            raise RpcDomainError(
                _ERR_IMPORT_PARAM,
                f"未知语音运行时变体：{raw_variant}"
                f"（可选：{'、'.join(valid_variants)}）",
            )
        desired = raw_variant
    else:
        desired = runtime_manifest.variant_for_machine("audio.cpp")

    state = audio_assets.marker_state(context.data_dir)
    installed = audio_assets.installed(context.data_dir)
    if installed and not _needs_variant_change(state, desired):
        raise RpcDomainError(_ERR_MODEL_STATE, "语音运行时已就绪")
    active = first_active_job(context, "audiocpp_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        install_kwargs: dict[str, Any] = {}
        # 自动选档保持 install 内部探测路径（含厂商原因文案）；仅显式换档时透传。
        if raw_variant:
            install_kwargs["variant"] = raw_variant
        result = audio_assets.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
            **install_kwargs,
        )
        return (
            f"语音运行时安装完成（{result['variant']}，{result['tag']}）："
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
            f"未知运行时组件：{component or '(空)'}"
            f"（可选：{'、'.join(runtime_manifest.COMPONENTS)}）",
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
