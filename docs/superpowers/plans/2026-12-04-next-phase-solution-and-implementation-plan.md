# DramaClip 下一阶段方案与实施计划

> 日期：2026-12-04　｜　基线：`main` @ 工作树（HEAD `6143e980`，v0.2.7）
> 定位：本文件是**决策与排期层**，回答"接下来做什么、按什么顺序、怎么验收"。
> 单一真相源：整改细节以 `docs/superpowers/plans/2026-11-29-remediation-priority-roadmap.md`（R0–R5）为准；模块拆分/写模型以 `docs/2026-12-03-工程演进路线图-v2.md` 为准；竞品差距以 `docs/research/2026-11-09-competitor-refresh.md` 与本轮 `DramaClip-项目分析与竞品调研-2026-12-04.md` 为准。本文件只做编排，不替代上述清单。
> 边界：只规划，未实施；不调用付费云端模型、不发布、不推送、不打 tag。

---

## 0. 一页结论（推荐路线）

把下一阶段拆成**五条轨道 + 四个里程碑**（A→B→C→D 为主线，E 与主线并行）：

| 轨道 | 目标 | 与既有清单的关系 | 建议周期 |
|---|---|---|---|
| **A · 发布止损** | 写操作可用、真值可信、缓存/回滚/发布绿灯真实 | = R0（沿用，不再改口径） | 第 1–2 周 |
| **B · 质量闭环** | 把"质量"从通过/失败升级为可量化、可对照、可回流的分数 | 新增（借 AutoClip/HotClip 形态） | 第 3–5 周 |
| **C · 差异化护城河** | 把跨集叙事 / 复述质检 / K 条方案的纵深做成闭环 | 新增（借 v2/motlab/HotClip 形态） | 第 4–8 周 |
| **D · 产能与生态** | 生产链无人值守 + 听感/节奏增强 | = R5-4/R5-6 扩展 | 第 8–12 周 |
| **E · Agent Skills 生态与分发** | 把自家 3 个 skill 变可分发、双端可用、契约可信 | 新增（2026-12-04） | 第 2–4 周（可与 A/B 并行） |

**第一切片（做完即可判定"下一版能不能发"）**：`R0-1 → R0-4 → R0-5 → R0-6 → R0-7 → R0-8`。这六项互不依赖、不碰提示词内容决策，全部做完 ≈ 8–12 人日。

**为什么不是先做功能**：项目已完成"功能能不能跑通"，当前最大风险是**"代码能力 ≠ 已提交能力"**与**运行时真值/缓存/回滚不可信**。在读数不可信的前提下继续加护城河或产能，等于把质量判断建立在假绿灯上。

---

## 1. 动手前的基线对齐（0.5 天）

任何一个波次开始前必须重做，不能把本文件当现状检测器：

- [x] `git status` / `git log --oneline -20`：确认 HEAD、脏树范围、并行改动文件（尤其 `flows/analysis_job.py`、`api/narration.py`、`llm_trace.py`、`infra/storage/repos/plans.py`、`docs/service/02-引擎设计.md`）。→ **2026-12-04 已做**：HEAD `467a6060`（计划基线 `6143e980` 后新增 2 提交，均为 narration 功能：选题重试带失败原因、三芯片多选目标——不影响 A 轨道前提，但 narration 主线仍在动，A 轨道提交需协调并行边界）；脏树 36 文件（15 M + 21 ??），"代码能力 ≠ 已提交能力"风险判断仍成立。
- [x] 复跑门禁，记录**真实**结果（不接受"应该绿"）。→ **2026-12-04 `test:core` 结果：5/6 绿**（frontend lint ✓ / typecheck ✓ / core tests ✓ / service ruff ✓ / service core tests ✓），唯一红门 `service mypy`：`paraformer.py:139 no-redef`（两分支变量名撞车 + 第二次带注解，两分支无数据流共享）。
- [x] 记录门禁基线快照（工作树内容摘要），后续每刀对照。→ **开门动作已做**：131 行分支解构改名 `whole_segments/whole_spans/whole_embeddings`（零行为变化，该分支立即 return），mypy 恢复 231 文件全绿；`tests/engines/analysis/` 207 passed。当前门禁 **6/6 绿**。
- [ ] 冻结本阶段**不做**清单（见 §12）。→ **待用户确认后冻结**。

> 注：2026-11-30 复核时门禁并非全绿（ruff 因新增未提交测试 F821 失败；桌面 vitest 1 failed 来自旧报告扫描）。**先把红门变绿或明确豁免，再动业务代码。**

---

## 2. 轨道 A · 发布止损（第 1–2 周）

沿用 R0 八项，**只调整排期与并行边界**。每项完成定义见 R0 文件 §11。

### 前置 A0 · 并发止血（2026-12-05 已完成，用户报告「检查遇到 RPC 错误，怀疑并发」）

**根因（源码核实，非推测）**：「重新检测」一次并发 3 个 RPC（`system.health` / `models.runtime_status` / `models.local_runtime_status`），**三者全在 `EXPLICIT_LIGHT_QUERIES`**，即全部挤进当时只有 **2 个 worker** 的 `query_executor`——第 3 个必然排队；叠加首屏 `Promise.all` + 5s 轮询，排队等到客户端 30s 预算超时。次因：`machine.specs(force)` 在 `_LOCK` 内跑探测（全进程串行）、`gpu.snapshot(force)` 先清缓存（探测失败则永久待定）、`ThreadPoolExecutor` 队列无界（池满静默排队）。

> ⚠️ 关键认知（用户指出）：**单加 worker 治不了根**。并发问题本质是「共享资源只有一份」；修复顺序必须是 **削峰 → 拆锁 → 扩容（配背压）**，扩容只做小幅且必须有界。

| 任务 | 做法 | 关键落点 | 状态 |
|---|---|---|---|
| **A0-1** | 排队时长打点（submit→start 与执行分开记，>0.5s 即池饥饿信号） | `service_app.py` | ✅ 已完成 |
| **A0-2** | 削峰：同键并发合流 `SingleFlight`（只对 `EXPLICIT_LIGHT_QUERIES`，写方法绝不进） | `infra/single_flight.py`（新）、`service_app.py` | ✅ 已完成 |
| **A0-3** | 拆锁：`machine.specs` 探测移出 `_LOCK`、失败保留旧缓存；`gpu.snapshot(force)` 不清缓存（修空洞） | `infra/machine.py`、`infra/gpu.py` | ✅ 已完成 |
| **A0-4** | 聚合：`system.recheck` 一次取三份（分源容错，环境探针失败只降该份为 null） | `api/system.py`、`protocol/schemas/system.json`、`protocol/ts`、`client.ts`、`MachinePanel.tsx` | ✅ 已完成 |
| **A0-5** | 背压：`BoundedSemaphore` 配额满即回 `-32090` busy（请求未执行、可重试）；只读池 2→3 worker；前端对 `[-32090]` 退避重试 2 次 | `service_app.py`、`transport/rpc.py`、`protocol/schemas/common.json`、`client.ts` | ✅ 已完成 |

**A0 验收证据（2026-12-05）**：`npm run test:core` **6/6 全绿**（frontend lint/typecheck/core tests + service ruff/mypy/core tests；mypy 231→232 源文件无错）。新增测试：`test_single_flight.py`(4)、`test_service_app_singleflight.py`(3)、`test_probe_locks.py`(6)、`test_system_recheck.py`(4)、`test_service_app_backpressure.py`(3)、`rpcBusyRetry.test.ts`(4)；`MachinePanelEnv.test.tsx`(23) 改 mock 层委托保持全过。契约三端同步（Router.method_names == schemas x-methods，含 `system.recheck`）。

> 备注：完整 `test:core` 在前两次运行中「frontend core tests」偶发失败，单独跑与第三次完整跑均 102/102 通过，判为多进程并发抢资源的偶发，非代码回归。

### A 波次任务卡（摘要，细节读 R0）

> **A1 完成记录（2026-12-05）**：① 真实 Router 集成证据：新增 `tests/test_service_app_write_evidence.py`，三个历史事故写方法（`jobs.clear_finished` / `models.download` / `export.import_settlement_csv`）经真实 `_on_message → 执行池 → build_router → 临时文件 DB` 全链验证：响应无 error、副作用从**独立新连接**读回、执行期间只读连接零写语句。**顺带抓到真缺陷：`JobStore.clear_finished` 缺 commit**（DELETE 挂在未提交事务里，独立连接不可见、重启即回滚，且占住写锁归属）——已修，这正是“单测用写连接自查永远发现不了”的那类缺口。② force download 先建后换：旧资产改名退位（复用 importer `_retire` 机制，同盘 rename 原子），成功才处置暂存与登记，失败/取消/被清扫一律还原；库外登记退位阶段零账面动作。新增 5 个 force 用例（进行中不删/失败还原/取消还原/成功换新/登记口径），顺带修掉 `_watch` 闭包 `retired` 未初始化的 NameError。回归：下载建在 running、串行闸、磁盘闸既有 11 用例全绿。验证：相关 77 测试全过，service 全量 2835 passed；门禁中的红门（ruff/mypy/lint）均来自**并行 speaker identity 主线的在途改动**（`speaker_identity_flow.py` 等），非 A1 引入。
| 任务 | 一句话目标 | 关键落点 | 估时 | 依赖 |
|---|---|---|---|---|
| **A1 = R0-1** | 真实 Router 写入有集成证据；force download 先建后换、不先删旧资产 | `service_app.py`、`api/models.py`、`downloads`、`importer.py` | 2–3d | 无 | **✅ 2026-12-05 完成，见下** |
| **A2 = R0-4** | 模型导入全路径回滚（verify false / 新 child / restore 失败） | `infra/model_manager/importer.py` | 1–2d | A1（同文件串行） |
| **A3 = R0-5** | 运行时下载强制 SHA256/签名校验，缺校验显式失败 | 下载/`fetch.py` | 1–2d | 无 |
| **A4 = R0-6** | Windows CI 关键矩阵 + release 依赖完整 CI + unknown 退 1 | `.github/workflows`、`quality_eval.py` | 2–3d | 无 |
| **A5 = R0-7** | 许可门：缺结论的模型阻止发布 | `docs/model_licenses.md`、发布流程 | 0.5–1d | 无 |
| **A6 = R0-8** | narration 导出 TTS 缓存身份补 key/model/device | `engines/narration/synthesis.py` | 1d | 无 |
| **A7 = R0-2** | ASR 旧 worker 退役契约 `close()` | `engines/analysis/runtime.py` | 1–2d | 无 |
| **A8 = R0-3** | README 隐私话术去绝对化 + 云端外发告知 | `README.md`、云端引擎 UI | 1d | 无 |

### A 放行条件（里程碑 M1「可发布」）

> **✅ M1 判定（2026-12-13:10 复核）：三条全部达成，A 轨道收口。**
> - R0-1（本会话）+ R0-2~R0-8（并行会话同日完成）八项全部有可复核证据：集成证据测试、close 契约、README/关于页话术、导入回滚（ImportRollbackError）、require_sha256 fail-closed、release needs:ci + 许可门入 CI、cache_identity 统一——逐项抽查属实；
> - `npm run test:core` **7/7 全绿**（含 service 全量 2835 passed）；
> - 许可门已挂进 CI 与 release，发布前自动拦截。
> - **后续 A 轨道不再排期**；遗留待办仅“未提交工作树的提交编排”（见 §13）。

- 真实 Router 写入、引擎切换、回滚、内容校验、缓存身份、严格 CI/release 门**全部有可复核证据**；
- 门禁全绿或豁免项有书面理由；
- A5 许可门在发布前通过。

**可并行：** A1、A3、A4、A5、A6、A7、A8；**同文件串行：** A1 → A2。

---

## 3. 轨道 B · 质量闭环与可测（第 3–5 周）

**问题**：现在质量证据是"6 条 smoke"，且门禁多为通过/失败，没有"分数漂移"；无法判断一次提示词/模型改动是变好还是只改了字。

**方案**：不先加功能，先把"我们到底证明了什么"写清楚，并建立客观读数。

### B1 · 评测分层与 run 元数据（借 AutoClip 方法论）
> **✅ 2026-12-05 完成**：`tools/eval_plan.py run` 批结束自动写 `run.json`（tier/prompt_hash/input_hash/sample_size/tokens/pass@1/missing）；baseline/claim 入口硬校验（单拒单裁、claim 必附证据）；三档定义与历史批次解读口径落在 `docs/research/2026-12-05-eval-tier-definitions.md`；历史批次 20261129_161503 已按新 schema 补录（不可回填项如实进 missing，不编造）。验证：新增 5 测试 + ruff/mypy/门禁 7/7 全绿。
- 给现有 `runs/*.json` 补字段：`model / prompt_hash / input_hash / sample_size / cost / pass@1 / missing`。
- 三档定义并写进文档：
  - **smoke**：6 条，验链路与成本，**不下质量结论**；
  - **baseline**：固定项目、固定模型、固定 prompt hash、≥18 条，才允许横向比较；
  - **claim**：跨项目/跨题材重复出现，才写成"规律"。
- 把历史第六~十一批统一改标为 `smoke`，不再用"基线"暗示结论。
- **验收**：任一 run 可回答"用了什么模型、什么 prompt、多少样本、花了多少、缺什么"。
- **估时**：1–2d。**落点**：评测脚本 + `docs/research/`。

### B2 · 冻结同口径 M0 基线（= R5-0，提前到 B）
> **✅ 2026-12-05 首批完成（用户授权直跑）**：deepseek-flash 双裁三批 n=18 方案，prompt/input hash 三批一致（可比性成立）；复述通过率裁1 88.9% / 严格双裁 72.2%，单方案 token 均值 24,999；硬违反 0 落库、无失败方案。汇总 `data/eval/baseline/summary.json`（tier=baseline，附三批 run 证据）+ 报告 `docs/research/2026-12-05-m0-baseline-single-drama.md`。口径偏离如实记录：单剧（库内仅一部 done=15）；eval_plan 补了评测态密钥装配（attach→config.load 同生产链）与预合成关闭。待办：第二部剧入库后补跑；overlap_max 跨批逐位同值疑点待查。
- 固定两部剧各 10 集、两个核心模式、K=3；冻结 rubric、裁判模型、样本与呈现顺序；只用生产 `script_driver`。
- 重复多批，记录硬违反率、单方案 token、复述通过率、失败阶段、重写触发率。
- **验收**：输出可复核原始 trace/汇总路径；第四批 6/6 只作单批信号，不与旧 rubric 结果直接比较。
- **估时**：2–3d（含重复批次与整合）。**前提**：付费调用需先授权。

### B3 · 质量黄金集量化（= R5-5 提前，借 HotClip `quality:eval` 形态）
- 固定样本跑 **CER / 词界中位与 P95 误差 / 选段 recall@k**；换模型或阈值先看漂移。
- 进 CI 或明确的人工门；先出趋势，不设 fail-under。
- **验收**：CAM++/paraformer/Qwen3-VL 任一换型都有分数对照。
- **估时**：2–3d。**依赖**：R3-4（设备真值）可后置，先做 CER/词界。

### B4 · 结构连续性软诊断（借 NarratoAI“校验先行”）
> **✅ 2026-12-05 完成**：新增 `service/dramaclip/engines/narration/structure_continuity.py`——`structure_continuity_findings(timeline)` 纯函数，产出三条软诊断（`STRUCT_ORIGINAL_RUN` 连续≥3段原声无旁白 / `STRUCT_CROSS_EPISODE_BRIDGE` 跨集切换前后都是原声 / `STRUCT_COLD_OPEN` 第一段非旁白钩子），全部 soft + needs_human、不拦截、不进生成 prompt。验证：新增 7 测试全过，ruff/mypy 全绿。
- 只加**软诊断**、不进生成 prompt、不拦截：`structure.original_run`（连续 3 段以上原声无旁白）、`structure.cross_episode_bridge`（跨集切换前后都是原声）、`structure.cold_open`（第一段不是旁白钩子，仅解说类模式）。
- **验收**：剧本驱动链路能暴露真实样本，再决定是否升格硬门禁。
- **估时**：1d。

### B5 · 出片后视频级自检（只读，借 HotClip）
- 检测黑屏 / 长静音 / 冻结帧 / 半词切点 / 时长/响度，写三态回执（达标/不达标/未知）。
- **只做只读检测**，自修复缓行。
- **验收**：与两级吸附互补，半词切点能被检出。
- **估时**：2–3d。

### B 放行条件（里程碑 M2「质量可测」）
- 任一质量结论都能指回 run 元数据；有可重复的同口径基线；黄金集进入门禁。

---

## 4. 轨道 C · 差异化护城河（第 4–8 周）

**问题**：DramaClip 的差异化（跨集叙事 + K 条卖点互异 + 复述质检 + 角色真名）目前是"单机版、不可追溯、不回流"，价值没被闭环兑现。

### C1 · 方案版本血缘 + 产物内容寻址（借 v2）
- 加列：`parent_plan_id`、`change_note`、`prompt_trace_id`；产物按内容哈希登记，`audio_path` 路径一变不失"这一版用的哪条音"。
- **验收**：任一重掷方案能指回父方案，父方案字节不变；能列出改动的槽位/事实/文案差异。
- **估时**：2–3d。**落点**：`narration_plans`、`plan_runner` 重掷路径、`infra/storage/repos/plans.py`。

### C2 · 结构化审片批注 + 定向重写联动（借 motlab / v2）
- 新表：`plan_id + slot_id + start/end + text + status`；批注落槽位与时间窗。
- 重掷读批注生成 `target_ids`，只重写被点名槽（复用现有"至多 3 句"定向重写）。
- **验收**：每条批注能定位到方案/槽位/时间窗；重掷只重写被点名槽，不整稿重生成。
- **估时**：3–4d。**依赖**：C1。

### C3 · 发布反馈对账 + 本地 A/B 实验中心（借 HotClip，最高价值）
- 每条成片登记稳定内容 ID；一键生成待回填 CSV；导入播放/互动后按 ID 或唯一标题**保守对账**（未匹配/歧义行明确列出）。
- 一片多版自动按候选/批次/平台建对照组；只比较同平台、72h 内、每版 ≥500 播放且数据齐全的版本，输出四态（等待/证据不足/差异不明显/方向性领先）。
- 表现规律回流下一轮选段。
- **验收**：K 条互异方案从"手录三项"升级为统计闭环；不作单变量因果承诺。
- **估时**：4–5d。**落点**：`export` 报告 + 回流表 + 前端作品详情。

### C4 · 发布侧合规与摩擦（借 HotClip，走业主裁决）
- 逐平台发布包（封面按平台重裁、文案按上限适配）；字幕安全区预览（多平台遮罩）；**隐式 AIGC 元数据标识**（与显式标注并存，是否默认开启走业主裁决）。
- **验收**：标题超限/封面画幅被自动适配并写进 manifest；字幕不被平台 UI 吃掉。
- **估时**：3–5d（平台规则表需持续维护）。

### C 放行条件（里程碑 M3「护城河闭环」）
- 重掷可追溯、批注可执行、A/B 有统计口径、发布物料按平台适配。

---

## 5. 轨道 D · 产能与生态（第 8–12 周）

### D1 · 生产链无人值守接口（= R5-6，依赖 E0）
- 复用现有 JSON-RPC 服务层包一层 **Headless CLI / MCP Server**；目录监听可后置。
- 契约前置由轨道 E 的 **E0（Agent `produce_chain` 契约求真，= R2-5）** 提供——无人值守与 skill 分发共用同一前置，只修一处。
- **验收**：脚本/Agent 可驱动"分析→编排→出片"整链；数据边界按真实实现表述，不写绝对承诺。
- **估时**：4–6d。
- Skill 侧的分发与双端验证见**轨道 E**（单一真相源）。

### D2 · 气口跳剪（三重门）
- 无词 + 声学静默 + 本地 VAD 三重门防误删；词间空隙仍有人声不剪；剪辑后字幕/混音时间轴重映射。
- ⚠️ 只作用于旁白/原声停顿，**不得侵入台词保护区**；默认保守、剪了什么逐条写回执。
- **估时**：4–6d（含时间轴重映射）。

### D3 · 逐字字幕动画 + TTS 停顿标签（= R5-4）
- ASS 逐字 override + 可选弹跳弹簧动画；TTS 原生 `[pause: 2s]` 停顿标签。
- **依赖**：R2-6、R3-4。**验收**：真机听感与逐字同步；失败不出片或降级可见。
- **估时**：3–4d。

### D4 · 引擎中心可靠性（= R1-5 / R2-6 / R3-4 的可选延伸）
- TTS 能力声明统一（`sample_rate / supports_cloning / speed_control / is_available`）、硬编试编码 + 运行时回退、SenseVoice 字级时间戳或明确标记。
- 已散落在 R1/R2/R3，按原口径执行，不另开语义。

---

## 6. 轨道 E · Agent Skills 生态与分发（第 2–4 周，可与 A/B 并行）

**问题**：项目自带 3 个 skill（`dramaclip-agent` / `dramaclip-narration` / `dramaclip-produce`），结构已达行业最佳实践（单一真相源、自动导出、测试拦截），但**生态里搜不到**；且 `produce_chain` 名实不符（R2-5）会直接暴露在 skill 使用面。生态供给已爆发（70+ 平台、约百万技能），窗口期有限。

**方案**：把 skill 从"仓库里的文件"升级为"可分发、双端可用、契约可信"的生态入口。成本极低（约 3–4 人日），但需先补契约。

### E0 · Agent `produce_chain` 契约求真（= R2-5，从 R2 波次提前）
- 新项目/半完成/已完成三类契约明确；要嘛等分析终态再规划，要嘛明确返回"分析已启动，完成后重试"；不得暗示 export 已执行。
- **E1 / D1 的共同前置**，只修一处，避免两个轨道各修一遍。
- **估时**：1–2d。

### E1 · skill 文案与契约对齐
- `dramaclip-produce` 的"一条龙跑完"表述随 E0 收紧；三个 skill 与真实端点逐一核对。
- **验收**：按 skill 指引跑一次，产出与描述一致（含"分析未完不出片"的明确提示）。
- **估时**：0.5d。**依赖**：E0。

### E2 · 规范化（六字段 + 跨客户端落位）
- frontmatter 只用规范六字段（`name`/`description`/`license`/`compatibility`/`metadata`/`allowed-tools`）；产品专属扩展留外。
- 放 `.agents/skills/` 共享副本（Codex 直接扫）；Claude Code 侧 `symlink` 到 `.claude/skills` 或 `~/.claude/skills`；`skills-ref validate` 过一遍。
- **估时**：0.5–1d。**无依赖，可最先做**。
- **状态（2026-12-04 已落地）**：三个 SKILL.md frontmatter 补齐 `license`/`compatibility`/`metadata`（仅规范字段，字段校验全 PASS）；新增 `scripts/setup_agent_skills.mjs` 以 junction 落位 `.agents/skills/` 与 `.claude/skills/`（幂等 + `--check`，`.gitignore` 已忽略防 git 双份入库，穿透读取与源一致）；既有 `test_export_skill.py` 守卫全绿。`skills-ref validate` 与真机双端发现归 **E3**（需真实宿主，待验证）。

### E3 · 双端发现与执行验证
- Claude Code 与 Codex 各发现一次并执行一次（加载、按描述触发、跑通）；记录宿主版本。
- **估时**：0.5–1d。**依赖**：E2。

### E4 · 分发
- 发 skills.sh（外部用户 `npx skills add` 一行装）；申请 SkillsMP / Pencil0 收录；README 补 skill 安装入口。
- **验收**：外部用户能从 skills.sh 一行安装；索引页可查到。
- **估时**：0.5–1d。**依赖**：E0 + E1 + E2。

### E5 · skill 侧安全与边界
- 密钥不进 skill 目录；带脚本的 skill 按"当依赖审查"口径写最小权限；数据边界告知话术（本地/云端外发类别）写进 skill。
- **验收**：skill 目录无密钥、无绝对化数据话术；文案真值扫描通过。
- **估时**：0.5d。

**放行条件（M-E「skill 可分发」）**：3 个 skill 规范化为六字段、Claude Code 与 Codex 双端可发现可执行、外部可一行安装；skill 描述与真实契约一致。

---

## 7. 排期与里程碑

假设 1 名主力开发、按上面的估时（人日）：

| 周 | 轨道 A | 轨道 B | 轨道 C | 轨道 D | 轨道 E | 里程碑 |
|---|---|---|---|---|---|---|
| W1 | A1 A3 A4 A5 A6 A7 A8 | — | — | — | E2 | — |
| W2 | A2（收尾） | B1 | — | — | E0 E3 | **M1 可发布** |
| W3 | — | B2 | — | — | E1 | — |
| W4 | — | B3 B4 | C1 | — | E4 E5 | **M-E skill 可分发** |
| W5 | — | B5 | C2 | — | — | **M2 质量可测** |
| W6 | — | — | C3 | — | — | — |
| W7 | — | — | C3 C4 | — | — | — |
| W8 | — | — | C4 | D1 | — | **M3 护城河闭环** |
| W9–W10 | — | — | — | D1 D2 | — | — |
| W11–W12 | — | — | — | D3 D4 | — | **M4 产能与生态** |

> 节奏可压缩：若只保核心，**W1–W5 是底线**（M1+M2），M3/M4 可延后或按实测瓶颈选择性启动。轨道 C 的 C3（A/B 闭环）是"低成本高确定性"里回报最高的一项，建议不要砍。轨道 E 成本最低（约 3–4 人日）且窗口期敏感——E2 建议 W1 就启动（不依赖任何前序），E0 可随 A 的节奏在 W2 一起做掉。

---

## 8. 依赖与并行边界

```
A1 ─→ A2        A3  A4  A5  A6  A7  A8     （A 内部：A1→A2 同文件串行，其余并行）

A ──→ B1 ──→ B2 ──→ B3/B4 ──→ B5
                 └─（B2 需付费授权）

B ──→ C1 ──→ C2
      └─→ C3 ──→ C4        （C3 依赖内容 ID 贯穿导出报告）

E2 ──→ E3
E0（=R2-5）──→ E1 ──→ E4
E0 ──→ D1                 （无人值守与 skill 分发共用 E0 前置）

R2-6 + R3-4 ─→ D3
```

**E 与主线并行**：E2 无前序（W1 即可起）；E0 与 A 波次同源（都是"运行时真值"），建议一并做掉；E1/E4 等 E0 完成后收口。E 与 A/B/C 无文件冲突（只动 `skills/`、`.agents/skills/`、README 的 skill 段、以及 `api/agent_gateway.py` 的契约）。

**协同禁区（R0 文件已列，务必遵守）**：`flows/analysis_job.py`（A7 只动 worker 生命周期）、`README.md`（A8 与文档真值只改相关 hunk）、`api/narration.py`/`variant_scoring.py`（等 prompt 线稳定）、`llm_trace.py`（等提交或拆 hunk）、`infra/storage/repos/plans.py`（等提交，与 C1 一起 review）、`narration/synthesis.py`（先确认无外来改动再改缓存身份）。

---

## 9. 验收与证明分层（防止自欺）

每个任务必须同时满足：

1. **先写失败测试再实现**；关键故障注入覆盖坏路径，不只 happy path。
2. 单测 / 类型检查 / lint / 完整回归通过；Windows 关键路径有真机或 CI 证据。
3. **真机 DoD 与单测绿灯分开记录**；未验证项明确写出，不用"应该"代替证据。
4. **三态纪律**：`unknown != ok`，检查失败不得记成通过；影响内容质量的降级一律失败不出片。
5. 同一含义只有一处真相源；新 RPC 必须同步 TS / JSON Schema / Python register 三处。
6. 提交前复查 `git status`/diff，只 stage 显式路径；提交后 `git show`/`git log` 核实。

**证据分档（写进评测报告）**：`smoke`（验链路，不下结论）→ `baseline`（可横向比较）→ `claim`（跨项目/跨题材复现才算规律）。每条记录至少含 `model / prompt_hash / input_hash / sample_size / cost / pass@1 / missing`。

---

## 10. 度量（本阶段结束时应能回答）

| 问题 | 目标读数 |
|---|---|
| 发布是否安全？ | R0 八项全部有可复核证据；门禁全绿或豁免有据 |
| 质量在变好还是变坏？ | 有冻结的同口径 baseline + 黄金集分数漂移 |
| 重掷有没有更优？ | 能指回父方案并列差异；A/B 有统计口径 |
| 长任务是否可恢复？ | 取消 1–2 秒退出、无残留、进度不倒退 |
| 无人值守能否成立？ | CLI/MCP 能驱动整链；契约与实现一致 |

---

## 11. 风险与回滚

| 风险 | 触发信号 | 处置 |
|---|---|---|
| 并行会话改同一文件 | `git status` 出现外来改动 | 停手或按 hunk 拆分，不覆盖、不宽 add |
| 质量改造引入回归 | 门禁转红 / 硬违反率上升 | 硬门禁数量只降不升；不达标即回退该项 |
| 付费评测失控 | token 成本超预算 | 评测前设预算硬顶，fail-closed |
| 拆分产生二次返工 | 打桩面失效 / 测试仍绿但没覆盖真实现 | 每刀只搬移与接口收口，不改 FFmpeg 参数语义 |
| 平台规则变化 | 发布包/安全区失效 | 规则表独立维护，失效可只更新表不动链路 |

---

## 12. 本阶段明确不做

不新增出片模式；不重写 FFmpeg 渲染引擎；不更换 Electron/React/SQLite；不跨界做画面生成；不做平台规避类卖点；不做授权存证；不做多语翻译；不做剪映草稿导出/EDL 时间线交接；不发布后端源码；手机端/web 端不在本阶段范围。

---

## 13. 下一步三个动作

1. **本周**：§1 基线对齐与 **A0 并发止血均已完成**（2026-12-05）；下一步从第一切片 `A1 → A2 → A3 → A4 → A5 → A6` 起，目标 M1；同时可并行启动 **E2**（skill 规范化，不依赖任何前序）。
2. **下周**：B1 评测分层落地（纯元数据，不改产品代码），随后 B2 冻结同口径基线（需付费授权）；E0（= R2-5 契约求真）随 A 的节奏一起做掉。
3. **再下周**：按 M2 结果决定 C1/C3 的启动——**若只投一项，投 C3（发布反馈对账 + 本地 A/B）**，它把 K 条卖点互异从"结构优势"变成"统计资产"。
4. **低成本并行项**：E0 修完后即可走 E1 → E3 → E4，把三个 skill 发到 skills.sh；这是本计划里"投入最小、窗口期最敏感"的一项，不要拖到 M4。
