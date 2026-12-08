"""夹具校验值：按换行归一化后的内容取 SHA-256，几个离线门禁共用。

为什么归一化——工具在 Windows 上写出的夹具是 CRLF，而 `.gitattributes` 的
`eol=lf` 让任何干净检出（CI、别人的克隆）都是 LF；git 又按归一化后的内容判
「未修改」。对原始字节取值，同一份提交会在本机与 CI 算出两个结果：本地绿、
CI 必红，且在写出夹具的那台机器上永远复现不出来（2026-12-08 实锤：黄金集漂移门
与人工签字门同时中招）。校验值要回答的是「内容变没变」，换行不算内容。

只依赖标准库：`quality_eval.py` 是离线门禁，不能因它带上引擎依赖。
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def fixture_digest(path: Path) -> str:
    """夹具文件的换行无关校验值（SHA-256）。"""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
