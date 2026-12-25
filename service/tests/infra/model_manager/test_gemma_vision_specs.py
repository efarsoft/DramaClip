"""Gemma 4 视觉档位：登记、落盘布局与 llama-server 会话发现口径一致。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.vision import runtime
from dramaclip.infra.model_manager import downloader, registry


def test_gemma_vision_specs_land_as_main_and_mmproj(tmp_path: Path) -> None:
    models = tmp_path / "models"
    expected = {
        "gemma-4-e4b": (
            "ggml-org/gemma-4-E4B-it-GGUF",
            ("gemma-4-E4B-it-Q4_0.gguf", "mmproj-gemma-4-E4B-it-Q8_0.gguf"),
        ),
        "gemma-4-e2b": (
            "ggml-org/gemma-4-E2B-it-GGUF",
            ("gemma-4-E2B-it-Q4_0.gguf", "mmproj-gemma-4-E2B-it-Q8_0.gguf"),
        ),
    }
    for model_id, (repo, files) in expected.items():
        spec = downloader.spec_by_id(model_id)
        assert spec is not None
        assert spec.kind == "vision" and spec.engine == "gemma4_vl"
        assert spec.repo_id == repo and spec.ms_repo == repo
        assert spec.placement == f"vl/{model_id}"
        assert spec.download_files == files and spec.required_files == files
        assert registry.engine_ready(spec) is True
        for rel in files:
            dest = downloader._dest(models, spec, rel)
            assert dest == models / spec.placement / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"GGUF")
        assert registry.detect_status(models, spec)["status"] == "installed"
        assert registry.verify(models, spec)["ok"] is True

        exe = tmp_path / "tools" / "llama.cpp" / "llama-server.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"MZ")
        session = runtime.open_session(
            tmp_path, models, {"vision.model": model_id, "vision.device": "cpu"}
        )
        assert session is not None and session.model_id == model_id
        assert session._model.name == files[0]  # noqa: SLF001 - 同包测试边界
        assert session._mmproj.name == files[1]  # noqa: SLF001 - 同包测试边界
        session.close()
