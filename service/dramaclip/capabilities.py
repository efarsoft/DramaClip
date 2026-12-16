"""引擎能力表的中性入口：「哪些引擎真接线了」只经这里回答。

为什么要有这个文件：模型清单要判「可用 / 储备」，判据是引擎工厂自己的 supported 表
（`engines/tts/factory`、`engines/analysis/runtime`）。但问这句话的是 `infra`
（`model_manager/registry`）——基础设施按分层规约不许 import engines（`docs/service/00 §2`）。
所以把「问」这件事挪到一个**既不属于 infra 也不属于 api** 的中性模块（与 `context.py`
同层），infra 只依赖它，引擎内部实现不外泄。

惰性 import 是这里的要点：导入期谁也不会问能力表，第一条查询通常在界面/体检时才发生。
启动早期不付引擎导入成本，也不制造「先 import 哪个」的顺序约束。
"""

from __future__ import annotations


def wired_engines(kind: str) -> frozenset[str]:
    """``kind``（``tts`` / ``asr``）下代码已接线的引擎名；其它 kind 一律空表。"""
    if kind == "tts":
        from dramaclip.engines.tts.factory import supported
    elif kind == "asr":
        from dramaclip.engines.analysis.runtime import wired
    else:
        return frozenset()
    return supported() if kind == "tts" else wired()
