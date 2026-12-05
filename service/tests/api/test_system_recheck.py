"""system.recheck：一次聚合三份读数，且保持分源容错（2026-12-05 A0-4）。"""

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
def light_health(monkeypatch: pytest.MonkeyPatch) -> Any:
    """把 health 的三处重活换掉：真实探测在这里不重要，只验装配与容错。"""
    from dramaclip.infra import device_profile as dp
    from dramaclip.infra import gpu as gpu_mod
    from dramaclip.infra import machine
    from dramaclip.infra.ffmpeg import binaries

    monkeypatch.setattr(gpu_mod, "snapshot", lambda force=False: dict(_NONE_GPU))
    monkeypatch.setattr(
        dp, "profile", lambda *_a, **_k: {"tier": "none", "caps": {}, "recommendation": ""}
    )
    monkeypatch.setattr(
        machine,
        "specs",
        lambda force=False: {
            "ram_total_gb": 32.0,
            "ram_free_gb": 16.0,
            "disk_free_gb": 100.0,
        },
    )
    monkeypatch.setattr(binaries, "version", lambda force=False: "8.1.1")
    return None


def test_recheck_aggregates_three_readings(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, light_health: None
) -> None:
    from dramaclip.api import system as system_api
    from dramaclip.infra.model_manager import cuda_runtime, tts_runtime

    monkeypatch.setattr(
        cuda_runtime, "status", lambda _d: {"cublas": True, "cudnn": True, "installed": True}
    )
    monkeypatch.setattr(
        tts_runtime, "status", lambda _d: {"installed": False, "dir": "x", "groups": {}}
    )

    result = system_api.recheck({}, tmp_path)

    assert result["health"]["ffmpeg_version"] == "8.1.1"
    assert result["cuda"] == {"cublas": True, "cudnn": True, "installed": True}
    assert result["local_runtime"]["installed"] is False


def test_recheck_one_probe_failure_does_not_kill_health(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, light_health: None
) -> None:
    """分源容错：本地环境安装态探不到 → 该份为 None，health 照常返回。

    选 ``tts_runtime.status`` 而不是 CUDA：health 自身也读 ``cuda_runtime.status``
    拼设备档位，CUDA 探针失败本来就会让 health 一起失败（既有耦合，不是本次引入）。
    """
    from dramaclip.api import system as system_api
    from dramaclip.infra.model_manager import cuda_runtime, tts_runtime

    monkeypatch.setattr(cuda_runtime, "status", lambda _d: {"installed": True})

    def boom(_d: Any) -> dict[str, Any]:
        raise OSError("venv 目录不可读")

    monkeypatch.setattr(tts_runtime, "status", boom)

    result = system_api.recheck({}, tmp_path)

    assert result["local_runtime"] is None, "失败的那份必须显式 null，不能冒充「未安装」"
    assert result["cuda"] == {"installed": True}
    assert result["health"]["status"] == "ok"


def test_recheck_health_failure_propagates(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, light_health: None
) -> None:
    """health 本身失败是整体失败：前端要据此显示「服务端未给出原因」。"""
    from dramaclip.api import system as system_api
    from dramaclip.infra import gpu as gpu_mod

    def boom(force: bool = False) -> dict[str, Any]:
        raise RuntimeError("探测崩了")

    monkeypatch.setattr(gpu_mod, "snapshot", boom)

    with pytest.raises(RuntimeError):
        system_api.recheck({}, tmp_path)


def test_recheck_without_data_dir_returns_null_env() -> None:
    from dramaclip.api import system as system_api

    result = system_api.recheck({}, None)
    assert result["cuda"] is None
    assert result["local_runtime"] is None
    assert "status" in result["health"]
