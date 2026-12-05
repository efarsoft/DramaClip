"""CI/release 配置契约：Windows 关键矩阵与发布前完整 CI 不许悄悄回退。"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _workflow(name: str) -> str:
    return (REPO / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_ci_is_reusable_and_windows_matrix_covers_critical_paths() -> None:
    ci = _workflow("ci.yml")
    assert "workflow_call:" in ci
    assert "tools/verify_model_licenses.py" in ci
    assert "tests/tools/test_model_licenses.py" in ci
    for token in (
        "tests/transport",
        "tests/api/test_models_download.py",
        "tests/api/test_models_import.py",
        "tests/api/test_export_submit.py",
        "tests/api/test_export_retry.py",
        "tests/api/test_analysis_resilience.py",
        "tests/test_service_app_write_evidence.py",
    ):
        assert token in ci, f"Windows 关键矩阵缺 {token}"


def test_release_requires_the_same_complete_ci_before_packaging() -> None:
    release = _workflow("release.yml")
    assert "uses: ./.github/workflows/ci.yml" in release
    release_job = release.split("\n  release:\n", 1)[1]
    assert "needs: ci" in release_job
    assert "npm run dist:service" in release_job
    assert "service/tools/verify_model_licenses.py" in release_job
