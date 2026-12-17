"""Fun-ASR-Nano 运行时（llama-funasr 二进制）的资产登记与按需下载。

落位 = ``data/tools/funasr-nano/``，两个变体各占一个子目录：``avx2/`` 与 ``cpu/``。
变体取舍实测（2026-12-07，同一集 24s 音频）：AVX2 7.2s，CPU 58.4s——慢 8 倍，
所以两包都下（合计不到 10MB，相对 910MB 权重可忽略），引擎优先 avx2、缺了退 cpu。

模型权重（三份 GGUF）不在这里：那是 ModelSpec ``fun-asr-nano-gguf`` 的事，走
modelscope 下载链路。本模块只管二进制，因为 release 资产不在模型仓库里。

SHA256/字节数按 tag 钉死（GitHub release asset digest，与本地下载实测一致）。
双源：gh-proxy 代理在前、GitHub 直连兜底（与 llama_assets 同序，真机实测代理更稳）。
"""

from __future__ import annotations

import json
import threading
import zipfile
from pathlib import Path
from typing import Any

from dramaclip.infra.model_manager.archive_utils import member_parts as _member_parts
from dramaclip.infra.model_manager.fetch import download_file, require_sha256

NANO_TAG = "runtime-llamacpp-v0.2.6"
_REPO = "modelscope/FunASR"
_DOWNLOAD_ROOT = f"https://github.com/{_REPO}/releases/download"
_PROXY_PREFIX = "https://gh-proxy.com/"

CLI_NAME = "llama-funasr-cli.exe"
_MARKER = "funasr-nano.asset.json"

# (归档名, 变体目录, 精确字节数, sha256)
_Assets = tuple[tuple[str, str, int, str], ...]
_ASSETS: _Assets = (
    (
        "funasr-llamacpp-windows-x64-avx2.zip",
        "avx2",
        5204372,
        "062cda8fefadd31c3e811227116daccf448a8520f4b0bb168d225c896e65ebbd",
    ),
    (
        "funasr-llamacpp-windows-x64.zip",
        "cpu",
        4967457,
        "f6a73a548413ba9fbaf2145263ea66ec53cbdad1fb11790dbeeee493e339492e",
    ),
)


def tool_dir(data_dir: Path) -> Path:
    return data_dir / "tools" / "funasr-nano"


def runtime_dir(data_dir: Path) -> Path | None:
    """优先 avx2，缺了退 cpu；两者都没有返回 None（= 未安装）。"""
    root = tool_dir(data_dir)
    for variant in ("avx2", "cpu"):
        if (root / variant / CLI_NAME).is_file():
            return root / variant
    if (root / CLI_NAME).is_file():
        return root
    return None


def installed(data_dir: Path) -> bool:
    return runtime_dir(data_dir) is not None


def marker_state(data_dir: Path) -> dict[str, Any]:
    """已装标记：tag/变体/文件清单（无标记=旧手动放置，如实 unknown）。"""
    marker = tool_dir(data_dir) / _MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tag": "", "variant": "", "files": []}
    if not isinstance(data, dict):
        return {"tag": "", "variant": "", "files": []}
    return {
        "tag": str(data.get("tag") or ""),
        "variant": str(data.get("variant") or ""),
        "files": [str(f) for f in data.get("files") or [] if isinstance(f, str)],
    }


def _sources_for(name: str) -> list[str]:
    base = f"{_DOWNLOAD_ROOT}/{NANO_TAG}/{name}"
    return [f"{_PROXY_PREFIX}{base}", base]


def _extract_zip_flat(archive: Path, dest: Path) -> list[str]:
    """剥一层仓库前缀 + 扁平化到 dest 根：cli 与随包 dll 必须同层。"""
    landed: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            _member_parts(member.filename)
            if member.is_dir():
                continue
            rel = (
                member.filename.split("/", 1)[1]
                if "/" in member.filename
                else member.filename
            )
            target = dest.joinpath(_member_parts(rel)[-1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member))
            if target.name not in landed:
                landed.append(target.name)
    return landed


def install(
    data_dir: Path,
    *,
    cancel: threading.Event,
    on_progress: Any | None = None,
) -> dict[str, Any]:
    """下载两个变体并解压落位，写标记。返回 {dir, variants, tag}。"""
    dest = tool_dir(data_dir)
    dest.mkdir(parents=True, exist_ok=True)
    landed: list[str] = []
    variants: list[str] = []

    for index, (name, variant, size, sha) in enumerate(_ASSETS):
        if cancel.is_set():
            raise RuntimeError("已取消")
        expected = require_sha256(sha, label=name)
        archive = dest / name
        last: Exception | None = None
        for url in _sources_for(name):
            if cancel.is_set():
                raise RuntimeError("已取消")
            try:
                download_file(url, archive, size, expected_sha256=expected, cancel=cancel)
                last = None
                break
            except Exception as exc:  # noqa: BLE001 - 双源容错
                last = exc
        if last is not None:
            raise RuntimeError(f"{name} 全部源下载失败: {last}") from last
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                _member_parts(member.filename)
        landed.extend(_extract_zip_flat(archive, dest / variant))
        archive.unlink(missing_ok=True)
        variants.append(variant)
        if on_progress is not None:
            on_progress(min(95.0, (index + 1) / len(_ASSETS) * 95), f"解压 {variant}")
        if cancel.is_set():
            raise RuntimeError("已取消")

    if runtime_dir(data_dir) is None:
        raise RuntimeError(
            f"解压后未找到 {CLI_NAME}——归档形状变了，需要更新资产登记"
        )

    marker = {"tag": NANO_TAG, "variant": "+".join(variants), "files": sorted(set(landed))}
    (dest / _MARKER).write_text(
        json.dumps(marker, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    if on_progress is not None:
        on_progress(100.0, "完成")
    return {"dir": str(dest), "variants": variants, "tag": NANO_TAG}
