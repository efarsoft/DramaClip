"""CosyVoice 源码补丁：训练专用 pyworld 不得成为推理启动硬依赖。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.infra.model_manager import cosyvoice_patch


def _processor(root: Path) -> Path:
    path = root / "cosyvoice" / "dataset" / "processor.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "import pyworld as pw\n\n"
        "def compute_f0(data, sample_rate, hop_size, mode='train'):\n"
        "    return pw.harvest(data)\n",
        encoding="utf-8",
    )
    return path


def test_patch_makes_pyworld_optional_and_guards_training_use(tmp_path: Path) -> None:
    path = _processor(tmp_path)
    cosyvoice_patch.patch_cosyvoice_training_imports(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "try:\n    import pyworld as pw\nexcept ImportError:\n    pw = None" in text
    assert "if pw is None:" in text
    assert "训练数据处理需要 pyworld" in text


def test_patch_is_idempotent(tmp_path: Path) -> None:
    path = _processor(tmp_path)
    cosyvoice_patch.patch_cosyvoice_training_imports(tmp_path)
    once = path.read_text(encoding="utf-8")
    cosyvoice_patch.patch_cosyvoice_training_imports(tmp_path)
    assert path.read_text(encoding="utf-8") == once
