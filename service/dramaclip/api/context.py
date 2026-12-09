"""兼容重导出：装配层上下文已下沉 `dramaclip/context.py`。

定义只留一处（包根）。这里保留重导出是为了 api 内部二十余处 `from
dramaclip.api.context import AppContext` 不必同日全改——它们本身没错，
只是不该是定义的家。新代码请直接从 `dramaclip.context` 引。
"""

from __future__ import annotations

from dramaclip.context import AppContext, llm_trace_dir

__all__ = ["AppContext", "llm_trace_dir"]
