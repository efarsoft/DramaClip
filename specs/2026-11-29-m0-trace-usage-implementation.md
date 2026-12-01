# M0 基线实施记录：成本、trace、缺陷快照、提示词快照

> 2026-11-29。对应
> `2026-11-28-prompt-system-master-plan.md`
> 的 A1、A2、A3、A6。
> 目标：先让「每条方案花了多少 token、这次调用属于谁、终稿犯了哪条规则」可查，
> 再谈提示词优劣。

## 1. 做了什么



| 任务       | 改动                                                                                                                  | 位置                                                                                               |
| -------- | ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| A2 用量    | 非流式读 `body["usage"]`；流式读末块 `usage` 帧；缺失按字符估算并标 `estimated=True`；同一动作内累计并记 `calls`                                   | `engines/semantic/llm_client.py`、`engines/llm_trace.py`                                          |
| A3 业务头   | `trace_context` 圈一次业务动作，范围内所有 `dump_trace` 自动带 `trace_id` 与业务字段                                                     | `engines/llm_trace.py`                                                                           |
| A3 提示词身份 | 16 个调用点在往返前声明 `prompt_key`；版本取 system 的 sha256 前 10 位，改字即换指纹                                                        | 各引擎 + `api/{narration,tools}.py`                                                                 |
| A1 缺陷落库  | 终稿再跑一次纯规则审查，未通过项挂 `PlanData.defects`，`plan_runner` 落 `narration_plans.defects_json`                                 | `script_driver.py`、`copywriter.py`、迁移 `029`、`repos/plans.py`                                     |
| A6 默认快照  | 10 条 `llm_prompts.SPECS` 默认文本逐字节存 fixture，改动必须交 diff                                                                | `tests/fixtures/prompts/`、`test_prompt_snapshots.py`                                             |
| A6 整段快照  | 12 个固定输入覆盖剧本链 4 例、逐槽链 6 模式、整篇 flow 2 例；锁 system+user 真实拼装（题材注入、风格、覆盖层）                                              | `test_prompt_rendered_snapshots.py`、`tests/fixtures/prompts/rendered/`                           |
| A3 复述留痕  | 复述报告按 `trace_id` 分文件落盘，带信封与用量，不再被同批方案覆盖                                                                             | `flows/narration.py`、`engines/llm_trace.py`                                                      |
| A4 评测工具  | `copy_ab*` 收进 `tools/prompt_eval/`（cli/core/score），入口 `python -m tools.prompt_eval`；`samples --subset fast` 每剧取开场一段 | `tools/prompt_eval/`                                                                             |
| 守卫       | 信封继承 / 隔离、用量不串场、提示词指纹、缺陷形状、JSON 列回读、渲染快照逐字节                                                                         | `test_llm_trace.py`、`test_defects_record.py`、`test_plans.py`、`test_prompt_rendered_snapshots.py` |

trace 文件新增结构：



```
{
  "trace": {
    "trace_id": "…",
    "stage": "plan",
    "job_id": "…",
    "mode": "dialogue_narration",
    "angle": "逆袭",
    "variant_index": 1,
    "prompt_key": "prompt.scriptwriter_system",
    "prompt_version": "a1b2c3d4e5",
    "usage": {
      "prompt_tokens": 1200,
      "completion_tokens": 800,
      "total_tokens": 2000,
      "estimated": false
    }
  },
  "system": "…",
  "user": "…",
  "attempts": []
}
```

`narration_plans` 新增一列：



```
ALTER TABLE narration_plans ADD COLUMN defects_json TEXT;
```

行读回时解析成 `defects`，NULL（老库 / 桩环境）读成空表；`plan_data` 不重复存缺陷。

## 2. 关键裁决



* **不伪造精确账单**：网关不回用量帧就按「2 字符≈1 token」估算，并显式标 `estimated`。估算只用于看量级与环比，不用于结算。

* **不往请求里塞&#x20;**`stream_options`：部分兼容网关会因未知字段直接 400；为拿用量把主链路弄挂不划算。有帧就收，没有就估。

* **提示词版本用内容指纹，不维护手工号**：改一个字指纹就变，trace 永远指得回真正发出去的那段 system；不需要「发版时记得 +1」的纪律。

* **缺陷只记终稿**：生成链内部审一次用于重掷；落库前对终稿再审一次，避免把中间废稿的违例记到用户看到的方案上。纯规则计算，无 LLM 成本。

* **缺陷是传输字段，不污染正文**：`PlanData.defects` 用 `exclude=True`，只走进程内到 `plan_runner`，落独立列。

## 3. 边界



* `plan_id` 仍缺：方案 id 在 `plans_repo.create` 时才生成，而 trace 在生成过程中写。现用 `job_id + angle + variant_index` 可反查；要严格绑 `plan_id`，需先分配 id 或生成后补写信封。

* 用量按「一次业务动作」累计：`record_usage` 把同一 `trace_context` 内的多轮重试 / 多段调用相加，信封里是到此为止的累计值（`calls` 记轮数），不是最后一次往返；读端按 `trace_id` 取最后 / 最大值即可，跨 trace 求和无意义。

* 复述报告按 `trace_id` 分文件落盘（`retell_<轮次>_<trace_id>.json`），同一批多方案不再共用 `retell_1.json` 互相覆盖；不在 `trace_context` 内调用时退回旧名 `retell_<轮次>.json`。

* A6 整段快照只覆盖 scriptwriter /copywriter/flow\_writer 三类出片提示词；`titles`、`retell`、`variant_scoring` 的整段拼装未纳入，若改这三处仍只能靠单测断言关键字。

* A5 黄金集（3 部剧 × 3 模式 × 3 条）未建；当前 `--subset fast` 只是把 dev 六段缩成两段冒烟，不是黄金集。

## 4. 验证



* `pytest -q`：全量通过（1 skip），A6/A4/D2/D11/D4 改动后复跑仍全绿。

* `ruff check dramaclip tools tests`：通过。

* D2 `python -m tools.rule_coverage --strict`：退出 0，四类缺口均为 0。

* D4 回放临时基线库里全部 21 条 ready 方案（含历史方案）：文案过 `repair_narration` 后 0 处变化 —— 说明它只清机械噪声，不是本轮复述失败的解药。

* `mypy` 改动模块：零错误。

* `python -m tools.prompt_eval samples --help`：七个子命令与 `--subset {full,fast}` 均可见。

* 行数棘轮：`_analyze_one` 199、`_run_plan_variants` 193、`write_script_episodes` 142，均不超帽。

## 5. 下一步



1. 真实基线已跑（钟情错付再回首，全片 / 交叉 × K=3）：硬违反 0/6，首轮复述 2/6、终稿 4/6，195,319 token（32,553 / 方案）。详见 `docs/research/2026-11-29-m0-baseline.md`。

2. 按基线结果，D 系列先做「审查覆盖矩阵（D2 工具）→ D11 规则唯一 + D4 确定性修复」；D1/D2 扩硬门禁、D3 风格降级、D9/D10 去重均后置。A5 黄金集在 D 方案定后再建。

## 6. D 系列第一批（2026-11-29）



* **D2 覆盖矩阵**：新增 `tools/rule_coverage.py`（AST 扫 `audit.py` / `copy_audit.py` 的 `Finding`，对 `RULE_TEXTS + PROMPT_QUOTES` 做集合差）与 `tests/tools/test_rule_coverage.py`。基线 31 条检查（hard 11 /soft 20）、22 条规则 + 1 条参数化引用；补 `FUND_EPISODE_OUT_OF_PACK → no_fabrication` 锚点后，`有生成无审查 / 审查引用不存在原文 / 无原文锚点 / 注册未进模板` 全为 0。`numerals_cn` 归 `DETERMINISTIC_RULES`，不占提示词（四处后处理已收口）。

* **D11 规则唯一**：新增 `tests/engines/narration/test_prompt_uniqueness.py`，对 12 个渲染快照断言「每条规则原文 ≤1 次」+「归一化后 ≥12 字句子的 Dice ≤0.85」。当前无精确 / 近似重复，纯守卫，不改提示词。

* **D4 确定性修复**：新增 `narration/text_repair.py`（数字→句首元叙述剥离→段内重复句合并），接入剧本 `Script` 校验、逐槽 `_sanitize`、整篇 `flow_writer`、收短重写与收尾修复；只剥「第三集，」「画面里，」「镜头一转，」这类带分隔符的句首框架，句中或剥空仍交给原硬闸。`tests/engines/narration/test_text_repair.py` 覆盖边界。

**判断**：D2 证明规则级没有漏审，D11 证明现有提示词没有重复，D4 只省机械重写 —— 三者本身都不解决基线暴露的「指代不清 / 人物关系混 / 钱物归属不明」，不值得为它们单独烧一轮真实基线；下一步先做**复述失败反馈与指代清晰度**，再用同一基线设置验证增量。



* **复述反馈升级（先行）**：重写反馈原来只给 `confusions` 标签与原句定位；现在把裁判的**闭卷复述全文**（≤400 字，跳过「没记住」）插入反馈首位，逐槽链 `_rewrite_copy_until_retellable` 与整篇链 `flow_writer` 重掷共用。模型能看到观众具体把「谁给谁钱 / 她是谁」记错成什么，不再靠 `persona_mix` 标签猜。测试：`test_rewrite_loop_injects_blind_retell`、`test_retell_gate_rejects_with_typed_fixes_then_adopts`。

* **反馈版真实跑批（2026-11-30）**：同项目 / 模式 / K=3，job `b06f933a7baf4701a03c7b25e09728b4`，run `20261130_085211`。硬违反仍 0/6；首轮 1/6、终稿 3/6，较旧基线 2/6、4/6 各降 1 条；token 218,763（+12%）。5 条重写的提示词均含复述全文，注入生效但没解决 `has_goal=false`。详见 `docs/research/2026-11-30-m0-retell-feedback-baseline.md`。

* **第三批（原句定位 + 单一结果目标，2026-11-30）**：job `ed3d3bd12948498a9b434abedb4fee7f`，run `20261130_103408`，临时库 `data/eval/tmp_baseline3/data.db`。硬违反 0/6；首轮 2/6、4 条重写救回 3 条、终稿 5/6；总 token 201,344，单方案 33,557，按通过方案 40,269。改善不能归因于单条改动：三批角度不同、样本仅 6 条。唯一失败「黑卡新娘抢婚」是素材本身没有单一主动目标（家族 vs 前未婚妻），不是文案句子问题。报告同文件第 6–8 节，含全局诊断与 P0–P4 方案：先修复述闸（旁白/原声分通道、代码校验 quote、四项事实替代布尔），再在选题期加 `StorySpine`、槽位改角色分工，最后才做全局规则去重。

* **修正重写指令（跑批后、未验证）**：原指令「优先删和拆，不要加新信息」与「补身份 / 关系澄清」冲突。按「少约束」原则改成**一个结果目标**：「让没看过的人读完后能说清谁、要什么、钱 / 物从谁到谁、此刻还悬着什么；再删冗余、拆长句，不换故事」，不再写逐句操作清单；整篇链原有的「开场三句内明确目标」「结尾一句点明处境」两条附加约束一并删掉。测试 `test_rewrite_prompt_states_outcome_not_micro_steps`。

* **复述裁判给原句定位**：`RetellReport` 新增 `goal_gap` / `suspense_gap`，复述 prompt 要求 `has_goal=false` / `has_suspense=false` 时引用「最该交代却没交代」的原句（必须摘自原文，不许概括）。重写反馈直接用「主角目标缺口原句：「…」——这句没交代他要什么」，不再加「开场三句必须…」这类模板约束。测试 `test_rewrite_loop_injects_goal_gap_quote`、`test_retell.py` 的 gap 解析；A6 的 retell 提示词快照已同步更新。

## 7. P0–P4 落地与第四批基线（2026-11-30）

* **P0 复述闸可信化**：`retell_check(narration, client, audio_context="")` 分「解说旁白 / 原声摘录」两个标记块，原声只作理解上下文；`RetellReport` 改为 `answers` 四项事实 + `ungrounded`，`confusions.quote` 代码校验必须能在旁白原文找到；`goal_gap/suspense_gap` 只在对应答案缺失且可定位时保留。调用方 `_retell_gate` 分通道、`flow_writer` 改用 `answer()`。

* **P1 选题期 StorySpine**：`StorySpine` 六项事实 + `evidence`；`angles._validate_spine` 强制字段非空、长度 ≤120、evidence ≥2 句且逐句能在转写原样找到；`AngleBrief.spine` 经 `_Variant` 注入 `PlanData.spine`，选题 prompt 与文案 prompt 都带脊柱块。测试覆盖缺 spine、空 goal、伪造 evidence、脊柱注入。

* **P2 槽位角色分工**：`NarrationText.role`；全片 8 槽改为「身份与目标 → 压力 → 交易 → 反转 → 后果 → 推进 → 悬念 → 收尾引导」，少槽时保留「压力→后果→悬念」骨架；`build_plan` 接收 spine 并在 `_finish` 落库；文案 prompt 只多脊柱事实块与当前槽 role，不增加句式约束。

* **P3 全局规则语义去重**：删掉生成侧与 role/spine 重复的句子（全片「评分看什么」、自检的复述检查、逐槽卡的收尾/开场重复、底座「短句为主」）；`RULE_TEXTS` 保留给 audit 当兜底；`prompt.copywriter_system`、`prompt.scriptwriter_fundamentals`、`prompt.flow_system` 与 12 张渲染快照同步。

* **P4 重写只修局部**：`_rewrite_target_ids` 把缺口落成槽位 id（目标→身份槽、悬念→悬念/倒二槽、卡点→原句所在槽，最多 3 槽），已接入 `_rewrite_copy_until_retellable`；`write_plan_copy(target_ids=...)` 只验收并替换目标槽，其余槽作为「上下文，不要重写」保留。一处也定位不到时只记日志并保留原稿（回选题），不付重写费。真实基线第八批验证：交叉「黑卡夺婚」首轮 5 处卡点，定向重写 3 槽后终稿通过。

* **第四批真实基线**：job `9a4468441ba7403faead7a6388f39138`，run `data/eval/tmp_baseline4/eval/runs/20261130_122458/`，临时库 `data/eval/tmp_baseline4/data.db`。首轮 6/6、终稿 6/6、零重写、硬违反 0/6、`defects_json` 全空；总 token 158,480，单方案 26,413。全片 3/3（61,904）、交叉 3/3（96,576）。六条 `answers` 均给出主角/目标/交易/未决动作；此前失败的「黑卡夺婚」首轮通过，脊柱与交易/反转均落进槽位。单批达标，连续 3 批稳定性未验证。

* **第五批**：job `bfee3f25c1a54de39461c7b60eb54d90`，run `20261130_140054`。请求 6 条、产出 5 条：交叉「至尊黑卡夺婚」被字符预算拦下（`cross-1` 59/54 字、`cross-2` 92/72 字），未进入复述。产出 5 条首轮/终稿 5/5，总 token 130,782（26,156/条）。

* **第六批**：job `28b1712b90e8455a84410184a23387eb`，run `20261130_141115`。请求 6 条、产出 5 条：交叉「黑卡夺婚礼」与「堵门红包六千六」取材重叠 65%（上限 60%），按 §4.3 主动不出。产出 5 条首轮/终稿 5/5，总 token 131,574（26,315/条）。

* **连续三批合计**：请求 18 / 产出 16，按产出 16/16 首轮与终稿通过；按请求 16/18，每批 ≥5/6。17 次复述全部通过，`answers.goal` 与 `answers.unresolved` 均无缺失；硬违反与 `defects_json` 全空；总 token 420,836，每产出方案 26,302。验收线（首轮 ≥4/6、终稿 ≥5/6、目标缺失 ≤1/6、单方案 ≤30k）三批均达到。两条未出片分别是字符预算与取材重叠，不是复述失败。


* **验证**：`tests/engines/narration`、`tests/engines/analysis`、`tests/api/test_plan_variants.py`、`tests/api/test_prompts.py`、`tests/tools/test_export_skill.py` 全绿；`ruff check dramaclip tests` 通过。全量 `pytest --ignore=tests/eval` 本轮已全绿（此前两条行帽欠账已随行数回落消失）。

## 8. 优先级两项与第七、第八批（2026-11-30）

* **交叉槽预算前移成硬合同**：`copywriter._slot_block` 槽头输出「本槽硬上限 {char_budget} 字，写超整条作废」；`_sanitize` 仍按 `min(全局帽, char_budget)` 逐槽验收。新增 `test_prompt_states_the_hard_char_budget`。真实效果：第七批交叉首次 57/54 字被拒后内部重试通过，整条没有像第五批那样掉。

* **取材重叠前移到成稿前**：`plan_runner._reject_overlap(plan, accepted)` 接收 `(标签, PlanData)` 列表，在逐槽 `build_plan` 后、`write_plan_copy` 前判 Jaccard；剧本驱动模式在剧本 plan 出来、`_retell_gate` 前判。成稿后的重叠 raise 删除，`worst` 仍用于 `plans_repo.create(..., overlap_max=...)`。`test_overlap_gate_runs_before_copy_for_slot_modes` 断言 `copy_calls == 1`。

* **P4 真实接线**：`_rewrite_target_ids(plan, report)` 按 `goal_gap` / `suspense_gap` / `confusions[].quote` 定位槽位，目标缺失回落身份槽、悬念缺失回落悬念/倒二槽，最多 3 槽；`_rewrite_copy_until_retellable` 把 `target_ids` 传给 `write_plan_copy`，一处也定位不到时只记日志并保留原稿。`test_rewrite_loop.py` 新增三条定位用例（原句定位并封顶 3 槽、目标缺失回落身份槽、全不可定位返回空表）。

* **第七批**：job `08f431d49a8a4ae6b3763d6edf8766af`，run `20261130_153348`。请求 6 / 产出 6；首轮 5/6、终稿 6/6；重写 1 条通过；总 128,142，按产出 21,357。全稿重写那条 44,249（P4 尚未接线）。

* **第八批**：job `b5dafb577390486484627aba9db506cf`，run `20261130_154911`。请求 6 / 产出 6；首轮 5/6、终稿 6/6；重写 1 条通过；总 129,983，按产出 21,664。定向重写 `cross-1/3/5` 后通过，重写 37,298。

* **结论**：两批首轮 ≥4/6、终稿 ≥5/6、目标缺失 0、平均单方案 21.5k；**单条 ≤30k 被重写方案破了**（44,249 / 37,298）。硬预算保住了出片率（6/6 无掉条），重叠前移目前只有单元证据，P4 把重写从 44k 压到 37k、但尚未进 30k。下一步先查重写调用为何仍有 4 次往返，再把输出契约收紧到只回目标槽。

## 9. 调研后的两处优化与第九批（2026-11-30）

* **交叉槽补角色**：`modes_w5._cross_slots` 复用 `modes_w8` 的 `_slot_roles` / `_ROLE_BRIEFS`，首槽定人定目标、中段压力/反转/后果/悬念、末槽收尾；CTA 保留原三段式 brief，不叠同义职责。`build_cross` 函数行帽保持 134，helper 在模块级。
* **局部重写只回目标槽**：`copywriter._structure_prompt(mode, partial=True)` 把任务句改成「只写标记『重写本槽』的槽位，其余不要出现在输出里」，硬约束改成「只输出标记槽位，一个不少、一个不多」；覆盖 system 时也追加同一句。新增测试断言 partial prompt 不含「为每个槽位各写一条」。
* **第九批**：job `7e278fe700da4a859415f9507ca85089`，run `20261130_161811`。请求 6 / 产出 6，**首轮 6/6、终稿 6/6、零重写**；总 128,937（21,489/条），全片 3/3（47,672）、交叉 3/3（81,265）。交叉六槽落库角色完整。单条最高 38,099（`cross-1` 22 字 > 21 预算触发一次重试，不是重写全稿）。
* **调研映射**：Dramatron/HOLLMWOOD 的分层写作与 Writer/Editor 分工对应现有角度→脊柱→plan→copy→复述；Showrunner/CineCrew 的持久角色状态与显式 IR 对应 `TimelineSegment + NarrationText`；DramaClaw/Rexgent 的叙事图留作下一步；shuohao-skills 的确定性质量门对应 line budget / copy audit / retell gate。可见报告第 13 节。

## 10. 叙事合同结构化与第十批（2026-11-30）

* **单一角色真相源**：新增 `dramaclip/engines/narration/story_contract.py`。`ROLE_BRIEFS` / `MIDDLE_ROLES` / `roles_for(mode, count)` / `bind_contract(plan, spine)` 全部从 `modes_w8`、`modes_w5` 抽出；两个模式不再各存一份角色表。
* **`NarrationText.fact`**：每槽绑定一条来自 `StorySpine` 的已核实事实（身份→主角+目标、压力→对手、交易→交易、反转→反转、悬念→悬念）。文案 prompt 新增「本槽事实」一行，不再让模型从全局脊柱里自己分配。
* **全模式绑定**：`pipeline._finish` 统一调用 `bind_contract`（`mode` 驱动角色序列，已有 role/fact 不覆盖）。`intro_narration` / `ultra_short_hook` 两槽固定「开场钩子 → 收尾引导」；`dialogue_narration` 不走 `_finish`，本轮明确留在边界外。
* **`StorySpine.cast`**：选题期输出人物统一称呼；`_validate_spine` 要求至少 2 人、每个名字必须能在转写里命中，防止模型给角色起新名；文案 prompt 注入人物表。
* **第十批**：job `5c169e39724b46e2b5b54cdad874e963`，run `20261130_165535`。请求 6 / 产出 6；首轮 6/6、终稿 6/6、零重写；总 115,814（19,302/条），全片 3/3（50,840）、交叉 3/3（64,974）；单条最高 14,385，全部低于 30k。对比第九批总 128,937→115,814。
* **测试**：新增 `tests/engines/narration/test_story_contract.py`（全片 8 槽事实、intro 钩子/CTA、幂等不覆盖、10 槽无越界）；`test_angles.py` 增人物表验证；`test_copywriter.py` 断言人物表与本槽事实进 prompt；prompt fixture 已更新。全量 `pytest --ignore=tests/eval` 通过，ruff 干净。

## 11. 全链精简与第十一批（2026-11-30）

* **删掉策略卡死链路**：`diversity.strategy_queue` / `STRATEGY_CARDS` / `_card_hint` / `copywriter.build_copy_request(variant_hint, past_copies)` 从未被提示词消费，整条删除；`_plan_one` 不再接 `variant_hint/next_hint`，`write_plan_copy` 只保留参与 prompt 与验收的参数。`test_diversity.py` 删对应策略队列用例。
* **重叠闸门单一实现**：`_reject_overlap` 不再复制最大重叠遍历，直接调 `_worst_overlap`；`_plan_one.accepted_plans` 类型改为 `list[tuple[_Variant, PlanData]]`。
* **`bind_contract` 脊柱回退**：省略 `spine` 时取 `plan.spine`，避免事实整段空掉；新增 `test_bind_uses_plan_spine_when_argument_omitted`。
* **文案提示词整理**：`write_plan_copy` 复用 `_line_cap_of`；`_structure_prompt` 去多余缩进空行，语义不变。
* **第十一批**：job `441f83cc49694607a9ebef1e254c5e05`，run `20261130_173320`。6/6、首轮 6/6、终稿 6/6、零重写；总 104,505（17,417/条），全片 51,779、交叉 52,726；单条最高 13,792。对比第十批 115,814→104,505，正文 token 基本持平（62,117→62,017）。
* **验证**：全量 `pytest --ignore=tests/eval` 通过，`ruff check dramaclip tests` 通过。



