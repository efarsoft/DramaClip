"""受限归档解包：只允许目录与常规文件落入目标目录。

归档来自第三方镜像或 GitHub，成员名属于外部输入。统一在写入前校验路径形状，
拒绝绝对路径、盘符与 ``..`` 逃逸；tar 额外跳过符号链接与硬链接，且绝不使用
``extractall``。
"""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path


def member_parts(name: str) -> tuple[str, ...]:
    """校验成员名并返回规范化路径段；路径逃逸直接报错。"""
    parts = tuple(p for p in name.replace("\\", "/").split("/") if p not in ("", "."))
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":") or not parts:
        raise RuntimeError(f"归档成员是绝对路径，拒绝解包：{name!r}")
    if ".." in parts:
        raise RuntimeError(f"归档成员路径逃逸目标目录，拒绝解包：{name!r}")
    return parts


def extract_zip_stripped(archive: Path, dest: Path) -> None:
    """GitHub zip 有一层 <repo>-<rev>/ 前缀，剥掉后落 dest。"""
    with zipfile.ZipFile(archive) as zf:
        prefix = zf.namelist()[0].split("/")[0]
        for member in zf.infolist():
            member_parts(member.filename)
            name = member.filename.removeprefix(prefix + "/")
            if not name:
                continue
            target = dest.joinpath(*member_parts(name))
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member))


def extract_tar_stripped(archive: Path, dest: Path) -> None:
    """GitHub /archive/<sha>.tar.gz 有一层 <repo>-<sha>/ 前缀，剥掉后落 dest。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        strip = members[0].name.split("/")[0]
        for member in members:
            member_parts(member.name)
            name = member.name.removeprefix(strip + "/")
            if not name:
                continue
            target = dest.joinpath(*member_parts(name))
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.issym() or member.islnk():
                # 仓库内数据目录的软链用不到，Windows 建链还要特权；跳过且不落地。
                continue
            elif member.isfile():
                handle = tar.extractfile(member)
                if handle is None:
                    raise RuntimeError(f"归档成员读不出来：{member.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(handle.read())
            else:
                raise RuntimeError(
                    f"归档里有非常规成员（{member.type!r}），拒绝解包：{member.name}"
                )
