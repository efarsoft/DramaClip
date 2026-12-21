"""system.recheck：聚合 health（GPU/视觉/内存/磁盘/FFmpeg），失败如实上抛。"""

from __future__ import annotations

from typing import Any

import pytest

_NONE_GPU = {
    "ready": True,
    "vendor": "none",
    "name": "",
    "driver_version": "",
    "max_cuda_version": "",
    "memory_total_mb": 0,
    "compute_cap": "",
    "adapters": [],
}


@pytest.fixture
def light_health(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 health 的重活换掉：只验装配与失败传播。"""
    from dramaclip.infra import device_profile as dp
    from dramaclip.infra import gpu as gpu_mod
    from dramaclip.infra import llama_device, machine
    from dramaclip.infra.ffmpeg import binaries

    monkeypatch.setattr(gpu_mod, "snapshot", lambda force=False: dict(_NONE_GPU))
    monkeypatch.setattr(
        dp,
        "profile",
        lambda *_a, **_k: {"summary": "CPU", "caps": [], "visual_backend": "cpu"},
    )
    monkeypatch.setattr(
        machine,
        "specs",
        lambda force=False: {"ram_total_gb": 32.0, "ram_free_gb": 16.0, "disk_free_gb": 100.0},
    )
    monkeypatch.setattr(llama_device, "server_exe", lambda _d: None)
    monkeypatch.setattr(llama_device, "build_backend", lambda _p: "")
    monkeypatch.setattr(binaries, "version", lambda force=False: "8.1.1")


def test_recheck_aggregates_health_readings(
    tmp_path: Any, light_health: None
) -> None:
    from dramaclip.api import system as system_api

    result = system_api.recheck({}, tmp_path)

    assert set(result) == {"health"}, "recheck 只聚合 health，不再夹带旧 CUDA/本地运行环境"
    health = result["health"]
    assert health["status"] == "ok"
    assert health["ffmpeg_version"] == "8.1.1"
    assert health["ram_total_gb"] == 32.0
    assert health["disk_free_gb"] == 100.0
    assert health["device_profile"]["visual_backend"] == "cpu"


def test_recheck_health_failure_propagates(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, light_health: None
) -> None:
    from dramaclip.api import system as system_api
    from dramaclip.infra import gpu as gpu_mod

    def boom(force: bool = False) -> dict[str, Any]:
        raise RuntimeError("探测崩了")

    monkeypatch.setattr(gpu_mod, "snapshot", boom)

    with pytest.raises(RuntimeError):
        system_api.recheck({}, tmp_path)


def test_recheck_without_data_dir_still_returns_health() -> None:
    from dramaclip.api import system as system_api

    result = system_api.recheck({}, None)
    assert "status" in result["health"]
    assert "device_profile" in result["health"]
