"""解说剧本装配：口味层选题（每任务一次）+ 跨集剧本驱动的对话解说。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from dramaclip.engines import llm_prompts
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import audit as narration_audit
from dramaclip.engines.narration import casting, flow_writer, scriptwriter, styles
from dramaclip.engines.narration import modes as narration_modes
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration.mode_templates import DIALOGUE_FOCUS_BRIEF
from dramaclip.engines.narration.models import PlanData, StrategySpec
from dramaclip.engines.semantic.llm_client import client_for

# 剧本生成实测可达 100s+（qwen3.7-plus），远超 LLM 客户端默认 60s 超时；
# 2026-09-29 十集跨集剧本 3×240s 全读超时（prompt 7.7k 字符不大，是**产出**
# 的完整剧本 JSON 太长）——提到 600s。端点 600s 都吐不完就该换端点了。
SCRIPT_LLM_TIMEOUT_S = 600.0

LogFn = Callable[[str, str], None]

#: brief.dialogue_focus 的代码默认（经 llm_prompts 登记表取，模板卡可覆盖）。
#: 从 mode_templates 引入并在此重导出，登记表按「script_driver 模块属性」延迟读取。
__all__ = ["DIALOGUE_FOCUS_BRIEF", "script_dialogue_plan"]


def _style_with_focus(settings: dict[str, str]) -> str:
    """把剧情解说编剧重点（brief.dialogue_focus）拼进解说风格要求。

    模板卡「单冲突高密版」等通过 settings 覆盖这张卡；默认文本保证没有模板时
    也有一条清晰的开场/因果/收尾要求。
    """
    base = str(settings.get("_style_directives") or "")
    focus = llm_prompts.current_text(settings, "brief.dialogue_focus").strip()
    if not focus:
        return base
    focus_block = f"【编剧重点（必须执行）】\n{focus}"
    return f"{base}\n{focus_block}" if base else focus_block


def template_focus_block(briefs: Mapping[str, str]) -> str:
    """把模板卡的编剧重点提升到角度块里当硬要求；未覆盖 dialogue_focus 返回空串。"""
    focus = str(briefs.get("brief.dialogue_focus") or "").strip()
    if not focus:
        return ""
    return f"\n【本模板写作要求（必须执行，优先于一般解说风格）】\n{focus}"


def _resolve_min_segments(settings: dict[str, str]) -> int:
    """段数下限旋钮：默认走 scriptwriter 常量；settings.narration_min_segments
    可被业主微调。业主优先级为「质量/完整度 > 时长」，故默认压得很低，避免逼
    短故事复述或整条失败；题材需要时调高即可（2~30 之外忽略，回落默认）。
    """
    raw = settings.get("narration_min_segments") if isinstance(settings, dict) else None
    if raw:
        try:
            val = int(str(raw).strip())
            if 2 <= val <= 30:
                return val
        except (TypeError, ValueError):
            pass
    return scriptwriter._MIN_BODY_SEGMENTS


def resolve_run_style(
    settings: dict[str, str],
    episode_inputs: list[dict[str, Any]],
    *,
    log: LogFn,
    trace_dir: Path | None = None,
) -> dict[str, Any]:
    """口味层解析，每个任务只跑一次。

    AUTO 不再跑 LLM 风格选题（2026-10-20 裁决：风格是母题的从属维度）——
    情绪配方随母题卡自动落定（angles.prompt_block 注入，两链共用），逐任务
    一次的独立风格匹配退役：根除「风格节拍×母题节拍」两个主人打架（真机
    实锤：层层揭皮×爽文向），且少付一次 LLM 往返、砍掉选题失败的降级路径。
    业主手动选风格仍最高优先（人工 > 母题配方 > 题材静态映射底）——默认
    auto 全自动，无人需要碰任何开关。
    """
    preferred = settings.get("narration.style_id")
    genre = settings.get("_genre")
    style_id = styles.resolve_style_id(preferred, genre)
    style = styles.get_style(style_id)
    log("info", _style_log_line(preferred, style, genre, ""))
    return style


def _prior_texts_of(settings: dict[str, str]) -> list[str] | None:
    """编排层塞进 settings 的同剧既往稿（api 层唯一写入点）：跨稿人物介绍的比对源。"""
    import json

    raw = settings.get("_prior_texts_json")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return [str(item) for item in parsed] if isinstance(parsed, list) else None


def _attach_defects(
    plan: PlanData,
    script: Any,
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
) -> PlanData:
    """把终稿的规则审查明细挂到方案上（A1）。

    生成链内部审一次用于重掷；这里对**终稿**再审一次落快照——不把重掷中间稿
    的违例记到用户看到的方案上。纯规则计算，无 LLM 往返。
    """
    transcript = [
        {
            "episode": int(episode["number"]),
            "start": float(seg["start"]),
            "end": float(seg["end"]),
            "text": str(seg.get("text") or ""),
        }
        for episode in episode_inputs
        for seg in episode.get("segments") or []
    ]
    durations = {
        int(episode["number"]): float(episode.get("duration") or 0.0)
        for episode in episode_inputs
    }
    report = narration_audit.audit_script(
        script,
        transcript,
        episode_durations=durations,
        prior_texts=_prior_texts_of(settings),
    )
    return plan.model_copy(update={"defects": report.defect_rows()})


def script_dialogue_plan(
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
    *,
    angle_block: str,
    trace_dir: Any = None,
    min_segments: int | None = None,
    past_copies: list[str] | None = None,
) -> tuple[PlanData, list[str]]:
    """跨集剧本驱动的对话解说。LLM 未配置或剧本不合格一律抛（降级已禁止）。
    """
    strategy = StrategySpec(platform="douyin")

    # 整篇叙事变体（W6 试验线，settings narration.flow_style=1）：自由文本生成
    # → 锚定台词引用 → 确定性铺轴；与槽位制/剧本链天然成 A/B 对照组。
    if str(settings.get("narration.flow_style") or "").strip() == "1":
        llm = client_for(settings, min_timeout_s=SCRIPT_LLM_TIMEOUT_S, site="剧情解说")
        script = flow_writer.write_flow_script(
            llm,
            episode_inputs,
            project_name=str(settings.get("_project_name") or "这部剧"),
            angle_block=angle_block,
            style_directives=_style_with_focus(settings),
            genre=str(settings.get("_genre") or ""),
            trace_path=(
                Path(trace_dir) / f"flow_{time.strftime('%m%d_%H%M%S')}.json"
                if trace_dir is not None
                else None
            ),
            prompts=llm_prompts.overrides_from(settings),
            prior_texts=_prior_texts_of(settings),
            settings=settings,
            past_copies=past_copies,
        )
        episode_map = {
            int(ep["number"]): (
                str(ep["episode_id"]),
                [AsrSegment.model_validate(seg) for seg in ep["segments"]],
            )
            for ep in episode_inputs
        }
        durations = {
            int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs
        }
        # 镜头切点必须随 episodes 一起进编排：`build_from_script_episodes` 的剪口
        # 精度是两级吸附（先台词边界、再外扩镜头切点），只给台词等于自断一级——
        # 剪口落在换镜头处才读作转场，落在画面中间就是撕裂（2026-12-09 立案）。
        scene_cuts = {
            int(ep["number"]): [float(c) for c in ep.get("scene_cuts") or []]
            for ep in episode_inputs
        }
        plan = narration_pipeline.build_from_script_episodes(
            episode_map, durations, script, strategy, scene_cuts=scene_cuts
        )
        # 与剧本链对齐：原声窗（若有）仍要过台词句界吸附，窗沿不切句。
        # 该函数只处理 audio=="original" 的段，旁白占位窗原样通过。
        # fence_all=True：这条链的旁白窗是候选表落位出的真实起止（不是渲染期重铺的
        # 占位），必须当让位栅栏——否则强拍呼吸窗「收进整句」会压到下一句旁白起点上，
        # 方案被判「内段区间重叠」→ draft 出不了片（2026-12-10 业主报的真机案例）。
        plan = plan.model_copy(
            update={
                "timeline": narration_modes.snap_windows_to_dialogue(
                    plan.timeline,
                    {
                        episode_id: casting.EpisodeMaterial(number=number, asr=segments)
                        for number, (episode_id, segments) in episode_map.items()
                    },
                    fence_all=True,
                )
            }
        )
        return _attach_defects(plan, script, episode_inputs, settings), sorted({
            str(int(ep["number"])) for ep in episode_inputs
        })

    # 基本功层内置于编剧 system prompt；口味层 directives 注入 user prompt
    llm = client_for(settings, min_timeout_s=SCRIPT_LLM_TIMEOUT_S, site="剧情解说")
    if min_segments is None:
        min_segments = _resolve_min_segments(settings)
    trace_path = None
    if trace_dir is not None:
        trace_dir = Path(trace_dir)
        trace_path = trace_dir / f"llm_script_{time.strftime('%m%d_%H%M%S')}.json"
    # 硬规则内联审查（默认开）：生成→审查→带规则原句重掷；soft 只进 trace 不拦
    audit_hard = str(settings.get("narration.script_audit", "1")).strip() == "1"
    script = scriptwriter.write_script_episodes(
        llm,
        episode_inputs,
        audit_hard=audit_hard,
        project_name=str(settings.get("_project_name") or "这部剧"),
        angle_block=angle_block,
        style_directives=_style_with_focus(settings),
        genre=str(settings.get("_genre") or ""),
        trace_path=trace_path,
        prompts=llm_prompts.overrides_from(settings),
        min_segments=min_segments,
        prior_texts=_prior_texts_of(settings),
    )

    episode_map = {
        int(ep["number"]): (
            str(ep["episode_id"]),
            [AsrSegment.model_validate(seg) for seg in ep["segments"]],
        )
        for ep in episode_inputs
    }
    durations = {int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs}
    scene_cuts = {
        int(ep["number"]): [float(c) for c in ep.get("scene_cuts") or []]
        for ep in episode_inputs
    }
    plan = narration_pipeline.build_from_script_episodes(
        episode_map, durations, script, strategy, scene_cuts=scene_cuts
    )
    # 对话完整转场全模式收口（业主 2026-10-27 策略）：剧本驱动的原声窗同样过
    # 台词句边界吸附——LLM 选段的 start/end 允许近似句界，收口保证窗沿不切句。
    # fence_all=True：同 flow 链，旁白窗是落位出的真实起止，必须当让位栅栏。
    plan = plan.model_copy(
        update={
            "timeline": narration_modes.snap_windows_to_dialogue(
                plan.timeline,
                {
                    episode_id: casting.EpisodeMaterial(number=number, asr=segments)
                    for number, (episode_id, segments) in episode_map.items()
                },
                fence_all=True,
            )
        }
    )
    # 清洗吃掉了几段随方案落库：方案卡据此说"剧本丢弃 N 段"（规格 §4.3 卡片可见性）
    plan = plan.model_copy(update={"dropped_segments": script.dropped_segments})
    plan = _attach_defects(plan, script, episode_inputs, settings)
    used_ids = sorted({seg.episode_id for seg in plan.timeline})
    return plan, used_ids



def _style_log_line(
    preferred: str | None,
    style: dict[str, Any],
    genre: str | None,
    reason: str,
) -> str:
    name = str(style.get("name", style.get("style_id", "")))
    if preferred == styles.AUTO_STYLE_ID or not preferred:
        if reason:
            return f"解说风格：AI 自选 {name} —— {reason}"
        origin = f"按题材「{genre}」自动匹配" if genre else "自动匹配"
        return f"解说风格：{origin} → {name}"
    return f"解说风格：{name}（手动选择）"
