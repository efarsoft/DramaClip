"""提示词 → 生成内容 审查 / 复核 / 持续优化闭环。

设计意图（对照 2026-10-09 提示词重写）：
- 每条审计规则都「锚定回 prompt 原文」——finding.prompt_quote 直接引用
  _STRUCTURE_PROMPT / _FUND_BASE / _FUND_FULL_ONLY / _FUND_SLOT_ONLY 里的原句，
  改 prompt 导致规则失效时，这里会先红，而不是默默放行。
- 区分 hard（违反即不合格，对应 prompt「结构硬约束」「零容忍」）与 soft
  （手艺方向，标「需人工复核」，绝不给虚高分）。
- 不堆虚荣指标：没有「综合得分」，只有「哪条规则没守住 + 原文在哪」。

典型用法见 tools/narration_review.py（CLI）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from dramaclip.engines.narration import copy_limits as _L
from dramaclip.engines.narration.cast_consistency import cast_consistency_findings
from dramaclip.engines.narration.findings import Finding, ReviewReport
from dramaclip.engines.narration.numerals import cn_to_int
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS as _RULES
from dramaclip.engines.narration.quote_grounding import quote_grounding_findings
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

# ---------------------------------------------------------------------------
# 通用侦探（heuristics）
# ---------------------------------------------------------------------------

# 「第X集」要同时认阿拉伯与中文数词：数字中文化收口（numerals）先于内联审查跑，
# 「第3集」到 audit 手里已经是「第三集」——只认 \d 的话这条零容忍硬规则对该形态恒为死规则。
_METANARRATIVE_RE = re.compile(
    r"第[零〇一二三四五六七八九十百千两\d]+\s*集|画面里|镜头|素材|转写|台词前|字幕"
)
# 两位及以上阿拉伯数字（应写中文）。date/range 形态（2026-10-22 / 3-4集）是
# numerals 的**故意放行**（读法不确定整串放过），audit 若仍按它们出「应写中文」
# 的修法提示，审查建议与代码设计打架——搜索前剔除放行形态（#19）。
_PASSTHROUGH_TOKEN_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d+-\d+|\d{4}\s*年")
_ARABIC_NUM_RE = re.compile(r"\d{2,}")
_PERSON_FIRST = ("我", "咱们", "咱")
_PERSON_SECOND = ("你", "你们", "您")
_SPEAKER_LABEL_RE = re.compile(r"\[角色[^\]]*\]")
_FORBIDDEN_CTA_RE = re.compile(r"关注|点赞|收藏|二维码")
# 只拦空钩模式；裸「竟然/居然」可带实体事实（揭晓词已由业主裁决放开），
# 实体锚由 HOOK_ANCHOR 软检兜底
_SUSPECT_EMPTY_RE = re.compile(r"他竟然|后续更精彩|更精彩")
_IDENTITY_DEATH_RE = re.compile(
    r"死|亡|杀|活埋|埋|救命|求救|真实身份|竟是|身份竟|公主|皇子|王爷|娘娘|陛下|皇帝"
)
# 具体反差锚点（除数字/身份/生死外的「物件/信物」类，避免漏判好 hook）
_CONCRETE_OBJECT_RE = re.compile(
    r"婚书|玉佩|信物|刀|剑|银子|银两|金|毒|血|诏|旨|印|契|账|银票|地契|书信|遗嘱|密函|"
    r"手机|通知书|录取通知|鞋|钥匙|合同|欠条|工资|违约金|录音|监控|视频|照片|病历"
)
# 五类具体冲突锚点（调研 §10.2）：与 prompt_rules.hook_concrete_contrast 同口径；软检宁漏勿冤。
_HOOK_CONFLICT_RE = re.compile(
    r"争吵|耳光|掌掴|撕|摔|砸|掀|对峙|追|杀|逼|跪|押|抢|夺|拦|堵|绑|翻脸|身份|总裁|董事长|千金|少爷|保姆|保洁|保安|赘婿|落魄|豪门|首富|乞丐|继承人|"
    r"秘密|误会|错认|冒充|偷听|真相|证据|录音|短信|消息|照片|病历|遗嘱|合同|协议|倒计时|期限|只剩|最后一天|来不及|婚礼|开庭|航班|到期|伪装|揭穿|真面目|竟是|原来是|其实是|摊牌"
)
# 编造外实体粗筛：仅盯「姓氏+称谓」式专名（百家姓首字 + 常见称谓尾字），大幅降噪；
# 仍标 soft+需人工，因为中文无大小写，纯靠字形无法 100% 判定。
_SURNAME = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹"
    "严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳"
)
_FABRIC_RE = re.compile(r"^([" + _SURNAME + r"])[爷娘姐妹哥弟子女君主公婆夫郎妃后王帝翁侄]$")
_CLICK_RE = re.compile(r"点击|点开|点进|点进去|继续看|接着看|主页|链接|左下角|右下角")
_WATCH_ALL_RE = re.compile(r"免费|立即观看|看全集|看全剧|全集|全剧|后续|下文|结局")
# 引号内是台词直给，不算旁白人称：提示词鼓励「关键台词可加引号直给」，
# 人称规则不能反过来罚它（实测一稿里引一句「你至于吗」就被判人称混用）。
_QUOTED_LINE_RE = re.compile(r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|\"[^\"]*\"")
# 可疑数量/专名锚点：无转写时也要标软风险（arabic 数 + 中文数量/称谓式专名）
_QUANTITY_RE = re.compile(
    r"\d{2,}|[零〇一二三四五六七八九十百千万亿]+\s*(两|金银|斤|块|岁|人|个|贯|锭|两银)"
)
# 转写外身份/称号类（如「九千岁/王爷/公主」）——出现即高疑似编造，需对照转写
_TITLE_CLAIM_RE = re.compile(r"九千岁|王爷|公主|皇子|娘娘|陛下|皇帝|宰相|丞相|将军|圣上")
# 数量锚点的「数字核」：文案写「二十三岁」而转写说「二十三的小姑娘」是同一件事，
# 按整串比对会把它判成编造——比对数字核才对。
_NUM_CORE_RE = re.compile(r"\d{2,}|[零〇一二三四五六七八九十百千万亿]+")


def _anchor_in_transcript(hit_text: str, transcript_text: str) -> bool:
    """锚点是否出自转写：整串命中，或数字核命中（量词说法不同不算编造）。"""
    if hit_text in transcript_text:
        return True
    core = _NUM_CORE_RE.match(hit_text)
    return bool(core and core.group(0) in transcript_text)


def _count(text: str, needles: Iterable[str]) -> int:
    return sum(text.count(n) for n in needles)


def _has_chinese_num(text: str) -> bool:
    # 粗判：出现「两/三/四/五/六/七/八/九/十/百/千/万/亿」任一即视为已中文化
    return bool(re.search(r"[两三四五六七八九十百千万亿零〇]", text))


# ---------------------------------------------------------------------------
# 剧本（scriptwriter 链路）审查
# ---------------------------------------------------------------------------


_EMOTION_BEAT_RE = re.compile(
    r"发烫|凉透|发凉|攥紧|指节|眼眶|鼻酸|哽咽|发抖|深吸|咬牙|咬着|僵在|红着眼|心[一-龥]"
)
_IMAGE_PHRASE_RE = re.compile(
    r"[一二两三四五六七八九十百千万零]{1,4}[斤吨年个月天夜尺丈里步块两]{1}"
)


def _narrative_texture_findings(segs: list[dict[str, Any]]) -> list[Finding]:
    """叙事质地组（全为软+需人工）：句式/意象/情绪落点的密度与去重。

    判据锚定 FUND_FULL_ONLY「叙事质地」段原句；纯启发式，宁可漏报不误伤——
    soft+needs_human 的语义是「人耳复核」，不是不合格。
    """
    texts = [
        str(s.get("text") or "")
        for s in segs
        if isinstance(s, dict) and str(s.get("text") or "").strip()
    ]
    findings: list[Finding] = []

    # 只剥收尾引号/括号，问号本体保留在串尾参与判定
    suspensive = [i for i, text in enumerate(texts) if text.rstrip("”’」』\"')").endswith("？")]
    findings.append(Finding(
        "NARR_SUSPENSE_QUOTA", "fund_full", _FS("NARR_SUSPENSE_QUOTA"),
        len(suspensive) <= _L.QUESTION_ENDING_CAP,
        "问号收尾配额内" if len(suspensive) <= _L.QUESTION_ENDING_CAP
        else f"以问号收尾的段 {len(suspensive)} 个（下标 {suspensive}）——悬问连发节拍单一",
        location="segments" if suspensive else "",
        prompt_quote=_RULES["question_ending_cap"],
        needs_human=True,
    ))

    phrase_locations: dict[str, list[int]] = {}
    for i, text in enumerate(texts):
        for match in _IMAGE_PHRASE_RE.finditer(text):
            phrase_locations.setdefault(match.group(0), []).append(i)
    over = {p: locs for p, locs in phrase_locations.items() if len(locs) > _L.CORE_MOTIF_CAP}
    findings.append(Finding(
        "NARR_IMAGE_QUOTA", "fund_full", _FS("NARR_IMAGE_QUOTA"), not over,
        "核心意象点名在配额内" if not over
        else f"同一「数字+量词」意象点名超过{_L.CORE_MOTIF_CAP}次：{over}——再提用代称或只讲新后果",
        location=";".join(sorted(over)) if over else "",
        prompt_quote=_RULES["core_motif_cap"],
        needs_human=True,
    ))

    window = _L.EMOTION_BEAT_WINDOW
    beatless = [
        start
        for start in range(0, max(len(texts) - window + 1, 0))
        if not any(_EMOTION_BEAT_RE.search(texts[start + k]) for k in range(window))
    ]
    findings.append(Finding(
        "NARR_EMOTION_BEAT", "fund_full", _FS("NARR_EMOTION_BEAT"), not beatless,
        "情绪落点分布健康" if not beatless
        else f"连续 {window} 段无情绪/体感落点的窗口：{beatless[:3]}"
        "——事件复述连排，情绪共鸣偏薄；在关键情绪转折处补一处动作或体感即可（不设固定配额）",
        location=";".join(f"segments[{i}]" for i in beatless[:3]) if beatless else "",
        prompt_quote=_RULES["body_sensation_sparse"],
        needs_human=True,
    ))
    findings.append(_phrase_monotony_finding(segs))

    # 中段俗语劝和空转粗筛（v0.2.5 7.3 实锤：n8「退一步海阔天空」）：中段出现
    # 俗语/劝和句式且不带具体锚=信息/关系/风险零变化。粗筛+人耳复核（soft），
    # 首尾段豁免——收尾俗语呼应常是设计。
    preachy = [
        i
        for i, text in enumerate(texts)
        if 0 < i < len(texts) - 1 and _PREACH_CLICHE_RE.search(text)
    ]
    findings.append(Finding(
        "NARR_NO_INFO_GAIN", "fund_full", _FS("NARR_NO_INFO_GAIN"),
        not preachy,
        "无俗语劝和空转句" if not preachy
        else f"中段疑似俗语劝和空转（下标 {preachy[:3]}）——信息/关系/风险没有变化，"
        "观众此刻要的是剧情推进不是人生道理",
        location=";".join(f"segments[{i}]" for i in preachy[:3]) if preachy else "",
        prompt_quote=_RULES["info_gain"],
        needs_human=True,
    ))
    return findings


_TAIL_PUNCT = "。，、；：！？…—,,.;:!?'\"」』）)>》"
# 整句复读归一（7.2）：剥全部标点与空白后比较；俗语劝和词表（7.3 粗筛，
# 人耳复核兜底——词表只锁「零剧情推进的人生道理」句式，不锁正常对话）。
_PUNCT_RE = re.compile(r"[，。、；：！？…—,,.;:!?'\"」』（）()<>《》\s]+")
_PREACH_CLICHE_RE = re.compile(
    r"(退一步|海阔天空|常言道|俗话说|老话说|冤冤相报|回头是岸|知足常乐"
    "|看开点|想开点|凡事看|何必呢|何必为难|苦海无边|放下执念)"
)


def _duplicate_line_finding(segs: list[dict[str, Any]]) -> Finding | None:
    """整句复读（v0.2.5 7.2 实锤：mono「被看的，就是我」×2）：剥标点后同一句
    全稿出现 ≥2 次即硬伤——重复句挤掉新信息位（架构与节奏：每段都要让信息
    真的变化）。与 _phrase_monotony_finding（连续 3 段同头尾）不同信号。

    severity=hard：进重掷循环，audit_details 自动带「位置+违例+fix_hint」。
    判据=剥标点后整串相等（保守），避免误伤合法的排比与呼应。
    """
    seen: dict[str, int] = {}
    duplicates: list[tuple[str, int, int]] = []  # (原句, 首现下标, 复现下标)
    for index, seg in enumerate(segs):
        normalized = _PUNCT_RE.sub("", str(seg.get("text") or ""))
        if not normalized:
            continue
        if normalized in seen:
            duplicates.append((str(seg.get("text") or ""), seen[normalized], index))
        else:
            seen[normalized] = index
    if not duplicates:
        return None
    sample = "；".join(
        f"「{text[:18]}」segments[{first}]↔segments[{again}]"
        for text, first, again in duplicates[:3]
    )
    locations = "；".join(f"segments[{idx}]" for _t, _f, idx in duplicates[:3])
    return Finding(
        "FUND_LINE_DUPLICATE", "fund_full", _FS("FUND_LINE_DUPLICATE"),
        passed=False,
        message=f"整句复读：{sample}——重复句挤掉新信息位",
        location=locations,
        prompt_quote=_RULES["info_gain"],
        needs_human=False,
        fix_hint="重复句保留首次出现，其余改写换角度（谁做了什么/数字怎么变/关系怎么变）或删除——每段只承载一个信息点",
    )


def _phrase_monotony_finding(segs: list[dict[str, Any]]) -> Finding:
    """句式雷同三连（软+需人工）：连续 ≥3 段同头或同尾＝模板感。

    批1（e888a42）宣称落了「句式雷同」检测，实际只落了问号配额/意象配额/情绪
    落点三条，原始病灶「同款句式三连（模板感）」始终无判据——这里补上：开头
    2 字或去尾标点后收尾 2 字，连续三段全同即点名。文案层的「相邻槽位禁止
    同款收尾」承诺同用这条判据兜底。
    """
    texts = [str(s.get("text", "") or "").strip() for s in segs]
    # 台词直开（引号开头）是钦定手法，不参与「同头」判定——连续三段台词直开
    # 是刻意设计不是模板感（重复判据要能说明损失，首尾呼应/引语排比有叙事作用）。
    _QUOTE_HEADS = ("\"", "'", "「", "『", "《", "“", "‘")
    heads = [
        t[:2] for t in texts if len(t) >= 2 and not t.startswith(_QUOTE_HEADS)
    ]
    tails = [t.rstrip(_TAIL_PUNCT)[-2:] for t in texts if len(t) >= 2]
    hits: list[str] = []
    for i in range(max(len(heads) - _L.PHRASE_MONOTONY_RUN + 1, 0)):
        if heads[i] and all(heads[i + k] == heads[i] for k in range(1, _L.PHRASE_MONOTONY_RUN)):
            hits.append(f"段{i + 1}-{i + _L.PHRASE_MONOTONY_RUN} 同头「{heads[i]}」")
        if tails[i] and all(tails[i + k] == tails[i] for k in range(1, _L.PHRASE_MONOTONY_RUN)):
            hits.append(f"段{i + 1}-{i + _L.PHRASE_MONOTONY_RUN} 同尾「{tails[i]}」")
    return Finding(
        "NARR_PHRASE_MONOTONY", "fund_full", _FS("NARR_PHRASE_MONOTONY"),
        not hits,
        "未检出句式雷同三连"
        if not hits
        else f"句式雷同三连：{'；'.join(hits[:4])}——换句式或换收尾，模板感是划走开关",
        location="segments",
        prompt_quote=_RULES["no_same_ending_adjacent"],
        needs_human=bool(hits),
    )


def _script_shape_findings(segs: list[dict[str, Any]]) -> list[Finding]:
    """结构组一：JSON 只输出（尾句）+ 每片段带 episode（首条）+ 跨集跳变点名（软）。"""
    findings: list[Finding] = []
    findings.append(Finding(
        "STRUCT_JSON_ONLY", "structure", _FS("STRUCT_JSON_ONLY"), True,
        "输出为合法 JSON（解析通过）", prompt_quote=_RULES["json_only"],
    ))
    missing_ep = [i for i, s in enumerate(segs) if "episode" not in s or s.get("episode") is None]
    findings.append(Finding(
        "STRUCT_EPISODE_REQUIRED", "structure",
        _FS("STRUCT_EPISODE_REQUIRED"),
        not missing_ep,
        "每个片段都带 episode" if not missing_ep else f"缺 episode 的片段下标：{missing_ep}",
        location="segments" if missing_ep else "",
        prompt_quote=_RULES["every_segment_episode"],
    ))
    findings.append(_episode_jump_finding(segs))
    return findings


def _episode_jump_finding(segs: list[dict[str, Any]]) -> Finding:
    """跨集跳变点名（软+需人工）：相邻段集号跨度 >1 即「相邻优先」承诺失守。

    prompt 承诺「换集优先取相邻集，大跨度跳集只许跳往确有关键爆点的集」——
    此前验证侧零覆盖，全靠模型自觉。跨度可算：点名交给人工判断「确有关键爆点」
    是否成立，不当 hard（大跨度跳集是 prompt 允许的例外路径，只是要过人眼）。
    """
    episodes = [int(s.get("episode", 1)) for s in segs]
    jumps: list[str] = []
    for i in range(len(episodes) - 1):
        span = abs(episodes[i + 1] - episodes[i])
        if span > 1:
            jumps.append(
                f"段{i + 1}→{i + 2}（第{episodes[i]}集→第{episodes[i + 1]}集，跨 {span} 集）"
            )
    return Finding(
        "STRUCT_EPISODE_JUMP", "structure", _FS("STRUCT_EPISODE_JUMP"),
        not jumps,
        "换集均为相邻集"
        if not jumps
        else f"存在大跨度跳集：{'；'.join(jumps[:4])}——须逐一确认目标集确有关键爆点",
        location="segments",
        prompt_quote=_RULES["adjacent_episode_jump"],
        needs_human=bool(jumps),
    )


def _script_time_findings(
    segs: list[dict[str, Any]], ep_bounds: dict[int, float]
) -> list[Finding]:
    """结构组二：起点必须落在本集内；end 越过集尾＝跨集，记账不拦。

    业主 2026-12-09 裁决「允许一段跨集」。此前 start/end 都按集上界硬判，而铺轴
    已把 end 钳在集尾、再 ``round(2)`` 上取整（116.936 → 116.94），4 毫秒的显示
    误差让每一稿都被判「超界」，三轮全废在同一处。现在：

    - start 越过集上界才是硬伤：连起点都不在集内，画面无从对齐；
    - end 越过集尾按跨集记账（soft），渲染期按集裁窗；
    - 时间码保留两位小数，容差取两个百分位，吃掉 round 误差。
    """
    _eps = 0.02
    _cross_tol = 5.0  # 与渲染铺轴同口径（pipeline 的 limit = 集长 + 5s）
    start_viol: list[tuple[int, int, float, float]] = []
    crosses: list[tuple[int, int, float, float]] = []
    overlap_viol = []
    last_end_per_ep: dict[int, float] = {}
    for i, s in enumerate(segs):
        ep = int(s.get("episode", 1))
        start, end = float(s.get("start", 0)), float(s.get("end", 0))
        ub = ep_bounds.get(ep)
        crossing = ub is not None and end > ub + _eps
        if ub is not None and start > ub + _cross_tol:
            # 起点整段漂到集外是明显错填；集尾 5 秒内的溢出算跨集，不硬拒
            start_viol.append((i, ep, start, ub))
        elif crossing and ub is not None:
            crosses.append((i, ep, end, ub))
        prev = last_end_per_ep.get(ep)
        if not crossing and prev is not None and start < prev - 1e-6:
            # 跨集溢出段的起点被钉在集尾、彼此会重叠，那是素材耗尽后的排列，
            # 渲染期由 pipeline 的 cursor 重排，不算「时间轴倒序」缺陷
            overlap_viol.append(i)
        last_end_per_ep[ep] = max(prev if prev is not None else 0.0, end)
    return [
        Finding(
            "STRUCT_TIME_BOUNDS", "structure", _FS("STRUCT_TIME_BOUNDS"),
            not start_viol,
            "每段起点都落在所在集内" if not start_viol else "；".join(
                f"第 {i + 1} 段 start={st:.2f}s 超出第 {ep} 集整集时长 {ub:.2f}s"
                for i, ep, st, ub in start_viol
            ),
            location=",".join(f"segments[{i}]" for i, *_ in start_viol),
            prompt_quote=_RULES["time_within_transcript"],
            fix_hint="" if not start_viol else "；".join(
                f"第 {i + 1} 段把 start 压到 {ub:.2f}s 以内，或改写成不落在第 {ep} 集的画面"
                for i, ep, _st, ub in start_viol
            ),
        ),
        Finding(
            "STRUCT_SEGMENT_CROSSES_EPISODE", "structure", _FS("STRUCT_SEGMENT_CROSSES_EPISODE"),
            not crosses,
            "没有跨集段" if not crosses else "；".join(
                f"第 {i + 1} 段 end={en:.2f}s 越过第 {ep} 集 {ub:.2f}s"
                for i, ep, en, ub in crosses
            ),
            location=",".join(f"segments[{i}]" for i, *_ in crosses),
            prompt_quote=_RULES["time_within_transcript"],
            needs_human=bool(crosses),
        ),
        Finding(
            "STRUCT_NON_OVERLAP", "structure", _FS("STRUCT_NON_OVERLAP"),
            not overlap_viol,
            "同集内按时间递增且互不重叠"
            if not overlap_viol else f"重叠/倒序片段下标：{overlap_viol}",
            location="segments" if overlap_viol else "",
            prompt_quote=_RULES["timeline_sorted_no_overlap"],
        ),
    ]


def _episode_pack_findings(
    segs: list[dict[str, Any]], ep_bounds: dict[int, float]
) -> list[Finding]:
    """包外集号引用告警（soft+人审）：业主裁决「不生成包外剧情」的验证侧补强（生成侧
    no_fabrication 已有强约束）。ep_bounds 没有的集号=素材没有，文案讲了就是包外剧情，
    哪怕画面已被清洗丢弃。集号按中文数字认——成稿已中文化，只认阿拉伯数字恒为死规则。"""
    if not ep_bounds:
        return []
    max_episode = max(ep_bounds)
    out_refs: dict[int, list[int]] = {}
    for i, seg in enumerate(segs):
        text = str(seg.get("text", ""))
        for ref in re.findall(r"第([零〇一二三四五六七八九十百千两\d]+)[集话]", text):
            if (ref_n := cn_to_int(ref)) is not None and ref_n > max_episode:
                out_refs.setdefault(ref_n, []).append(i)
    if not out_refs:
        return []
    refs_desc = "、".join(
        f"第{n}集（段 {','.join(str(i) for i in idxs)}）" for n, idxs in sorted(out_refs.items())
    )
    return [
        Finding(
            "FUND_EPISODE_OUT_OF_PACK", "fund_base", _FS("FUND_EPISODE_OUT_OF_PACK"),
            False,
            f"文案引用了素材包外的集号：{refs_desc}——素材只到第{max_episode}集，"
            "确认是否在讲素材外剧情（清洗层已丢弃包外画面段，但文案讲述仍在）",
            location="segments", prompt_quote=_RULES["no_fabrication"],
            needs_human=True,
        )
    ]


def _hook_findings(hook: str) -> list[Finding]:
    """结构组三：空泛悬念/无具体锚点属风格，soft+需人工，不硬拒（五类冲突锚点，不用长度兜底）。"""
    hook_empty = bool(_SUSPECT_EMPTY_RE.search(hook))
    hook_has_anchor = bool(
        _has_chinese_num(hook)
        or _ARABIC_NUM_RE.search(hook)
        or _IDENTITY_DEATH_RE.search(hook)
        or _CONCRETE_OBJECT_RE.search(hook)
        or _HOOK_CONFLICT_RE.search(hook)
    )
    return [
        Finding(
            "STRUCT_HOOK_FACT", "structure", _FS("STRUCT_HOOK_FACT"),
            not hook_empty,
            "hook 非「他竟然…」式空泛悬念" if not hook_empty else "hook 为空泛悬念（'他竟然'式）",
            location="hook" if hook_empty else "",
            prompt_quote=_RULES["hook_concrete_contrast"], needs_human=hook_empty,
        ),
        Finding(
            "STRUCT_HOOK_ANCHOR", "structure", _FS("STRUCT_HOOK_ANCHOR"),
            hook_has_anchor,
            "hook 含具体冲突锚点（冲突/身份/生死/数字/秘密/期限/揭示/物件）" if hook_has_anchor
            else "hook 未检出具体冲突锚点（可能偏虚，需人工复核）",
            location="hook" if not hook_has_anchor else "",
            prompt_quote=_RULES["hook_concrete_contrast"],
            needs_human=True,
        ),
    ]


def _hook_payoff_finding(hook: str, segs: list[dict[str, Any]]) -> Finding:
    """钩子兑现（软+需人工）：钩子抛出的具体锚（物件/数字/人名/身份）至少一个在正文再现。

    标题党一次就伤账号权重：钩子说「他背着一口锅」，正文再没提锅＝观众被骗一次。
    锚点抓不到（纯抽象/纯情绪钩子）不判——宁漏勿冤；锚点宽松匹配（正文出现
    即算兑现），抓「彻底悬空」的硬伤，不做精细的兑现度评分。
    """
    body = "".join(str(s.get("text", "") or "") for s in segs)
    anchors: list[str] = []
    for regex in (
        _CONCRETE_OBJECT_RE,
        _TITLE_CLAIM_RE,
        re.compile(r"[零〇一二三四五六七八九十百千万两]+\s*[斤吨年个月天夜尺丈里步块两银两贯]"),
        re.compile(r"[" + _SURNAME + r"][一-龥]{1,3}"),
    ):
        for match in regex.finditer(hook):
            text = match.group(0)
            if len(text) >= 2:
                anchors.append(text)
    payoff = any(anchor in body for anchor in anchors) if anchors else True
    detail = "；".join(anchors[:5]) if anchors else ""
    return Finding(
        "FUND_HOOK_PAYOFF", "fund_base", _FS("FUND_HOOK_PAYOFF"),
        payoff,
        "钩子锚点在正文有兑现"
        if payoff
        else f"钩子抛出的锚点（{detail}）正文全部未再现——承诺的悬念没兑现＝标题党，"
             "要么正文给答案，要么钩子换锚",
        location="hook" if not payoff else "",
        prompt_quote=_RULES["hook_concrete_contrast"],
        needs_human=not payoff,
    )


def _cta_findings(cta: str) -> list[Finding]:
    """结构组四：自然导看引导 + 禁空喊。"""
    forbidden = bool(_FORBIDDEN_CTA_RE.search(cta))
    action = bool(_CLICK_RE.search(cta))
    target = bool(_WATCH_ALL_RE.search(cta)) or bool(re.search(r"[？?]", cta))
    complete = action and target
    return [
        Finding(
            "STRUCT_CTA_FORBIDDEN", "structure", _FS("STRUCT_CTA_FORBIDDEN"), not forbidden,
            "cta 未空喊关注/点赞/收藏/二维码"
            if not forbidden
            else "cta 出现禁用引导词（关注/点赞/收藏/二维码）",
            location="cta" if forbidden else "",
            prompt_quote=_RULES["no_spoiler_climax"],
        ),
        Finding(
            "STRUCT_CTA_THREE_PART", "structure", _FS("STRUCT_CTA_THREE_PART"), complete,
            "cta 含自然导看引导（行动 + 全集/悬念）" if complete
            else f"cta 导看意图不全（行动={action} 全集/悬念={target}）",
            location="cta" if not complete else "",
            prompt_quote=_RULES["cta_three_part"],
            needs_human=True,
        ),
    ]


def _speaker_and_meta_findings(
    segs: list[dict[str, Any]], hook: str, cta: str
) -> list[Finding]:
    """基本功组一：声纹标签 [角色X] 应换真名 + 禁元叙述（零容忍）。"""
    findings: list[Finding] = []
    unresolved = []
    for i, s in enumerate(segs):
        t = s.get("text", "") or ""
        if _SPEAKER_LABEL_RE.search(t):
            unresolved.append(i)
    findings.append(Finding(
        "FUND_SPEAKER_RESOLVE", "fund_base", _FS("FUND_SPEAKER_RESOLVE"),
        not unresolved,
        "声纹标签 [角色X] 已全部解析为剧里称呼/代称" if not unresolved
        else f"仍存在未解析声纹标签的片段下标：{unresolved}（应换剧里称呼/代称或保留原标签并说明）",
        location="segments" if unresolved else "",
        prompt_quote=_RULES["speaker_tag_realname"],
        needs_human=True,
    ))
    meta_hits = []
    for key, txt in (("hook", hook), ("cta", cta)):
        if _METANARRATIVE_RE.search(txt):
            meta_hits.append(key)
    for i, s in enumerate(segs):
        if _METANARRATIVE_RE.search(s.get("text", "") or ""):
            meta_hits.append(f"segment[{i}]")
    findings.append(Finding(
        "FUND_NO_METANARRATIVE", "fund_base", _FS("FUND_NO_METANARRATIVE"),
        not meta_hits,
        "无元叙述字眼（第X集/画面里/镜头/素材/转写）"
        if not meta_hits
        else f"出现元叙述：{meta_hits}",
        location=";".join(meta_hits) if meta_hits else "",
        prompt_quote=_RULES["metanarrative"],
        fix_hint="删掉该字眼，改成角色的动作或台词直接呈现；hook 与 cta 里出现时整句重写",
    ))
    return findings


def _numerals_and_person_findings(
    segs: list[dict[str, Any]], hook: str, cta: str
) -> list[Finding]:
    """基本功组二：数字写中文（软）+ 人称二选一（软，启发式）。"""
    findings: list[Finding] = []
    arabic_in_text = []
    for i, s in enumerate(segs):
        t = s.get("text", "") or ""
        if _ARABIC_NUM_RE.search(_PASSTHROUGH_TOKEN_RE.sub("", t)):
            arabic_in_text.append(i)
    findings.append(Finding(
        "FUND_NUMERALS_CN", "fund_base", _FS("FUND_NUMERALS_CN"),
        not arabic_in_text,
        "解说文案中未见阿拉伯数字（已中文化）" if not arabic_in_text
        else f"含阿拉伯数字的片段下标：{arabic_in_text}（应写中文）",
        location="segments" if arabic_in_text else "",
        prompt_quote=_RULES["numerals_cn"],
        needs_human=True,
        fix_hint="把这些片段里的阿拉伯数字逐个改写成中文数词（2000→两千，47→四十七）",
    ))
    joined = _QUOTED_LINE_RE.sub("", hook + cta + " ".join(s.get("text", "") for s in segs))
    fp = _count(joined, _PERSON_FIRST)
    sp = _count(joined, _PERSON_SECOND)
    findings.append(Finding(
        "FUND_PERSON_CONSISTENT", "fund_base", _FS("FUND_PERSON_CONSISTENT"),
        not (fp > 0 and sp > 0),
        "人称未混用（一/二人称未同时出现）" if not (fp > 0 and sp > 0)
        else f"一/二人称同时出现（第一={fp} 第二={sp}），可能中途切换",
        prompt_quote=_RULES["person_consistent"],
        needs_human=True,
    ))
    return findings


def _fabrication_findings(
    segs: list[dict[str, Any]], transcript: list[dict[str, Any]]
) -> list[Finding]:
    """基本功组三：编造转写外事件（软，靠 transcript 粗查「姓氏+称谓」式专名）。"""
    transcript_text = "".join(seg.get("text", "") for seg in transcript)
    fabricated = []
    for i, s in enumerate(segs):
        novel = [
            m.group(0) for m in _FABRIC_RE.finditer(s.get("text", "") or "")
            if m.group(0) not in transcript_text
        ]
        if novel:
            fabricated.append((i, novel[:3]))
    return [
        Finding(
            "FUND_NO_FABRICATION", "fund_base", _FS("FUND_NO_FABRICATION"),
            not fabricated,
            "未检出明显转写外专名" if not fabricated else f"疑似编造专名：{fabricated[:3]}",
            prompt_quote=_RULES["no_fabrication"],
            needs_human=True,
        )
    ]


def _invented_anchor_findings(
    segs: list[dict[str, Any]],
    transcript: list[dict[str, Any]] | None = None,
    hook: str = "",
    cta: str = "",
) -> list[Finding]:
    """基本功组四：可疑数量/称号锚点（软+需人工）：只报转写里查不到的那些。

    原实现只看「有没有数量词形状」，从不核对转写——「二十三岁」这类转写原话
    也会被报成疑似编造，喂回模型等于让它删掉真实数字；「一个」这种量词更纯属
    噪声。现在与 _fabrication_findings 同口径：命中且转写里没有才算疑似；
    无转写（网关/样本复核）时保守照报，不吞风险。

    同时把 hook/cta 纳入扫描：钩子恰恰是最容易为凑锚点编数字的地方（实测稿的
    「两万」「朝南的房子」都在钩子与 CTA 里），只看正文等于漏掉一半。
    """
    transcript_text = "".join(seg.get("text", "") for seg in (transcript or []))
    targets: list[tuple[str, str]] = [("hook", hook or ""), ("cta", cta or "")]
    targets += [
        (f"segment[{i}]", str(s.get("text") or "")) for i, s in enumerate(segs)
    ]
    invent_hits: list[tuple[str, str]] = []
    for where, t in targets:
        seen: set[str] = set()
        for regex in (_QUANTITY_RE, _TITLE_CLAIM_RE):
            for hit in regex.finditer(t):
                # 「一个/两人」这类两字量词不是硬锚点，直接放过
                if len(text := hit.group(0)) < 3 or text in seen:
                    continue
                if transcript is not None and _anchor_in_transcript(text, transcript_text):
                    continue
                seen.add(text)
                invent_hits.append((where, text))
    return [
        Finding(
            "FUND_NO_INVENTED_ANCHOR", "fund_base", _FS("FUND_NO_INVENTED_ANCHOR"),
            not invent_hits,
            "未检出可疑转写外数量/称号锚点"
            if not invent_hits
            else f"疑似转写外硬锚点：{invent_hits[:3]}（须原样出自转写，禁止为凑锚点发明）",
            location=";".join(where for where, _ in invent_hits) if invent_hits else "",
            prompt_quote=_RULES["anchor_from_transcript"],
            needs_human=True,
        )
    ]


def _cross_episode_finding(segs: list[dict[str, Any]]) -> Finding:
    """跨集因果桥接（软+需人工）：涉及多集时必须人工确认前集段尾已说破因果。"""
    eps_present = sorted({int(s.get("episode", 1)) for s in segs})
    cross = len(eps_present) > 1
    return Finding(
        "FUND_CROSS_EPISODE_BRIDGE", "fund_full", _FS("FUND_CROSS_EPISODE_BRIDGE"),
        not cross,
        "本稿未跨集（无需桥接）"
        if not cross
        else f"跨集涉及 {eps_present}，需人工确认每处跳集前段尾已把跨集因果说破",
        location="segments" if cross else "",
        prompt_quote=_RULES["adjacent_episode_jump"],
        needs_human=cross,
    )


# 人物完整介绍的三种中文句式（追更纪律：同一人物全套介绍只许出现一次）。
# 称号词表与短剧题材对齐（古装宫斗/权谋为主）；单字称号（王/帝/后）太短、误报源，不收。
_INTRO_TITLES = (
    "皇帝|可汗|皇后|皇太后|太后|太妃|王爷|亲王|郡王|侯爷|将军|大将军|大人|公公|太监|"
    "皇子|公主|太子|世子|公子|小姐|夫人|娘子|姑娘|阁老|尚书|御史|太尉|侍卫|指挥使|"
    "千户|百户|县令|知府|丞相|宰相|首辅|军师|管家|掌柜|掌门|长老|国师|太师|太傅|驸马|锦衣卫|"
    "殿下|陛下|娘娘|状元|捕头|镖头|少主|家主|宗主|摄政王|九千岁|千岁"
)
# 式A：称号同位语「摄政王萧临，先帝胞弟」——称号后紧跟百家姓起头的人名，防「将军出征，」误报
_INTRO_APPOSITE_RE = re.compile(
    r"(?:" + _INTRO_TITLES + r")([" + _SURNAME + r"][\u4e00-\u9fa5]{1,2})[，,、]"
    r"[^,,。;;!?!?]{2,16}"
)
# 式B：名字+逗号+称号「李若琏，锦衣卫指挥使」「王承恩，司礼监秉笔太监」——人名以百家姓
# 起头；称号前允许 ≤6 字修饰（司礼监秉笔/当朝/先帝亲封式），偶发从句误报交软规则人工兜
_INTRO_DESC_RE = re.compile(
    r"([" + _SURNAME + r"][\u4e00-\u9fa5]{1,3})[，,]"
    r"[^,,。;;!?!?]{0,6}?(?:" + _INTRO_TITLES + r")"
)
# 式C：系词式「李若琏是当朝锦衣卫指挥使」——姓氏起头 + 系词 + 少量引导字 + 称号
_INTRO_COPULA_RE = re.compile(
    r"([" + _SURNAME + r"][\u4e00-\u9fa5]{1,3})(?:便是|正是|乃是|就是|是)"
    r"[^,,。;;!?!?]{0,6}?(?:" + _INTRO_TITLES + r")"
)


def _extract_intro_names(text: str) -> list[tuple[str, str]]:
    """从一段解说文本提取「完整介绍句」的人名键 + 展示片段。

    三式命中即算完整介绍（身份随出场带出的句式）；提取是启发式，人名键只用作
    「同一人名被介绍几次」的计数——软规则+需人工，宁可漏报不可冤枉从句。
    同一处介绍被多式同时命中（如「李若琏，锦衣卫指挥使」既中式B也似中式C的
    邻域）只计一次：按人名 span 重叠去重，重复计数会把一次介绍报成两次。
    """
    names: list[tuple[str, str]] = []
    seen_spans: list[tuple[int, int]] = []
    for regex in (_INTRO_APPOSITE_RE, _INTRO_DESC_RE, _INTRO_COPULA_RE):
        for match in regex.finditer(text):
            start, end = match.start(1), match.end(1)
            if any(start < seen_end and end > seen_start for seen_start, seen_end in seen_spans):
                continue
            name = match.group(1)
            if len(name) >= 2:
                seen_spans.append((start, end))
                names.append((name, text[max(0, match.start() - 2) : match.end() + 4]))
    return names


def _person_intro_findings(
    segs: list[dict[str, Any]], prior_texts: list[str] | None = None
) -> list[Finding]:
    """人物纪律组（软+需人工）：同一人物被「完整介绍」超过一次，或前集已介绍过再走全套。

    「完整介绍」= 身份随出场带出的句式（式A/B/C）；同稿内第二次出现就是违例
    ——观众刚认识又要重认识一遍；prior_texts（同剧前集稿文本，调用方注入）里
    已介绍过的人物再走全套，追更观众早已知晓。prompt 只许「身份或关系随出场
    带一句」，全套介绍重复出现即违反。与九规则组同款：固定一条记录通过/不通过，
    跨稿规则只在 prior_texts 在场时才参审（没有前集数据时不该装作查过）。
    """
    texts = [str(s.get("text", "") or "") for s in segs]
    hits: dict[str, list[str]] = {}
    for text in texts:
        for name, snippet in _extract_intro_names(text):
            hits.setdefault(name, []).append(snippet)
    findings: list[Finding] = []
    repeated = {name: spots for name, spots in hits.items() if len(spots) >= 2}
    detail = "；".join(
        f"『{name}』×{len(spots)}（{spots[0][:10]}…）" for name, spots in repeated.items()
    )
    findings.append(
        Finding(
            "FUND_PERSON_INTRO_ONCE", "fund_base", _FS("FUND_PERSON_INTRO_ONCE"),
            not repeated,
            "未检出同一人物被完整介绍多次"
            if not repeated
            else f"同一人物被完整介绍多次：{detail}——第二次只许一句带过，禁止重走全套介绍",
            location=",".join(
                f"segment[{i}]"
                for i, text in enumerate(texts)
                if any(name in text for name in repeated)
            )[:200],
            prompt_quote=_RULES["characters_recognizable"],
            needs_human=bool(repeated),
        )
    )
    if not prior_texts:
        return findings
    prior_names: set[str] = set()
    for text in prior_texts:
        prior_names.update(name for name, _ in _extract_intro_names(text))
    carried = {name: spots[0] for name, spots in hits.items() if name in prior_names}
    carried_detail = "；".join(
        f"『{name}』（{snippet[:10]}…）" for name, snippet in carried.items()
    )
    findings.append(
        Finding(
            "FUND_PERSON_INTRO_CARRIED", "fund_base", _FS("FUND_PERSON_INTRO_CARRIED"),
            not carried,
            "前集无重复介绍"
            if not carried
            else f"前集已完整介绍过的人物本稿再走全套：{carried_detail}"
            "——追更观众早已知晓，应改为一句带过（如「上集说到的某人」）",
            location="segments",
            prompt_quote=_RULES["characters_recognizable"],
            needs_human=bool(carried),
        )
    )
    return findings


def review_script(
    script: dict[str, Any],
    transcript: list[dict[str, Any]] | None = None,
    *, prior_texts: list[str] | None = None, episode_durations: dict[int, float] | None = None,
) -> ReviewReport:
    """审查 _STRUCTURE_PROMPT + 基本功层（full）约束。

    transcript: 清洗后的带时间戳台词，字段 episode/start/end/speaker/text。
    用于时间上界、互不重叠、声纹换名、编造外事件等可验证项。
    prior_texts: 同剧前集稿的解说文本（调用方注入，缺省 None 只查同稿内重复）。
    episode_durations: 各集整集时长（秒）——时间上界与清洗层同源用它；缺省退回
    「转写摘录最大 end」旧口径。两口径差＝摘录尾到集尾的无台词段：模型在那写段
    合法，旧口径却硬判超界带原句重掷，最坏三次全废（真集摘录普遍只到 60-80%）。
    规则按组拆在 _*_findings 子函数里，这里只做装配；产出顺序与拆分前逐条一致。
    """
    transcript = transcript or []

    # 时间上界表：episode -> 上界秒。整集时长在场优先（与清洗钳制同一真相源）；
    # 缺省退旧口径（转写摘录最大 end），网关等无时长上下文的调用方不受影响。
    ep_bounds: dict[int, float] = {}
    if episode_durations:
        ep_bounds = {ep: float(dur) for ep, dur in episode_durations.items() if dur > 0}
    else:
        for seg in transcript:
            ep = int(seg.get("episode", 1))
            ep_bounds[ep] = max(ep_bounds.get(ep, 0.0), float(seg.get("end", 0.0)))

    segs = script.get("segments", []) if isinstance(script, dict) else []
    hook = (script.get("hook", "") if isinstance(script, dict) else "") or ""
    cta = (script.get("cta", "") if isinstance(script, dict) else "") or ""

    findings: list[Finding] = []
    findings.extend(_script_shape_findings(segs))
    findings.extend(_script_time_findings(segs, ep_bounds))
    findings.extend(_episode_pack_findings(segs, ep_bounds))
    findings.extend(_hook_findings(hook))
    findings.append(_hook_payoff_finding(hook, segs))
    findings.extend(_cta_findings(cta) if cta.strip() else [])  # CTA 非必填（2026-12-08）：空着合法
    findings.extend(_speaker_and_meta_findings(segs, hook, cta))
    findings.extend(_numerals_and_person_findings(segs, hook, cta))
    if transcript:
        findings.extend(_fabrication_findings(segs, transcript))
        findings.extend(cast_consistency_findings(segs, transcript))
        findings.extend(quote_grounding_findings(segs, transcript, hook, cta))
    findings.extend(_invented_anchor_findings(segs, transcript, hook, cta))
    findings.extend(_narrative_texture_findings(segs))
    duplicate = _duplicate_line_finding(segs)
    if duplicate is not None:
        findings.append(duplicate)
    findings.append(_cross_episode_finding(segs))
    findings.extend(_person_intro_findings(segs, prior_texts))

    return ReviewReport(target="script", findings=findings,
                        meta={"n_segments": len(segs), "ep_bounds": ep_bounds})


def audit_script(
    script: Any, transcript: list[dict[str, Any]] | None = None,
    *, prior_texts: list[str] | None = None, episode_durations: dict[int, float] | None = None,
) -> ReviewReport:
    """编剧链内联审查封装：`Script` 模型（或同形 dict）→ 规则审查报告。

    write_script_episodes 的 attempts 循环逐稿调用；hard 未过条目带 prompt_quote
    重掷（规则锚定原句），soft 只记账不拦。prior_texts/episode_durations 透传给
    人物介绍重复与时间上界规则。
    """
    payload = script.model_dump() if hasattr(script, "model_dump") else script
    return review_script(
        payload, transcript, prior_texts=prior_texts, episode_durations=episode_durations
    )


# 写稿阶段可能整体改写编剧初稿；这些规则只看文本，必须按最终旁白重算，不能展示旧稿快照。
FINAL_COPY_REFRESH_RULES = frozenset({
    "STRUCT_HOOK_FACT",
    "STRUCT_HOOK_ANCHOR",
    "FUND_NUMERALS_CN",
    "FUND_PERSON_CONSISTENT",
    "NARR_SUSPENSE_QUOTA",
    "NARR_IMAGE_QUOTA",
    "NARR_EMOTION_BEAT",
    "NARR_PHRASE_MONOTONY",
    "NARR_NO_INFO_GAIN",
})


def final_copy_defect_rows(
    texts: list[str], *, dialogue_driven: bool = False
) -> list[dict[str, Any]]:
    """按最终旁白稿重算纯文本软建议。

    对白驱动模式中大量“我/你”属于角色原话而非解说视角切换，问号和情绪词密度也由
    对白节奏决定，因此只保留跨模式有效的开场锚点检查；其余规则不套旁白散文口径。
    """
    clean = [str(text or "").strip() for text in texts if str(text or "").strip()]
    if not clean:
        return []
    hook = clean[0]
    segments = [{"text": text} for text in clean]
    findings = [*_hook_findings(hook)]
    if not dialogue_driven:
        findings.extend(_numerals_and_person_findings(segments, hook, ""))
        findings.extend(_narrative_texture_findings(segments))
    rows = ReviewReport(target="script", findings=findings).defect_rows()
    # 只替换注册表声明的纯文本规则；纹理 helper 将来新增规则时，未登记项不能
    # 绕过 reconcile 的“先删旧行”集合，否则会新旧快照并存。
    return [row for row in rows if row.get("rule_id") in FINAL_COPY_REFRESH_RULES]


# ---------------------------------------------------------------------------
# 报告渲染 + 持续优化
# ---------------------------------------------------------------------------


def format_report(report: ReviewReport) -> str:
    out = [f"# 审查报告 · {report.target}  ({report.summary_line()})", ""]
    if report.hard_fails:
        out.append("## ❌ 硬约束未守住（REJECT）")
        for f in report.hard_fails:
            loc = f" @ {f.location}" if f.location else ""
            out.append(f"- **{f.rule_id}**{loc}：{f.message}")
            out.append(f"  - 规则原文：_{f.prompt_quote}_")
        out.append("")
    if report.soft_flags:
        out.append("## ⚠️ 手艺方向需复核（soft，非一票否决）")
        for f in report.soft_flags:
            loc = f" @ {f.location}" if f.location else ""
            tag = "（需人工复核）" if f.needs_human else ""
            out.append(f"- **{f.rule_id}**{loc}：{f.message} {tag}")
            out.append(f"  - 规则原文：_{f.prompt_quote}_")
        out.append("")
    ok = [f for f in report.findings if f.passed]
    out.append(f"## ✅ 已守住 {len(ok)}/{len(report.findings)} 条")
    return "\n".join(out)


# 把 finding 展平为可聚合的记录
def _flat(findings: list[Finding], sample_id: str) -> list[dict[str, Any]]:
    return [{"sample_id": sample_id, **asdict(f)} for f in findings]


def propose_prompt_tweaks(
    records: list[dict[str, Any]], min_hits: int = 2
) -> list[dict[str, Any]]:
    """持续优化：从累积的审查记录里找「反复失守」的硬规则，给出 prompt 加固建议。

    只建议、不自动改 prompt（避免回归 354 条 substring 断言）。每条建议带：
    rule_id / 失守次数 / 当前 prompt 原文 / 建议动作。
    """
    from collections import Counter

    fail: Counter[str] = Counter()
    quote: dict[str, str] = {}
    for r in records:
        if not r["passed"] and r["severity"] == "hard":
            fail[r["rule_id"]] += 1
            quote.setdefault(r["rule_id"], r["prompt_quote"])
    proposals: list[dict[str, Any]] = []
    for rid, n in fail.items():
        if n >= min_hits:
            proposals.append({
                "rule_id": rid,
                "fail_count": n,
                "current_prompt": quote.get(rid, ""),
                "action": (
                    "该硬规则反复被突破 → 在对应 prompt 段加重语气/补反例，"
                    "或在重试强化里显式点名此规则（见 _FORMAT_REINFORCEMENT 模式）。"
                ),
            })
    proposals.sort(key=lambda proposal: int(proposal["fail_count"]), reverse=True)
    return proposals
