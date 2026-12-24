"""只读「当前生效阈值」清单：把散落在各模块的剪辑手感参数收成一份视图。

2026-12-23 全流程体检 P1（阈值与裁决分散）：冲突分、合并间隙、单窗跨度、重叠
阈值、历史避重批数等过去只活在注释里，改一处不知道影响谁。本模块不复制数值——
全部直接 import 各模块的常量并附「出处模块:行/常量名 + 影响范围」，供
`scripts/params_sheet.py` 与排查时核对（始终与代码同步，不会漂移）。
"""

from __future__ import annotations

from typing import Any


def current_params(settings: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """返回当前代码里实际生效的阈值清单（每项含 value/raw/scope/where）。"""
    from dramaclip.api import narration as narration_api
    from dramaclip.engines.narration import (
        candidates,
        feasibility,
        modes_p3,
        modes_w5,
        overlap,
        pace,
    )
    from dramaclip.engines.narration import modes as modes_pkg
    from dramaclip.engines.narration.candidates import min_score_from_settings
    from dramaclip.flows import plan_runner

    resolved_min_score = min_score_from_settings(settings or {})
    return [
        {
            "key": "pace.chars_per_second",
            "label": "口播语速换算（字/秒）",
            "value": pace.CHARS_PER_SECOND,
            "unit": "字/秒",
            "scope": "写稿软预算、门禁 estimate_duration、审查期可播性预检",
            "where": "engines/narration/pace.py:CHARS_PER_SECOND",
        },
        {
            "key": "pace.min_duration_s",
            "label": "单段估算时长下限",
            "value": pace.MIN_DURATION_S,
            "unit": "秒",
            "scope": "estimate_duration 下限（空/极短文案）",
            "where": "engines/narration/pace.py:MIN_DURATION_S",
        },
        {
            "key": "candidates.min_score",
            "label": "候选窗冲突分门槛（当前生效值）",
            "value": resolved_min_score,
            "unit": "分",
            "scope": "规划取材：低于门槛的场景不进候选表（项目设置可调，夹在 50~70）",
            "where": "engines/narration/candidates.py:min_score_from_settings",
        },
        {
            "key": "candidates.max_gap_s",
            "label": "同集邻接窗合并间隙",
            "value": candidates.DEFAULT_MAX_GAP_S,
            "unit": "秒",
            "scope": "候选窗合并：间隙 ≤ 此值视为连续剧情",
            "where": "engines/narration/candidates.py:DEFAULT_MAX_GAP_S",
        },
        {
            "key": "candidates.max_span_s",
            "label": "单个候选窗上限跨度",
            "value": candidates.DEFAULT_MAX_SPAN_S,
            "unit": "秒",
            "scope": "候选窗切段：超过即断开，避免长尾段装不下节奏",
            "where": "engines/narration/candidates.py:DEFAULT_MAX_SPAN_S",
        },
        {
            "key": "raw_clip.min_score",
            "label": "纯原片筛选冲突分门槛",
            "value": modes_pkg.RAW_CLIP_MIN_SCORE,
            "unit": "分",
            "scope": "纯原片剪辑挑高光场景",
            "where": "engines/narration/modes/__init__.py:RAW_CLIP_MIN_SCORE",
        },
        {
            "key": "raw_clip.history_limit",
            "label": "纯原片跨批避重窗重叠上限",
            "value": modes_pkg._RAW_HISTORY_LIMIT,  # noqa: SLF001 - 只读展示
            "unit": "比例",
            "scope": "纯原片：与历史已出方案窗口重叠超过此值优先避开",
            "where": "engines/narration/modes/__init__.py:_RAW_HISTORY_LIMIT",
        },
        {
            "key": "overlap.limit",
            "label": "同形态方案取材重叠提示线",
            "value": overlap.OVERLAP_LIMIT,
            "unit": "比例",
            "scope": "规划批内：同形态兄弟方案超出仅警告保留，卡面标注重叠率",
            "where": "engines/narration/overlap.py:OVERLAP_LIMIT",
        },
        {
            "key": "plan_runner.cross_form_overlap_limit",
            "label": "跨形态重叠提示线（仅逐段同序同窗时提示）",
            "value": plan_runner._CROSS_FORM_OVERLAP_LIMIT,  # noqa: SLF001
            "unit": "比例",
            "scope": "纯原片三形态之间：换排/换窗不提示，仅完全同剪法才警告保留",
            "where": "flows/plan_runner.py:_CROSS_FORM_OVERLAP_LIMIT",
        },
        {
            "key": "plan_runner.story_history_batches",
            "label": "跨批软避回看批数",
            "value": plan_runner._STORY_HISTORY_BATCHES,  # noqa: SLF001
            "unit": "批",
            "scope": "纯原片故事线：最近 N 批作软避，已导出成片作硬避",
            "where": "flows/plan_runner.py:_STORY_HISTORY_BATCHES",
        },
        {
            "key": "feasibility.tight_ratio",
            "label": "可播性预检「偏紧」判定比例",
            "value": feasibility.TIGHT_RATIO,
            "unit": "比例",
            "scope": "审查期预检：估算时长 > 可用窗 × 此值标 tight",
            "where": "engines/narration/feasibility.py:TIGHT_RATIO",
        },
        {
            "key": "modes_w5.hook_budget_s",
            "label": "超短钩子画面预算",
            "value": modes_w5._HOOK_BUDGET_S,  # noqa: SLF001
            "unit": "秒",
            "scope": "超短悬念版：冲突窗之前预留的钩子画面量（软参考，实测为准）",
            "where": "engines/narration/modes_w5.py:_HOOK_BUDGET_S",
        },
        {
            "key": "modes_w5.cta_budget_s",
            "label": "超短 CTA 画面预算",
            "value": modes_w5._CTA_BUDGET_S,  # noqa: SLF001
            "unit": "秒",
            "scope": "超短悬念版：冲突窗之后的结尾引导画面量",
            "where": "engines/narration/modes_w5.py:_CTA_BUDGET_S",
        },
        {
            "key": "long_story.max_episodes",
            "label": "长剧情单条方案最多取集数",
            "value": modes_p3.MAX_EPISODES_PER_PLAN,
            "unit": "集",
            "scope": "长剧情：连续三集窗口",
            "where": "engines/narration/modes_p3.py:MAX_EPISODES_PER_PLAN",
        },
        {
            "key": "narration.max_variants",
            "label": "单次规划最多条数 K",
            "value": narration_api._MAX_VARIANTS,  # noqa: SLF001
            "unit": "条",
            "scope": "规划生成页笔数上限",
            "where": "api/narration.py:_MAX_VARIANTS",
        },
    ]


def format_table(rows: list[dict[str, Any]] | None = None) -> str:
    """Markdown 表格（供脚本/文档输出）。"""
    items = rows if rows is not None else current_params()
    lines = ["| 参数 | 当前值 | 单位 | 影响范围 | 出处 |", "| --- | --- | --- | --- | --- |"]
    for item in items:
        lines.append(
            f"| {item['label']} | {item['value']} | {item['unit']}"
            f" | {item['scope']} | `{item['where']}` |"
        )
    return "\n".join(lines)
