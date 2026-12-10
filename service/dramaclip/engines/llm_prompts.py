"""可编辑 LLM 提示词登记表：默认值仍在各引擎模块，settings 只存覆盖。

键即 settings 表键（`prompt.*`）；重置 = 删除该键。新增可编辑提示词在
SPECS 登记一行，引擎函数以 `system_override` 取覆盖、模块常量兜底。

默认值按「模块路径 + 属性名」延迟取：本模块被各引擎 import，若在模块顶层
反过来 import 引擎就成环（mypy 判不出类型、运行时靠 import 顺序侥幸过关）。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable

# 提示词原样进每一次 LLM 往返：不设上限等于让人一键撑爆上下文预算
MAX_PROMPT_CHARS = 20_000


class PromptSpec:
    def __init__(
        self,
        key: str,
        title: str,
        description: str,
        default_getter: Callable[[], str],
    ) -> None:
        self.key = key
        self.title = title
        self.description = description
        self.default_getter = default_getter

    @property
    def default(self) -> str:
        return self.default_getter()



def _default(module: str, name: str) -> Callable[[], str]:
    """延迟到读取时再 import：登记处因此不需要认识任何引擎模块。"""

    def read() -> str:
        return str(getattr(importlib.import_module(module), name))

    return read


SPECS: list[PromptSpec] = [
    # description 是给人看的「何时跑 + 管什么 + 改坏会怎样」——引擎中心提示词页
    # 的卡片正文只显示它，原文收进「查看全文」。所以每条都要说清后果，不写空话。
    PromptSpec(
        "prompt.genre_system",
        "题材分类",
        "每集分析都跑一次，判定该集主导题材（判不出自动降级关键词）；改坏会把剧分错类，选题重点和模式推荐全跟着偏。",
        _default("dramaclip.engines.semantic.genre", "_SYSTEM_PROMPT"),
    ),
    PromptSpec(
        "prompt.conflict_system",
        "冲突打分",
        (
            "每集分析都跑一次，逐场景打 0–100 冲突分，决定选料排序；"
            "改坏会让高光段落排到后面，成片开头变平。"
        ),
        _default("dramaclip.engines.semantic.conflict", "_SYSTEM_PROMPT"),
    ),
    PromptSpec(
        "prompt.angles_system",
        "选题角度",
        (
            "生成方案时每个模式跑一次，选 K 条卖点互异的取材角度；"
            "改坏会让 K 条方案撞点，等于同一段素材放几遍。"
        ),
        _default("dramaclip.engines.narration.angles", "_SYSTEM_PROMPT"),
    ),
    PromptSpec(
        "prompt.scriptwriter_system",
        "剧情解说·结构指令",
        (
            "剧本链每次写稿都拼在开头，规定 JSON 格式与段数、时间轴（手艺底线在下面那张卡）；"
            "改坏会让稿件结构不合规，解析失败或时长失控。"
        ),
        _default("dramaclip.engines.narration.scriptwriter", "_STRUCTURE_PROMPT"),
    ),
    PromptSpec(
        "prompt.scriptwriter_fundamentals",
        "解说基本功（编剧与填词共用）",
        "每条解说稿都拼上，管说书人视角、半句钩、导看全集等底线；改坏不是某条片子差，是所有片子一起掉味。",
        _default("dramaclip.engines.narration.scriptwriter", "FUNDAMENTALS"),
    ),
    PromptSpec(
        "prompt.copywriter_system",
        "逐槽填词·结构指令",
        "六种逐槽模式（片头/交叉/超短/全片/双人/独白）共用槽位契约；改坏会让槽位缺内容或串位，拼不成一条完整片。",
        _default("dramaclip.engines.narration.copywriter", "_COPY_STRUCTURE_DEFAULT"),
    ),
    PromptSpec(
        "prompt.flow_system",
        "整篇解说·结构指令",
        "整篇线（narration.flow_style）写稿时用，管结构与引用纪律；改坏会让引用失守——出现转写里没有的情节。",
        _default("dramaclip.engines.narration.flow_prompt", "FLOW_SYSTEM"),
    ),
    PromptSpec(
        "prompt.titles_system",
        "候选标题",
        "发布前生成 8 条标题、文案与话题时用；改坏要么标题党到被平台限流，要么平淡到没人点。",
        _default("dramaclip.engines.narration.titles", "_SYSTEM_PROMPT"),
    ),
    PromptSpec(
        "prompt.retell_system",
        "复述测试",
        "文案质检时用，让模型闭卷复述并找感受流卡点；改坏会让质检失灵——听不懂的稿子也能全绿。",
        _default("dramaclip.engines.narration.retell", "_SYSTEM_PROMPT"),
    ),
    PromptSpec(
        "prompt.variant_scoring_system",
        "方案评分",
        "方案排序时用，六维打分只影响顺序、不参与门禁；改坏会让好方案排在后面，但不会挡你出片。",
        _default("dramaclip.engines.narration.variant_scoring", "_SYSTEM_PROMPT"),
    ),
]

SPEC_BY_KEY = {spec.key: spec for spec in SPECS}


def overrides_from(settings: dict[str, str]) -> dict[str, str]:
    """仅收集 SPECS 键的非空覆盖，供无 settings 的引擎函数透传。"""
    return {k: v for k, v in settings.items() if k in SPEC_BY_KEY and v}


def system_override(settings: dict[str, str], key: str) -> str | None:
    """settings 里的非空覆盖优先，否则返回 None（引擎用内置默认）。"""
    value = settings.get(key, "")
    return value if value else None

