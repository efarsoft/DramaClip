"""模型运行时资产的安装/状态接口：CUDA、llama.cpp、audio.cpp 与旧本地语音环境。"""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import first_active_job, launch_threaded_job
from dramaclip.api.model_errors import _ERR_IMPORT_PARAM, _ERR_MODEL_STATE
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.transport.rpc import RpcDomainError


def runtime_status(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """CUDA 运行库安装态（GpuCard 状态机第四档的判据）。"""
    from dramaclip.infra.model_manager import cuda_runtime

    return cuda_runtime.status(context.data_dir)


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


def nano_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """Fun-ASR-Nano 精修通道的资产就绪度（模型权重 + 运行时二进制两段）。"""
    from dramaclip.infra.model_manager import nano_assets

    models_dir = context.data_dir / "models"
    spec = downloader.spec_by_id("fun-asr-nano-gguf")
    model_ready = spec is not None and registry.find(spec, models_dir) is not None
    runtime = nano_assets.runtime_dir(context.data_dir)
    return {
        "model_ready": model_ready,
        "runtime_ready": runtime is not None,
        "ready": model_ready and runtime is not None,
        "runtime_dir": str(runtime) if runtime is not None else "",
        "size_label": spec.size_label if spec is not None else "",
        "ready_reason": (
            "权重与运行时都在"
            if model_ready and runtime is not None
            else "权重未下载" if not model_ready else "运行时未安装"
        ),
        **nano_assets.marker_state(context.data_dir),
    }


def nano_install(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """一键下载 Fun-ASR-Nano 运行时（约 10MB，作业模式）。

    权重不走这里：那份是 910MB 的模型资产，用既有的 models.download 链路
    （fun-asr-nano-gguf），前端按 nano_status 的缺口分别补。
    """
    from dramaclip.infra.model_manager import nano_assets

    if nano_assets.installed(context.data_dir):
        raise RpcDomainError(_ERR_MODEL_STATE, "Fun-ASR-Nano 运行时已就绪")
    active = first_active_job(context, "funasr_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        result = nano_assets.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return f"Fun-ASR-Nano 运行时安装完成（{'+'.join(result['variants'])}）"

    job_id = launch_threaded_job(
        context,
        job_type="funasr_runtime",
        ref_id="funasr-nano-runtime",
        thread_prefix="funasr-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def install_runtime(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """下载并启用 CUDA 运行库（作业模式：进度走 set_progress，可取消）。"""
    from dramaclip.infra.model_manager import cuda_runtime

    if cuda_runtime.status(context.data_dir)["installed"]:
        raise RpcDomainError(_ERR_MODEL_STATE, "CUDA 运行库已安装")
    active = first_active_job(context, "cuda_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        cuda_runtime.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent: context.job_store.set_progress(
                job_id, float(percent), "下载 CUDA 运行库"
            ),
        )
        return "CUDA 运行库安装完成，重启服务后对已运行进程生效"

    job_id = launch_threaded_job(
        context,
        job_type="cuda_runtime",
        ref_id="cuda-runtime",
        thread_prefix="cuda-runtime",
        work=_install,
    )
    return {"job_id": job_id}



def local_runtime_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """本地识别运行环境安装态（按能力分组：funasr / torch）。"""
    from dramaclip.infra.model_manager import tts_runtime

    return tts_runtime.status(context.data_dir)


def install_local_runtime(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """引导本地识别运行环境安装（诚实命名的入口）。

    ``repair=true``：环境看起来装好了也照跑。安装流程每一步都是幂等的（uv/venv 已在
    就跳过、依赖按 pin 收敛重装），所以「重跑一遍」就是可用的修复手段——此前那句
    「已就绪」的拒装把这条唯一的修复路堵死了，而报错又让用户去点一个装好之后就不
    再出现的按钮（2026-12-08 真机六条出片全红）。
    """
    return _install_local_runtime(
        context,
        ready_label="本地识别运行环境已就绪",
        repair=bool(params.get("repair")),
    )


def _failure_with_origin(exc: Exception) -> str:
    """异常消息带上最内层业务帧（文件:行 函数名）。

    `'NoneType' object is not subscriptable` 这类无上下文报错（真机 2026-11-13：
    运行环境安装作业只落了这一句，无从排查）必须有出处可查——取 traceback 里
    最深一帧本仓库代码，不动原消息语义。
    """
    frames = [
        f for f in traceback.extract_tb(exc.__traceback__)
        if "dramaclip" in Path(f.filename).as_posix().lower()
    ]
    if not frames:
        return str(exc)
    last = frames[-1]
    return f"{exc}（出处：{Path(last.filename).name}:{last.lineno} {last.name}）"


def _install_local_runtime(
    context: AppContext, *, ready_label: str, repair: bool = False
) -> dict[str, Any]:
    from dramaclip.infra.model_manager import tts_runtime

    state = tts_runtime.status(context.data_dir)
    groups = state.get("groups") or {}
    # 拒装判据 = 全能力组齐备：存量已装用户（双栈 ok 但缺 E-2 新组）必须能触发
    # 补装，不能被旧的「双栈即 installed」口径挡在门外。repair 显式要求时不拒——
    # 「装好了但坏了」正是最需要重跑一遍的那一类，而安装流程每步幂等。
    if not repair and state["installed"] and groups.get("funasr"):
        raise RpcDomainError(_ERR_MODEL_STATE, ready_label)
    active = first_active_job(context, "local_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        tts_runtime.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return "本地识别运行环境安装完成"

    job_id = launch_threaded_job(
        context,
        job_type="local_runtime",
        ref_id="local-runtime",
        thread_prefix="local-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}
