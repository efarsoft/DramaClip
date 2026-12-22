"""audio.cpp / llama.cpp 在线归档安装共用的下载—解压—原子替换管道。

两个运行时的选档决策（``variant_for`` / ``variant_reason``）、归档字节表、解压
形态（保留目录树 vs 扁平化）、必需可执行文件与装后钩子（如 audio 补 VAD）因上游
包结构不同，仍由各资产模块以参数/回调提供；本模块只固化原本在两个 ``install``
里逐行重复的 I/O 流程，避免修一处下载、校验或回滚缺陷时漏改另一个组件。

离线导入（``runtime_manifest.install_local``）的来源与清单校验不同，不走这条管道。
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.infra import gpu
from dramaclip.infra.model_manager.archive_utils import member_parts
from dramaclip.infra.model_manager.fetch import (
    download_file as _download_file,
)
from dramaclip.infra.model_manager.fetch import (
    require_sha256 as _require_sha256,
)

Asset = tuple[str, int, str]  # (归档文件名, 字节数, sha256)
Extract = Callable[[Path, Path], list[str]]
SourcesFor = Callable[[str], list[str]]
AfterReplace = Callable[[], None]
Downloader = Callable[..., None]
ShaChecker = Callable[..., str]


def select_variant(
    variant_for: Callable[..., str],
    variant_reason: Callable[..., str],
    explicit: str | None,
) -> tuple[str, str]:
    """解析要安装的变体与给人看的原因。

    ``explicit`` 非空表示用户/调用方指定（如崩溃后手动换装 CPU），不再跑显卡探测；
    否则读显卡缓存快照，交给各组件自己的选型阶梯与原因文案。
    """
    if explicit is not None:
        return explicit, f"指定 {explicit} 档"
    snapshot = gpu.snapshot_sync()
    raw = snapshot.get("adapters") or []
    adapters = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
    max_cuda = str(snapshot.get("max_cuda_version") or "")
    compute_cap = str(snapshot.get("compute_cap") or "")
    chosen = variant_for(adapters, max_cuda, compute_cap)
    vendor = str(snapshot.get("vendor") or "")
    reason = variant_reason(chosen, max_cuda, compute_cap, vendor)
    return chosen, reason


def install_archives(
    data_dir: Path,
    *,
    tag: str,
    marker_name: str,
    variant: str,
    reason: str,
    assets: tuple[Asset, ...],
    dest: Path,
    sources_for: SourcesFor,
    extract: Extract,
    required_files: tuple[str, ...],
    cancel: threading.Event,
    on_progress: Callable[[float, str], None] | None = None,
    after_replace: AfterReplace | None = None,
    # 由调用方显式传入本模块命名空间内的下载/校验函数：测试 monkeypatch 的是
    # ``audio_assets.download_file`` 这类模块属性，静态绑定到本模块会让补丁失效。
    download_file: Downloader = _download_file,
    require_sha256: ShaChecker = _require_sha256,
) -> dict[str, Any]:
    """下载全部归档并校验，再统一解压、原子替换 ``dest``。

    先下完所有包再解压、先备份旧目录再切换：任一步失败都清理半成品并把备份还原，
    不留下「只有 exe、缺运行库」或新旧文件混杂的半装状态。``after_replace`` 在新
    目录切换成功、旧备份删除后执行（如补齐随包资产、清熔断账）；它失败时新版本
    已经落位，不再回滚二进制，异常照常上抛。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{dest.name}.install-", dir=str(dest.parent)))
    backup: Path | None = None
    try:
        archives: list[Path] = []
        for name, size, sha in assets:
            if cancel.is_set():
                raise RuntimeError("已取消")
            expected_sha = require_sha256(sha, label=name)
            archive = staging / name
            last: Exception | None = None
            for url in sources_for(name):
                if cancel.is_set():
                    raise RuntimeError("已取消")
                try:
                    download_file(
                        url, archive, size, expected_sha256=expected_sha, cancel=cancel
                    )
                    last = None
                    break
                except Exception as exc:  # noqa: BLE001 - 多源失败要保留最后一个原因
                    last = exc
            if last is not None:
                archive.unlink(missing_ok=True)
                for done_archive in archives:
                    done_archive.unlink(missing_ok=True)
                raise RuntimeError(f"{name} 全部源下载失败: {last}") from last
            archives.append(archive)
            if on_progress is not None:
                on_progress(min(80.0, len(archives) / len(assets) * 80), f"下载 {name}")

        landed: list[str] = []
        for index, archive in enumerate(archives):
            if cancel.is_set():
                raise RuntimeError("已取消")
            # 解压前先做路径安全校验（拒绝绝对路径/盘符/目录穿越）；extract 内部
            # 落盘前会再校验一次，这里提前扫完整个归档，避免边解边写。
            with zipfile.ZipFile(archive) as zf:
                for member in zf.infolist():
                    member_parts(member.filename)
            landed.extend(extract(archive, staging))
            archive.unlink(missing_ok=True)
            if on_progress is not None:
                on_progress(
                    min(99.0, 80 + (index + 1) / len(archives) * 19),
                    f"解压 {archive.name}",
                )

        missing = [name for name in required_files if not (staging / name).is_file()]
        if missing:
            raise RuntimeError(
                f"解压后未找到 {' / '.join(missing)}，请更新资产登记"
            )

        marker = {"tag": tag, "variant": variant, "files": sorted(set(landed))}
        (staging / marker_name).write_text(
            json.dumps(marker, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        if dest.exists():
            backup = dest.parent / f".{dest.name}.backup-{uuid.uuid4().hex}"
            dest.rename(backup)
        staging.rename(dest)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
        if after_replace is not None:
            after_replace()
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists() and not dest.exists():
            backup.rename(dest)
        raise
    if on_progress is not None:
        on_progress(100.0, "完成")
    return {
        "dir": str(dest),
        "variant": variant,
        "tag": tag,
        "variant_reason": reason,
    }
