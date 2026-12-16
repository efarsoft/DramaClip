"""注释卫生审计：找出注释与文档字符串里的历史标记，出工单、记棘轮台账、证明改动只碰了注释。

用法（在 service/ 目录下）：
  python -m tools.comment_audit scan [--json] [--files 路径片段]   工单：逐文件列出命中行
  python -m tools.comment_audit write-ledger                   把当前计数写进棘轮台账
  python -m tools.comment_audit prove --from REV [--to REV]    证明两版之间只有注释变了

历史标记（计入棘轮）：DATE 日期、HASH 提交号、LABEL 批次编号、JARGON 内部称呼、VERSION 版本号。
待人工判断（只进工单）：NARRATIVE 变更叙述、SHORTDATE 省略年份的日期。

分类规则与桌面端的 commentHygiene 测试共用同一份样本做对拍
（service/tests/fixtures/comments/samples.json），改这里的正则要同步改那一侧。
"""

from __future__ import annotations

import ast
import io
import json
import re
import subprocess
import sys
import tokenize
import warnings
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO

REPO = Path(__file__).resolve().parents[2]
LEDGER = REPO / "service" / "tests" / "infra" / "comment_ratchet.json"
SCAN_ROOTS = ("service/dramaclip", "service/tests", "service/tools", "scripts")
# 硬标记：出现即说明注释在讲历史而不是讲代码。
HARD: dict[str, re.Pattern[str]] = {
    "DATE": re.compile(
        r"20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|20\d{2}\s*年\s*\d{1,2}\s*月|\d{1,2}\s*月\s*\d{1,2}\s*日"
    ),
    "HASH": re.compile(
        r"(?<![0-9A-Za-z])(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7,10}(?![0-9A-Za-z])"
    ),
    "LABEL": re.compile(
        r"(?<![A-Za-z0-9_])[WM]\d{1,2}(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])[A-S]\s?线"
        r"|批\s?[A-Z](?![A-Za-z])"
        r"|批\s?[一二三四五六七八九十]"
        r"|批\s?\d(?!\d)"
        r"|A-M\d"
        r"|(?<![A-Za-z0-9_])P\d[a-c](?![A-Za-z0-9_])"
    ),
    "JARGON": re.compile(r"业主|并行会话|另一个会话|外部会话|本会话|这次会话|会话里|另一会话"),
    "VERSION": re.compile(r"(?<![0-9A-Za-z.])v?0\.[2-9]\.\d+(?![0-9A-Za-z.])"),
}
# 软标记：多数是变更叙述，但也可能是正当的契约表述，交人判断。
NARRATIVE = re.compile(
    r"原来|此前|当初|早先|曾|以前是|之前是|改成|改为|已改|已删|已拆|已迁|已挪|已并入|已下沉|"
    r"已升级|修复了|修复前|修复后|旧口径|老口径|历史遗留|老逻辑|旧逻辑|新增于|不再是"
)
SHORTDATE = re.compile(
    r"(?<![0-9A-Za-z.])(1[0-2]|0?[1-9])-(0?[1-9]|[12][0-9]|3[01])(?![0-9A-Za-z.])"
)
_SHORTDATE_CONTEXT = re.compile(r"起|实锤|实测|审查|裁决|装测|对拍|事故|上线|修复|补位")
# 工具指令不是注释内容（noqa / type: ignore 等），不计。
PRAGMA = re.compile(r"^\s*(noqa\b|type:\s*ignore|pylint:|fmt:|pragma:|ruff:|mypy:)")
# 样本目录里有故意写坏的 Python：词法或语法错误一律当「扫不出」，不报错。
_UNPARSEABLE = (tokenize.TokenError, SyntaxError, IndentationError, ValueError)
_BLOCKS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def classify(text: str) -> str | None:
    """返回命中的类别名；硬标记优先，其次 NARRATIVE、SHORTDATE；干净返回 None。"""
    for name, pattern in HARD.items():
        if pattern.search(text):
            return name
    if NARRATIVE.search(text):
        return "NARRATIVE"
    if SHORTDATE.search(text) and _SHORTDATE_CONTEXT.search(text):
        return "SHORTDATE"
    return None


@dataclass(frozen=True)
class Hit:
    line: int
    cls: str
    text: str


@dataclass(frozen=True)
class FileReport:
    path: str
    hits: tuple[Hit, ...]

    @property
    def score(self) -> int:
        """棘轮计分：硬标记行数。"""
        return sum(1 for hit in self.hits if hit.cls in HARD)


def _docstring(node: ast.AST) -> ast.Expr | None:
    """模块、类、函数体首句是字符串字面量时返回它。"""
    if not isinstance(node, _BLOCKS):
        return None
    first = node.body[0] if node.body else None
    if not isinstance(first, ast.Expr):
        return None
    value = first.value
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return first
    return None


def parse(source: str) -> ast.AST | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        try:
            return ast.parse(source)
        except _UNPARSEABLE:
            return None


_JUNK_PARTS = {".venv", "__pycache__", "node_modules"}
# 调研脚本与文档附件不是产品代码，不计。
_OUT_OF_SCOPE = ("tools/wemm/", "docs/")


def python_files() -> list[Path]:
    """扫描范围：全部被跟踪的 .py，加上主目录下尚未跟踪的新文件。"""
    paths = {
        REPO / name for name in _git("ls-files", "-z", "--", "*.py").stdout.split("\0") if name
    }
    for root in SCAN_ROOTS:
        base = REPO / root
        if base.is_dir():
            paths.update(base.rglob("*.py"))
    return sorted(
        path
        for path in paths
        if not path.relative_to(REPO).as_posix().startswith(_OUT_OF_SCOPE)
        and not _JUNK_PARTS & set(path.parts)
    )


def scan_python(path: Path) -> FileReport:
    """扫一个 Python 文件：整行注释、行尾注释、文档字符串都算，一行最多记一次。"""
    rel = path.relative_to(REPO).as_posix()
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FileReport(rel, ())
    texts: dict[int, str] = {}
    reader: IO[str] = io.StringIO(source)
    try:
        for token in tokenize.generate_tokens(reader.readline):
            if token.type == tokenize.COMMENT:
                body = token.string[1:].strip()
                if not PRAGMA.match(body):
                    texts.setdefault(token.start[0], body)
    except _UNPARSEABLE:
        pass
    tree = parse(source)
    if tree is not None:
        lines = source.splitlines()
        for node in ast.walk(tree):
            doc = _docstring(node)
            if doc is not None:
                for line_no in range(doc.lineno, (doc.end_lineno or doc.lineno) + 1):
                    texts.setdefault(line_no, lines[line_no - 1])
    hits = tuple(
        Hit(line_no, classify(text) or "CLEAN", text) for line_no, text in sorted(texts.items())
    )
    return FileReport(rel, hits)


def scan_all() -> list[FileReport]:
    return [scan_python(path) for path in python_files()]


def scores() -> dict[str, int]:
    """仓库根相对路径 → 硬标记行数（只列非零）。"""
    return {report.path: report.score for report in scan_all() if report.score}


def load_ledger() -> dict[str, object]:
    return json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {}


def code_shape(source: str) -> str | None:
    """去掉文档字符串后的语法树形状；解析不了返回 None。"""
    tree = parse(source)
    if tree is None:
        return None
    for node in ast.walk(tree):
        if isinstance(node, _BLOCKS) and _docstring(node) is not None:
            node.body = node.body[1:] or [ast.Pass()]
    return ast.dump(tree, include_attributes=False)


def only_comments_changed(old: str, new: str) -> bool:
    old_shape = code_shape(old)
    return old_shape is not None and old_shape == code_shape(new)


def cmd_scan(argv: list[str]) -> int:
    as_json = "--json" in argv
    needles = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--files" and i + 1 < len(argv)]
    reports = scan_all()
    if needles:
        reports = [r for r in reports if any(needle in r.path for needle in needles)]
    flagged = [r for r in reports if any(hit.cls != "CLEAN" for hit in r.hits)]
    if as_json:
        rows = [
            {"path": r.path, "hits": [asdict(h) for h in r.hits if h.cls != "CLEAN"]}
            for r in flagged
        ]
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    total = Counter(hit.cls for r in flagged for hit in r.hits if hit.cls != "CLEAN")
    summary = "，".join(f"{name} {count}" for name, count in sorted(total.items()))
    print(f"文件 {len(reports)} 个，有命中 {len(flagged)} 个；{summary}")
    for report in sorted(flagged, key=lambda r: (-r.score, r.path)):
        print(f"\n## {report.path}  硬标记 {report.score}")
        for hit in report.hits:
            if hit.cls != "CLEAN":
                print(f"  {hit.line:4d} [{hit.cls}] {hit.text.strip()[:150]}")
    return 0


LEDGER_DOC = (
    "注释棘轮台账：仓库根相对路径 → 注释与文档字符串里的历史标记行数。"
    "只许降不许升；清理后用 python -m tools.comment_audit write-ledger 重写。"
)


def cmd_write_ledger() -> int:
    current = scores()
    ledger = {"_doc": LEDGER_DOC, "files": dict(sorted(current.items()))}
    LEDGER.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    total = sum(current.values())
    print(f"[已写] {LEDGER.relative_to(REPO).as_posix()}：{len(current)} 个文件，合计 {total} 行")
    return 0


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=False
    )


def cmd_prove(argv: list[str]) -> int:
    """两版之间所有 .py 改动在去掉文档字符串后语法树一致，即证明只动了注释。"""
    from_rev = argv[argv.index("--from") + 1]
    to_rev = argv[argv.index("--to") + 1] if "--to" in argv else None
    diff = _git("diff", "--name-status", from_rev, *([to_rev] if to_rev else []))
    if diff.returncode != 0:
        print(diff.stderr.strip(), file=sys.stderr)
        return 2
    modified: list[str] = []
    structural: list[str] = []
    for row in diff.stdout.splitlines():
        fields = row.split("\t")
        flag, path = fields[0], fields[-1]
        if path.endswith(".py"):
            (modified if flag == "M" else structural).append(path)
    if to_rev is None:
        untracked = _git("ls-files", "--others", "--exclude-standard", "--", "*.py")
        if untracked.returncode == 0:
            structural.extend(
                path for path in untracked.stdout.splitlines() if path.endswith(".py")
            )
    failed = []
    for path in modified:
        old = _git("show", f"{from_rev}:{path}").stdout
        new = (
            _git("show", f"{to_rev}:{path}").stdout if to_rev else (REPO / path).read_text("utf-8")
        )
        if not only_comments_changed(old, new):
            failed.append(path)
    print(
        f"改动过的 .py {len(modified)} 个：{len(modified) - len(failed)} 个只动了注释，"
        f"{len(failed)} 个动了代码；新增/删除/改名 {len(structural)} 个"
    )
    for path in [*structural, *failed]:
        print(f"  [不是纯注释改动] {path}")
    return 1 if failed or structural else 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in {"-h", "--help"}:
        print(__doc__)
        return 0
    if args[0] == "scan":
        return cmd_scan(args[1:])
    if args[0] == "write-ledger":
        return cmd_write_ledger()
    if args[0] == "prove" and "--from" in args:
        return cmd_prove(args)
    print(f"不认识的参数：{args}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
