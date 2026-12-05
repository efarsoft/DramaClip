"""CUDA 运行库的下载对账：wheel 的 SHA256 从两条源都要拿到，装进校验。

这里落盘的是会被进程直接加载的 DLL。只比字节数等于「长度对、内容被换过」也照装——
清华索引的 href 锚点和 pypi.org 的 ``digests.sha256`` 本来就给了凭据，不校验等于没拿来。
"""

from __future__ import annotations

import urllib.error
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import cuda_runtime


def test_href_anchor_parsed_only_when_shaped_right() -> None:
    digest = "a" * 64
    assert cuda_runtime._href_sha256(f"pkg-1.0.whl#sha256={digest}") == digest  # noqa: SLF001
    assert cuda_runtime._href_sha256("pkg-1.0.whl") == ""  # noqa: SLF001
    assert cuda_runtime._href_sha256(f"pkg-1.0.whl#sha256={'b' * 40}") == ""  # noqa: SLF001


def test_wheel_meta_surfaces_the_pypi_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    """镜像索引读不通时，兜底源的 digests.sha256 同样是校验凭据。"""

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("镜像 DNS 挂了")

    def _json(_url: str) -> dict:
        return {
            "urls": [
                {
                    "filename": "nvidia_cublas-12.4.5.8-py3-none-win_amd64.whl",
                    "url": "https://files.pythonhosted.org/x.whl",
                    "size": 4096,
                    "digests": {"sha256": "B" * 64},
                }
            ]
        }

    monkeypatch.setattr(cuda_runtime.urllib.request, "urlopen", _boom)
    monkeypatch.setattr(cuda_runtime, "fetch_json", _json)

    meta = cuda_runtime._wheel_meta("nvidia-cublas-cu12", "12.4.5.8")  # noqa: SLF001

    assert meta["sha256"] == "b" * 64, "大小写归一，且必须带上"
    assert meta["size"] == 4096


def test_install_refuses_wheel_without_sha_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = False

    def fake_download(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(
        cuda_runtime, "_wheel_meta",
        lambda *_args: {"url": "https://example.invalid/x.whl", "size": 1,
                        "filename": "x.whl", "sha256": ""},
    )
    monkeypatch.setattr(cuda_runtime, "download_file", fake_download)
    with pytest.raises(ValueError, match="SHA256"):
        cuda_runtime.install(tmp_path, cancel=__import__("threading").Event())
    assert called is False


def test_packages_cover_ort_cuda12_runtime() -> None:
    """ORT CUDA EP 需要 cudart/cufft：只装 cublas+cudnn 的旧组合会静默落 CPU。"""
    by_name = {pkg["name"]: pkg for pkg in cuda_runtime._PACKAGES}  # noqa: SLF001
    assert by_name["cudart"]["dll"] == "cudart64_12.dll"
    assert by_name["cufft"]["dll"] == "cufft64_11.dll"


def test_status_requires_every_package(tmp_path: Path) -> None:
    root = cuda_runtime.runtime_dir(tmp_path)
    for pkg in cuda_runtime._PACKAGES:  # noqa: SLF001
        (root / pkg["name"]).mkdir(parents=True)
        (root / pkg["name"] / pkg["dll"]).write_bytes(b"x")
    assert cuda_runtime.status(tmp_path)["installed"] is True
    (root / "cufft" / "cufft64_11.dll").unlink()
    status = cuda_runtime.status(tmp_path)
    assert status["installed"] is False and status["cufft"] is False


def test_mirror_url_rewrites_both_index_origins() -> None:
    """清华与 pypi.org 的 packages 前缀都要能换成任意镜像——只认 pypi.org 的话，
    清华解析出的 URL 在「pypi 兜底」一轮会被原样打回清华，容错名存实亡。"""
    tsinghua = (
        "https://pypi.tuna.tsinghua.edu.cn/packages/e2/2a/abc/nvidia_cublas_cu12-12.4.5.8"
        "-py3-none-win_amd64.whl"
    )
    pypi = "https://pypi.org/packages/e2/2a/abc/nvidia_cublas_cu12-12.4.5.8-py3-none-win_amd64.whl"
    tail = "e2/2a/abc/nvidia_cublas_cu12-12.4.5.8-py3-none-win_amd64.whl"
    for origin in (tsinghua, pypi):
        assert cuda_runtime._mirror_url(origin, "https://pypi.org") == (  # noqa: SLF001
            f"https://pypi.org/packages/{tail}"
        )
        assert cuda_runtime._mirror_url(origin, cuda_runtime._MIRRORS[0]) == tsinghua  # noqa: SLF001
        assert cuda_runtime._mirror_url(origin, cuda_runtime._MIRRORS[1]) == (  # noqa: SLF001
            f"https://mirrors.aliyun.com/pypi/packages/{tail}"
        )


def test_wheel_meta_without_digest_degrades_to_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """上游没给哈希就留空串（退字节数校验），不许造一个假的出来。"""

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("镜像 DNS 挂了")

    def _json(_url: str) -> dict:
        return {
            "urls": [
                {
                    "filename": "nvidia_cublas-12.4.5.8-py3-none-win_amd64.whl",
                    "url": "https://files.pythonhosted.org/x.whl",
                    "size": 4096,
                }
            ]
        }

    monkeypatch.setattr(cuda_runtime.urllib.request, "urlopen", _boom)
    monkeypatch.setattr(cuda_runtime, "fetch_json", _json)

    meta = cuda_runtime._wheel_meta("nvidia-cublas-cu12", "12.4.5.8")  # noqa: SLF001

    assert meta["sha256"] == ""
