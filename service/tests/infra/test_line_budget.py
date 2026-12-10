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
    # +34：包外集号告警规则（W14-A）
    # +36（2026-12-09 剧情解说成片质量批）：跨集判定重写（end 越集尾记账不拦、
    # 时间码按两位小数比），外加 NARR_EMOTION_BEAT / STRUCT_EPISODE_JUMP 两条
    # 结构检查。结构检查与判定规则同源，拆出会多一处真相源，故记账不拆；
    # 下一轮整理 audit 规则注册表时随拆清。
    "dramaclip/engines/narration/audit.py": 877,
    # +51（2026-12-09 剧情解说成片质量批 S4）：选段表先排片、写稿按号落位——
    # FlowLine.no 解析、候选块渲染、按号取真实起止/同段重用降级/跳序与超窗分类。
    # 这几段与 write_flow_script 共用同一套落位语义，下一步把「落位」提炼成
    # flow_place.py 一并降回 800 以下。
    "dramaclip/engines/narration/flow_writer.py": 851,
    # +124（2026-12-09 剧情解说成片质量批 S1/S2/S3/S5/S6）：跨集尾接落段
    # （_apply_tail_links）、旁白槽位的角色兜底与情绪档传递、双角色音色选择、
    # 越集尾四出口。都是同一条编排链上的阶段，拆出去会变成「编排被切成两半」，
    # 下一步随尾接/音色两块各自成模块时一起降。
    "dramaclip/engines/narration/pipeline.py": 924,
    # +8（2026-12-09）：写稿提示词加【语气纪律】段与 emo 字段读取。
    "dramaclip/engines/narration/scriptwriter.py": 808,
    # +3：episode_detail 暴露 characters（人物表随详情按集补拉，坏列降级空表守卫，
    # 294ddc15）。api 层拆分启动时随 episode_detail 一并下沉，此账随拆清
    # +69（2026-12-09 并行主题，未提交在工作树）：转写精修/分析预检相关入参校验与
    # 守卫。该批落地并拆分 api/analysis 时随拆清，本行暂锁定当前实测值防继续膨胀。
    "dramaclip/api/analysis.py": 876,
    # +3：stderr None 防御（2026-11-18 装测实锤）；+4：xpu 轮镜像 fallback（008eecf）
    # +4：uv 报错带 exit code+stdout 兜底；+16：失败全量输出落盘 uv-last-error.log
    # +4：报错带目标包名；+4：print→logger 十处（装测批·日志进文件）
    # +4：audio-separator --no-deps 单装摘 diffq（cp310 轮止步，用户机无 MSVC
    # 编译必炸，2026-11-19 新机实锤——注释两处 + 安装调用）
    # +3：_run_uv 显式 UTF-8 解码——text=True 默认 GBK，uv 的 UTF-8 输出把读流
    # 线程炸死，「exit 1 双流全空」真凶（2026-11-19 A/B 实锤）
    # −25：PyWorld/WORLD 整链摘除（推理链不 import，源码构建须 MSVC 用户机没有，
    # 2026-11-19 worker --check 卸载自检绿实证）
    # +14（2026-12-09）：_worker_script 按包根推算 worker 脚本路径，替掉两处
    # import engines 取 __file__（infra → engines 反向边）——含常量、helper 与注释。
    "dramaclip/infra/model_manager/tts_runtime.py": 959,
}

_FUNC_RATCHET: dict[str, int] = {
    # _run_plan_variants：2026-09 起的欠账（api 时代 200），下沉 flows 后实测 195。
    "dramaclip/flows/plan_runner.py::_run_plan_variants": 195,
    "dramaclip/flows/plan_runner.py::_plan_one": 136,
    "dramaclip/flows/analysis_episode.py::_analyze_one": 204,
    "dramaclip/api/export_render.py::render_export": 297,
    # +6（2026-12-09 并行主题）：侧链路 apad=whole_dur 补齐到段长再进
    # sidechaincompress——旁白比画面短时该路提前收尾，会把压底后的原声一起截断，
    # 成片音轨短于画面（真机：160.3s 片子音轨只到 157.76s）。出片链拆分/收口时随拆清。
    # +71（2026-12-09 剧情解说成片质量批 S5）：尾接段改成双输入——两支各自一遍
    # 几何链（缩放/补黑/擦字/eq）后在 concat=n=2 处合流，淡入淡出/字幕/标注挂合流
    # 之后，音频三分支各处理两段音床。几何链与音频分支已原地复用，膨胀来自两遍
    # 滤镜串的字面构造。下一步把「单源/双源」提炼成函数再降回来——现在先记账，
    # 因为这条函数是渲染热路径，改动要配一次真渲复验，不塞进本批。
    "dramaclip/engines/exporter/segment_command.py::cut_segment_args": 286,
    # +3：P1-11 取消贯穿（cancel 参数与两处透传行，2026-11-30）
    "dramaclip/engines/exporter/loudness.py::normalize_in_place": 123,
    # +3（2026-12-09）：每句可带语气档（emo 字段透传进 FlowLine），与角色兜底同源。
    "dramaclip/engines/narration/flow_writer.py::write_flow_script": 151,
    # +29（2026-12-09 S4）：按号落位分支（号不存在/跳序→invalid_nos、同段重用→
    # 降级无锚续写、文案超窗→overs 而不拉长窗口）。与 write_flow_script 同批落位，
    # 一起往 flow_place.py 提炼后降回。
    "dramaclip/engines/narration/flow_writer.py::_flow_to_script": 149,
    # +50（2026-12-09 S1/S2/S5）：整篇线补场景切点与窗对齐、越集尾窗口让尾、
    # 旁白槽位带情绪档。同属「按集铺轴」这一件事，拆开会让铺轴语义散在两处。
    "dramaclip/engines/narration/pipeline.py::build_from_script_episodes": 190,
    # +19（2026-12-09 S4）：剧本链把选段表（带号/有效分/台词摘要）喂给写稿，
    # 并把落位失败分类（invalid_nos/overs/同段重用）带进重写反馈。
    "dramaclip/engines/narration/script_driver.py::script_dialogue_plan": 157,
    "dramaclip/engines/narration/layout.py::_layout_cross": 190,
    "dramaclip/engines/narration/layout.py::_patch_timeline": 148,
    "dramaclip/engines/narration/modes_w5.py::build_cross": 134,
    "dramaclip/engines/narration/modes_w5.py::build_ultra_short": 138,
    # +2：兼容端点 TTS（两处 _EnginePool 调用点带 base_url 透传，2026-12-01）
    "dramaclip/engines/narration/pipeline.py::synthesize_narration_texts": 205,
    "dramaclip/engines/narration/scriptwriter.py::write_script_episodes": 142,
    # +9：分离 cap 点亮 DML 实况（intel_xpu 块——徽标漏报 DirectML，2026-11-19 Arc 实测批）
    # +12：funasr 双实况门（dev 主进程 torch 无 XPU 只熄自己的灯——自检实锤批）
    "dramaclip/infra/device_profile.py::profile": 285,
    # +10：P1-14 四件归档 SHA256 钉死（常量+调用点带参，2026-11-30）
    "dramaclip/infra/model_manager/tts_runtime.py::install": 161,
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
