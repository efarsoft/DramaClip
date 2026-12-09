"""文档引用存在性门：按设计不入库的本机生成物不算悬空引用，仓库文件仍然逐个查。

门禁 2026-12-08 首次进 CI 时，全新检出上有 5 处引用必然悬空——两份 README 里的
``service/.venv``（虚拟环境）与三处 ``service/scratch/…``（草稿脚本），它们都在
``.gitignore`` 里，本机有、CI 没有。门禁若因此常红，等于没有门禁。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "verify_docs.py"


def _gate() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_docs_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_local_artifacts_are_not_treated_as_repo_references() -> None:
    gate = _gate()
    for ref in (
        "service/.venv",
        ".venv/Scripts/python",
        "service/scratch/score_packet.py",
        "scratch/x.json",
    ):
        assert gate.looks_like_path(ref) is False, ref


def test_repo_paths_are_still_checked() -> None:
    gate = _gate()
    for ref in (
        "service/dramaclip/infra/net.py",
        "docs/06-经验参数表.md",
        "scripts/verify_docs.py",
    ):
        assert gate.looks_like_path(ref) is True, ref


def test_active_docs_have_no_dangling_references() -> None:
    """门禁本身在仓库上必须过——CI 的全新检出与本机同口径。"""
    gate = _gate()
    assert gate.missing_refs() == []
