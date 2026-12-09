"""分层守卫：依赖方向必须是 transport → api → flows → engines → infra。

原来的实际情况是文档写三层、代码有四层，且方向是反的：`flows` 里 8 个模块
`from dramaclip.api.context import AppContext`、1 个模块在函数里调 `api.export.retry`、
`plan_runner` 还借了 `api.job_runner`。后果不是「看着难受」——它让流程层被动继承
api 的整个依赖闭包（`api/agent_gateway` 这类 HTTP 工具面也跟着进来），并且
`AppContext` 想搬家要动十几个模块（2026-12-09 审查 §4-P1-2）。

已修的部分：`AppContext` 下沉到 `dramaclip/context.py`，作业启动壳下沉到
`flows/job_runner.py`。本测试把这两条守住，并给尚未下沉的行为边留一本只减不增的账。
"""

from __future__ import annotations

import re
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[1] / "dramaclip"

#: 已知欠账：这些模块仍会反向用到 api。只许减不许增。
#:
#: resume.py 在函数体里调 `api.export.retry`（守卫 + CAS 复位 + 投递都在那里）；
#: 要把它变成 api → flows 的正常方向，得先把导出执行体一起下沉，而
#: api/export_render.py 正在并行改造中，故本轮不动（审查 §4-P1-2 已注明）。
_REVERSE_EDGES: dict[str, str] = {}
# 已清空（2026-12-09）：`flows/resume.py` 原在账上，重试动作改为由装配层注入
# 回调（service_app 接 api.export.retry），流程层不再 import api。账本留着条目会
# 遮住下一次漂移，所以清干净后必须删掉。

_API_IMPORT = re.compile(r"^\s*(?:from dramaclip\.api[\s.]|import dramaclip\.api\b)", re.MULTILINE)


def _flows_modules() -> list[Path]:
    return sorted((_PACKAGE / "flows").rglob("*.py"))


def test_flows_do_not_import_api() -> None:
    offenders: list[str] = []
    for path in _flows_modules():
        relative = path.relative_to(_PACKAGE).as_posix()
        if relative in _REVERSE_EDGES:
            continue
        source = path.read_text(encoding="utf-8")
        if _API_IMPORT.search(source):
            offenders.append(relative)
    assert offenders == [], (
        "flows 反向依赖 api：" + "; ".join(offenders) + "——装配上下文请用 dramaclip.context，"
        "作业启动壳请用 flows.job_runner；确需欠账必须登记到 _REVERSE_EDGES 并写明理由"
    )


def test_reverse_edge_ledger_is_live() -> None:
    """账本只减不增：已清干净的模块必须从账上删掉，否则下一次漂移会被它遮住。"""
    stale = [
        name
        for name in _REVERSE_EDGES
        if not _API_IMPORT.search((_PACKAGE / name).read_text(encoding="utf-8"))
        if (_PACKAGE / name).exists()
    ]
    missing = [name for name in _REVERSE_EDGES if not (_PACKAGE / name).exists()]
    assert stale == [], f"这些模块已不再反向依赖 api，请从账本删除：{stale}"
    assert missing == [], f"账本里的模块已不存在，请清理：{missing}"


def test_flows_do_not_import_agent_gateway_transitively() -> None:
    """流程层不得因为装配上下文而被拖进 api 的 HTTP 工具面。

    这是原先那条 `flows → api.context → api.agent_gateway` 的直接后果：改一个
    流程会顺带加载一个监听 socket 的模块。

    必须在**子进程**里探：全量跑时同进程前面的用例早就 import 过 api，
    sys.modules 已被污染，原地断言只会随跑法不同而时红时绿。
    """
    import subprocess
    import sys

    probe = (
        "import sys;"
        "from dramaclip.flows import analysis, narration, plan_runner;"
        "print(','.join(sorted(m for m in sys.modules if m.startswith('dramaclip.api.'))))"
    )
    result = subprocess.run(  # noqa: S603 - 固定参数、无 shell
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(_PACKAGE.parent),
        check=False,
    )
    assert result.returncode == 0, f"导入 flows 失败：{result.stderr[-2000:]}"
    pulled = [name for name in result.stdout.strip().split(",") if name]
    assert pulled == [], f"导入 flows 时被拖进了 api 模块：{pulled}"