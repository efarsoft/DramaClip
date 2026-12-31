"""行帽棘轮（W13·门禁缺口收口）：函数 120 行 / 文件 800 行，AST 全量扫描。

背景：行帽超限此前只靠人眼 AST 扫描才发现（2026-11-18 质量审查实锤四处，
其中 write_flow_script 已到 244 行=帽的 2 倍）。本守卫把扫描变成 CI 棘轮：

- **台账是上界不是目标**：每个键的现测值 ≤ 台账值才绿——只许降不许升；
- 台账外的**新增超帽直接红**（写新代码时就控制，而不是留给下一轮审查）；
- 台账键失配（函数改名/删除）也红——逼着顺手清账，不许带着死键漂。

扫 service 生产包（dramaclip/），测试与脚本不扫；口径：函数 = def 行到
end_lineno（含签名与 docstring），文件 = 总行数。"""

from __future__ import annotations

import ast
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[2]
PACKAGE = SERVICE / "dramaclip"

# 棘轮台账：现值锁死只降不升。清一笔账就把对应键删掉；新增超帽必须先记账
# 并写明欠账理由——「先合再还」可以，「不记账」不行。
_FILE_RATCHET: dict[str, int] = {
    # Agent 网关是本地只读工具面：鉴权、路由表与生产链薄壳共用一份请求契约，
    # 拆开会让工具清单与权限判定两处各说各话；随网关按鉴权/路由分模块时降。
    "dramaclip/api/agent_gateway.py": 906,
    # +34：包外集号告警规则（W14-A）
    # +36（2026-12-09 剧情解说成片质量批）：跨集判定重写（end 越集尾记账不拦、
    # 时间码按两位小数比），外加 NARR_EMOTION_BEAT / STRUCT_EPISODE_JUMP 两条
    # 结构检查。结构检查与判定规则同源，拆出会多一处真相源，故记账不拆；
    # 下一轮整理 audit 规则注册表时随拆清。
    # +38（2026-12-10 门禁精简批）：三条规则去误伤——人称统计剔除引号内台词、
    # 编造锚点改为核对转写（含数字核与 hook/cta）、CTA 认「点开」。都是「规则判错」
    # 的修正而非新规则，拆出去会多一处真相源；随规则注册表整理一并清。
    # +40（2026-12-29 终稿重评）：现代冲突词表、终稿文本规则集合与纯文本重算入口；
    # 随规则注册表/读模型调和模块拆分一并偿还。
    "dramaclip/engines/narration/audit.py": 955,
    # +124（2026-12-09 剧情解说成片质量批 S1/S2/S3/S5/S6）：跨集尾接落段
    # （_apply_tail_links）、旁白槽位的角色兜底与情绪档传递、双角色音色选择、
    # 越集尾四出口。都是同一条编排链上的阶段，拆出去会变成「编排被切成两半」，
    # 下一步随尾接/音色两块各自成模块时一起降。
    # +1（2026-12-10）：estimate_duration 改从 pace.py 单一真相源引入。
    "dramaclip/engines/narration/pipeline.py": 925,
    # 质量门规则、模式镜像与读时缺陷调和同源；2026-12-29 终稿重评/对白增量降噪后
    # 暂时超帽，下一步把读模型 reconcile 拆为独立模块后降回。
    # +39：评分不可用留痕（mark_score_unavailable）与正文签名 text_signature——
    # 同属质量门状态机；随质量门读模型拆出时一并收。
    "dramaclip/engines/narration/quality_gate.py": 929,
    # 配音执行族（两层内容缓存/落位/引擎回退/干音电平归一）同一模块；逐句耗时、
    # 缓存来源与失败分类指标只在既有出口接线，不改变缓存、回退与音频处理，随 TTS
    # 执行链拆分偿还。
    "dramaclip/engines/narration/synthesis.py": 833,
    # 语音运行时托管（进程生命周期、后端选择、硬件故障归因、全部 audio.cpp 模型族的发现）
    # 同读一份运行时标记，拆开会让「装了哪档 / 跑在哪档」两处各说各话；
    # 随运行时收进会话层时一起拆。+9：TTS 家族表加四个候选家族（每族一行）。
    # 语音家族与安装/下载态继续扩展，现值上调；随运行时收进会话层时降。
    "dramaclip/engines/tts/audiocpp_runtime.py": 893,
    # 证据接地三档策略（EvidencePolicy / 档位覆盖归一 / 证据校验与警告）与角度校验
    # 同属一份选题契约，拆开会让档位阈值与校验两处各说各话；随 angles 按校验/提示词
    # 分模块时一起降。故事线逐句接地与跨批去重并入后继续膨胀，随接地校验/
    # 故事线分模块时降。
    # 增量锚点字段与角度提示词引导并入同一选题契约（同一处 prompt_block/sanitize 真相源）。
    # 模板规格/校验/干跑/导入导出同源：结构位 + policy/quality + 序列化都按同一口径清洗，
    # 拆开会让「模板保存」与「方案快照」两处校验漂移；随模板模型单独拆模块时收。
    # +19：先抑后扬情感版内置卡（品类差异进模板策略层）。
    "dramaclip/engines/narration/mode_templates.py": 1083,
    "dramaclip/engines/narration/angles.py": 1271,
    # 以下为全量行帽扫描补登：均已超文件帽、此前未记账的既有文件，先锁现值，
    # 随各自模块拆分偿还，不在功能批次内强行拆分。
    # ASR audio.cpp 进程托管、模型发现与转写结果解析同文件，随运行时会话层拆分。
    "dramaclip/engines/analysis/asr/audiocpp.py": 821,
    # OCR 识别通道：抽帧调度、字幕带定位、逐行擦除框与跨帧结果合并同属一条管线，
    # 拆开会让字幕带几何与文本相似度阈值多处取数；随 OCR 按阶段拆分偿还。
    # 显卡 OCR 档与窄字幕条保护并入同一识别管线，随 OCR 拆分偿还。
    "dramaclip/engines/analysis/subtitle_ocr.py": 1017,
    # 模式编排总入口：故事线选窗与多形态共用选景仍在同一编排轴，随选窗逻辑拆分。
    "dramaclip/engines/narration/modes/__init__.py": 1046,
    # 剧本写稿链：提示词装配、格式重试与落库同函数族，随写稿链拆分。
    # 末轮对偏短稿与内容类硬违例带批注接受，重试分支增量；随写稿循环拆分偿还。
    # +7：对谈人称豁免改读 ModePolicy.dual_person_rule（策略位收口）。
    # +1：钩子教学与评分端同构的一句文案。
    "dramaclip/engines/narration/scriptwriter.py": 838,
    # ASS 字幕渲染：样式头、布局压位、逐行花字与逐字节奏同属一份渲染器；词级放大
    # 的行内字号状态并入花字 span，随字幕样式拆模块时降回文件帽内。
    # +31：预设 fallback 对齐调研字高与安全区，带内压位下限与 fallback 边距解耦（同一渲染器职责）。
    "dramaclip/engines/subtitle/ass_generator.py": 893,
    # 单集分析 flow：云端 ASR/VL/OCR 档位、阶段事件与失败归因暂在同一编排链；
    # 912 行为并行分析链路遗留台账，随分析阶段拆分偿还（_analyze_one 函数仍在预算内）。
    "dramaclip/flows/analysis_episode.py": 912,
    # 规划 flow：运行设置注入、评分/复述反馈与故事线兜底同链，随规划阶段拆分。
    # 复述与增量两族包装入口（同一条写稿收口链，随规划阶段拆分时一起收）。
    # +7：长剧情窗口变体接候选故事线（先定弧后选场的取材入口），随规划阶段拆分收。
    # +36：评分失败时给方案打 score_unavailable 标记（导出守卫 fail-open）；评分写回
    # 时记正文签名。随规划阶段拆分时一起收。
    "dramaclip/flows/narration.py": 1121,
    # 方案批量执行器：选题、证据、故事线去重与单方案落库同链，随批量编排拆分。
    # 失败批处理策略：致命错误判定抽为模块函数，非致命连续失败改为警告并继续，
    # 不再因连续条数 raise 停批；待失败归因词表外迁后随降随收。
    # 增量上下文注入与报告落库串（同一条单方案落库链，随批量编排拆分时一起收）。
    # +6：模板身份与策略快照写入（template_id/template_version/template_policy）。
    # +20：模式分叉收口到 ModePolicy（零文案/变体轴/模板卡历史避重判定助手）。
    # +25：多稿竞争接线（drafts_per_variant 读取 + 竞争构建闭包 + race 调用位）；
    # 随规划编排拆分收账。
    # +14：回流建议注入（performance_hint 读回流 → settings 一行 + angle_block 拼接）。
    "dramaclip/flows/plan_runner.py": 903,
    # 出参模型总表：故事理解与回流建议两组模型先后并入后越帽；随模型域拆分偿还。
    "dramaclip/transport/result_models.py": 811,
}

_FUNC_RATCHET: dict[str, int] = {
    # _run_plan_variants：2026-09 起的欠账（api 时代 200），下沉 flows 后实测 195；
    # 选集链路（episode_ids/纯原片历史去重）批次恢复落地后升到 205，随降随收。
    # +13（证据三档）：本次证据口径覆盖并入作业设置 + warn 档作业日志留痕。
    # +11：回流建议注入（开关读 + 取数 + 日志 + angle_block 拼接）。
    "dramaclip/flows/plan_runner.py::_run_plan_variants": 294,
    # +6：模板身份与策略快照三字段写入（与文件行帽同笔）。
    # +1：剧本驱动/零文案判定改读 ModePolicy。
    # +2：回流建议一行拼到 angle_block 末尾。
    "dramaclip/flows/plan_runner.py::_plan_one": 164,
    "dramaclip/flows/analysis_episode.py::_analyze_one": 206,
    "dramaclip/api/export_render.py::render_export": 298,
    # +6（2026-12-09 并行主题）：侧链路 apad=whole_dur 补齐到段长再进
    # sidechaincompress——旁白比画面短时该路提前收尾，会把压底后的原声一起截断，
    # 成片音轨短于画面（真机：160.3s 片子音轨只到 157.76s）。出片链拆分/收口时随拆清。
    # +71（2026-12-09 剧情解说成片质量批 S5）：尾接段改成双输入——两支各自一遍
    # 几何链（缩放/补黑/擦字/eq）后在 concat=n=2 处合流，淡入淡出/字幕/标注挂合流
    # 之后，音频三分支各处理两段音床。几何链与音频分支已原地复用，膨胀来自两遍
    # 滤镜串的字面构造。下一步把「单源/双源」提炼成函数再降回来——现在先记账，
    # 因为这条函数是渲染热路径，改动要配一次真渲复验，不塞进本批。
    "dramaclip/engines/exporter/segment_command.py::cut_segment_args": 286,
    # +3：P1-11 取消贯穿（cancel 参数与两处透传行）
    "dramaclip/engines/exporter/loudness.py::normalize_in_place": 132,
    # +3（2026-12-09）：每句可带语气档（emo 字段透传进 FlowLine），与角色兜底同源。
    # +11（2026-12-10 门禁精简批）：accepted 改为全链通过后写、soft 白名单回喂、
    # 落位三笔账抽成 _record_layout_notes——净增 11 行，仍在 120 帽内（现 151）。
    # 末轮对审查硬违例带批注放行，与语义闸末轮采纳对齐；主循环增量随写稿编排拆分偿还。
    "dramaclip/engines/narration/flow_writer.py::write_flow_script": 177,
    # +50（2026-12-09 S1/S2/S5）：整篇线补场景切点与窗对齐、越集尾窗口让尾、
    # 旁白槽位带情绪档。同属「按集铺轴」这一件事，拆开会让铺轴语义散在两处。
    "dramaclip/engines/narration/pipeline.py::build_from_script_episodes": 190,
    # +19（2026-12-09 S4）：剧本链把选段表（带号/有效分/台词摘要）喂给写稿，
    # 并把落位失败分类（invalid_nos/overs/同段重用）带进重写反馈。
    "dramaclip/engines/narration/script_driver.py::script_dialogue_plan": 157,
    "dramaclip/engines/narration/layout.py::_layout_cross": 190,
    "dramaclip/engines/narration/layout.py::_patch_timeline": 148,
    "dramaclip/engines/narration/modes_w5.py::build_cross": 134,
    # +2：兼容端点 TTS（两处 _EnginePool 调用点带 base_url 透传）
    "dramaclip/engines/narration/pipeline.py::synthesize_narration_texts": 208,
    # 末轮篇幅/硬违例接受分支与批注留痕增量；随写稿重试循环拆分偿还。
    "dramaclip/engines/narration/scriptwriter.py::write_script_episodes": 168,
    # +9：分离 cap 点亮 DML 实况（intel_xpu 块——徽标漏报 DirectML，2026-11-19 Arc 实测批）
    # +12：funasr 双实况门（dev 主进程 torch 无 XPU 只熄自己的灯——自检实锤批）
    # 全量行帽扫描补登：选题校验、超短布局、纯原片故事线选窗、参数归一与作业
    # 执行的既有超帽函数，先锁现值，随对应链路抽函数/拆模块时降。
    "dramaclip/engines/narration/angles.py::select_angles": 138,
    "dramaclip/engines/narration/modes/__init__.py::_build_line_raw_clip": 233,
    "dramaclip/engines/narration/params.py::current_params": 138,
    # 自动批量导出主循环：闸序（幂等/名额/软跳过/致命分类）一条轴，拆开即失真；
    # 随费用预算与速率熔断补齐时一并降回帽内。
    "dramaclip/flows/auto_export.py::run_auto_export": 121,
    # 判官解析与问题单生成同函数族，随判官拆分时收
    "dramaclip/engines/narration/increment.py::increment_check": 171,
}


def _scan() -> tuple[dict[str, int], dict[str, int]]:
    """全量 AST 扫描：返回 (文件行数, 函数行数)，键同台账。"""
    files: dict[str, int] = {}
    funcs: dict[str, int] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(SERVICE).as_posix()
        source = path.read_text(encoding="utf-8")
        files[rel] = len(source.splitlines())
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = node.end_lineno - node.lineno + 1
                if length > 120:
                    key = f"{rel}::{node.name}"
                    funcs[key] = max(funcs.get(key, 0), length)
    return files, funcs


def test_files_within_ratchet() -> None:
    files, _ = _scan()
    over = {k: v for k, v in files.items() if v > 800}
    for key, value in over.items():
        budget = _FILE_RATCHET.get(key)
        if budget is None:
            raise AssertionError(
                f"新文件超行帽且未记账：{key} = {value} 行（帽 800）——"
                "拆分或在 _FILE_RATCHET 记账并写明欠账理由"
            )
        assert value <= budget, f"{key} = {value} 行，超出棘轮台账 {budget}（只许降不许升）"
    stale = set(_FILE_RATCHET) - set(over)
    assert not stale, f"台账键已还清账（请删掉死键）：{stale}"


def test_functions_within_ratchet() -> None:
    _, funcs = _scan()
    for key, value in funcs.items():
        budget = _FUNC_RATCHET.get(key)
        if budget is None:
            raise AssertionError(
                f"新函数超行帽且未记账：{key} = {value} 行（帽 120）——"
                "拆分或在 _FUNC_RATCHET 记账并写明欠账理由"
            )
        assert value <= budget, f"{key} = {value} 行，超出棘轮台账 {budget}（只许降不许升）"
    stale = set(_FUNC_RATCHET) - set(funcs)
    assert not stale, f"台账键已还清账（请删掉死键）：{stale}"
