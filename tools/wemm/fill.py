"""补下缺失分块并合并、校验。用于 dl.py 被中断后的收尾。

用法：
    python tools/wemm/fill.py
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import requests

ROOT = Path(r"D:\PersonProjects\DramaClip\data\models\wemm-video-2b")
CHUNK = 32 * 1024 * 1024
SIZES = {
    "model-00001-of-00002.safetensors": 4296516368,
    "model-00002-of-00002.safetensors": 2270879536,
}
SUMS = {
    "model-00001-of-00002.safetensors": "2c05a5a88d893d867252b634de82ad03690f3186c6c93004b967c228daa28072",
    "model-00002-of-00002.safetensors": "331cd6f66e76e99e1d5060acdeb6e8ccfe35cf86e6d486ed2a4ad6159466ceec",
}
HOSTS = [
    "https://hf-mirror.com/tencent/WeMM-Video-2B/resolve/main/",
    "https://modelscope.cn/models/Tencent/WeMM-Video-2B/resolve/master/",
]


def grab(url: str, start: int, end: int, dest: Path) -> None:
    last = None
    for host in HOSTS:
        for attempt in range(4):
            try:
                r = requests.get(
                    host + url, headers={"Range": f"bytes={start}-{end - 1}"},
                    stream=True, timeout=120,
                )
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                data = b"".join(r.iter_content(1024 * 512))
                if len(data) != end - start:
                    raise RuntimeError(f"长度 {len(data)} != {end - start}")
                tmp = dest.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(dest)
                print(f"  补上 {dest.name} ({len(data)/1048576:.0f}MB) via {host.split('/')[2]}")
                return
            except Exception as e:  # noqa: BLE001
                last = e
    raise RuntimeError(f"{dest.name} 仍失败: {last}")


def main() -> int:
    for name, total in SIZES.items():
        parts = ROOT / f".{name}.parts"
        parts.mkdir(exist_ok=True)
        need = (total + CHUNK - 1) // CHUNK
        missing = [i for i in range(need) if not (parts / f"{i:05d}").exists()]
        print(f"{name}: {need} 块, 缺 {missing}")
        for i in missing:
            grab(name, i * CHUNK, min((i + 1) * CHUNK, total), parts / f"{i:05d}")

        final = ROOT / name
        tmp = final.with_suffix(".merging")
        with open(tmp, "wb") as w:
            for i in range(need):
                w.write((parts / f"{i:05d}").read_bytes())
        tmp.replace(final)

        h = hashlib.sha256()
        with open(final, "rb") as f:
            for b in iter(lambda: f.read(8 << 20), b""):
                h.update(b)
        ok = h.hexdigest() == SUMS[name]
        print(f"{'OK ' if ok else 'BAD'} {name} {final.stat().st_size/1073741824:.2f}GB {h.hexdigest()[:16]}")
        if not ok:
            return 1
    print("全部校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())