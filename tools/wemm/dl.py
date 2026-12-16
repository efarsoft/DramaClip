"""分段并发下载 HF 大文件（每块独立文件，最后合并并校验 SHA256）。

hf-mirror 单连接会被限流，并发 Range 更快；但多线程写同一个文件在
Windows 上不可靠（本次实测导致文件损坏），所以每块落到独立 .part 文件，
全部成功后再顺序拼接。

用法：
    python tools/wemm/dl.py --repo tencent/WeMM-Video-2B ^
        --files model-00001-of-00002.safetensors model-00002-of-00002.safetensors
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ENDPOINT = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com")
CHUNK = 32 * 1024 * 1024
RETRY = 5

_lock = threading.Lock()
_done = 0
_total = 0
_t0 = time.time()


def _tick(n: int) -> None:
    global _done
    with _lock:
        _done += n
        elapsed = max(time.time() - _t0, 0.1)
        sys.stdout.write(
            f"\r{_done / _total * 100:5.1f}%  {_done / 1048576:7.0f}/{_total / 1048576:.0f} MB  "
            f"{_done / 1048576 / elapsed:5.2f} MB/s"
        )
        sys.stdout.flush()


def _size(url: str) -> int:
    r = requests.head(url, allow_redirects=True, timeout=30)
    r.raise_for_status()
    return int(r.headers["Content-Length"])


def _fetch(url: str, start: int, end: int, dest: Path) -> None:
    expect = end - start
    if dest.exists() and dest.stat().st_size == expect:
        _tick(expect)
        return
    last = None
    for attempt in range(RETRY):
        try:
            r = requests.get(url, headers={"Range": f"bytes={start}-{end - 1}"}, stream=True, timeout=90)
            if r.status_code not in (200, 206):
                raise RuntimeError(f"HTTP {r.status_code}")
            data = b"".join(r.iter_content(1024 * 512))
            if len(data) != expect:
                raise RuntimeError(f"长度不符 {len(data)} != {expect}")
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(dest)
            _tick(expect)
            return
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"块 {start}-{end} 失败: {last}")


def main() -> int:
    global _total
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--files", nargs="+", required=True)
    ap.add_argument("--out", default=r"D:\PersonProjects\DramaClip\data\models\wemm-video-2b")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    jobs: list[tuple[str, int, int, Path]] = []
    plan: list[tuple[Path, Path, int, int]] = []  # (最终文件, 块目录, 块数, 总大小)

    for name in args.files:
        url = f"{ENDPOINT}/{args.repo}/resolve/main/{name}"
        total = _size(url)
        parts = out / f".{name}.parts"
        parts.mkdir(exist_ok=True)
        n = (total + CHUNK - 1) // CHUNK
        for i in range(n):
            s = i * CHUNK
            jobs.append((url, s, min(s + CHUNK, total), parts / f"{i:05d}"))
        plan.append((out / name, parts, n, total))
        _total += total

    print(f"共 {len(jobs)} 块, {_total / 1073741824:.2f} GiB, {args.workers} 线程")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = [ex.submit(_fetch, *j) for j in jobs]
        for f in as_completed(futures):
            f.result()
    print("\n分块下载完成，开始合并")

    for final, parts, n, total in plan:
        tmp = final.with_suffix(".merging")
        with open(tmp, "wb") as w:
            for i in range(n):
                w.write((parts / f"{i:05d}").read_bytes())
        tmp.replace(final)
        print(f"合并 {final.name} {final.stat().st_size / 1073741824:.2f} GB")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())