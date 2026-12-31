"""配音完成后的时间轴装配：实测时长回填、模型校验、转场重算与结构防线。

从 ``narration.pipeline`` 拆出（#233 埋点接线时主文件触及行帽棘轮）：这里是「所有
语音已合成完毕」后的纯装配收口，不参与收短/重配循环，也不做推理与外部 I/O。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dramaclip.engines.narration.conversion import structural_defects
from dramaclip.engines.narration.layout import _assert_within_source
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.transitions import apply as apply_transitions


def assemble_laid_plan(
    plan: PlanData,
    voiced: Mapping[str, tuple[str | Path, str, float]],
    timeline: list[dict[str, Any]],
    source_durations: dict[str, float],
    compute_reports: dict[str, Any],
    voice_audit: list[dict[str, Any]] | None = None,
) -> PlanData:
    """把实测配音时长回填进方案，模型化时间轴并重算转场，最后过结构硬防线。

    顺序与原内联实现严格一致：先证明没有段越出源片时长，再回填文案/时长/音频路径；
    timeline 是裸 dict，必须过 ``PlanData.model_validate`` 才是模型实例；转场按最终
    窗口重算（否则游标修补挪过段界后 fade/cut 判定失真）；结构缺陷是进 ffmpeg 前的
    最后拦截，避免静默截断或坏片。
    """
    _assert_within_source(timeline, source_durations)
    updated = [
        item.model_copy(
            update={
                "audio_path": voiced[item.id][0],
                "duration": voiced[item.id][2],
                # 定向重写后文案已换血（voiced 里存的是实际配音文本），方案里的
                # narration_texts 必须同步，否则详情页展示的还是收短前的旧稿。
                "text": voiced[item.id][1],
            }
        )
        for item in plan.narration_texts
    ]
    # 段级重写也会真推理（重写循环在 synthesize 主流程里用 pool），所以算力回执已在
    # `_voice_all_items` 里按槽位汇总好，这里直接用。
    laid = PlanData.model_validate(
        {
            **plan.model_dump(),
            "narration_texts": updated,
            "timeline": timeline,
            "compute": [report.to_dict() for report in compute_reports.values()],
            "voice_audit": list(voice_audit or plan.voice_audit),
        }
    )
    # 转场判定按最终窗口重算：此前只有超短/交叉重铺后重算，走游标修补的模式
    # 段界被挪后 fade/cut 判定失真（该 cut 处叠 fade，历史审计确认过）。
    laid = apply_transitions(laid)
    # 结构最终防线：重铺产物不回写 plan_data，export 门的 defects 查的还是
    # 占位时间轴——负起点/非正窗若不在这一步拦下就直接进 ffmpeg（静默截断或
    # 坏片）。与「素材不 fit 重新选取而非失败」不冲突：那是间隙预算问题（收短
    # 循环+弃段留痕消化），这里是布局代码必须保证的硬不变量。
    structural = structural_defects(laid)
    if structural:
        raise RuntimeError(
            "配音后重铺产出结构缺陷（布局 bug，请反馈日志）："
            + "；".join(structural)
        )
    return laid
