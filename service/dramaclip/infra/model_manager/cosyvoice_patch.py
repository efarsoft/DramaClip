"""CosyVoice 上游源码的运行时兼容补丁。"""

from __future__ import annotations

from pathlib import Path


def patch_cosyvoice_training_imports(src_dir: Path) -> None:
    """让训练专用 pyworld 导入失败时不拖垮 CosyVoice 推理。

    上游 ``cosyvoice/dataset/processor.py`` 在模块顶层 ``import pyworld``，而该文件会被
    推理配置间接导入；pyworld 只有 cp38 Windows 轮，Python 3.11 终端机装它要 MSVC。
    pyworld 只在训练 ``compute_f0`` 用到，推理链不调用，因此改为可选导入并在真调用时
    明确报错。补丁幂等，修复运行环境时也会替存量源码补上。
    """
    processor = src_dir / "cosyvoice" / "dataset" / "processor.py"
    if not processor.is_file():
        raise RuntimeError(f"CosyVoice 源码缺少 dataset/processor.py：{processor}")
    text = processor.read_text(encoding="utf-8")
    optional_import = "try:\n    import pyworld as pw\nexcept ImportError:\n    pw = None"
    if optional_import in text:
        return
    if "import pyworld as pw" not in text:
        raise RuntimeError(
            "CosyVoice 上游 processor.py 形态变化，无法安全应用 pyworld 可选导入补丁"
        )
    patched = text.replace(
        "import pyworld as pw",
        "try:\n    import pyworld as pw\nexcept ImportError:\n    pw = None",
        1,
    )
    needle = "def compute_f0(data, sample_rate, hop_size, mode='train'):\n"
    guard = (
        "def compute_f0(data, sample_rate, hop_size, mode='train'):\n"
        "    if pw is None:\n"
        "        raise RuntimeError('CosyVoice 训练数据处理需要 pyworld；当前推理运行时未安装')\n"
    )
    if needle not in patched:
        raise RuntimeError("CosyVoice 上游 processor.py 缺少 compute_f0，无法安全应用 pyworld 补丁")
    processor.write_text(patched.replace(needle, guard, 1), encoding="utf-8")
