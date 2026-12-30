"""故事理解引擎（只读 MVP）：每集抽取 → 跨集合并 → 反推报告。

对外只暴露 `build` / `fingerprint` / `render_markdown`；确定性证据层，
不调用模型，不改写、不生成新剧。
"""

from __future__ import annotations

from dramaclip.engines.story.aggregate import build, fingerprint
from dramaclip.engines.story.report import render_markdown

__all__ = ["build", "fingerprint", "render_markdown"]
