"""关键文档事实必须与运行时配置一致，避免 README/ADR/schema 各说各话。"""

from __future__ import annotations

import json
from pathlib import Path

from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES


def test_wire_transport_docs_match_loopback_tcp(repo_root: Path) -> None:
    common = json.loads(
        (repo_root / "protocol" / "schemas" / "common.json").read_text(encoding="utf-8")
    )
    transport = str(common["x-wire"]["transport"])
    assert "TCP" in transport
    assert "named-pipe" not in transport.lower()
    assert "unix-socket" not in transport.lower()

    architecture = (repo_root / "docs" / "02-总体架构与文档地图.md").read_text(encoding="utf-8")
    assert "127.0.0.1 环回 TCP" in architecture
    assert "命名管道/UDS" not in architecture
    assert "唯一外部依赖" not in architecture


def test_node_engine_matches_readme_and_lockfile(repo_root: Path) -> None:
    package = json.loads((repo_root / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((repo_root / "package-lock.json").read_text(encoding="utf-8"))
    readme = (repo_root / "README.md").read_text(encoding="utf-8")

    assert package["engines"]["node"] == ">=24"
    assert lock["packages"][""]["engines"]["node"] == ">=24"
    assert "Node.js-24%2B" in readme


def test_readme_distinguishes_local_media_processing_from_optional_cloud(
    repo_root: Path,
) -> None:
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "素材不出本机" not in readme
    assert "媒体切分、渲染与字幕烧录在本机完成" in readme
    assert "启用云端时相应内容会发送至所选服务商" in readme


def test_mode_badge_matches_supported_mode_registry(repo_root: Path) -> None:
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert len(SUPPORTED_MODES) == 9
    assert f"出片模式-{len(SUPPORTED_MODES)}-" in readme
    assert "出片模式-10-" not in readme
