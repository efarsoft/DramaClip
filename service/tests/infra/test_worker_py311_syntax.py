"""3.11 语法契约（tts-venv 侧）：worker 可达的模块必须能被 3.11 解析。

背景：tts-venv 钉 Python 3.11（IndexTTS/funasr/kokoro 的上游依赖锁死），而
服务包口径是 requires-python >=3.12、ruff target py312——PEP 695 泛型、PEP 701
多行 f-string 这类写法在主进程里合法，一旦落进 3.11 worker 的 import 闭包，
worker 一启动就 SyntaxError: invalid syntax。2026-12-06 的 loudness.py:219
（多行 dict 带注释写在 f-string 的 {} 里）就是这一类先例。

守卫分两层，都不需要机器上真有 3.11 解释器（CI 与服务 venv 都是 3.12+）：

1. **全包解析**：``dramaclip/**/*.py`` 逐个按 3.11 语法判，失败的文件必须
   逐字登记在 ``PY312_ONLY``（有意用 3.12 语法、且只在 3.12 主进程里跑的
   模块）。台账 = 精确集合：新增失败即红，已修却留键也红（逼着顺手清账）。
2. **worker 闭包**：从 ``engines/**/workers/*_worker.py`` 出发，沿
   ``dramaclip.*`` 导入（含相对导入、含各级包的 ``__init__.py``）求闭包，
   闭包与 ``PY312_ONLY`` 必须不相交。这一层才是产品守卫：把 3.12 写法加进
   worker 链上，这里直接红，不必等真机装完 venv 才发现。

判据是两种手段拼的，因为**没有单一手段能覆盖全**（2026-12-06 实测）：

- ``ast.parse(feature_version=(3, 11))`` 能拦下全部 PEP 695（``class C[T]``、
  ``def f[T]``、``type X = ...``），但**拦不住 PEP 701**——f-string 的放宽
  在 tokenizer 里，feature_version 管不到；
- 所以 f-string 单独用 ``tokenize`` 走一遍，按 3.11 的四条实限判：单引号
  f-string 跨行、表达式区出现反斜杠、表达式区出现与外层同引号的字符串、
  表达式区出现 ``#`` 注释。字面部分（``FSTRING_MIDDLE``）里的反斜杠合法，
  靠 ``{}`` 深度区分，不误报。

守的是「语法」不是「可用性」：3.11 能解析 ≠ 依赖装得上，后者由安装阶段
import 自检把守（tts_runtime 的 95-100 阶段）。
"""

from __future__ import annotations

import ast
import io
import tokenize
from dataclasses import dataclass
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = SERVICE / "dramaclip"
PY311 = (3, 11)

# 3.12-only 语法台账：有意使用、且只在 3.12 主进程里跑的服务模块。
# 反向约束在 test_worker_import_closure_avoids_py312_only——它们不许出现在
# worker 的 import 闭包里。要往这里加键，先确认没有任何 venv worker 会加载它。
PY312_ONLY: frozenset[str] = frozenset(
    {
        # StaleWhileRevalidate 的 _Entry[T] / _Flight[T]（tts_runtime 的缓存门）
        "dramaclip/infra/stale_cache.py",
        # SingleFlight[T]
        "dramaclip/infra/single_flight.py",
        # _chunks[T] / SlotRunner[T]（并行槽位调度）
        "dramaclip/engines/narration/tts_scheduler.py",
    }
)

_TRIPLE = ('"""', "'''")

# 判据自检用的正反样本：每条规则都得真能拦住对应写法，也得放过合法写法。
_PY311_OK = (
    "def f(x: int) -> int:\n    return x + 1\n",
    # 字面部分的反斜杠在 3.11 合法（别被「反斜杠」规则误伤）
    'v = f"a\\\\b{x}c"\n',
    # 三引号 f-string 跨行在 3.11 合法
    'v = f"""line1\nline2 {x}"""\n',
    # 表达式区用另一种引号，3.11 合法
    "v = f\"{'a'}b\"\n",
)
_PY312_SAMPLES = (
    # PEP 695 三种形态
    "class Entry[T]:\n    pass\n",
    "def f[T](x: T) -> T:\n    return x\n",
    "type X = int\n",
    # PEP 701：单引号 f-string 跨行（loudness.py:219 的原形，还带注释）
    'v = f"[0:a]{dict(\n    a=1,\n)}[a]"\n',
    'v = f"{dict(\n    # 注释\n    a=1,\n)}"\n',
    # PEP 701：表达式区反斜杠 / 同引号嵌套
    "v = f\"{'\\n'.join(a)}\"\n",
    'v = f"{"a"}"\n',
)


@dataclass
class _FStringLevel:
    """一层 f-string 的判据状态（嵌套 f-string 各算各的）。"""

    quote: str
    row: int
    depth: int = 0

    @property
    def triple(self) -> bool:
        return self.quote.endswith(_TRIPLE)


def _rel(path: Path) -> str:
    return path.relative_to(SERVICE).as_posix()


def _expression_problems(tok: tokenize.TokenInfo, level: _FStringLevel) -> list[str]:
    """表达式区（``{}`` 内）里 3.11 不允许的 token。"""
    if tok.type == tokenize.COMMENT:
        return [f"L{tok.start[0]}: f-string 表达式区有 # 注释（3.11 不允许）"]
    if tok.type != tokenize.STRING:
        return []
    problems: list[str] = []
    if "\\" in tok.string:
        problems.append(f"L{tok.start[0]}: f-string 表达式区有反斜杠（3.11 不允许）")
    if not level.triple and tok.string[:1] == level.quote[-1:]:
        problems.append(f"L{tok.start[0]}: f-string 表达式区用了与外层同一种引号（3.11 不允许）")
    return problems


def _fstring_problems(source: str) -> list[str]:
    """3.11 拦不住的 PEP 701 写法（按 token 流判，字面/表达式分开算）。"""
    problems: list[str] = []
    levels: list[_FStringLevel] = []

    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.FSTRING_START:
            levels.append(_FStringLevel(quote=tok.string, row=tok.start[0]))
            continue
        if not levels:
            if tok.type == tokenize.FSTRING_END:
                problems.append(f"L{tok.start[0]}: FSTRING_END 没有对应的 START")
            continue
        if tok.type == tokenize.FSTRING_END:
            level = levels.pop()
            if not level.triple and tok.end[0] > level.row:
                problems.append(f"L{level.row}: 单引号 f-string 跨行（3.11 不允许）")
        elif tok.type == tokenize.OP:
            if tok.string == "{":
                levels[-1].depth += 1
            elif tok.string == "}":
                levels[-1].depth -= 1
        elif levels[-1].depth > 0:
            problems.extend(_expression_problems(tok, levels[-1]))

    return problems


def _py311_problem(source: str) -> str | None:
    """3.11 解析不了时返回一句原因，能解析则 None。"""
    try:
        ast.parse(source, feature_version=PY311)
    except SyntaxError as exc:
        return f"L{exc.lineno}: {exc.msg}"
    problems = _fstring_problems(source)
    return problems[0] if problems else None


def _source_files() -> list[Path]:
    return sorted(p for p in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in p.parts)


def _module_name(path: Path) -> list[str]:
    """``dramaclip/a/b.py`` -> ``['dramaclip','a','b']``；包则截掉 __init__。"""
    parts = list(path.relative_to(SERVICE).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return parts


def _resolve(parts: list[str]) -> Path | None:
    """模块名 -> 文件；先试模块，再试包。"""
    as_module = SERVICE.joinpath(*parts).with_suffix(".py")
    if as_module.is_file():
        return as_module
    as_package = SERVICE.joinpath(*parts, "__init__.py")
    if as_package.is_file():
        return as_package
    return None


def _dramaclip_targets(path: Path) -> list[Path]:
    """某文件的全部 dramaclip 导入目标（已解析成文件）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    own = _module_name(path)
    package = own if path.name == "__init__.py" else own[:-1]
    names: list[list[str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "dramaclip":
                    names.append(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            base: list[str] = []
            if node.level:
                if node.level > len(package) + 1:
                    continue  # 越界的相对导入（不会真正生效，也不必追）
                base = package[: len(package) - (node.level - 1)]
            module = node.module.split(".") if node.module else []
            full = base + module
            if full[:1] != ["dramaclip"]:
                continue
            names.append(full)
            # ``from pkg import name`` 里的 name 可能是子模块而非属性：
            # 只把能解析成文件的算进闭包（属性名解析不到文件，自然被过滤掉）。
            names.extend(full + [alias.name] for alias in node.names)

    targets: list[Path] = []
    for parts in names:
        target = _resolve(parts)
        if target is not None:
            targets.append(target)
    return targets


def _worker_closure(entries: list[Path]) -> set[str]:
    """从 worker 入口求 dramaclip 导入闭包（含各级包的 __init__.py）。"""
    seen: set[Path] = set()
    stack = list(entries)
    while stack:
        path = stack.pop()
        if path in seen:
            continue
        seen.add(path)
        for parent in path.parents:
            if parent == SERVICE or not parent.is_relative_to(SERVICE):
                break
            init = parent / "__init__.py"
            if init.is_file() and init not in seen:
                stack.append(init)
        stack.extend(t for t in _dramaclip_targets(path) if t not in seen)
    return {_rel(p) for p in seen}


def _worker_entries() -> list[Path]:
    candidates = sorted((PACKAGE_ROOT / "engines").rglob("*_worker.py"))
    return [p for p in candidates if p.parent.name == "workers"]


def test_guard_actually_rejects_py312_syntax() -> None:
    """自检：判据本身有效，别让守卫静默失效。

    feature_version 挡不住 f-string 就是这么发现的——没有这条自检，守卫会
    静默放过 PEP 701，看着全绿却毫无用处。
    """
    for source in _PY311_OK:
        assert _py311_problem(source) is None, f"误报 {source!r} -> {_py311_problem(source)}"
    for source in _PY312_SAMPLES:
        assert _py311_problem(source) is not None, f"漏判 {source!r}"


def test_every_package_file_parses_as_python_311() -> None:
    offenders = {_rel(p) for p in _source_files() if _py311_problem(p.read_text(encoding="utf-8"))}
    assert offenders == set(PY312_ONLY), (
        "3.11 解析结果与台账不符。\n"
        f"  新出现（要修，或确认只在 3.12 主进程跑再登记）：{sorted(offenders - PY312_ONLY)}\n"
        f"  台账里已能解析（清账）：{sorted(PY312_ONLY - offenders)}"
    )


def test_worker_import_closure_avoids_py312_only() -> None:
    entries = _worker_entries()
    assert entries, "没找到任何 worker 入口——路径口径变了？"
    inside = _worker_closure(entries) & set(PY312_ONLY)
    assert not inside, (
        "3.12-only 语法落进 venv worker 的导入闭包（3.11 下 worker 启动即 SyntaxError）：\n"
        + "\n".join(f"  - {name}" for name in sorted(inside))
        + f"\n  worker 入口：{sorted(_rel(p) for p in entries)}"
    )
