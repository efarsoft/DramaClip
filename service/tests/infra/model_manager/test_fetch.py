"""fetch 原语：Range 续传、镜像忽略 Range 时覆盖写、size/SHA256/blob 校验与取消、
连接截断的断点保留（装测 2026-11-17：1.4GB 在 88% 被静默掐断，磨盘救回）。"""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramaclip.infra.model_manager import fetch

_FILES: dict[str, bytes] = {"/model.bin": b"0123456789" * 8}
_IGNORE_RANGE = False
#: 响应体截断位置（模拟源站/中间盒发着发着关连接）；None=不截断。
#: Content-Length 仍按未截断值发送——正是真实世界的静默掐法。
_TRUNCATE_AT: int | None = None
#: 响应不发 Content-Length（连接关闭界定长度）——截断兜底路径的载体。
_NO_LENGTH = False


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server 约定
        data = _FILES.get(self.path, b"")
        if not data:
            self.send_error(404)
            return
        rng = self.headers.get("Range")
        if rng and not _IGNORE_RANGE:
            start = int(str(rng).split("=")[1].split("-")[0])
            chunk = data[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            chunk = data
            self.send_response(200)
        if _TRUNCATE_AT is not None:
            chunk = chunk[:_TRUNCATE_AT]
        if not _NO_LENGTH:
            full = len(data[start:]) if (rng and not _IGNORE_RANGE) else len(data)
            self.send_header("Content-Length", str(full))
        self.end_headers()
        self.wfile.write(chunk)

    def log_message(self, *args: Any) -> None:  # 静默测试输出
        return


@pytest.fixture()
def server() -> object:
    global _TRUNCATE_AT, _NO_LENGTH
    _TRUNCATE_AT = None
    _NO_LENGTH = False
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"  # type: ignore[attr-defined]
    httpd.shutdown()


def _get(tmp_path: Path, base: str) -> tuple[Path, Path]:
    dest = tmp_path / "model.bin"
    url = f"{base}/model.bin"
    return dest, url


def _blob_id(payload: bytes) -> str:
    """git blob SHA1 的对照实现（非流式，故意与生产代码不同路）。"""
    header = b"blob " + str(len(payload)).encode("ascii") + b"\0"
    return hashlib.sha1(header + payload, usedforsecurity=False).hexdigest()


def test_download_then_resume_from_partial(tmp_path: Path, server: str) -> None:
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    partial = dest.with_name(dest.name + fetch.TMP_SUFFIX)
    partial.write_bytes(payload[:16])  # 模拟上次中断
    fetch.download_file(url, dest, len(payload), cancel=threading.Event())
    assert dest.read_bytes() == payload
    assert not partial.exists()


def test_complete_tmp_validates_and_promotes_without_http(
    tmp_path: Path, server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """恰好写满却没落位的半成品：跳过 HTTP 直接对账落位。

    Range bytes=N-（N=全长）会被源站按 RFC 416 拒掉且换源无效——旧实现
    对这种半成品必发 Range 请求，模型从此永久下载失败。
    """

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("完整半成品不应再发起任何请求")

    monkeypatch.setattr(fetch.urllib.request, "urlopen", _boom)
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    dest.with_name(dest.name + fetch.TMP_SUFFIX).write_bytes(payload)
    fetch.download_file(url, dest, len(payload), cancel=threading.Event())
    assert dest.read_bytes() == payload
    assert not dest.with_name(dest.name + fetch.TMP_SUFFIX).exists()


def test_complete_tmp_bad_content_deleted_and_redownloaded(tmp_path: Path, server: str) -> None:
    """写满但内容坏（中途断电写花）：哈希对不上删掉整文件、交调用方重下，
    不把坏字节落位；随后的整文件重下走常规路径成功。"""
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    dest.with_name(dest.name + fetch.TMP_SUFFIX).write_bytes(b"X" * len(payload))
    with pytest.raises(IOError, match="SHA256 校验失败"):
        fetch.download_file(
            url,
            dest,
            len(payload),
            expected_sha256=hashlib.sha256(payload).hexdigest(),
            cancel=threading.Event(),
        )
    assert not dest.exists()
    assert not dest.with_name(dest.name + fetch.TMP_SUFFIX).exists()
    fetch.download_file(url, dest, len(payload), cancel=threading.Event())
    assert dest.read_bytes() == payload


def test_ignored_range_overwrites_instead_of_append(tmp_path: Path, server: str) -> None:
    global _IGNORE_RANGE
    _IGNORE_RANGE = True
    try:
        dest, url = _get(tmp_path, server)
        payload = _FILES["/model.bin"]
        dest.with_name(dest.name + fetch.TMP_SUFFIX).write_bytes(b"JUNK" * 16)
        fetch.download_file(url, dest, len(payload), cancel=threading.Event())
        assert dest.read_bytes() == payload
    finally:
        _IGNORE_RANGE = False


def test_size_mismatch_keeps_partial_and_reports_truncation(tmp_path: Path, server: str) -> None:
    """期望远大于实际（无 CL 头源的截断兜底路径）：不再删半成品、不再报「大小
    校验失败」——保留断点抛「连接中断」，重试从断点续传（磨盘救回的前提）。"""
    dest, url = _get(tmp_path, server)
    with pytest.raises(fetch.ConnectionTruncated, match="连接中断"):
        fetch.download_file(url, dest, 999999, cancel=threading.Event())
    partial = dest.with_name(dest.name + fetch.TMP_SUFFIX)
    assert partial.is_file()  # 断点保留
    assert partial.stat().st_size == len(_FILES["/model.bin"])


def test_truncated_connection_keeps_partial_then_resumes(tmp_path: Path, server: str) -> None:
    """主检测路径（响应带 Content-Length 实收不足）：断点保留 + 续传磨完。
    完整复刻装测实锤——1.4GB 传到 88% 被静默掐断，重试从 88% 接着要。"""
    global _TRUNCATE_AT
    _TRUNCATE_AT = 40  # 80 字节发到一半断开，CL 仍按 80 发
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    with pytest.raises(fetch.ConnectionTruncated) as excinfo:
        fetch.download_file(url, dest, len(payload), cancel=threading.Event())
    assert excinfo.value.received == 40
    assert excinfo.value.expected == len(payload)
    partial = dest.with_name(dest.name + fetch.TMP_SUFFIX)
    assert partial.is_file() and partial.stat().st_size == 40
    # 第二次下载（掐断已过去）：从断点续传拼回完整文件
    _TRUNCATE_AT = None
    fetch.download_file(url, dest, len(payload), cancel=threading.Event())
    assert dest.read_bytes() == payload
    assert not partial.exists()


def test_no_length_truncation_falls_back_to_keep_partial(tmp_path: Path, server: str) -> None:
    """源不发 Content-Length（连接关闭界定长度）：主检测拦不到，大小对账
    兜底同样保断点——两类源行为一致。"""
    global _NO_LENGTH, _TRUNCATE_AT
    _NO_LENGTH = True
    _TRUNCATE_AT = 40
    dest, url = _get(tmp_path, server)
    with pytest.raises(fetch.ConnectionTruncated, match="连接中断"):
        fetch.download_file(url, dest, len(_FILES["/model.bin"]), cancel=threading.Event())
    assert dest.with_name(dest.name + fetch.TMP_SUFFIX).stat().st_size == 40



def test_sha256_match_passes(tmp_path: Path, server: str) -> None:
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    fetch.download_file(
        url,
        dest,
        len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest().upper(),  # 大小写不敏感
        cancel=threading.Event(),
    )
    assert dest.read_bytes() == payload


def test_require_sha256_rejects_missing_or_malformed() -> None:
    assert fetch.require_sha256("A" * 64, label="runtime") == "a" * 64
    for bad in ("", "a" * 63, "g" * 64, "a" * 65):
        with pytest.raises(ValueError, match="SHA256"):
            fetch.require_sha256(bad, label="runtime")


def test_sha256_mismatch_preserves_existing_destination(tmp_path: Path, server: str) -> None:
    """同长度篡改只坏临时文件：旧可用资产必须原样留在 dest。"""
    dest, url = _get(tmp_path, server)
    dest.write_bytes(b"old-usable-asset")
    with pytest.raises(IOError, match="SHA256 校验失败"):
        fetch.download_file(
            url, dest, len(_FILES["/model.bin"]), expected_sha256="0" * 64,
            cancel=threading.Event(),
        )
    assert dest.read_bytes() == b"old-usable-asset"
    assert not dest.with_name(dest.name + fetch.TMP_SUFFIX).exists()


def test_sha256_mismatch_deletes_partial(tmp_path: Path, server: str) -> None:
    """哈希不对的半成品必须删干净：留着它，下次续传会把坏内容当合法前缀接着拼。"""
    dest, url = _get(tmp_path, server)
    with pytest.raises(IOError, match="SHA256 校验失败"):
        fetch.download_file(
            url, dest, len(_FILES["/model.bin"]), expected_sha256="0" * 64,
            cancel=threading.Event(),
        )
    assert not dest.exists()
    assert not dest.with_name(dest.name + fetch.TMP_SUFFIX).exists()


def test_cancelled_before_read(tmp_path: Path, server: str) -> None:
    dest, url = _get(tmp_path, server)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(fetch.DownloadCancelled):
        fetch.download_file(url, dest, 0, cancel=cancel)


def test_blob_id_match_passes(tmp_path: Path, server: str) -> None:
    """HF 非 LFS 小文件没有 SHA256 可对（tree API 的 oid 就是 blob 号）——本机现算补上这道闸。"""
    dest, url = _get(tmp_path, server)
    payload = _FILES["/model.bin"]
    fetch.download_file(
        url,
        dest,
        len(payload),
        expected_blob_id=_blob_id(payload).upper(),  # 大小写不敏感
        cancel=threading.Event(),
    )
    assert dest.read_bytes() == payload


def test_blob_id_mismatch_deletes_partial(tmp_path: Path, server: str) -> None:
    """字节数对得上但内容被换过（坏代理/截断重组）：blob 号一算就露馅。"""
    dest, url = _get(tmp_path, server)
    with pytest.raises(IOError, match="blob 校验失败"):
        fetch.download_file(
            url, dest, len(_FILES["/model.bin"]), expected_blob_id="0" * 40,
            cancel=threading.Event(),
        )
    assert not dest.exists()
    assert not dest.with_name(dest.name + fetch.TMP_SUFFIX).exists()


def test_sha256_and_blob_id_single_pass(tmp_path: Path) -> None:
    """一次读盘两个哈希：sha256 与单算法一致；blob_id 是 git 对象 SHA1
    （头 ``blob <字节数>\\0`` + 内容）——trees 清单的 blob_id 按本机现算，
    不用触网抄上游 oid。对照实现故意用一把梭（非流式）：抓头格式与分块错误。"""
    payload = b"hello world" * 100
    path = tmp_path / "model.bin"
    path.write_bytes(payload)
    sha256, blob_id = fetch.sha256_and_blob_id_of(path)
    assert sha256 == hashlib.sha256(payload).hexdigest()
    header = b"blob " + str(len(payload)).encode("ascii") + b"\0"
    assert blob_id == hashlib.sha1(header + payload).hexdigest()
