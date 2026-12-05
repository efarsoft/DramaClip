"""下载原语：JSON API 拉取 + 单文件 Range 续传下载（stdlib，零第三方依赖）。
"""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.request
from collections.abc import Callable
from pathlib import Path

_CHUNK = 1 << 20  # 1 MiB
_UA = "DramaClip/2.0"

#: 半成品统一后缀：资产体检的残留判据（registry._verify_residue）扫的就是 ``*.incomplete``。
#: 自家下载器的半成品必须能被体检看见并可被「清理残留」收走——曾经用 ``.download``，
#: 结果是自己的断点文件对体检永久隐身，只有别的工具（hf hub）的残留看得见。
TMP_SUFFIX = ".incomplete"


class DownloadCancelled(Exception):
    """用户取消下载（经 cancel Event 触发）。"""


class ConnectionTruncated(Exception):
    """连接被源站/中间设备提前关闭（截断）——半成品已保留，重试将从断点续传。

    实锤（2026-11-17 装测）：1.4GB 模型在 88% 被静默掐断——服务端/中间盒优雅
    关闭（FIN）让客户端看到「正常读到结尾」，截断只有走到大小对账才露馅；
    旧实现校验失败删半成品 → 每次掐断从 0 重下，大文件永远磨不完。
    """

    def __init__(self, received: int, expected: int) -> None:
        self.received = received
        self.expected = expected
        percent = f"{received / expected:.0%}" if expected > 0 else "?"
        super().__init__(
            f"连接中断于 {received}/{expected} 字节（{percent}），断点已保留——再次下载将从断点续传"
        )


def fetch_json(url: str, *, timeout: float = 30.0) -> object:
    """GET 并解析 JSON（带 UA；HTTP 错误抛 URLError/HTTPError）。"""
    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def require_sha256(value: str, *, label: str) -> str:
    """运行时下载的强制内容凭据：缺失或形状不对直接失败，禁止退字节数校验。"""
    digest = value.strip().lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError(f"{label} 缺少有效 SHA256，拒绝下载")
    return digest


def sha256_and_blob_id_of(path: Path) -> tuple[str, str]:
    """一次读盘同时算两个哈希：内容 SHA256 + git blob SHA1（HF trees 清单的 blob_id）。

    git blob 头就是 ``blob <字节数>\\0``：本机可算、不依赖网络，算出来的是
    「这份盘上字节的 git 身份」——relayout 补清单时比抄上游 API 的 oid 更诚实
    （对账对的就是本机这份）。1.5GB 的权重也只读一遍。
    """
    sha256 = hashlib.sha256()
    sha1 = hashlib.sha1()
    size = path.stat().st_size
    sha1.update(b"blob " + str(size).encode("ascii") + b"\0")
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            sha256.update(chunk)
            sha1.update(chunk)
    return sha256.hexdigest(), sha1.hexdigest()


def download_file(
    url: str,
    dest: Path,
    expected_size: int,
    *,
    expected_sha256: str | None = None,
    expected_blob_id: str = "",
    cancel: threading.Event,
    on_progress: Callable[[int], None] | None = None,
) -> None:
    """下载单文件到 dest（.incomplete 续传 + 大小/SHA256 校验 + 原子改名落位）。

    ``expected_sha256`` 给得上就逐字节对账（HF 的 lfs.oid / ModelScope 的 Sha256 都是
    文件内容的 SHA256）：只比字节数的校验放得过「长度碰巧对、内容断了半截」的文件。
    校验失败的半成品直接删——留着它，下次续传会把坏内容当合法前缀接着拼。

    ``expected_blob_id`` 是 HF 非 LFS 小文件的 git blob SHA1：这类文件上游不给 SHA256
    （tree API 的 oid 就是 blob 号），过去只有字节数一道闸。blob 号本机可算
    （:func:`sha256_and_blob_id_of` 同一次读盘），补上它，清单里每条都真的有对账。
    """
    tmp = dest.with_name(dest.name + TMP_SUFFIX)
    dest.parent.mkdir(parents=True, exist_ok=True)
    start = tmp.stat().st_size if tmp.is_file() else 0
    if expected_size > 0 and start > expected_size:
        tmp.unlink()
        start = 0
    if expected_size > 0 and start == expected_size:
        # 恰好写满却没落位的半成品（写完最后一块、改名前中断/杀软锁过 rename）：
        # Range bytes=N- 会被源站按 RFC 416 拒掉且换源无效——不发请求直接对账，
        # 过了就地落位，不过删掉整文件重下。
        _validate_and_promote(tmp, dest, expected_size, expected_sha256, expected_blob_id)
        return
    headers = {"User-Agent": _UA}
    if start > 0:
        headers["Range"] = f"bytes={start}-"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as resp:
        append = start > 0 and resp.status == 206
        position = start if append else 0
        declared_length = resp.headers.get("Content-Length")
        with tmp.open("ab" if append else "wb") as sink:
            while True:
                if cancel.is_set():
                    raise DownloadCancelled(url)
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                sink.write(chunk)
                position += len(chunk)
                if on_progress is not None:
                    on_progress(position)
        # 截断检测：响应自带 Content-Length 时，实收不足即连接被提前关闭——
        # 保留半成品抛专用异常（下校验还会兜一次，这里先拦是因为半成品保留
        # 与否的分界在「截断」而非「对账失败」）。无 CL 头的源走对账兜底。
        if declared_length is not None:
            expected_end = start + int(declared_length) if append else int(declared_length)
            received_this = position - start if append else position
            if received_this != int(declared_length):
                raise ConnectionTruncated(position, expected_end)
    _validate_and_promote(tmp, dest, expected_size, expected_sha256, expected_blob_id)


def _validate_and_promote(
    tmp: Path,
    dest: Path,
    expected_size: int,
    expected_sha256: str | None,
    expected_blob_id: str,
) -> None:
    """下载完成或半成品恰好写满时的统一收口：大小/哈希对账 + 原子改名落位。

    大小不符分方向处理：偏短（actual < expected）= 连接截断的兜底捕获（源不发
    Content-Length 时主检测拦不到）——保留半成品抛「连接中断」，重试从断点续传；
    偏长 = 字节流和期望的文件不是同一个东西，删。SHA/Blob 不符仍删（坏内容
    不能当续传前缀），最终落位前的哈希终验是内容完整性的兜底防线。
    """
    actual = tmp.stat().st_size
    if expected_size > 0 and actual != expected_size:
        if actual < expected_size:
            raise ConnectionTruncated(actual, expected_size)
        tmp.unlink(missing_ok=True)
        raise OSError(
            f"大小校验失败：期望 {expected_size} 字节，实际 {actual} 字节（超长，半成品已删）"
        )
    if expected_sha256 or expected_blob_id:
        digest, blob = sha256_and_blob_id_of(tmp)
        if expected_sha256 and digest != expected_sha256.strip().lower():
            tmp.unlink(missing_ok=True)
            raise OSError(
                f"SHA256 校验失败：期望 {expected_sha256[:12]}…，实际 {digest[:12]}…"
                "（半成品已删，重试将整文件重下）"
            )
        if expected_blob_id and blob != expected_blob_id.strip().lower():
            tmp.unlink(missing_ok=True)
            raise OSError(
                f"git blob 校验失败：期望 {expected_blob_id[:12]}…，实际 {blob[:12]}…"
                "（半成品已删，重试将整文件重下）"
            )
    if dest.exists():
        dest.unlink()
    tmp.replace(dest)
