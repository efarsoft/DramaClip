"""关键文档事实必须与运行时配置一致，避免 README/ADR/schema 各说各话。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES
from dramaclip.infra import config
from dramaclip.infra.storage.repos import exports as exports_repo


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
    assert len(SUPPORTED_MODES) == 8
    assert f"出片模式-{len(SUPPORTED_MODES)}-" in readme
    assert "出片模式-9-" not in readme


def test_readme_asr_default_matches_runtime(repo_root: Path) -> None:
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert config.DEFAULTS["asr.engine"] == "audiocpp"
    assert "audio.cpp" in readme
    assert "**ASR 转写**：faster-whisper" not in readme
    assert "paraformer 逐段转写" not in readme
    assert "推荐 Paraformer-large" not in readme
    assert "**paraformer-large（funasr）** - 中文转写主通道" not in readme


def test_data_model_k_default_matches_runtime(repo_root: Path) -> None:
    doc = (repo_root / "docs" / "service" / "04-数据模型.md").read_text(encoding="utf-8")
    key = "narration.variants_per_mode"
    row = next(line for line in doc.splitlines() if line.startswith(f"| `{key}` |"))
    assert f"| `{key}` | `{config.DEFAULTS[key]}` |" in row


def test_data_model_migration_list_matches_files(repo_root: Path) -> None:
    doc = (repo_root / "docs" / "service" / "04-数据模型.md").read_text(encoding="utf-8")
    section = doc.split("**已应用迁移清单**", 1)[1].split("## 5.", 1)[0]
    documented = re.findall(r"`(\d{3}_[^`]+\.sql)`", section)
    migrations = repo_root / "service/dramaclip/infra/storage/migrations"
    actual = [path.name for path in migrations.glob("*.sql")]
    assert sorted(documented) == sorted(actual)
    assert f"实测 {len(actual)} 个文件" in section


def test_data_model_export_state_invariants_match_runtime(repo_root: Path) -> None:
    doc = (repo_root / "docs" / "service" / "04-数据模型.md").read_text(encoding="utf-8")
    assert {
        exports_repo.STATUS_PENDING,
        exports_repo.STATUS_RUNNING,
        exports_repo.STATUS_COMPLETED,
        exports_repo.STATUS_FAILED,
        exports_repo.STATUS_CANCELLED,
    } == {"pending", "running", "completed", "failed", "cancelled"}
    compact = " ".join(doc.split())
    assert "`exports_repo.reset_stale_pending()` 同时清扫 `pending` 与 `running`" in compact
    assert "`mark_running()`" in compact
    assert "`mark_cancelled()`" in compact
    assert "`reset_for_retry()` 只接受 `failed`" in compact
    assert "当前没有任何代码路径把导出行写成" not in compact


def test_engine_doc_lists_every_engine_package(repo_root: Path) -> None:
    doc = (repo_root / "docs" / "service" / "02-引擎设计.md").read_text(encoding="utf-8")
    engines = repo_root / "service" / "dramaclip" / "engines"
    packages = sorted(
        path.name for path in engines.iterdir() if path.is_dir() and path.name != "__pycache__"
    )
    for name in packages:
        assert f"`{name}`" in doc, f"引擎文档缺少包：{name}"
    assert "prescreen.py" not in doc
