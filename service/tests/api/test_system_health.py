"""system.health：设备画像唯一装配点——GPU 快照 + llama.cpp 视觉后端。"""

from __future__ import annotations

from typing import Any

import pytest

_NONE = {
    "ready": True,
    "vendor": "none",
    "name": "",
    "driver_version": "",
    "max_cuda_version": "",
    "memory_total_mb": 0,
    "compute_cap": "",
    "adapters": [],
}


def test_health_assembles_device_profile_from_gpu_and_visual_backend(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import system as system_api
    from dramaclip.infra import device_profile as dp
    from dramaclip.infra import gpu as gpu_mod
    from dramaclip.infra import llama_device

    seen: dict[str, Any] = {}

    def fake_profile(snapshot: dict[str, Any], *, visual_backend: str = "") -> dict[str, Any]:
        seen["snapshot"] = snapshot
        seen["visual_backend"] = visual_backend
        return {"summary": "stub", "caps": []}

    monkeypatch.setattr(gpu_mod, "snapshot", lambda force=False: dict(_NONE))
    monkeypatch.setattr(dp, "profile", fake_profile)
    monkeypatch.setattr(llama_device, "server_exe", lambda _d: tmp_path / "llama-server.exe")
    monkeypatch.setattr(llama_device, "build_backend", lambda _p: "cpu")

    result = system_api.health({}, tmp_path)

    assert seen["snapshot"]["vendor"] == "none"
    assert seen["visual_backend"] == "cpu", "profile 必须收到 llama.cpp 实际构建后端"
    assert result["gpu_info"]["vendor"] == "none"
    assert result["device_profile"]["summary"] == "stub"
    assert result["status"] == "ok"
    assert result["ffmpeg_version"]


def test_health_without_data_dir_skips_visual_backend_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.api import system as system_api
    from dramaclip.infra import device_profile as dp
    from dramaclip.infra import gpu as gpu_mod

    seen: dict[str, Any] = {}

    def fake_profile(snapshot: dict[str, Any], *, visual_backend: str = "") -> dict[str, Any]:
        seen["visual_backend"] = visual_backend
        return {"summary": "stub", "caps": []}

    monkeypatch.setattr(gpu_mod, "snapshot", lambda force=False: dict(_NONE))
    monkeypatch.setattr(dp, "profile", fake_profile)

    result = system_api.health({}, None)

    assert seen["visual_backend"] == ""
    assert result["status"] == "ok"
