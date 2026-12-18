"""数据/资源目录解析。唯一来源：DRAMACLIP_* 环境变量（由 Electron 注入）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_SUBDIRS = ("models", "cache", "outputs", "logs", "bgm")

#: 打包态由 Electron 注入的成片导出根（文档库等数据目录/安装目录之外的位置）。
_OUTPUTS_ENV = "DRAMACLIP_OUTPUTS_DIR"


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
        if name == "outputs":
            # 导出根可能被 DRAMACLIP_OUTPUTS_DIR 指到数据目录外（文档库）：
            # 建实际生效目录，而不是在 data 下留一个永不使用的空 outputs。
            default_outputs_dir(base, env).mkdir(parents=True, exist_ok=True)
        else:
            (base / name).mkdir(parents=True, exist_ok=True)
    return base


def default_outputs_dir(data_dir: Path, env: dict[str, str] | None = None) -> Path:
    """缺省成片导出根：Electron 注入的 ``DRAMACLIP_OUTPUTS_DIR`` 优先，否则 ``<data>/outputs``。

    注入值必须是绝对路径；相对值/空白忽略（Electron 拉起的服务 cwd 不固定，
    不能按进程工作目录猜）。只解析不建目录——渲染时按项目子目录 mkdir。
    """
    environ = os.environ if env is None else env
    raw = environ.get(_OUTPUTS_ENV, "").strip()
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return data_dir / "outputs"


def outputs_root(
    data_dir: Path,
    output_dir: str | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """成片输出根目录：``export.output_dir`` 绝对路径优先，否则用注入默认导出目录。

    只解析不建目录——渲染时按项目子目录 mkdir，探测/展示路径不该有副作用。
    相对路径不按进程工作目录猜（Electron 拉起的服务 cwd 不固定），settings.update
    已拒绝相对值；库里若被手工写入相对值，这里安全回退默认导出目录。
    """
    raw = (output_dir or "").strip()
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return default_outputs_dir(data_dir, env)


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
