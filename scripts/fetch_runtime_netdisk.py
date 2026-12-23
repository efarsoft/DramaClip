r"""下载运行时离线包所需的全部归档（audio.cpp / llama.cpp 各变体），供上传网盘。

国内直连/单连接代理很容易被限速到 100KB/s 级，本脚本把每个归档切成 8MB 分片、
多连接并发下载（分片落盘即断点，重跑自动跳过已完成分片），下载完成后逐文件核对
文件名、字节数与 SHA256。下载完后用 scripts/package_runtime_netdisk.py 生成可上传
的网盘目录结构。

用法（仓库根）：
    .venv\Scripts\python.exe scripts\fetch_runtime_netdisk.py --dest D:\DramaClip-runtimes-src
    .venv\Scripts\python.exe scripts\fetch_runtime_netdisk.py --dest D:\runtimes --component audio.cpp --variant cuda124
"""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = REPO_ROOT / "service"
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from dramaclip.infra.model_manager import runtime_manifest as rm  # noqa: E402

_MB = 1024 * 1024
_CHUNK = 8 * _MB
_UA = "DramaClip/2.0"


def _sources(url_base: str) -> list[str]:
    """gh-proxy 为主（实测唯一稳定可用），GitHub 直连兜底。"""
    return [f"https://gh-proxy.com/{url_base}", url_base]


def _base_url(component: str, version: str, filename: str) -> str:
    if component == rm.COMPONENT_AUDIO:
        root = "https://github.com/0xShug0/audio.cpp/releases/download"
    else:
        root = "https://github.com/ggml-org/llama.cpp/releases/download"
    return f"{root}/{version}/{filename}"


def _human(n: int) -> str:
    return f"{n / _MB:.1f}MB"


def _fetch_chunk(
    url_base: str,
    start: int,
    end: int,
    part: Path,
    attempts: int = 10,
) -> None:
    """下载一个闭区间分片到 part；成功返回，失败换源/重试。"""
    want = end - start + 1
    if part.is_file() and part.stat().st_size == want:
        return
    last_error = ""
    for attempt in range(1, attempts + 1):
        for source in _sources(url_base):
            tmp = part.with_name(part.name + ".now")
            try:
                req = urllib.request.Request(
                    source,
                    headers={
                        "User-Agent": _UA,
                        "Range": f"bytes={start}-{end}",
                    },
                )
                with urllib.request.urlopen(req, timeout=30) as resp, tmp.open("wb") as sink:
                    got = 0
                    while got < want:
                        block = resp.read(min(1 << 20, want - got))
                        if not block:
                            break
                        sink.write(block)
                        got += len(block)
                if got == want:
                    tmp.replace(part)
                    return
                last_error = f"分片不完整 {got}/{want}"
                tmp.unlink(missing_ok=True)
            except Exception as exc:  # noqa: BLE001 - 换源重试
                last_error = f"{type(exc).__name__}: {exc}"
                tmp.unlink(missing_ok=True)
        time.sleep(min(2 * attempt, 15))
    raise RuntimeError(f"分片 {start}-{end} 多轮重试仍失败：{last_error}")


def _fetch_one(
    dest: Path, component: str, version: str, entry: dict[str, Any], workers: int
) -> None:
    filename = str(entry["filename"])
    size = int(entry["size"])
    sha = str(entry["sha256"])
    target = dest / filename
    if target.is_file():
        try:
            rm.verify_file(target, entry)
            print(f"[skip] {filename}（已存在且校验通过）", flush=True)
            return
        except ValueError as exc:
            print(f"[redo] {filename}：{exc}，删除重下", flush=True)
            target.unlink(missing_ok=True)
    # 旧单连接版本遗留的 .incomplete 不再使用
    target.with_name(target.name + ".incomplete").unlink(missing_ok=True)

    url_base = _base_url(component, version, filename)
    parts_dir = dest / ".parts" / filename
    parts_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[tuple[int, int, int, Path]] = []
    index = 0
    pos = 0
    while pos < size:
        end = min(pos + _CHUNK - 1, size - 1)
        chunks.append((index, pos, end, parts_dir / f"{index:04d}.part"))
        index += 1
        pos = end + 1

    started = time.monotonic()
    stop = threading.Event()

    def report() -> None:
        while not stop.wait(15):
            done = sum(p.stat().st_size for _, _, _, p in chunks if p.is_file())
            elapsed = max(time.monotonic() - started, 0.01)
            print(
                f"       {filename}: {done / size * 100:5.1f}% "
                f"{_human(done)}/{_human(size)}  {done / elapsed / _MB:.1f}MB/s",
                flush=True,
            )

    reporter = threading.Thread(target=report, daemon=True)
    reporter.start()
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_fetch_chunk, url_base, start, end, part)
                for _, start, end, part in chunks
            ]
            for future in futures:
                future.result()
    finally:
        stop.set()
        reporter.join(timeout=1)

    # 全部完成：按序拼接 → 校验 SHA256/大小 → 落位；失败则整个清掉重来。
    print(f"[join] {filename}：{len(chunks)} 个分片下载完成，合并校验…", flush=True)
    assembling = target.with_name(target.name + ".incomplete")
    with assembling.open("wb") as out:
        for _, _, _, part in chunks:
            with part.open("rb") as src:
                shutil.copyfileobj(src, out, length=8 * _MB)
    try:
        actual = assembling.stat().st_size
        if actual != size:
            raise ValueError(f"合并后大小不符：{actual} != {size}")
        assembling.replace(target)
        rm.verify_file(target, entry)
    except Exception:
        target.unlink(missing_ok=True)
        assembling.unlink(missing_ok=True)
        raise
    shutil.rmtree(parts_dir, ignore_errors=True)
    elapsed = max(time.monotonic() - started, 0.01)
    print(
        f"[ ok ] {filename} 完成 {_human(size)} 用时 {elapsed:.0f}s "
        f"（{size / elapsed / _MB:.1f}MB/s，校验通过）",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="下载运行时网盘离线包所需归档")
    parser.add_argument("--dest", type=Path, required=True, help="归档暂存目录")
    parser.add_argument("--component", action="append", choices=rm.COMPONENTS)
    parser.add_argument("--variant", action="append")
    parser.add_argument("--workers", type=int, default=12, help="每文件并发分片连接数")
    args = parser.parse_args()

    dest: Path = args.dest
    dest.mkdir(parents=True, exist_ok=True)
    selected: list[dict[str, Any]] = []
    for component in (args.component or list(rm.COMPONENTS)):
        for variant in rm.variants(component):
            if args.variant and variant not in args.variant:
                continue
            selected.append(rm.manifest_for(component, variant))
    if not selected:
        print("没有匹配的运行时清单", file=sys.stderr)
        return 2

    total_files = 0
    total_bytes = 0
    for manifest in selected:
        for entry in manifest["files"]:
            _fetch_one(
                dest, manifest["component"], manifest["version"], entry, max(1, args.workers)
            )
            total_files += 1
            total_bytes += int(entry["size"])
    print(
        f"[done] {len(selected)} 个变体 / {total_files} 个归档 / {_human(total_bytes)} 已就绪于 {dest}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())