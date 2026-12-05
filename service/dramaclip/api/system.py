"""system 命名空间：ping / health / shutdown（W1 全量）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from dramaclip.infra import device_profile, gpu, llama_device, machine
from dramaclip.infra.ffmpeg import binaries
from dramaclip.infra.model_manager import cuda_runtime, tts_runtime
from dramaclip.transport.rpc import Router

_STARTED_AT = time.monotonic()


def health(params: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """system.health：GPU 快照 + 各处安装态 marker → 设备档位与各引擎能力结论。

    安装态一律按调用方传入的 data_dir 读——档位表若与解析入口各读一份真相，
    界面上就会和实际执行结论打架。
    """
    force_refresh = bool(params.get("refresh"))
    gpu_snapshot = gpu.snapshot(force=force_refresh)
    return {
        "status": "ok",
        "uptime_s": round(time.monotonic() - _STARTED_AT, 1),
        "gpu_info": gpu_snapshot,
        "device_profile": device_profile.profile(
            gpu_snapshot,
            cuda_runtime.status(data_dir)["installed"] if data_dir is not None else False,
            separation_ort=tts_runtime.ort_state(data_dir) if data_dir is not None else None,
            torch_variant=tts_runtime.torch_variant(data_dir) if data_dir is not None else None,
            visual_cuda_build=(
                llama_device.has_cuda_build(llama_device.server_exe(data_dir))
                if data_dir is not None
                else False
            ),
        ),
        "ram_total_gb": machine.specs(force=force_refresh).get("ram_total_gb"),
        "ram_free_gb": machine.specs().get("ram_free_gb"),
        "disk_free_gb": machine.specs().get("disk_free_gb"),
        "ffmpeg_version": binaries.version(force=force_refresh),
    }


def recheck(params: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """system.recheck：一次取回本机健康 + CUDA 运行库 + 本地智能环境三份读数。

    为什么存在（2026-12-05 A0-4）：前端「重新检测」原来发三个独立 RPC，且
    ``system.health`` / ``models.runtime_status`` / ``models.local_runtime_status``
    全在只读轻量清单里——三个请求挤进两个 worker 的查询池，必然有一个排队。
    聚合成单入口后并发面从 3 降到 1，且三份数据同刻，不会出现「健康已刷新、
    环境还是上一轮」。

    ``refresh=True`` 时 GPU 探测走后台刷新（非阻塞），先返回已知值。

    分源容错：health 失败则整体抛（前端走「服务端未给出原因」）；两个安装态
    各自 try，一份探不到只把该份置 None，不拖垮健康读数（与原三个独立
    RPC 的容错边界一致，2026-12-05 A0-4）。
    """
    force_refresh = bool(params.get("refresh"))
    if data_dir is None:
        return {
            "health": health({"refresh": force_refresh}, None),
            "cuda": None,
            "local_runtime": None,
        }
    try:
        cuda = cuda_runtime.status(data_dir)
    except Exception:  # noqa: BLE001 - 分源容错：安装态探不到只降该份
        cuda = None
    try:
        local_runtime = tts_runtime.status(data_dir)
    except Exception:  # noqa: BLE001 - 同上
        local_runtime = None
    return {
        "health": health({"refresh": force_refresh}, data_dir),
        "cuda": cuda,
        "local_runtime": local_runtime,
    }


def register(
    router: Router,
    *,
    service_version: str,
    protocol_version: int,
    shutdown: Callable[[], None],
    data_dir: Any = None,
) -> None:
    """注册 system.* 方法。data_dir 供设备档位读 CUDA 运行库安装态。"""

    def ping(_params: dict[str, Any]) -> dict[str, Any]:
        return {"service_version": service_version, "protocol_version": protocol_version}

    def _shutdown(_params: dict[str, Any]) -> dict[str, Any]:
        shutdown()
        return {"ok": True}

    router.register("system.ping", ping)
    router.register("system.health", lambda params: health(params, data_dir))
    router.register("system.recheck", lambda params: recheck(params, data_dir))
    router.register("system.shutdown", _shutdown)
