"""IndexTTS 辅助模型完整性补齐（在隔离 TTS venv 内运行）。

上游 ``ensure_models_available`` 只按「文件存在」判齐，72MB 的 4.4GB 半包也会被
当成完成。这里按上游仓库实量字节数校验，损坏文件先删再续传；网络类失败自动重试。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path

_W2V_DIR = "w2v-bert-2.0"
_EXPECTED: dict[str, int] = {
    f"{_W2V_DIR}/config.json": 1874,
    f"{_W2V_DIR}/preprocessor_config.json": 275,
    f"{_W2V_DIR}/conformer_shaw.pt": 2_329_131_983,
    f"{_W2V_DIR}/model.safetensors": 2_322_063_736,
    "bigvgan/config.json": 1405,
    "bigvgan/bigvgan_generator.pt": 449_228_171,
    "semantic_codec_model.safetensors": 177_183_712,
    "campplus_cn_common.bin": 28_036_335,
}


def size_ok(path: Path, expected: int) -> bool:
    try:
        return path.is_file() and path.stat().st_size == expected
    except OSError:
        return False


def invalid_files(cache: Path) -> list[Path]:
    return [cache / rel for rel, size in _EXPECTED.items() if not size_ok(cache / rel, size)]


def _clean(path: Path) -> None:
    path.unlink(missing_ok=True)
    for residue in path.parent.rglob("*.incomplete"):
        if residue.is_file():
            residue.unlink(missing_ok=True)


def _retry(label: str, action: Callable[[], object], attempts: int = 3) -> None:
    for index in range(attempts):
        try:
            action()
            return
        except Exception:
            if index + 1 >= attempts:
                raise
            time.sleep(2 ** index)


def ensure(model_dir: Path, src_dir: Path) -> None:
    sys.path.insert(0, str(src_dir))
    from indextts.utils import model_download as md  # noqa: PLC0415

    cache = model_dir / "hf_cache"
    cache.mkdir(parents=True, exist_ok=True)
    for path in invalid_files(cache):
        size = path.stat().st_size if path.exists() else 0
        print(f">> 删除不完整辅助模型：{path.name}（{size} 字节）", flush=True)
        _clean(path)

    w2v = cache / _W2V_DIR
    if invalid_files(cache):
        print(">> 续传 w2v-bert-2.0...", flush=True)
        _retry("w2v-bert-2.0", lambda: md.snapshot_download(
            "facebook/w2v-bert-2.0", local_dir=str(w2v), max_workers=1,
        ))

    print(">> 补齐 BigVGAN / semantic codec / CAMPPlus...", flush=True)
    _retry("aux", lambda: md.ensure_models_available(str(model_dir)))

    broken = invalid_files(cache)
    if broken:
        for path in broken:
            _clean(path)
        if any(path.is_relative_to(w2v) for path in broken):
            _retry("w2v-bert-2.0", lambda: md.snapshot_download(
                "facebook/w2v-bert-2.0", local_dir=str(w2v), max_workers=1, force_download=True,
            ))
        _retry("aux", lambda: md.ensure_models_available(str(model_dir)))

    broken = invalid_files(cache)
    if broken:
        names = "、".join(str(path.relative_to(cache)) for path in broken)
        raise RuntimeError(f"辅助模型仍不完整：{names}；请检查网络后重试")
    print(">> 辅助模型完整性与字节数校验通过", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--src", required=True)
    args = parser.parse_args()
    ensure(Path(args.model_dir), Path(args.src))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
