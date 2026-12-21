"""system 命名空间：ping / health / shutdown（W1 全量）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from dramaclip.infra import device_profile, gpu, llama_device, machine
from dramaclip.infra.ffmpeg import binaries
from dramaclip.transport.rpc import Router

_STARTED_AT = time.monotonic()


def health(params: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """system.health：GPU 快照 → 设备画像与本地视觉能力结论。"""
    force_refresh = bool(params.get("refresh"))
    gpu_snapshot = gpu.snapshot(force=force_refresh)
    return {
        "status": "ok",
        "uptime_s": round(time.monotonic() - _STARTED_AT, 1),
        "gpu_info": gpu_snapshot,
        "device_profile": device_profile.profile(
            gpu_snapshot,
            visual_backend=(
                llama_device.build_backend(llama_device.server_exe(data_dir))
                if data_dir is not None
                else ""
            ),
        ),
        "ram_total_gb": machine.specs(force=force_refresh).get("ram_total_gb"),
        "ram_free_gb": machine.specs().get("ram_free_gb"),
        "disk_free_gb": machine.specs().get("disk_free_gb"),
        "ffmpeg_version": binaries.version(force=force_refresh),
    }


def recheck(params: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """system.recheck：一次取回本机健康读数（前端「重新检测」聚合入口）。"""
    force_refresh = bool(params.get("refresh"))
    return {"health": health({"refresh": force_refresh}, data_dir)}


def register(
    router: Router,
    *,
    service_version: str,
    protocol_version: int,
    shutdown: Callable[[], None],
    data_dir: Any = None,
) -> None:
    """注册 system.* 方法。"""

    def ping(_params: dict[str, Any]) -> dict[str, Any]:
        return {"service_version": service_version, "protocol_version": protocol_version}

    def _shutdown(_params: dict[str, Any]) -> dict[str, Any]:
        shutdown()
        return {"ok": True}

    router.register("system.ping", ping)
    router.register("system.health", lambda params: health(params, data_dir))
    router.register("system.recheck", lambda params: recheck(params, data_dir))
    router.register("system.shutdown", _shutdown)
