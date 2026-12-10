"""CI/release 配置契约：Windows 关键矩阵与发布前完整 CI 不许悄悄回退。"""

from __future__ import annotations

import re
from pathlib import Path

from dramaclip import PROTOCOL_VERSION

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
    assert "tools/quality_eval.py --check\n" in release_job
    assert release_job.index("tools/quality_eval.py --check") < release_job.index(
        "npm run dist:service"
    )
    # pip 会把 faster-whisper 的 CPU 轮与 ml 声明的 GPU 轮同名混装，build-service 的单变体
    # 断言对此拒绝构建——建 venv 之后、打包之前必须归一，否则 Release 作业必红在 dist:service
    # （2026-12-10 按同款命令建 venv 实测：两份都在，构建 3 秒退出）。
    normalize = release_job.index("pip.exe uninstall -y onnxruntime")
    assert release_job.index("service[ml]") < normalize < release_job.index("npm run dist:service")
    assert "onnxruntime-directml" in release_job[normalize:], "归一步骤要把三个变体名一起卸净"


def test_scripts_answer_hello_with_the_protocol_version() -> None:
    """替桌面端回握手确认的脚本，必须带上整数协议版本。

    服务端 2026-12-05 起拒收不带 ``protocol_version`` 的确认帧，发版冒烟脚本那一行
    没跟着改。它只在 Release 工作流打完包之后才运行，平时没有任何门禁读它——要到
    发版当次才红（2026-12-08 本机重建 sidecar 实测）。在这里按源码对账：协议版本
    升位、或新写一个冒烟脚本漏了这一项，都在推送前被拦下。
    """
    acks: dict[str, list[str]] = {}
    for path in sorted((REPO / "scripts").glob("*.mjs")):
        found = re.findall(
            r"\{[^{}]*type:\s*['\"]hello-ack['\"][^{}]*\}", path.read_text(encoding="utf-8")
        )
        if found:
            acks[path.name] = found
    assert {"verify_e2e.mjs", "verify_sidecar.mjs"} <= acks.keys(), "冒烟脚本改名了？同步这份清单"
    for name, statements in acks.items():
        for statement in statements:
            assert f"protocol_version: {PROTOCOL_VERSION}" in statement, (
                f"scripts/{name} 的握手确认没带 protocol_version: {PROTOCOL_VERSION}"
            )


def test_sidecar_smoke_watches_the_real_ocr_log_lines() -> None:
    """发版冒烟盯 OCR 字幕通道，靠的是服务端日志原文——原文一改这边要同步。

    这条门只在 Release 工作流打完包之后才跑。标记与服务端对不上的话，门就成了
    永远通过的空门：rapidocr 包内数据没随包时，安装包照样「冒烟全部通过」
    （2026-12-08 导出打包实锤）。
    """
    smoke = (REPO / "scripts" / "verify_sidecar.mjs").read_text(encoding="utf-8")
    flows = REPO / "service" / "dramaclip" / "flows"
    sources = [
        (flows / name).read_text(encoding="utf-8")
        for name in ("analysis_job.py", "analysis_episode.py")
    ]
    stage = "全剧挖掘（字幕OCR/热词）耗时"
    assert f"'{stage}'" in smoke, "冒烟脚本不再盯全剧挖掘这一步"
    assert stage in sources[0], "服务端的全剧挖掘日志改了措辞，同步冒烟标记"
    for mark in ("OCR 字幕通道失败", "OCR 字幕通道不可用"):
        assert f"'{mark}'" in smoke, f"冒烟脚本不再盯「{mark}」"
        assert any(mark in text for text in sources), (
            f"服务端没有「{mark}」这条日志了，同步冒烟标记"
        )


def test_sidecar_smoke_measures_bpm_in_the_frozen_package() -> None:
    """发版冒烟必须在冻结包里真测一次曲库 BPM。

    librosa 是运行时才懒加载的，依赖链在调用时才摸到 unittest——它没进包时曲库 BPM
    与床曲首拍测量全部静默降级（只留一行 INFO），此前冒烟照样「全部通过」
    （2026-12-09 冻结包实测）。靠的是两个 RPC：全库重扫 + 读曲库。
    """
    smoke = (REPO / "scripts" / "verify_sidecar.mjs").read_text(encoding="utf-8")
    bgm_api = (REPO / "service" / "dramaclip" / "api" / "bgm.py").read_text(encoding="utf-8")
    for method in ("bgm.rescan", "bgm.library"):
        assert f"rpc('{method}'" in smoke, f"冒烟脚本不再调 {method}（曲库 BPM 实测）"
        assert f'router.register("{method}"' in bgm_api, f"服务端没有 {method} 这个 RPC 了"
