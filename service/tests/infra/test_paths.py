"""infra.paths：数据目录解析（env 注入优先）。"""

from __future__ import annotations

import sys
from pathlib import Path

from dramaclip.infra import paths


def test_env_override_creates_subdirs(tmp_path: Path) -> None:
    base = tmp_path / "data-home"
    result = paths.resolve_data_dir(env={"DRAMACLIP_DATA_DIR": str(base)})
    assert result == base
    for name in ("models", "cache", "outputs", "logs", "bgm"):
        assert (base / name).is_dir()


def test_external_outputs_env_creates_outputs_outside_data(tmp_path: Path) -> None:
    base = tmp_path / "data-home"
    exports = tmp_path / "Documents" / "DramaClip" / "outputs"
    result = paths.resolve_data_dir(env={
        "DRAMACLIP_DATA_DIR": str(base),
        "DRAMACLIP_OUTPUTS_DIR": str(exports),
    })
    assert result == base
    assert exports.is_dir()
    # outputs 已重定向到数据目录外，data 下不再建空 outputs；其余子目录照旧
    assert not (base / "outputs").exists()
    assert (base / "models").is_dir()
    assert (base / "logs").is_dir()


def test_blank_env_falls_back_to_appdata(tmp_path: Path) -> None:
    """空 env 按平台回退：win32 走 %APPDATA%/DramaClip，其余走 ~/.local/share/dramaclip。"""
    appdata = tmp_path / "appdata"
    result = paths.resolve_data_dir(env={"DRAMACLIP_DATA_DIR": "  ", "APPDATA": str(appdata)})
    if sys.platform == "win32":
        assert result == appdata / "DramaClip"
    else:
        assert result == Path.home() / ".local" / "share" / "dramaclip"


def test_db_path(tmp_path: Path) -> None:
    assert paths.db_path(tmp_path) == tmp_path / "data.db"


def test_outputs_root_defaults_to_data_outputs(tmp_path: Path) -> None:
    # 显式空 env：脱离 Electron（无 DRAMACLIP_OUTPUTS_DIR）时回退 <data>/outputs
    assert paths.outputs_root(tmp_path, "", env={}) == tmp_path / "outputs"
    assert paths.outputs_root(tmp_path, None, env={}) == tmp_path / "outputs"
    # 相对路径不按进程 cwd 猜（settings.update 已拦，脏值安全回退）
    assert paths.outputs_root(tmp_path, "relative/out", env={}) == tmp_path / "outputs"


def test_outputs_root_uses_absolute_custom_dir(tmp_path: Path) -> None:
    custom = tmp_path / "D" / "Exports"
    assert paths.outputs_root(tmp_path, str(custom), env={}) == custom


def test_outputs_env_default_used_when_setting_blank(tmp_path: Path) -> None:
    injected = tmp_path / "Documents" / "DramaClip" / "outputs"
    env = {"DRAMACLIP_OUTPUTS_DIR": str(injected)}
    assert paths.default_outputs_dir(tmp_path, env) == injected
    assert paths.outputs_root(tmp_path, "", env) == injected
    assert paths.outputs_root(tmp_path, None, env) == injected


def test_outputs_explicit_setting_beats_env_default(tmp_path: Path) -> None:
    injected = tmp_path / "Documents" / "DramaClip" / "outputs"
    custom = tmp_path / "D" / "Exports"
    env = {"DRAMACLIP_OUTPUTS_DIR": str(injected)}
    assert paths.outputs_root(tmp_path, str(custom), env) == custom


def test_outputs_env_relative_value_ignored(tmp_path: Path) -> None:
    env = {"DRAMACLIP_OUTPUTS_DIR": "relative/outputs"}
    assert paths.default_outputs_dir(tmp_path, env) == tmp_path / "outputs"


def test_resources_env_override(tmp_path: Path) -> None:
    result = paths.resolve_resources_dir(env={"DRAMACLIP_RESOURCES_DIR": str(tmp_path)})
    assert result == tmp_path


def test_resources_blank_env_falls_back_to_repo_root() -> None:
    result = paths.resolve_resources_dir(env={"DRAMACLIP_RESOURCES_DIR": "  "})
    assert result.name == "resources"
    assert (result / "ffmpeg").is_dir(), "开发模式回退应指向仓库根 resources/"
