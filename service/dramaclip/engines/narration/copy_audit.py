"""逐槽文案（copywriter 链路）审查。

自 audit.py 拆出（拆分专项）：copy 层审查只消费 lines/slots 两个输入，与
script 审查（review_script）是两个独立目标——前者审「逐槽填词是否守住槽位
契约」，后者审「剧本结构与基本功层」。复用 audit 的 Finding / ReviewReport /
规则原文注册表（_RULES）与共享正则（_METANARRATIVE_RE / _SPEAKER_LABEL_RE），
单向依赖 audit，不反向。
"""

from __future__ import annotations

import re
from typing import Any

from dramaclip.engines.narration import mode_vocab
from dramaclip.engines.narration.audit import _METANARRATIVE_RE, _SPEAKER_LABEL_RE
from dramaclip.engines.narration.conversion import cta_missing
from dramaclip.engines.narration.findings import Finding, ReviewReport
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.numerals import to_chinese_numerals
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS as _RULES
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

#: 一口气念得完的上限（字）。桌面前端不再自带一份，只渲染本模块的结论。
#: 只用于**收尾槽**（CTA 必须一口气说完）；其余槽的长句不再判缺陷，见
#: `_readability_findings` 的说明。
#:
#: 45 不是拍的：2026-12-10 对生产库 63 条已接受方案全量回放，收尾末句长度
#: 分布 12–43 字全部被管线接受并出片（25 字常数把 35% 的已接受稿判死）。
#: 45 = 实测上界 43 + 余量；按语速 3.4 字/秒折合 13 秒——再长的单句才是
#: 真念不完。与「CTA 是否单独成句」是两把尺子：黏连由 `COPY_CTA_NOT_STANDALONE`
#: 把守（同批 63 条仅 1 条命中，与生产事实一致）。
LONG_SENTENCE_CHARS = 45

#: 收尾末句允许的指令开头。与离线基线 score_packet 的 ACTION_TAIL 同表，
#: 再加提示词里给的第二套写法（立即观看全集）——两边不许各自长出新词。
_CTA_INSTRUCTION = (
    "点击左下角", "点左下角", "左下角进", "点进去", "点击下方", "左下角看",
    "点击观看", "点击看全集", "立即观看全集", "立即看全集", "马上看全集",
)

_SENTENCE_SPLIT = re.compile(r"[。！？!?；;\n]+")

#: 末句前的标点（拆句后残留的逗号/破折号），只剥开头。
_LEAD_PUNCT = re.compile(r"^[，,、—\- ]+")

#: 中文化之后仍然残留的数字/符号——这类字符进 TTS 必读错，且不是「故意保留」。
_NUMERAL_RESIDUE = re.compile(r"[0-9０-９%％~～]")


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]


def _closing_id(slots: list[dict[str, Any]]) -> str | None:
    """收尾槽 = 编排器给的最后一个槽（时间轴末段旁白，门禁同一定义）。"""
    return slots[-1].get("id") if slots else None



def review_plan_copy(plan: PlanData) -> list[dict[str, Any]]:
    """一条方案的文案体检结论（落库形状）。

    **唯一出口**：写方案时（copywriter._attach_copy_defects）与读旧方案时
    （api.narration._annotate_gate 补算）都走这里。桌面前端不再自带一份判据——
    以前前端 copyCheck.ts 里还抄了一套 25 字/CTA 词表，两边靠注释口头对齐，
    改了一边另一边就是错的尺子；现在界面只渲染这里的结论。
    """
    lines, slots = plan_copy_inputs(plan)
    report = review_copy(lines, slots, mode=plan.mode)
    return report.defect_rows()


def plan_copy_inputs(plan: PlanData) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从 plan_data 还原 review_copy 的 (lines, slots) 入参。

    单列出来给误伤夹具重冻工具用：夹具回放与写方案时的体检必须吃同一形状，
    各自手拼槽位表迟早漂移（前端抄词表翻过车的教训同款）。
    """
    times = {seg.narration_id: seg for seg in plan.timeline if seg.narration_id}
    slots: list[dict[str, Any]] = []
    for text in plan.narration_texts:
        seg = times.get(text.id)
        slots.append(
            {
                "id": text.id,
                "task": text.brief,
                "start": seg.start if seg else 0.0,
                "end": seg.end if seg else 0.0,
                "lines": [],
            }
        )
    return [{"id": text.id, "text": text.text} for text in plan.narration_texts], slots


def review_copy(
    lines: list[dict[str, Any]],
    slots: list[dict[str, Any]],
    mode: str = "",
) -> ReviewReport:
    """审查 copywriter 结构指令 + 逐槽基本功约束。

    lines: 模型输出 [{"id","text"}]；slots: 编排器给的 [{"id","task","start","end","lines"}]。
    """
    findings: list[Finding] = []
    line_ids = [line.get("id") for line in lines]
    slot_ids = [slot.get("id") for slot in slots]

    # —— 覆盖全部槽位 id（硬性要求一字不差）——
    missing = [sid for sid in slot_ids if sid not in line_ids]
    findings.append(Finding(
        "COPY_COVER_ALL_IDS", "copy", _FS("COPY_COVER_ALL_IDS"),
        not missing,
        "lines 覆盖全部槽位 id" if not missing else f"漏覆盖槽位：{missing}",
        location="lines" if missing else "",
        prompt_quote=_RULES["lines_cover_all_slots"],
    ))

    # —— 禁元叙述（零容忍，同样适用填词）——
    meta_hits = [
        line.get("id")
        for line in lines
        if _METANARRATIVE_RE.search(line.get("text", "") or "")
    ]
    findings.append(Finding(
        "COPY_NO_METANARRATIVE", "copy", _FS("COPY_NO_METANARRATIVE"),
        not meta_hits,
        "无元叙述字眼" if not meta_hits else f"出现元叙述的槽位：{meta_hits}",
        location=";".join(str(h) for h in meta_hits) if meta_hits else "",
        prompt_quote=_RULES["metanarrative"],
    ))

    # —— 完成「要做的事」（软：空文本 / 明显跑题无法全判，标需人工）——
    empty = [line.get("id") for line in lines if not (line.get("text") or "").strip()]
    findings.append(Finding(
        "COPY_DOES_THE_JOB", "fund_slot", _FS("COPY_DOES_THE_JOB"),
        not empty,
        "无空文案槽位" if not empty else f"空文案槽位：{empty}（未完成任务契约）",
        location=";".join(str(e) for e in empty) if empty else "",
        prompt_quote=_RULES["slot_contract"],
        needs_human=True,
    ))

    # —— 声纹换名（软，同剧本）——
    unresolved = [
        line.get("id")
        for line in lines
        if _SPEAKER_LABEL_RE.search(line.get("text", "") or "")
    ]
    findings.append(Finding(
        "COPY_SPEAKER_RESOLVE", "fund_slot", _FS("COPY_SPEAKER_RESOLVE"),
        not unresolved,
        "声纹标签已换真名" if not unresolved else f"未解析声纹标签槽位：{unresolved}",
        prompt_quote=_RULES["speaker_tag_realname"],
        needs_human=True,
    ))

    findings.extend(_readability_findings(lines, slots, mode))
    findings.extend(_closing_sentence_findings(lines, slots, mode))

    # 每槽最长句只作观测（不进缺陷）：字数不是质量标准，但出了「某一句特别长」
    # 时运维/调试要能看见是哪一个 —— 只放 meta，前端只渲染 defect_rows，不显示。
    longest = {
        str(line.get("id", "")): max(
            (len(s) for s in _sentences(line.get("text", "") or "")), default=0
        )
        for line in lines
    }
    return ReviewReport(
        target="copy",
        findings=findings,
        meta={"mode": mode, "n_lines": len(lines), "longest_sentence": longest},
    )


def _readability_findings(
    lines: list[dict[str, Any]], slots: list[dict[str, Any]], mode: str
) -> list[Finding]:
    """念出来会不会别扭：**收尾槽**一口气念不完 + 数字写法（中文化后的残留）。

    这条规则只拦收尾那一句（2026-12-08 业主裁决「字数不是太重要，语义和层次
    更重要」）：CTA 必须在最后几秒一口气说完，念不完就是废句，硬拦成立。
    其余槽的长句属于措辞节奏，只记进报告 meta 供观测，不再当缺陷——此前它们
    会挂一条 soft，还会因为 location 里并进收尾槽而被整体判成 hard，等于用
    一个边缘指标替整篇文案背锅。

    行总长仍不设上限（长文案能否落下由 TTS 实测与布局决定）。
    """
    closing = _closing_id(slots)
    long_ids: list[str] = []
    residue_ids: list[str] = []
    for line in lines:
        line_id = str(line.get("id", ""))
        text = line.get("text", "") or ""
        if line_id == closing and any(
            len(s) > LONG_SENTENCE_CHARS for s in _sentences(text)
        ):
            long_ids.append(line_id)
        if _NUMERAL_RESIDUE.search(to_chinese_numerals(text)):
            residue_ids.append(line_id)
    findings = [
        # 这里的 hard 是写稿审查口径：copywriter 会定向重试一次。它不进入
        # conversion.grade/export_gate，末轮仍超长也只作为文案建议展示，不挡生成。
        Finding(
            "COPY_SENTENCE_LENGTH", "copy", _FS("COPY_SENTENCE_LENGTH"), not long_ids,
            "收尾末句一口气念得完" if not long_ids
            else f"收尾末句一口气念不完（超 {LONG_SENTENCE_CHARS} 字）：{long_ids}",
            location=";".join(long_ids) if long_ids else "",
            prompt_quote=_RULES["cta_three_part"],
            fix_hint=(
                f"把收尾末句在自然停顿处拆成两句，让导看动作单独成句、"
                f"每句不超过 {LONG_SENTENCE_CHARS} 字"
            ) if long_ids else "",
        ),
        Finding(
            "COPY_NUMERALS_RESIDUE", "copy", _FS("COPY_NUMERALS_RESIDUE"),
            not residue_ids,
            "数字已全中文读法" if not residue_ids
            else f"数字写法中文化后仍有残留的槽位：{residue_ids}（配音会读错）",
            location=";".join(residue_ids) if residue_ids else "",
            prompt_quote=_RULES["numerals_cn"],
        ),
    ]
    return findings


def _closing_sentence_findings(
    lines: list[dict[str, Any]], slots: list[dict[str, Any]], mode: str
) -> list[Finding]:
    """导看动作必须单独成句：收尾最后一句要是指令句，不是剧情句。

    抽检 50 条里 CTA 不成句 44 条（88%），病根是「半句剧情 + 行动引导」连读——
    实锤「撂话别办，温手珠账怎算看全集」：整条收尾只有一句，动作被压在一截
    剧情后面，读起来「怎算看全集」根本不成句。

    判法（与离线基线 score_packet 的 ③ 同轴，不许两套尺子）：
    - 整条收尾只有一句、且不是指令开头 → 硬拦（挤成一句就是病句）；
    - 收尾断成了多句、但末句不是指令开头 → 软提示（看得懂，只是不像人在劝）。

    未带导看动作的收尾不在这里报——那是门禁 conversion.cta_missing 的活。
    """
    closing = _closing_id(slots)
    if closing is None:
        return []
    if mode:
        try:
            if not mode_vocab.policy_of(mode).tts:
                return []
        except KeyError:
            pass
    text = next(
        (line.get("text", "") or "" for line in lines if str(line.get("id")) == closing), ""
    )
    if not text.strip() or cta_missing(text):
        return []
    sentences = _sentences(text)
    last = _LEAD_PUNCT.sub("", sentences[-1])
    standalone = last.startswith(_CTA_INSTRUCTION)
    glued = not standalone and len(sentences) == 1
    return [Finding(
        "COPY_CTA_NOT_STANDALONE", "copy", _FS("COPY_CTA_NOT_STANDALONE", glued=glued), standalone,
        "导看动作单独成句" if standalone
        else (
            f"整条收尾只有一句，导看动作压在这截剧情后面：{last}"
            if glued
            else f"收尾末句不是指令句（{last}），动作被放到剧情后面"
        ),
        location=closing if not standalone else "",
        prompt_quote=_RULES["cta_three_part"],
        needs_human=not glued,
        fix_hint=(
            "先在句号处断一次，让剧情落一句；导看动作另起一句、以"
            "「点击左下角，免费观看全集」或「立即观看全集」开头"
        ) if not standalone else "",
    )]

