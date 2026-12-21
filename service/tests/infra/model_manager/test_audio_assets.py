"""audio.cpp 运行时资产：变体解析 / 双源下载校验 / 解压保留目录 / 失败清理。"""

import hashlib
import io
import json
import sqlite3
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import models as models_api
from dramaclip.infra import gpu
from dramaclip.infra.model_manager import audio_assets
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest


def _zip_bytes(top: str = "") -> bytes:
    """构造分发包替身：可带一层顶层目录，含 exe 与 model_specs 子目录。"""
    buf = io.BytesIO()
    prefix = f"{top}/" if top else ""
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{prefix}audiocpp_server.exe", b"MZ server")
        zf.writestr(f"{prefix}audiocpp_cli.exe", b"MZ cli")
        zf.writestr(f"{prefix}model_specs/index_tts2.json", b"{}")
    return buf.getvalue()


@pytest.fixture
def no_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gpu, "snapshot_sync",
        lambda: {"ready": True, "vendor": "none", "adapters": []},
    )


def _only_asset(
    monkeypatch: pytest.MonkeyPatch, variant: str, payload: bytes, sha: str | None = None
) -> None:
    digest = sha if sha is not None else hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(
        audio_assets._VARIANTS,
        variant,
        ((f"audio-{variant}.zip", len(payload), digest),),
    )


def test_variant_for_nvidia_follows_arch_and_driver_cuda_line() -> None:
    nv = [{"vendor": "nvidia"}]
    assert audio_assets.variant_for(nv, "13.0", "8.9") == "cuda133"
    assert audio_assets.variant_for(nv, "13.3", "12.0") == "cuda133"
    assert audio_assets.variant_for(nv, "12.8", "8.6") == "cuda124"
    # audio.cpp 的 CUDA 12.4 构建只含 sm_61 起的内核：Maxwell 5.x 与 Pascal 6.0 没有内核镜像
    assert audio_assets.variant_for(nv, "12.0", "5.2") == "vulkan"
    assert audio_assets.variant_for(nv, "13.0", "5.2") == "vulkan"
    assert audio_assets.variant_for(nv, "12.0", "6.1") == "cuda124"
    assert audio_assets.variant_for(nv, "12.8", "12.0") == "vulkan"
    assert audio_assets.variant_for(nv, "12.8", "10.0") == "vulkan"
    assert audio_assets.variant_for(nv, "13.5", "10.0") == "cuda133"
    assert audio_assets.variant_for(nv, "11.8", "8.6") == "vulkan"
    assert audio_assets.variant_for(nv, "12.4", "3.5") == "vulkan"
    assert audio_assets.variant_for(nv, "", "8.6") == "vulkan"
    assert audio_assets.variant_for(nv, "12.4", "") == "cuda124"


def test_variant_for_non_nvidia_uses_vulkan_and_empty_uses_cpu() -> None:
    assert audio_assets.variant_for([{"vendor": "amd"}], "12.8") == "vulkan"
    assert audio_assets.variant_for([{"vendor": "intel"}], "") == "vulkan"
    assert (
        audio_assets.variant_for(
            [{"vendor": "intel", "name": "Intel(R) Arc(TM) A770 Graphics"}], ""
        )
        == "vulkan"
    )
    assert audio_assets.variant_for([{"vendor": "other"}], "") == "vulkan"
    assert audio_assets.variant_for([], "12.8") == "cpu"
    assert audio_assets.variant_for(None, "12.8") == "cpu"


def test_variant_reason_names_the_driver_fact() -> None:
    assert "CUDA 13" in audio_assets.variant_reason("cuda133", "13.0", "8.9", "nvidia")
    assert "12.4" in audio_assets.variant_reason("cuda124", "12.8", "8.6", "nvidia")
    amd = audio_assets.variant_reason("vulkan", "", "", "amd")
    assert "AMD" in amd and "Vulkan" in amd
    intel = audio_assets.variant_reason("vulkan", "", "", "intel")
    assert "Intel" in intel and "Arc" in intel and "Vulkan" in intel and "ReBAR" in intel
    old = audio_assets.variant_reason("vulkan", "11.8", "8.6", "nvidia")
    assert "11.8" in old
    # Maxwell/Pascal 6.0 落 vulkan 是算力低于 6.1 门槛（驱动够也跑不了），不是驱动问题
    low_cap = audio_assets.variant_reason("vulkan", "13.0", "5.2", "nvidia")
    assert "6.1" in low_cap and "算力" in low_cap and "驱动" not in low_cap
    # 显式指定变体（无探测）不冒充「非 N 卡」
    assert audio_assets.variant_reason("vulkan", "", "", "") == "指定 Vulkan 档（未做显卡探测）"
    assert "CPU" in audio_assets.variant_reason("cpu", "", "", "")


def test_install_keeps_model_specs_tree_and_marks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    payload = _zip_bytes()
    _only_asset(monkeypatch, "cpu", payload)
    urls: list[str] = []

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        urls.append(url)
        dest.write_bytes(payload)

    monkeypatch.setattr(audio_assets, "download_file", fake_download)
    result = audio_assets.install(tmp_path, cancel=threading.Event())

    assert result["variant"] == "cpu" and result["tag"] == audio_assets.AUDIOCPP_TAG
    assert audio_assets.installed(tmp_path)
    root = tmp_path / "tools" / "audio.cpp"
    assert (root / "model_specs" / "index_tts2.json").is_file()
    assert urls[0].startswith("https://gh-proxy.com/"), "第一源是 gh-proxy"
    marker = json.loads((root / "audio.cpp.asset.json").read_text(encoding="utf-8"))
    assert marker["variant"] == "cpu"
    assert "model_specs/index_tts2.json" in marker["files"]
    assert "audiocpp_server.exe" in marker["files"]


def test_install_strips_single_top_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    payload = _zip_bytes(top="audio-release")
    _only_asset(monkeypatch, "cpu", payload)
    monkeypatch.setattr(
        audio_assets, "download_file",
        lambda url, dest, size, **_: dest.write_bytes(payload),
    )
    audio_assets.install(tmp_path, cancel=threading.Event())
    root = tmp_path / "tools" / "audio.cpp"
    assert (root / "audiocpp_server.exe").is_file()
    assert (root / "model_specs" / "index_tts2.json").is_file()
    assert not (root / "audio-release").exists()


def test_install_cuda133_downloads_both_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    main, runtime = _zip_bytes("bin"), _zip_bytes("cudart")
    monkeypatch.setitem(
        audio_assets._VARIANTS,
        "cuda133",
        (
            ("audio-cuda133.zip", len(main), hashlib.sha256(main).hexdigest()),
            ("audio-cudart133.zip", len(runtime), hashlib.sha256(runtime).hexdigest()),
        ),
    )
    downloaded: list[str] = []

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        downloaded.append(dest.name)
        dest.write_bytes(main if dest.name == "audio-cuda133.zip" else runtime)

    monkeypatch.setattr(audio_assets, "download_file", fake_download)
    result = audio_assets.install(tmp_path, cancel=threading.Event(), variant="cuda133")

    assert result["variant"] == "cuda133"
    assert downloaded == ["audio-cuda133.zip", "audio-cudart133.zip"]
    assert audio_assets.marker_state(tmp_path)["variant"] == "cuda133"


def test_install_second_package_failure_leaves_no_half_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    main = _zip_bytes()
    monkeypatch.setitem(
        audio_assets._VARIANTS,
        "cuda124",
        (
            ("audio-cuda124.zip", len(main), hashlib.sha256(main).hexdigest()),
            ("audio-cudart124.zip", 1, hashlib.sha256(b"x").hexdigest()),
        ),
    )

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        if dest.name == "audio-cuda124.zip":
            dest.write_bytes(main)
            return
        raise OSError("断线")

    monkeypatch.setattr(audio_assets, "download_file", fake_download)
    with pytest.raises(RuntimeError, match="audio-cudart124"):
        audio_assets.install(tmp_path, cancel=threading.Event(), variant="cuda124")
    assert not audio_assets.installed(tmp_path)
    assert list((tmp_path / "tools" / "audio.cpp").glob("*.zip")) == []


def test_install_refuses_asset_without_sha_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _only_asset(monkeypatch, "cpu", b"payload", sha="")
    called = False

    def fake_download(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(audio_assets, "download_file", fake_download)
    with pytest.raises(ValueError, match="SHA256"):
        audio_assets.install(tmp_path, cancel=threading.Event(), variant="cpu")
    assert called is False


def test_install_rejects_unknown_variant(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="未知变体"):
        audio_assets.install(tmp_path, cancel=threading.Event(), variant="rocm")


def _rpc_context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    from dramaclip.infra import jobs as jobs_mod
    from dramaclip.infra.storage import db

    db.migrate(memory_db)
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda m: None),
        cancel_events={},
        job_store=jobs_mod.JobStore(memory_db),
    )


def test_rpc_audiocpp_status_and_install(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RPC 接线：status 读安装态；install 起作业至 completed、取消事件回收。"""
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)

    def rpc(method: str):
        response = router.dispatch(RpcRequest(id="t", method=method, params={}))
        assert response.error is None, response.error
        return response.result

    status = rpc("models.audiocpp_status")
    assert status["installed"] is False and status["variant"] == ""

    monkeypatch.setattr(
        audio_assets,
        "install",
        lambda data_dir, cancel, on_progress: {
            "dir": str(data_dir),
            "variant": "cpu",
            "tag": audio_assets.AUDIOCPP_TAG,
            "variant_reason": "未检测到可用显卡：装 CPU 档",
        },
    )
    result = rpc("models.audiocpp_install")
    job_id = str(result["job_id"])
    job: dict[str, Any] | None = None
    for _ in range(200):
        job = context.job_store.get(job_id)
        assert job is not None
        if job["status"] in ("completed", "failed"):
            break
        threading.Event().wait(0.05)
    assert job is not None and job["status"] == "completed", job.get("error")
    assert context.cancel_events == {}, "终态后取消事件要回收"


def test_rpc_runtime_import_local_installs_from_directory(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """离线包 RPC：目录 manifest 对账通过后落位；组件名非法给清晰参数错误。"""
    from dramaclip.infra.model_manager import runtime_manifest

    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    source = tmp_path / "offline"
    source.mkdir()
    payload = _zip_bytes("pkg")
    (source / "audio-cpu.zip").write_bytes(payload)
    manifest = {
        "schema_version": runtime_manifest.SCHEMA_VERSION,
        "component": "audio.cpp",
        "version": "v-test",
        "variant": "cpu",
        "requires": {},
        "files": [{
            "filename": "audio-cpu.zip",
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }],
    }
    (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(runtime_manifest, "manifest_for", lambda _c, _v: manifest)

    response = router.dispatch(RpcRequest(
        id="t", method="models.runtime_import_local",
        params={"component": "audio.cpp", "path": str(source), "variant": "cpu"},
    ))
    assert response.error is None, response.error
    assert response.result["variant"] == "cpu"
    assert audio_assets.installed(tmp_path)

    bad = router.dispatch(RpcRequest(
        id="t2", method="models.runtime_import_local",
        params={"component": "rocket", "path": str(source)},
    ))
    assert bad.error is not None and "未知运行时组件" in bad.error.message


def test_rpc_audiocpp_install_rejects_when_already_installed(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    root = tmp_path / "tools" / "audio.cpp"
    root.mkdir(parents=True)
    (root / "audiocpp_server.exe").write_bytes(b"MZ")
    (root / "audiocpp_cli.exe").write_bytes(b"MZ")

    response = router.dispatch(RpcRequest(id="t", method="models.audiocpp_install", params={}))
    assert response.error is not None and "已就绪" in response.error.message


def test_rpc_audiocpp_install_allows_upgrade_from_bundled_cpu(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    root = tmp_path / "tools" / "audio.cpp"
    root.mkdir(parents=True)
    (root / "audiocpp_server.exe").write_bytes(b"MZ")
    (root / "audiocpp_cli.exe").write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "cpu", "files": []}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        gpu, "snapshot_sync",
        lambda: {
            "ready": True, "vendor": "nvidia", "adapters": [{"vendor": "nvidia"}],
            "max_cuda_version": "13.3", "compute_cap": "8.9",
        },
    )
    monkeypatch.setattr(
        gpu, "snapshot",
        lambda force=False: {
            "ready": True, "vendor": "nvidia", "adapters": [{"vendor": "nvidia"}],
            "max_cuda_version": "13.3", "compute_cap": "8.9",
        },
    )
    monkeypatch.setattr(
        audio_assets, "install",
        lambda data_dir, cancel, on_progress, variant=None: {
            "dir": str(data_dir), "variant": "cuda133", "tag": audio_assets.AUDIOCPP_TAG,
        },
    )

    response = router.dispatch(RpcRequest(id="t", method="models.audiocpp_install", params={}))
    assert response.error is None, response.error
    status = router.dispatch(RpcRequest(id="t2", method="models.audiocpp_status", params={}))
    assert status.result["recommended_variant"] == "cuda133"


def test_install_upgrade_failure_keeps_existing_bundled_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    root = tmp_path / "tools" / "audio.cpp"
    root.mkdir(parents=True)
    (root / "audiocpp_server.exe").write_bytes(b"MZ old server")
    (root / "audiocpp_cli.exe").write_bytes(b"MZ old cli")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "cpu", "files": []}),
        encoding="utf-8",
    )
    main = _zip_bytes()
    monkeypatch.setitem(
        audio_assets._VARIANTS,
        "cuda124",
        (
            ("audio-cuda124.zip", len(main), hashlib.sha256(main).hexdigest()),
            ("audio-cudart124.zip", 1, hashlib.sha256(b"x").hexdigest()),
        ),
    )

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        if dest.name == "audio-cuda124.zip":
            dest.write_bytes(main)
            return
        raise OSError("断线")

    monkeypatch.setattr(audio_assets, "download_file", fake_download)
    with pytest.raises(RuntimeError, match="audio-cudart124"):
        audio_assets.install(tmp_path, cancel=threading.Event(), variant="cuda124")

    assert audio_assets.installed(tmp_path)
    assert audio_assets.marker_state(tmp_path)["variant"] == "cpu"
    assert (root / "audiocpp_server.exe").read_bytes() == b"MZ old server"


def test_rpc_audiocpp_install_allows_switching_to_recommended_variant(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """已装档与推荐档不一致（如 cuda124 → vulkan 门槛修正）时允许重装换档。"""
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    root = tmp_path / "tools" / "audio.cpp"
    root.mkdir(parents=True)
    (root / "audiocpp_server.exe").write_bytes(b"MZ")
    (root / "audiocpp_cli.exe").write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "cuda124", "files": []}),
        encoding="utf-8",
    )
    snapshot = {
        "ready": True, "vendor": "nvidia", "adapters": [{"vendor": "nvidia"}],
        "max_cuda_version": "13.0", "compute_cap": "5.2",
    }
    monkeypatch.setattr(gpu, "snapshot_sync", lambda: snapshot)
    monkeypatch.setattr(gpu, "snapshot", lambda force=False: snapshot)
    monkeypatch.setattr(
        audio_assets, "install",
        lambda data_dir, cancel, on_progress, variant=None: {
            "dir": str(data_dir), "variant": "vulkan", "tag": audio_assets.AUDIOCPP_TAG,
        },
    )

    response = router.dispatch(RpcRequest(id="t", method="models.audiocpp_install", params={}))
    assert response.error is None, response.error


def test_rpc_audiocpp_install_rejects_unknown_variant(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)

    response = router.dispatch(
        RpcRequest(id="t", method="models.audiocpp_install", params={"variant": "mps"})
    )
    assert response.error is not None
    assert "未知语音运行时变体" in response.error.message


def test_rpc_audiocpp_install_explicit_cpu_variant_switches(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPU 变体在本机崩溃时，显式 variant=cpu 应被透传并允许从已装 vulkan 换档。"""
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    root = tmp_path / "tools" / "audio.cpp"
    root.mkdir(parents=True)
    (root / "audiocpp_server.exe").write_bytes(b"MZ")
    (root / "audiocpp_cli.exe").write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "vulkan", "files": []}),
        encoding="utf-8",
    )

    requested: list[str | None] = []

    def fake_install(
        data_dir: Path,
        cancel: threading.Event,
        on_progress: Any,
        variant: str | None = None,
    ):
        requested.append(variant)
        return {"dir": str(data_dir), "variant": variant, "tag": audio_assets.AUDIOCPP_TAG}

    monkeypatch.setattr(audio_assets, "install", fake_install)

    response = router.dispatch(
        RpcRequest(id="t", method="models.audiocpp_install", params={"variant": "cpu"})
    )
    assert response.error is None, response.error
    job_id = str(response.result["job_id"])
    for _ in range(200):
        job = context.job_store.get(job_id)
        if job is not None and job["status"] in ("completed", "failed"):
            break
        threading.Event().wait(0.05)
    assert job is not None and job["status"] == "completed", job.get("error")
    assert requested == ["cpu"]
