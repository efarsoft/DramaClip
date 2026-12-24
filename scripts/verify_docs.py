#!/usr/bin/env python3
"""活跃文档本地引用存在性门禁（CI 与本地同口径）。

只扫描 README、升级说明、docs 顶层/服务端/桌面端设计，以及当前整改路线图；
docs/research 与历史 specs/plans 是留档，不按现行相对路径解释。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROADMAP = ROOT / "docs/superpowers/plans/2026-11-29-remediation-priority-roadmap.md"
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
CODE_RE = re.compile(r"`([^`\n]+)`")
ROOT_FILES = {"README.md", "LICENSE", "upgrade.md"}
GENERATED_PREFIXES = ("resources/dramaclip-service/",)
# 按设计不入库的本机生成物（.gitignore 的 ``.venv/``、``scratch/`` 与 ``resources/runtimes/``）：
# 虚拟环境、草稿脚本、证据包与发版前下载的运行时归档。文档提到它们是在说「装好/写好之后在这里」，
# 不是仓库里的文件——全新检出里必然不存在，按引用查就成了只有在本机才绿的门（CI 首跑即悬空）。
LOCAL_PREFIXES = (
    "service/.venv",
    ".venv",
    "service/scratch/",
    "scratch/",
    "resources/runtimes",
)
REPO_PREFIXES = (
    "docs/",
    "service/",
    "desktop/",
    "protocol/",
    "scripts/",
    "resources/",
    "specs/",
    "skills/",
)

# 代码位置引用（`…/file.py:118` 或带行段 `…/file.py:93-173,431`）指的是同一文件的
# 某些行——存在性只看文件本身，行号后缀剥掉再查，否则位置引用全是假悬空。
_LINE_SUFFIX_RE = re.compile(r"(?::\d[\d,\s\-]*)+$")


def _strip_line_suffix(ref: str) -> str:
    return _LINE_SUFFIX_RE.sub("", ref)


def active_docs() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "service/README.md", ROOT / "upgrade.md"]
    files.extend(sorted((ROOT / "docs").glob("*.md")))
    files.extend(sorted((ROOT / "docs/service").glob("*.md")))
    files.extend(sorted((ROOT / "docs/desktop").glob("*.md")))
    files.append(ROADMAP)
    return [path for path in files if path.is_file()]


def looks_like_path(ref: str) -> bool:
    clean = _strip_line_suffix(ref.split("#", 1)[0].split("::", 1)[0].strip().strip("'\""))
    if clean.startswith(("http://", "https://", "mailto:", "#")):
        return False
    if clean.startswith(GENERATED_PREFIXES) or clean.startswith(LOCAL_PREFIXES):
        return False
    if not clean or any(token in clean for token in ("<", ">", "*", "{", "}", "$")):
        return False
    if clean.startswith(("npm ", "node ", "python ", "uv ", "git ", "cd ", "pip ", "SELECT ")):
        return False
    if clean in ROOT_FILES or clean.startswith(REPO_PREFIXES):
        return True
    if clean.startswith(("./", "../")):
        return True
    return doc_relative_prefix(clean)


def doc_relative_prefix(ref: str) -> bool:
    """docs/desktop 与 docs/service 内的短路径按对应子项目根解释。"""
    return ref.startswith(("src/", "main/", "dramaclip/", "tests/", "tools/"))


def resolve_ref(doc: Path, ref: str) -> Path:
    clean = _strip_line_suffix(ref.split("#", 1)[0].split("::", 1)[0].strip().strip("'\""))
    if clean in ROOT_FILES or clean.startswith(REPO_PREFIXES):
        return ROOT / clean
    if clean.startswith(("./", "../")):
        return doc.parent / clean
    if clean.startswith(("tests/", "tools/", "dramaclip/")):
        return ROOT / "service" / clean
    if clean.startswith(("src/", "main/")):
        return ROOT / "desktop" / clean
    if doc_relative_prefix(clean):
        if doc.is_relative_to(ROOT / "docs/desktop"):
            return ROOT / "desktop" / clean
        if doc.is_relative_to(ROOT / "docs/service"):
            return ROOT / "service" / clean
    return doc.parent / clean


def missing_refs() -> list[str]:
    missing: list[str] = []
    for doc in active_docs():
        text = doc.read_text(encoding="utf-8")
        refs = [(match.group(1), match.start()) for match in LINK_RE.finditer(text)]
        refs.extend((match.group(1), match.start(1)) for match in CODE_RE.finditer(text))
        for ref, offset in refs:
            if not looks_like_path(ref):
                continue
            target = resolve_ref(doc, ref)
            if target.exists():
                continue
            line = text[:offset].count("\n") + 1
            missing.append(f"{doc.relative_to(ROOT)}:{line}: {ref} -> {target.relative_to(ROOT)}")
    return missing


def main() -> int:
    missing = missing_refs()
    if missing:
        print("活跃文档引用不存在：", file=sys.stderr)
        for item in missing:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"文档引用存在性通过（{len(active_docs())} 个活跃文档）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
