"""设备画像：视觉档位 cap 与模型名后缀一一对应，显存门槛按档位给出。"""

from __future__ import annotations

from dramaclip.infra import device_profile


def test_visual_caps_cover_qwen_and_gemma_suffixes() -> None:
    snapshot = {"vendor": "nvidia", "name": "RTX", "memory_total_mb": 0}
    cpu = device_profile.profile(snapshot, visual_backend="cpu")
    assert set(cpu["caps"]) == {
        "local_visual_2b",
        "local_visual_4b",
        "local_visual_8b",
        "local_visual_e4b",
        "local_visual_e2b",
    }


def test_visual_caps_gate_gemma_by_vram_like_qwen() -> None:
    gpu_5gb = device_profile.profile(
        {"vendor": "nvidia", "name": "RTX 3060", "memory_total_mb": 5 * 1024},
        visual_backend="cuda",
    )
    assert "local_visual_2b" in gpu_5gb["caps"] and "local_visual_e2b" in gpu_5gb["caps"]
    assert "local_visual_4b" not in gpu_5gb["caps"] and "local_visual_e4b" not in gpu_5gb["caps"]
    assert "local_visual_8b" not in gpu_5gb["caps"]

    gpu_8gb = device_profile.profile(
        {"vendor": "nvidia", "name": "Quadro M4000", "memory_total_mb": 8 * 1024},
        visual_backend="cuda",
    )
    assert {"local_visual_8b", "local_visual_e4b"} <= set(gpu_8gb["caps"])
