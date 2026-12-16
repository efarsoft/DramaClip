"""按官方 SHA256SUMS 校验已下载的权重文件。"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

SUMS = {
    "model-00001-of-00002.safetensors": "2c05a5a88d893d867252b634de82ad03690f3186c6c93004b967c228daa28072",
    "model-00002-of-00002.safetensors": "331cd6f66e76e99e1d5060acdeb6e8ccfe35cf86e6d486ed2a4ad6159466ceec",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else r"D:\PersonProjects\DramaClip\data\models\wemm-video-2b")
    bad = 0
    for name, expect in SUMS.items():
        p = root / name
        if not p.exists():
            print(f"MISSING {name}")
            bad += 1
            continue
        got = sha256(p)
        ok = got == expect
        print(f"{'OK  ' if ok else 'BAD '} {name}  {p.stat().st_size/1073741824:.2f}GB  {got[:16]}")
        bad += 0 if ok else 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())