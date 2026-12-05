"""_fetch_first 的内容哈希对账（P1-14）：哈希不符删半成品、顺位试下一镜像。

上游模型链（downloader）早已逐字节对账（HF lfs.oid/ModelScope Sha256）；
本文件钉的是四件 GitHub 归档（uv/indextts/cosyvoice/matcha）——修订版
钉死后字节可复现，SHA256 是供应链的真闸。
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import tts_runtime


@pytest.mark.parametrize("bad", ["", "a" * 63, "g" * 64])
def test_fetch_first_requires_valid_sha_before_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    called = False

    def fake_download(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(tts_runtime, "download_file", fake_download)
    with pytest.raises(ValueError, match="SHA256"):
        tts_runtime._fetch_first(
            ["https://example.invalid/x"], tmp_path / "x.bin", 1,
            threading.Event(), expected_sha256=bad,
        )
    assert called is False


def test_fetch_first_hash_mismatch_falls_through_to_next_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """坏镜像给了对得上字节数的错内容：删除并顺位试下一源，好源落位成功。"""
    seen_urls: list[str] = []
    payloads: dict[str, bytes] = {}

    def fake_download(
        url: str,
        dest: Path,
        expected_size: int,
        *,
        expected_sha256: str | None = None,
        expected_blob_id: str = "",
        cancel: threading.Event,
        on_progress: object = None,
    ) -> None:
        seen_urls.append(url)
        data = payloads[url]
        dest.write_bytes(data)
        if expected_sha256 is not None:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                dest.unlink(missing_ok=True)
                raise RuntimeError(
                    f"SHA256 校验失败：期望 {expected_sha256[:12]}…，实测 {actual[:12]}…"
                )

    good = b"golden" * 2
    bad = b"X" * len(good)  # 字节数凑得上、内容是错的（同长度篡改）
    payloads = {"https://bad.example/a.bin": bad, "https://good.example/a.bin": good}
    monkeypatch.setattr(tts_runtime, "download_file", fake_download)

    target = tmp_path / "out.bin"
    tts_runtime._fetch_first(
        ["https://bad.example/a.bin", "https://good.example/a.bin"],
        target,
        len(good),
        threading.Event(),
        expected_sha256=hashlib.sha256(good).hexdigest(),
    )
    assert seen_urls == ["https://bad.example/a.bin", "https://good.example/a.bin"]
    assert target.read_bytes() == good, "顺位源落位成功"


def test_fetch_first_hash_mismatch_on_all_sources_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全部源都是坏内容：报「全部源下载失败」，半成品不留。"""
    import hashlib

    def fake_download(
        url: str,
        dest: Path,
        expected_size: int,
        *,
        expected_sha256: str | None = None,
        expected_blob_id: str = "",
        cancel: threading.Event,
        on_progress: object = None,
    ) -> None:
        dest.write_bytes(b"corrupt!")
        if expected_sha256 is not None:
            actual = hashlib.sha256(b"corrupt!").hexdigest()
            if actual != expected_sha256:
                dest.unlink(missing_ok=True)
                raise RuntimeError(f"SHA256 校验失败：{actual[:12]}…")

    monkeypatch.setattr(tts_runtime, "download_file", fake_download)
    target = tmp_path / "out.bin"
    with pytest.raises(RuntimeError, match="全部源下载失败"):
        tts_runtime._fetch_first(
            ["https://a.example/x.bin", "https://b.example/x.bin"],
            target,
            8,
            threading.Event(),
            expected_sha256=hashlib.sha256(b"golden").hexdigest(),
        )
    assert not target.exists(), "半成品已收走"
