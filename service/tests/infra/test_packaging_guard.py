"""打包完整性守卫：collect-data 清单缺一就是装测级发布缺陷。

silero_vad_v6.onnx 没进包的实锤（2026-11-17）：dev/CI 从源码跑探不到，
只有装测产物才暴露——守卫读打包脚本源码静态钉住，防后续改脚本时漏回。

2026-12-08 导出打包又揭两处同类缺口（都只有冻结包里才出事）：
  - rapidocr 的配置与模型没随包 → OCR 字幕通道整体失效，分析静默降级成纯 ASR；
  - 按路径执行的 worker 源码没随包 → 装完配乐运行环境、下完模型点生成仍然失败。
  旧 Python 语音运行时（faster-whisper / FunASR / worker / runtime-base）退役后，
  对应条目一并删除，只留下主服务自身的打包守卫。
2026-12-09 冻结包实测又揭一类：运行时才懒加载的依赖（librosa → … → unittest）没进包，
曲库 BPM 与床曲首拍测量在安装包里全部静默降级。
所以参数表与产物断言改成按行为验：直接调用脚本里的函数，对着临时目录断言。
"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest


def _script(repo_root: Path) -> str:
    return (repo_root / "scripts" / "build-service.py").read_text(encoding="utf-8")


def _build(repo_root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_service_under_test", repo_root / "scripts" / "build-service.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_legacy_python_voice_runtime_is_gone_from_packaging(repo_root: Path) -> None:
    src = _script(repo_root)
    assert "faster_whisper" not in src
    assert "ctranslate2" not in src
    assert "_assert_runtime_base_packaged" not in src
    assert "_assert_worker_sources_packaged" not in src
    assert "cuda" not in src.lower()
    package = (repo_root / "package.json").read_text(encoding="utf-8")
    assert "prepare-runtime-base.py" not in package
    config = (repo_root / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    assert "runtime-base" not in config
    assert "app-resources/runtimes" in config
    assert "prepare-bundled-runtimes.py" in package


def test_silero_vad_asset_is_bundled_with_the_runtime(repo_root: Path) -> None:
    """预编译 audio.cpp 包不带 VAD：随包资产与白名单缺一都会让 SenseVoice 家族报缺文件。"""
    import hashlib

    config = (repo_root / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    assert "app-resources/runtime-assets" in config
    asset = (
        repo_root
        / "resources"
        / "runtime-assets"
        / "silero_vad"
        / "silero_vad_16k.safetensors"
    )
    assert asset.is_file()
    assert asset.stat().st_size == 1_239_740
    assert hashlib.sha256(asset.read_bytes()).hexdigest().upper() == (
        "D7FB67A5B4DE0414A0178270EE81439B9E3067C883C304AA758C247D50FFD79D"
    )


def test_existing_data_collections_intact(repo_root: Path) -> None:
    src = _script(repo_root)
    for key in ('"--collect-data", "dramaclip"', '"--collect-data", "jieba"'):
        assert key in src, f"既有数据收集不得回退：{key}"


def test_ocr_engine_package_data_is_collected(repo_root: Path) -> None:
    """rapidocr 按 __file__ 找 config.yaml / default_models.yaml / 模型，静态分析只收 .py。"""
    args = _build(repo_root)._pyinstaller_args()
    assert ("--collect-data", "rapidocr") in list(zip(args, args[1:], strict=False))


def test_build_refuses_to_release_without_ocr_engine_data(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = _build(repo_root)
    dist = tmp_path / "dist"
    monkeypatch.setattr(build, "DIST_DIR", dist)
    assert build._assert_rapidocr_packaged() == 2

    base = dist / "_internal" / "rapidocr"
    (base / "models").mkdir(parents=True)
    for name in ("config.yaml", "default_models.yaml"):
        (base / name).write_text("", encoding="utf-8")
    assert build._assert_rapidocr_packaged() == 2, "只有配置没有模型文件：OCR 起不来"

    (base / "models" / "PP-OCRv6_det_small.onnx").write_bytes(b"")
    assert build._assert_rapidocr_packaged() == 0


def test_unittest_ships_because_the_lazy_audio_stack_needs_it(repo_root: Path) -> None:
    """unittest 曾躺在体积排除表里：测 BPM 时 librosa 才被懒加载，它的依赖链在调用时
    才摸到 unittest——冻结包里曲库 BPM 与床曲首拍测量全部降级，源码环境却正常
    （2026-12-09 冻结包实测）。"""
    build = _build(repo_root)
    assert "unittest" not in build.EXCLUDES
    assert "unittest" in build.HIDDEN_IMPORTS


def test_lazy_import_roots_are_the_third_party_modules_loaded_by_name(repo_root: Path) -> None:
    """懒加载根从源码里扫出来：按字符串 import_module 的第三方模块一个不漏。"""
    build = _build(repo_root)
    roots = build._lazy_import_roots()
    assert {"librosa.beat", "librosa.core", "rapidocr"} <= set(roots)
    assert not [root for root in roots if root.startswith(("dramaclip", "acestep"))]
    # 每个根都得被真调用过：自己登记了调用形态，或同包的兄弟根带着调到了
    exercised = set(build._RUNTIME_EXERCISES)
    for root in roots:
        package = root.partition(".")[0]
        assert root in exercised or any(item.partition(".")[0] == package for item in exercised), (
            f"{root} 只导入不调用：调用时才进来的依赖查不到，给它登记一个调用形态"
        )


def test_base_library_zip_entries_count_as_packaged(repo_root: Path, tmp_path: Path) -> None:
    """引导期的标准库不进 PYZ、单独成包：对账时算在产物里，否则满屏假缺口。"""
    build = _build(repo_root)
    archive = tmp_path / "base_library.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("collections/__init__.pyc", b"")
        zf.writestr("collections/abc.pyc", b"")
        zf.writestr("traceback.pyc", b"")
    assert build._zip_module_names(archive) == {"collections", "collections.abc", "traceback"}
    assert build._zip_module_names(tmp_path / "absent.zip") == set()


class _Run:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout, self.returncode, self.stderr = stdout, returncode, ""


def test_build_refuses_to_release_when_a_lazy_module_did_not_ship(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """运行时才懒加载的模块没进包：必须拒绝发布（冻结包里 BPM 静默测不出的那一类）。"""
    build = _build(repo_root)
    closure = build._CLOSURE_MARK + '["librosa.beat","scipy.sparse","unittest"]\n'
    monkeypatch.setattr(build, "_lazy_import_roots", lambda: ["librosa.beat"])
    monkeypatch.setattr(build.subprocess, "run", lambda *_a, **_k: _Run("库自己的输出\n" + closure))
    monkeypatch.setattr(build, "_product_module_names", lambda: {"librosa.beat", "scipy.sparse"})

    assert build._assert_lazy_imports_packaged() == 2
    assert "'unittest'" in capsys.readouterr().err, "要点名缺的是哪个模块"

    monkeypatch.setattr(
        build, "_product_module_names", lambda: {"librosa.beat", "scipy.sparse", "unittest"}
    )
    assert build._assert_lazy_imports_packaged() == 0

    monkeypatch.setattr(build.subprocess, "run", lambda *_a, **_k: _Run("", returncode=2))
    assert build._assert_lazy_imports_packaged() == 2, "懒加载根在构建环境里导不动：不许放行"


def test_build_refuses_when_two_onnxruntime_distributions_are_installed(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """构建 venv 里混装两份 onnxruntime：谁生效取决于安装顺序，产物不可复现，拒绝构建。"""
    import importlib.metadata

    build = _build(repo_root)

    class _Dist:
        def __init__(self, name: str) -> None:
            self.metadata = {"Name": name}

    monkeypatch.setattr(
        importlib.metadata,
        "distributions",
        lambda: [_Dist("onnxruntime"), _Dist("onnxruntime-gpu"), _Dist("numpy")],
    )
    assert build._assert_single_onnxruntime() == 2
    err = capsys.readouterr().err
    assert "onnxruntime-gpu" in err and "2 份" in err

    monkeypatch.setattr(importlib.metadata, "distributions", lambda: [_Dist("onnxruntime-gpu")])
    assert build._assert_single_onnxruntime() == 0


def test_payload_must_hold_exactly_one_onnxruntime_directory(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = _build(repo_root)
    dist = tmp_path / "dist"
    monkeypatch.setattr(build, "DIST_DIR", dist)
    assert build._assert_onnxruntime_in_payload() == 2, "没有 onnxruntime 目录：不许发布"

    internal = dist / "_internal"
    (internal / "onnxruntime").mkdir(parents=True)
    assert build._assert_onnxruntime_in_payload() == 2, "capi 缺失：import 成功但推理必挂"

    (internal / "onnxruntime" / "capi").mkdir(parents=True)
    (internal / "onnxruntime" / "capi" / "onnxruntime_providers_shared.dll").write_bytes(b"")
    assert build._assert_onnxruntime_in_payload() == 0

    (internal / "onnxruntime-directml").mkdir()
    assert build._assert_onnxruntime_in_payload() == 2, "两份变体目录：谁生效看顺序"
