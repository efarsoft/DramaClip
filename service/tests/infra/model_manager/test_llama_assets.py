"""llama.cpp 资产一键下载：变体解析 / 双源下载校验 / 解压扁平化 / 作业接线。"""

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
from dramaclip.infra.model_manager import llama_assets
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest


def _zip_bytes(tag: str) -> bytes:
    """构造 llama.zip 替身（一层仓库前缀，llama-server.exe 在二层）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"llama-{tag}/readme.txt", tag.encode())
        zf.writestr(f"llama-{tag}/llama-server.exe", b"MZ fake server")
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
    """把某变体的资产表缩成单包替身（不碰真实下载）。"""
    digest = sha if sha is not None else hashlib.sha256(payload).hexdigest()
    monkeypatch.setitem(
        llama_assets._VARIANTS,
        variant,
        ((f"llama-{variant}.zip", len(payload), digest),),
    )


def test_variant_for_nvidia_follows_arch_and_driver_cuda_line() -> None:
    """N 卡：Turing+ 且 CUDA 13 驱动 → cuda135；更老架构/驱动 → cuda124；跑不了 → vulkan。"""
    nv = [{"vendor": "nvidia"}]
    assert llama_assets.variant_for(nv, "13.0", "8.9") == "cuda135"
    assert llama_assets.variant_for(nv, "13.5", "12.0") == "cuda135"
    assert llama_assets.variant_for(nv, "12.8", "8.6") == "cuda124", (
        "CUDA 12.x 靠 minor version compatibility：12.0 驱动即可跑 12.4 构建"
    )
    assert llama_assets.variant_for(nv, "12.0", "5.2") == "cuda124", (
        "Maxwell 算力 5.2 只吃 12.x 内核；CUDA 13 已删掉 Maxwell"
    )
    assert llama_assets.variant_for(nv, "13.0", "5.2") == "cuda124", (
        "新驱动配老卡：CUDA 13 档没有 Maxwell 内核，仍装 12.4 档"
    )
    assert llama_assets.variant_for(nv, "12.8", "12.0") == "vulkan", (
        "Blackwell 要 CUDA 12.8+ 编译的 sm_120；12.4 构建点不亮，驱动不够 13 时走 Vulkan"
    )
    assert llama_assets.variant_for(nv, "12.8", "10.0") == "vulkan", (
        "数据中心 Blackwell（sm_100）同理：12.4 构建没有这层内核"
    )
    assert llama_assets.variant_for(nv, "13.5", "10.0") == "cuda135"
    assert llama_assets.variant_for(nv, "11.8", "8.6") == "vulkan", "驱动低于 12：CUDA 档起不来"
    assert llama_assets.variant_for(nv, "12.4", "3.5") == "vulkan", "Kepler 没有 CUDA 12 内核"
    assert llama_assets.variant_for(nv, "", "8.6") == "vulkan", "CUDA 上限读不出：不赌大包"
    assert llama_assets.variant_for(nv, "12.4", "") == "cuda124", (
        "算力读不出：12.4 档覆盖面最宽（5.0–9.0），13.x 只到 Turing"
    )


def test_variant_for_non_nvidia_uses_vulkan_and_empty_uses_cpu() -> None:
    assert llama_assets.variant_for([{"vendor": "amd"}], "12.8") == "vulkan"
    assert llama_assets.variant_for([{"vendor": "intel"}], "") == "vulkan"
    assert (
        llama_assets.variant_for(
            [{"vendor": "intel", "name": "Intel(R) Arc(TM) B580 Graphics"}], ""
        )
        == "vulkan"
    )
    assert llama_assets.variant_for([{"vendor": "other"}], "") == "vulkan"
    assert llama_assets.variant_for([], "12.8") == "cpu"
    assert llama_assets.variant_for(None, "12.8") == "cpu"


def test_variant_reason_names_the_driver_fact() -> None:
    assert "CUDA 13" in llama_assets.variant_reason("cuda135", "13.0", "8.9", "nvidia")
    assert "12.4" in llama_assets.variant_reason("cuda124", "12.8", "8.6", "nvidia")
    amd = llama_assets.variant_reason("vulkan", "", "", "amd")
    assert "AMD" in amd and "Vulkan" in amd
    intel = llama_assets.variant_reason("vulkan", "", "", "intel")
    assert "Intel" in intel and "Arc" in intel and "Vulkan" in intel and "ReBAR" in intel
    old = llama_assets.variant_reason("vulkan", "11.8", "8.6", "nvidia")
    assert "11.8" in old
    # 低于 CUDA 12.4 档下限（Maxwell 5.0）落 vulkan 是算力问题，不是驱动问题
    low_cap = llama_assets.variant_reason("vulkan", "13.0", "3.5", "nvidia")
    assert "5.0" in low_cap and "算力" in low_cap and "驱动" not in low_cap
    assert llama_assets.variant_reason("vulkan", "", "", "") == "指定 Vulkan 档（未做显卡探测）"
    assert "CPU" in llama_assets.variant_reason("cpu", "", "", "")


def test_install_downloads_flattens_and_marks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    """CPU 变体一包：第一源（gh-proxy）命中 → sha256 校验 → 解压扁平化（server 落根）→ 写标记。"""
    payload = _zip_bytes("cpu")
    _only_asset(monkeypatch, "cpu", payload)
    urls: list[str] = []

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        urls.append(url)
        dest.write_bytes(payload)

    monkeypatch.setattr(llama_assets, "download_file", fake_download)

    result = llama_assets.install(tmp_path, cancel=threading.Event())

    assert result["variant"] == "cpu" and result["tag"] == llama_assets.LLAMA_TAG
    assert llama_assets.installed(tmp_path), "llama-server.exe 必须扁平落在工具目录根"
    assert urls[0].startswith("https://gh-proxy.com/"), "第一源是 gh-proxy"
    marker = json.loads(
        (tmp_path / "tools" / "llama.cpp" / "llama.cpp.asset.json").read_text(encoding="utf-8")
    )
    assert marker["variant"] == "cpu" and "llama-server.exe" in marker["files"]


def test_install_cuda135_downloads_both_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    """CUDA 13.5 档 = 主包 + cudart 两包，都落下才写标记。"""
    main, runtime = _zip_bytes("cuda135"), _zip_bytes("cudart135")
    monkeypatch.setitem(
        llama_assets._VARIANTS,
        "cuda135",
        (
            ("llama-cuda135.zip", len(main), hashlib.sha256(main).hexdigest()),
            ("cudart-135.zip", len(runtime), hashlib.sha256(runtime).hexdigest()),
        ),
    )
    downloaded: list[str] = []

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        name = dest.name
        downloaded.append(name)
        dest.write_bytes(main if "llama-" in name else runtime)

    monkeypatch.setattr(llama_assets, "download_file", fake_download)
    result = llama_assets.install(tmp_path, cancel=threading.Event(), variant="cuda135")

    assert result["variant"] == "cuda135"
    assert downloaded == ["llama-cuda135.zip", "cudart-135.zip"]
    assert llama_assets.marker_state(tmp_path)["variant"] == "cuda135"


def test_install_raises_when_sha_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    """内容哈希对不上 → 双源全拒（资产表钉的 sha 是防篡改底线；sha 校验本体在 fetch 层）。"""

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        raise OSError("SHA256 校验失败：期望 a…，实际 b…（半成品已删，重试将整文件重下）")

    monkeypatch.setattr(llama_assets, "download_file", fake_download)
    with pytest.raises(RuntimeError, match="全部源下载失败.*SHA256"):
        llama_assets.install(tmp_path, cancel=threading.Event())
    assert not llama_assets.installed(tmp_path)


def test_install_second_package_failure_leaves_no_half_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_gpu: None
) -> None:
    """第二个包失败时不许留下 exe：否则 installed() 误报就绪，重试还会被「已就绪」拒掉。"""
    main = _zip_bytes("cuda124")
    monkeypatch.setitem(
        llama_assets._VARIANTS,
        "cuda124",
        (
            ("llama-cuda124.zip", len(main), hashlib.sha256(main).hexdigest()),
            ("cudart-124.zip", 1, hashlib.sha256(b"x").hexdigest()),
        ),
    )

    def fake_download(url: str, dest: Path, size: int, **_: Any) -> None:
        if dest.name == "llama-cuda124.zip":
            dest.write_bytes(main)
            return
        raise OSError("断线")

    monkeypatch.setattr(llama_assets, "download_file", fake_download)
    with pytest.raises(RuntimeError, match="cudart-124"):
        llama_assets.install(tmp_path, cancel=threading.Event(), variant="cuda124")
    assert not llama_assets.installed(tmp_path)


def test_install_refuses_asset_without_sha_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _only_asset(monkeypatch, "cpu", b"payload", sha="")
    called = False

    def fake_download(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(llama_assets, "download_file", fake_download)
    with pytest.raises(ValueError, match="SHA256"):
        llama_assets.install(tmp_path, cancel=threading.Event(), variant="cpu")
    assert called is False


def test_install_rejects_unknown_variant(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="未知变体"):
        llama_assets.install(tmp_path, cancel=threading.Event(), variant="rocm")


def test_rpc_llama_status_and_install(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RPC 接线：status 读安装态；install 起作业至 completed、取消事件回收。"""
    from dramaclip.infra import jobs as jobs_mod
    from dramaclip.infra.storage import db

    conn = memory_db
    context = SimpleNamespace(
        conn=conn,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda m: None),
        cancel_events={},
        job_store=jobs_mod.JobStore(conn),
    )
    db.migrate(conn)
    router = Router()
    models_api.register(router, context)

    def rpc(method: str):
        response = router.dispatch(RpcRequest(id="t", method=method, params={}))
        assert response.error is None, response.error
        return response.result

    status = rpc("models.llama_status")
    assert status["installed"] is False and status["variant"] == ""

    monkeypatch.setattr(
        llama_assets, "install",
        lambda data_dir, cancel, on_progress: {
            "dir": str(data_dir), "variant": "cpu", "tag": llama_assets.LLAMA_TAG,
        },
    )
    result = rpc("models.llama_install")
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
    assert rpc("models.llama_status")["installed"] is False  # 替身没真落文件，作业链路走通即可


def test_rpc_llama_install_rejects_when_already_installed(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    from dramaclip.infra import jobs as jobs_mod
    from dramaclip.infra.storage import db

    db.migrate(memory_db)
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda m: None),
        cancel_events={},
        job_store=jobs_mod.JobStore(memory_db),
    )
    router = Router()
    models_api.register(router, context)
    exe = tmp_path / "tools" / "llama.cpp" / "llama-server.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    response = router.dispatch(RpcRequest(id="t", method="models.llama_install", params={}))
    assert response.error is not None and "已就绪" in response.error.message


def _rpc_context(conn: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    from dramaclip.infra import jobs as jobs_mod

    return SimpleNamespace(
        conn=conn,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache",
        settings={},
        notifier=Notifier(lambda m: None),
        cancel_events={},
        job_store=jobs_mod.JobStore(conn),
    )


def test_rpc_llama_install_rejects_unknown_variant(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    from dramaclip.infra.storage import db

    db.migrate(memory_db)
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)

    response = router.dispatch(
        RpcRequest(id="t", method="models.llama_install", params={"variant": "mps"})
    )
    assert response.error is not None
    assert "未知视觉运行时变体" in response.error.message


def test_rpc_llama_install_explicit_cpu_variant_switches(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPU 变体在本机崩溃时，显式 variant=cpu 应透传并允许从已装 vulkan 换档。"""
    from dramaclip.infra.storage import db

    db.migrate(memory_db)
    context = _rpc_context(memory_db, tmp_path)
    router = Router()
    models_api.register(router, context)
    root = tmp_path / "tools" / "llama.cpp"
    root.mkdir(parents=True)
    (root / "llama-server.exe").write_bytes(b"MZ")
    (root / "llama.cpp.asset.json").write_text(
        json.dumps({"tag": llama_assets.LLAMA_TAG, "variant": "vulkan", "files": []}),
        encoding="utf-8",
    )

    requested: list[str | None] = []

    def fake_install(
        data_dir: Path,
        cancel: threading.Event,
        on_progress: Any,
        variant: str | None = None,
    ) -> dict[str, Any]:
        requested.append(variant)
        return {"dir": str(data_dir), "variant": variant, "tag": llama_assets.LLAMA_TAG}

    monkeypatch.setattr(llama_assets, "install", fake_install)

    response = router.dispatch(
        RpcRequest(id="t", method="models.llama_install", params={"variant": "cpu"})
    )
    assert response.error is None, response.error
    job_id = str(response.result["job_id"])
    job: dict[str, Any] | None = None
    for _ in range(200):
        job = context.job_store.get(job_id)
        assert job is not None
        if job["status"] in ("completed", "failed"):
            break
        threading.Event().wait(0.05)
    assert job is not None and job["status"] == "completed", job.get("error")
    assert requested == ["cpu"]
