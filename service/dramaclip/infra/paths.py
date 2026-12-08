"""数据/资源目录解析。唯一来源：DRAMACLIP_* 环境变量（由 Electron 注入）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_SUBDIRS = ("models", "cache", "outputs", "logs", "bgm")


def data_root(env: dict[str, str] | None = None) -> Path:
    """数据目录在哪（纯解析，不建目录）：机器探测要的是「哪个盘」，不该有副作用。

    安装版的数据目录在用户目录下、程序在安装目录下，两者可以不在同一个盘——
    按代码所在位置猜，量到的是安装盘而不是数据盘。
    """
    environ = os.environ if env is None else env
    raw = environ.get("DRAMACLIP_DATA_DIR", "").strip()
    if raw:
        return Path(raw)
    if sys.platform == "win32":
        appdata = environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))
        return Path(appdata) / "DramaClip"
    return Path.home() / ".local" / "share" / "dramaclip"


def resolve_data_dir(env: dict[str, str] | None = None) -> Path:
    """解析并初始化数据目录；env 参数便于测试注入。"""
    base = data_root(env)
    for name in _SUBDIRS:
        (base / name).mkdir(parents=True, exist_ok=True)
    return base


def resolve_resources_dir(env: dict[str, str] | None = None) -> Path:
    """随应用分发的只读资源根（ffmpeg/fonts/subtitle-presets）。
    """
    environ = os.environ if env is None else env
    raw = environ.get("DRAMACLIP_RESOURCES_DIR", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[3] / "resources"


def db_path(base: Path) -> Path:
    return base / "data.db"
