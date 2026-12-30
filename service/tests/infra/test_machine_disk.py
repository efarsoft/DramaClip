"""机器探测的磁盘余量按数据目录量。

安装版的数据目录在用户目录下、程序在安装目录下，两者可以不在同一个盘；按
代码所在位置去猜，量到的是安装盘。用户把数据目录迁到别的盘后，「数据盘可用
不足，无法下载」的判定与机器面板的磁盘余量都必须跟着数据目录走。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

import dramaclip.infra.machine as machine
from dramaclip.infra import paths


def _spy_disk_usage(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """记下探测实际量的是哪个路径；真实测量照做。"""
    seen: list[Path] = []
    real = shutil.disk_usage

    def spy(path: Path, *args: object, **kwargs: object) -> object:
        seen.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(machine.shutil, "disk_usage", spy)
    return seen


def test_disk_free_is_measured_on_the_data_dir_drive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = _spy_disk_usage(monkeypatch)
    moved = tmp_path / "迁走的数据目录"  # 目录还不存在也要量得出：全新安装的第一次自检就是这会儿
    monkeypatch.setenv("DRAMACLIP_DATA_DIR", str(moved))
    free = machine._disk_free()
    assert seen == [Path(moved.anchor)], "量的是数据目录所在的盘，不是用户主目录所在盘"
    assert free == shutil.disk_usage(tmp_path.anchor).free


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="盘符消失是 Windows 移动盘场景；POSIX 路径锚点始终可回退到根目录",
)
def test_disk_free_falls_back_to_home_when_data_dir_drive_is_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """数据目录所在盘取不到（比如移动硬盘拔了）：退回用户主目录，不让探测炸。"""
    gone = Path("Z:/拔掉的盘/dramaclip/data")
    seen: list[Path] = []
    real = shutil.disk_usage
    home_usage = real(tmp_path)

    def flaky(path: Path) -> object:
        path = Path(path)
        seen.append(path)
        if path == gone.anchor:
            raise OSError("设备未就绪")
        if path == tmp_path:
            return home_usage
        return real(path)

    monkeypatch.setattr(machine.shutil, "disk_usage", flaky)
    monkeypatch.setenv("DRAMACLIP_DATA_DIR", str(gone))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    assert machine._disk_free() == home_usage.free
    assert seen == [Path(gone.anchor), tmp_path]


@pytest.mark.skipif(sys.platform != "win32", reason="磁盘与内存探测只在 Windows 有实现")
def test_health_specs_use_the_injected_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = _spy_disk_usage(monkeypatch)
    monkeypatch.setenv("DRAMACLIP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(machine, "_CACHE", None)
    specs = machine.specs(force=True)
    assert seen == [Path(tmp_path.anchor)]
    assert specs["disk_free_gb"] == round(shutil.disk_usage(tmp_path.anchor).free / 1024**3, 1)


def test_data_root_is_pure_resolution(tmp_path: Path) -> None:
    """data_root 只报位置、不建目录；resolve_data_dir 的初始化行为不变。"""
    base = tmp_path / "elsewhere"
    assert paths.data_root({"DRAMACLIP_DATA_DIR": str(base)}) == base
    assert not base.exists()
    if sys.platform == "win32":
        fallback = tmp_path / "DramaClip"
    else:
        fallback = Path.home() / ".local" / "share" / "dramaclip"
    assert paths.data_root({"DRAMACLIP_DATA_DIR": "  ", "APPDATA": str(tmp_path)}) == fallback
