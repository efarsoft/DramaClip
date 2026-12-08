# DramaClip 全项目深度分析与实施建议（2026-12-08）

> 对象：`D:\PersonProjects\DramaClip`（`dramaclip` 0.2.7，MIT）
> 方法：只读复核源码 / 文档 / Git 状态 / SQLite 实况，并实际运行当前门禁。
> 证据分级：**【实测】**＝本轮真跑或数据库只读查询；**【源码】**＝代码/文档可证；**【推断】**＝由代码与数据推得，未做真机逐页验证。
> 边界：本报告只做分析与建议，未改动业务代码、未提交、未推送、未发布。付费模型调用、真实出片均未发生。

---

## 0. 结论摘要（先看这 6 条）

1. **项目能力已过“能跑”阶段，当前最大风险是“能跑 ≠ 可交付、可解释、可复现”。** 主线 4 天提交 33 次、31,549 行新增，工作树同时压着 191 个文件的未提交改动（4,703 行新增、1,969 行删除）。代码产能远超评审与提交边界，这是当前第一风险。
2. **门禁实况是 5/8，不是全绿。**【实测】`npm run test:core`：前端 lint / typecheck / core tests、skill links、service core tests 通过；**文档引用、service ruff、service mypy 三项红**。而 CI 的 Windows 注释显示 12-08 之前 `doctor` 死在第一步、后面的文档门/ lint / typecheck 从未真正执行——**过去的“绿灯”含假**。
3. **产品链路的真问题是“中游数据塌陷”，不是模型不会写。**【实测】本机库 4 个项目、81 集、44 集已分析，但 `episode_analysis.characters` **44/44 全空**；说话人标签仍高度倾斜（角色A 841 / 角色B 164 / 角色C 11 / NONE 53）。这意味着下游解说文案没有可靠的“谁在说”的地基——这是观众三秒能看出的硬伤。
4. **生产链当前没有闭环证据。**【实测】本机库 `narration_plans = 0`、`export_jobs = 0`，即当前数据从未真正产出过一条成片；质量结论全部来自离线评测（baseline 35/36 复述通过、0 硬违反），**没有一条“真机端到端出片”的证据**。
5. **LLM 侧存在 JSON 解析失败与成本不可见的缺口。**【实测】`data/logs/llm/llm_angles_ultra_short_hook_1208_144039.json` 两次 attempt 均以 `LlmUnavailable` 收场，trace 里 `content len = 0`，失败时没有保留原始响应和 usage。这会让“选题失败”既无法复盘、也无法计费审计。
6. **下一步不是加功能，是“止血 → 补地基 → 立标准 → 再扩产能”。** 先让工作树可提交、门禁真绿、一条真实成片跑通；再补说话人装配与叙事自检；最后才做评测资产与生态分发。

---

## 1. 实际取证基线（本轮真跑）

### 1.1 版本、提交与工作树

| 项 | 实况 | 判读 |
|---|---|---|
| HEAD | `057a930c feat(narration): complete R5 quality remediation` | 主线最新提交 |
| 分支 | `main` 领先 `origin/main` 6 个提交 | 有未推送提交，发布不可追溯 |
| 并行分支 | `feat/correctness-wiring d390b037` | 存在并行开发线 |
| 近 4 天提交 | 12-04 起 33 个提交 | 迭代极快 |
| 窗口内代码变更 | 357 文件、+31,549 / −2,327 | 接近“每天一次大重构”的强度 |
| 当前工作树 | **244 条脏项**（191 个已跟踪改动 + 约 53 个未跟踪） | “代码能力 ≠ 已提交能力”仍成立 |
| 未提交 diff | 191 文件、**+4,703 / −1,969** | 足以构成一次中等版本的全部内容 |

**判读**：这不是“几个小改动没提交”，而是一整条“说话人映射 + 转写精修 + 模式退役”的未收口主线。它同时解释了为什么门禁会红——门禁跑的是“工作树内容”，不是“已提交的 057a930c”。

### 1.2 门禁实况（本轮 `npm run test:core`）

| 门 | 结果 | 细节 |
|---|---|---|
| frontend lint | ✅ | — |
| frontend typecheck | ✅ | — |
| frontend core tests | ✅ | 37.3s |
| agent skill links | ✅ | 2.6s |
| docs file references | ❌ | 5 处引用不存在 |
| service ruff | ❌ | 2 处 import 排序（`api/narration.py` 导入块） |
| service mypy | ❌ | 3–4 处（`infra/net.py` 私有属性 `_context` / `_check_hostname` / `_GLOBAL_DEFAULT_TIMEOUT`） |
| service core tests | ✅ | 206.9s，全过 |

失败原文（摘要）：

- docs：`docs/06-经验参数表.md:96` 指向 `tools/crop_wechat_group.py`，实际应在 `service/tools/`；`docs/2026-12-07-成片质量与说话人整体方案.md` 的 `tests/engines tests/api` 被当成路径，实际应为 `service/tests/...`。
- ruff：`I001 Import block is un-sorted or un-formatted` → `service/dramaclip/api/narration.py`。
- mypy：`service/dramaclip/infra/net.py:236` 的 `_NotingHTTPSHandler` 在 Python 3.12 下 `_context`、`_check_hostname` 属性不被识别，`_GLOBAL_DEFAULT_TIMEOUT` 同理——这是**网络守卫代码的类型脆弱点**，非本轮业务逻辑引入，但一直在红。

### 1.3 CI 的“假绿”问题

`.github/workflows/ci.yml` 12-08 的注释已经自证：

> “Windows runner 的管道默认 cp1252……`PYTHONUTF8:"1"`……（2026-12-08 实锤：doctor 死在本 job 第一步，后面的文档门 / lint / typecheck / test 在 CI 上从没被真正执行过）”

**结论**：在 12-08 之前，CI 的 Windows 前端管道没有真正执行过文档门与 lint；本地门禁才是有效信号。这条必须写进“发布前必须复核”的清单，不能再把历史 CI 绿灯当作证据。

### 1.4 数据实况（本机 `data/data.db`，只读）

| 指标 | 值 | 判读 |
|---|---|---|
| 项目 | 4 | 莞城那条街 / 全职妈妈的逆风翻盘 / 错位的全家福 / 绝境守护家人 |
| 集数 | 81 | — |
| 已分析 | 44（另有 27 预筛、**10 集分析中**） | 分析并非全量完成 |
| `episode_analysis` 行 | 44 | — |
| `characters` 非空 | **0 / 44（100% 空）** | 说话人装配未落地 |
| 说话人标签分布 | 角色A 841 / 角色B 164 / 角色C 11 / NONE 53 | 明显“一个角色吞掉大半” |
| `narration_plans` | **0** | 规划未沉淀 |
| `export_jobs` | **0** | 当前库从未出片 |
| `jobs` | 10，其中 2 条 running | 见下 |
| 运行中作业 | ① `analysis` 18%「全剧字幕热词挖掘 6/10 集」② `narration` 5.9%，error 含「选题未产出……LlmUnavailable」 | ② 是失败被写进 running 行 |

**两条命中的现象**：

- **10 集卡在 `analyzing`**，且 `analyzed_at = None`。这不是“正在分析”的必然结果，更像“作业已死、状态未收口”的残留（需与真实运行中的 `analysis` 作业区分）。
- **narration 作业 5.9% 但 error 字段已有“选题失败”**。`append_detail` 的设计是“运行中把失败明细写进 error 列”，本身合理；但**作业最终状态仍停在 running**，UI 会出现“一个正在跑、却已经报错的作业”，这是状态机语义问题。

### 1.5 LLM 失败的原始证据

失败 trace：`data/logs/llm/llm_angles_ultra_short_hook_1208_144039.json`

- attempt 0、1 均为 `{"error": "LlmUnavailable: LLM 未返回有效 JSON（输出开头：{\"angles\":[{\"name\":\"委培费死线\"..."}`；
- `content len = 0`；
- trace 字段只有 `stage / job_id / project_id / mode / angle / variant_index / trace_id / prompt_key / prompt_version / usage`，**没有原始响应体**。

代码可证：

- `llm_client.py: parse_json_blob` 失败时只截 `head = " ".join(text.split())[:120]`，所以“输出开头”只是**错误预览**，不是模型完整输出；
- `_read_sse` 只在 `[DONE]` 或 `delta` 上聚合，**没有检查 `finish_reason`**，无法区分“正常结束”与“长度截断”；
- `record_usage` 在 `chat_json` 成功路径才被调用，**失败时不记账**；
- `dump_trace` 只在成功/可解析时写 payload，失败路径不落原始响应。

**结论**：这不是“模型不行”，是**解析与留痕链路没有为失败设计**。在成本和质量都要审计的项目里，这是 P0。

### 1.6 组件规模（只读统计）

| 区域 | 文件 | 行数 | 测试文件 |
|---|---|---|---|
| `service/dramaclip` | 259 个 `.py` | 56,080 行 | — |
| `service/tests` | 343 个测试文件 | — | — |
| `desktop/src` | 321 个 `.ts/.tsx` | 44,414 行 | 117 个测试文件 |

**热门大文件**（行数，源码）：
`tts_runtime.py 944` / `audit.py 840` / `scriptwriter.py 798` / `pipeline.py 789` / `importer.py 782` / `analysis.py 771` / `selfcheck.py 761` / `ass_generator.py 753` / `flos/narration.py 752` / `models.py 745` / `registry.py 739` / `flow_writer.py 672` / `subtitle_ocr.py 671` / `scene_selection.py 670` / `copywriter.py 650` / `export.py 648` / `synthesis.py 646` / `paraformer.py 642` / `angles.py 610` / `service_app.py 588` / `narration.py 584` / `downloader.py 571` / `agent_gateway.py 569`。

桌面侧 `client.ts 570`、`MusicTab.tsx 570`、`MachinePanel.tsx 531`。

**判读**：单文件 500+ 行、部分 900+ 行，且 `api/models.py` 在本轮未提交 diff 里独占 512 行改动，`flos/narration.py` 283 行改动，`copywriter.py` 220 行、`scene_selection.py` 314 行。**大文件 + 大 diff + 高并发提交**三者叠加，是评审和回滚的隐患。

---

## 2. 架构与代码结构（源码可证）

### 2.1 三端分层没有跑偏

- **desktop**：Electron（Electron 44）+ React 19 + TypeScript 5.9 strict + Vitest；渲染层只经 preload typed API 调用主进程。
- **protocol**：`protocol/schemas/*.json` + `protocol/ts/index.ts` 是 JSON-RPC 契约的唯一真相源，Python 侧 `api/*.py` 的注册与 TS 方法名对齐。
- **service**：Python 3.12，`transport → api → engines → infra` 单向依赖；SQLite（WAL）独占写入。

这条“渲染层不碰系统、主进程薄壳、Python 独占数据与业务”的纪律，是项目最值钱的结构资产，应继续守住。

### 2.2 本轮未提交改动的真实主题

从 diff 与未跟踪文件看，工作树在做**四件事**：

1. **说话人映射装配线**：`casting.py` 增加 `cast` 字段；`sence_paradox_ratio`、`free_windows` 等场景函数；`speaker_identity.py` 声纹对齐与真名抽取扩张；`cast_terms`（`desktop/src/features/analysis/castTerms.ts` + 服务端 `hotwords.cast_terms`）前后端同源。
2. **转写精修作业**：新增 `service/dramaclip/api/analysis_refine_job.py`（`run_refine`：抽音频→第二通道识别→字符对齐替换→写回）；`analysis.refine_episode` 接入协议与 `client.ts`。
3. **模式退役**：`subtitle_flow`（字幕金句流）完全下线，`long_story`（长剧情）补位；`modes_w9.py`、`golden_lines.py` 被删除；`migration 033` 已应用。
4. **前端联动**：`moteMeta.ts` 九模式文案与`planCards.ts`、`usePlanBatch.ts`、`PlanCard/PlanPickList` 等改动；`castTerms.ts`、`useRefineEpisode.ts` 新增。

**这是一条方向正确的主线**：把“说话人是谁”从文本推断提升为结构字段，再把转写精修与下游规划打通。但**它尚未收口**，所以当前门禁红、数据空、状态残留。

---

## 3. 产品链路状态（四阶段）

### 3.1 素材 → 分析

**能做的**：扫描目录、按集登记、时长/分辨率探测、ASR 转写、OCR 硬字幕、LLM 断句、场景检测、可选视觉理解。

**现在的硬伤**：

- `characters` 字段全空（44/44）。代码里 `speaker_identity.align()` 的结果只用于“生成时临时映射”，**没有落进** `episode_analysis.characters`；
- 说话人标签仍然“角色A 一家独大”（841 vs 164 vs 11），说明聚类在真实素材上仍会塌簇；
- 10 集 `analyzing` 残留，需要与运行中的作业区分；
- 分析作业失败时，`episode_analysis` 不一定回写终态，UI 会长期显示“分析中”。

**这为什么最贵**：下游所有解说文案、对谈音色、人物关系、标题钩子都以“谁在说”为地基。地基不开花，后面每一层都在猜。

### 3.2 规划

**能做的**：九模式 × 多目标 × K 条方案；`produce_chain` 已明确“只做分析与规划、不自动出片”；`plan_runner` 有连续失败熔断。

**现在的问题**：

- 本轮实测库 `narration_plans = 0`，说明规划产物没有沉淀；
- LLM angles JSON 解析失败两次 → 选题失败 → 计划条数为 0；
- `plan_runner` 的失败明细写进 error 列但作业仍 running，前端“进度 + 失败”并存；
- 模式从“字幕金句流”切到“长剧情”，但长剧情**没有验收标准**（12-07 九模式方案已自认“没有靶子”）。

### 3.3 出片

**能做的**：段级切割、拼接、字幕烧录、混音归一、响度复核、取消/断点续跑。

**现在的问题**：

- 当前库 `export_jobs = 0`，**从未真正出过片**；
- ETA/进度只在离线评测里验证过，没在大素材上真机复核；
- 出片前端“五个重跑按钮”没有分诊，用户不知道该点哪个（12-07 评审 U2）。

### 3.4 发布与反馈

- `publish_pack` 与平台适配存在，但**没有发布反馈对账闭环**（12-07 评审 C3 尚未开始）；
- 当前库没有任何 `export`/发布数据，**平台适配与“能不能发”都是未验证状态**。

---

## 4. 质量与评测体系

### 4.1 已有的资产

- **smoke / baseline / claim 三档**已写进文档（`docs/research/2026-12-05-eval-tier-definitions.md`）；
- **M0 基线**：两剧各 10 集、`full_narration + cross_narration`、K=3、每剧 3 批、同模型双裁——36 方案 / 35 成功，严格双裁 94.29%，硬违反 0/35，单方案 token 均值 26,107，空闲成本约 ¥2.32–2.65（官方价目估算）；
- **黄金集**：CER 0.0668、词界 P95 1.270s、recall@5 1.00；
- **门禁纪律**：硬检查只降不升、唯一硬规则 ≤8、误伤率 >5% 即 CI 失败。

### 4.2 缺口（按严重度）

1. **人工签字未完成**：50 条抽检全部 `pending`，release 签字门挂着“自动回放通过、人工未验收”。**不能把自动回放写成人工通过。**
2. **评测是“自证”**：baseline 由同一模型写、同一模型裁，缺盲测与人工对照，方向性结论需谨慎。
3. **没有生产相关性**：无真实成片的完播/转化数据，质量结论只对“评测集”成立。
4. **长剧情没有验收标准**：九模式方案明确“四条件尚未建立”，新补位的 `long_story` 不能继承旧模式的口径。
5. **失败不可复盘**：LLM 解析失败不落原始响应、不记 usage，导致成本与根因都不可审计。

---

## 5. 风险清单（P0 / P1 / P2）

### P0（阻断发布 / 阻断可信）

| 编号 | 风险 | 证据 | 影响 |
|---|---|---|---|
| P0-1 | **未提交工作树过大** | 244 脏项、191 文件、+4,703/−1,969；main 领先 origin 6 提交 | 无法评审、无法回滚、无法追溯“哪版能发” |
| P0-2 | **门禁假绿 + 当前 3 红** | 实测 5/8；CI 注释自证 Windows 文档门/lint 从未真跑 | 发布证据不可信 |
| P0-3 | **LLM 解析失败不留痕、不记账** | `llm_angles_...144039.json` 两次 attempt 均失败、content len 0、trace 无原始响应 | 选题失败无法复盘，token 成本不可审计 |
| P0-4 | **状态机残留** | 10 集 `analyzing` 且 `analyzed_at=None`；narration 作业 5.9% 却带 error | UI 撒谎、“正在跑”的作业已经坏了 |
| P0-5 | **零端到端出片证据** | 当前库 `export_jobs=0`、`narration_plans=0` | 所有质量结论停在离线层 |

### P1（质量地基 / 用户体验）

| 编号 | 风险 | 证据 | 影响 |
|---|---|---|---|
| P1-1 | **说话人装配未落地** | `characters` 44/44 空；标签 841/164/11 | 解说“谁在说”不可靠，观众三秒出戏 |
| P1-2 | **九模式缺验收标准** | 12-07 九模式方案自认“没有靶子” | 模式优化无方向，long_story 无法验收 |
| P1-3 | **长剧情新模式的真实缺口** | 纯原声 15 秒钩子缺失；对谈 A/B 按奇偶分配不按内容 | 对谈“像两个真人在聊”未达标 |
| P1-4 | **前端决策成本高** | 9 模式、5 个重跑按钮、无 43 集总览 | 用户每天都在误点、找不到全剧 |
| P1-5 | **转写版本过期无提示** | 12-07 评审 Q2 | 文案与画面/语音对不上，用户不知道 |

### P2（生态 / 长期）

| 编号 | 风险 | 证据 | 影响 |
|---|---|---|---|
| P2-1 | **skills 未分发** | README 无 skill 段落；`.agents/skills` 仅有符号链接；无 skills.sh 上架 | 生态入口未打开 |
| P2-2 | **文档落位污染门禁** | 新文档 `docs/2026-12-07-成片质量与说话人整体方案.md` 在 `docs/` 顶层（扫描面内），引用短路径被误判 | 门禁红，且会持续 |
| P2-3 | **大文件 & 大 diff** | 见 §1.6；`api/models.py` 512 行 diff | 评审带宽被吞，回归面扩大 |
| P2-4 | **无崩溃/重启对账** | 无 `reconcile_stale_jobs` 或等价启动清扫 | 重启后脏状态长期不收敛 |

---

## 6. 建议总览（按时间与依赖）

> 原则：**先止血、再补地基、再立标准、最后扩产能**。以下排序按“对可发布性/可信度的影响 ÷ 成本”。

| 阶段 | 目标 | 关键动作 | 验收 |
|---|---|---|---|
| **0–48h 止血** | 可提交、真绿、可复现 | ① 按主题拆 3–4 个提交；② 修 3 个红门；③ 落 LLM 失败留痕；④ 启动对账；⑤ 跑一条真端到端 | 8/8 绿、dirty=0、`export_jobs ≥1` |
| **3–7 天 补地基** | 说话人装配 | 把 `characters` 写进 `episode_analysis`；cast terms 前后端同源；重跑 5 集验证 | `characters` 非空 ≥90%、同一人跨集一致 |
| **1–2 周 立标准** | 九模式验收 + 叙事自检 | 九模式四判据（结构忠实/内容差异/时长合理/可复现）；开场/收尾/钩子自检进 `selfcheck` | 每模式有可复算判据；自检不通过不出片 |
| **2–4 周 评测资产** | 可对照、可签字 | 50 条人工签字；盲测 A/B；黄金集进 CI；C3 发布反馈对账 | 50/50 签字；盲测有方向性结论；黄金集阈值可守 |
| **并行（低成本）** | 生态分发 | README 补 skill 段；E4 skills.sh 上架；`.agents/skills` 双端验证 | 外部一行安装可复现 |

---

## 7. 具体任务清单（可执行，带路径与验收）

### A. 止血（P0）

**A1. 按主题收口工作树**（0.5–1 人日）

- 建议拆法：
  1. `feat(speaker): casting + cast_terms + castTerms`（`service/dramaclip/engines/narration/casting.py`、`desktop/src/features/analysis/castTerms.ts`、`hotwords.py`）；
  2. `feat(refine): analysis_refine_job + refine_episode RPC`（`api/analysis_refine_job.py`、`api/analysis.py`、`protocol/ts/index.ts`、`desktop/src/services/client.ts`）；
  3. `refactor(modes): retire subtitle_flow / add long_story`（`mode_vocab.py`、`pipeline.py`、`modes_w9.py` 删除、`golden_lines.py` 删除、`migration 033`）；
  4. `docs(quality): 12-07 成片质量三篇 + 落位修正`。
- 验收：`git status` 只剩有意保留的未跟踪研究文件；每提交单独能过 `test:core`。

**A2. 修 3 个红门**（0.5 人日）

- ruff：`service/dramaclip/api/narration.py:4` 导入块排序 → `ruff check --fix`；
- mypy：`service/dramaclip/infra/net.py:236/251/290`：给 `_NotingHTTPSHandler` 补 `__init__` / 类型注释，或用 `urllib.request.HTTPSHandler` 的标准子类写法；`_GLOBAL_DEFAULT_TIMEOUT` 用 `socket._GLOBAL_DEFAULT_TIMEOUT` 显式导入；
- docs：
  - `docs/06-经验参数表.md:96`：`tools/crop_wechat_group.py` → `service/tools/crop_wechat_group.py`；
  - `docs/2026-12-07-成片质量与说话人整体方案.md`：`tests/engines tests/api` → `service/tests/engines` / `service/tests/api`，并按仓库约定**移到** `docs/superpowers/analysis/` 或 `docs/research/`（顶层 `docs/*.md` 在扫描面内）。
- 验收：`npm run test:core` 8/8；`python scripts/verify_docs.py` 0 缺失。

**A3. LLM 失败留痕与预算**（0.5–1 人日）

- `llm_client.py`：
  - `_read_sse` 增加 `finish_reason` 识别：`length` → raise `LlmLengthExceeded`（可重试、加大 `max_tokens`）；
  - `chat_json` 失败时 `try/finally` 调 `record_usage`（哪怕 estimated），并在 `llm_trace` 落 `raw_response_head` + `finish_reason` + `usage`；
  - angles 调用显式传 `max_tokens`（建议 2,000–4,000），并把“每轮只生成 1 条角度”作为低预算兜底。
- 验收：失败 trace 能看到原始响应前 500 字 + finish_reason + usage；`LLM 未返回有效 JSON` 占比 < 1%。

**A4. 启动对账**（0.5 人日）

- `infra/jobs.py` 增加 `reconcile_stale_jobs(now)`：启动时把 `status='running'` 且 `updated_at < now-15min` 的作业标 `failed`，错误写“服务重启/上一进程已退出”；把对应 `episodes.status='analyzing'` 回退为 `interrupted`（或 `pending`），由用户决定重跑。
- 验收：重启后不再出现 10 集永久 `analyzing`；`jobs` 表无 running 超过 15 分钟且无心跳的僵尸。

**A5. 真端到端一条**（1 人日，需用户授权付费）

- 选 1 部剧、1 集、1 模式、K=1，跑 `analysis → plan → export`；验收：`export_jobs ≥1`、产出文件存在、DB 有 `export` 记录；**并且人工看一遍片**，记录“哪里不对”。

### B. 补地基（P1）

**B1. 说话人装配落库**（1–2 人日）

- 在 `analysis` 写回路径把 `speaker_identity.align()` 的 `characters`（含 `name / speaker_id / evidence / confidence`）写入 `episode_analysis.characters`；
- `casting.py` 的 `cast` 字段要能到达 `plan_runner`，让编排层拿得到“角色 A 是谁”；
- 验收：重跑 5 集后 `characters` 非空率 ≥90%；同一人跨集 `speaker_id` 一致；`cast_terms` 每条有出处（`text / count / source`）。

**B2. 转写版本过期提示**（0.5–1 人日）

- 精修/重跑改变 `asr_segments` 时，给受影响的 `narration_plans` 打 `stale=true`；前端方案卡显示“引用的转写已更新，建议重跑”；
- 验收：改一集转写→旧方案出现提示→重跑后提示消失。

**B3. 九模式验收标准**（1–2 人日）

- 按 12-07 九模式方案 §1 的四判据落地：
  - 结构忠实（每模式不同的“承诺是否兑现”判据）；
  - 内容差异（`diversity/overlap` 阈值）；
  - 时长合理（`timeline` 求和 vs 模式区间）；
  - 可复现（两次 `PlanData` 结构比对）。
- 验收：每模式至少 1 条可算判据进 `selfcheck.py`；不通过不出片或降级可见。

### C. 立标准与评测（P1–P2）

**C1. 50 条人工签字**（1 人日）

- 使用 `service/review_fixtures/rule_false_positive_review_packet_v1.md`，把 50 条 `pending` 逐条签字；签字门 `rule_false_positive_review.py check` 通过后才允许 release。
- 验收：50/50 `approved` 或 `rejected`，误伤率 ≤5%。

**C2. 盲测 A/B**（1–2 人日）

- 用同一素材、同一模式、同一模型，跑“旧 prompt vs 新 prompt”各 3 条，去掉来源标签，至少 2 名评审盲选；记录“更想看完/更想点”的比例。
- 验收：盲测结论与自动指标方向一致，或解释差异。

**C3. 黄金集进 CI**（1 人日）

- `tools/quality_eval.py` 输出 CER / 词界 P95 / recall@5 进 CI；阈值只降不升。
- 验收：黄金集红则 CI 红。

### D. 生态（P2，可并行）

**D1. skills 分发**（0.5–1 人日）

- README 补“Skill 安装”段（当前 `grep skill README.md` 为空）；
- `scripts/setup_agent_skills.mjs` 已验证 junction；补 `skills.sh` 上架与外部一行安装说明；
- 验收：外部用户按 README 能一行安装并在 Claude Code / Codex 发现三个 skill。

---

## 8. 明确不建议做

1. **不要继续加模式**：9 个已达决策带宽上限，新增只会让 `ModePicker` 的组合爆炸；缺口用“raw_clip 时长参数”“对谈按内容分配音色”解决，不新增第 10 个模式。
2. **不要为了“看起来简洁”砍模式**：每个模式背后有真实投放形态；要做的是分组与解释（12-07 评审 5.5-A），不是删选项。
3. **不要在没有人工签字的情况下宣称“质量已达标”**：自动回放 ≠ 人工验收；release 签字门必须真签。
4. **不要用“放宽阈值”掩盖回归**：硬检查只降不升，误伤率 >5% 即失败。
5. **不要跨端重构 Electron/React/SQLite**：当前瓶颈在数据与状态机，不在框架。
6. **不要在没有真端到端出片的情况下继续堆离线评测**：先有一条真片，再谈规模化。

---

## 9. 度量（下一阶段每周看）

| 维度 | 指标 | 目标 |
|---|---|---|
| 提交健康 | dirty 文件数 / main 领先 origin | 0 / 0 |
| 门禁 | `npm run test:core` | 8/8 |
| 数据 | `characters` 非空率 | ≥90% |
| 数据 | 同一人跨集一致率 | ≥85% |
| 规划 | `narration_plans > 0` 的剧数 | ≥1 |
| 出片 | `export_jobs > 0` 的剧数 | ≥1（真机验证） |
| LLM | JSON 解析失败率 / 失败留痕率 | <1% / 100% |
| 状态机 | 僵尸 running / stale analyzing | 0 / 0 |
| 质量 | 人工签字 | 50/50 |
| 生态 | skills 外部安装验证 | 1 次成功 |

---

## 10. 结论

DramaClip 的**工程底盘（三端分层、单一契约源、门禁纪律、离线评测资产）是扎实的**；它的问题不在“能不能写”，而在**“写了这么多，能不能被证明、被复现、被交付”**。

当前最该做的不是第十个模式、不是更多 prompt 规则，而是：

1. **把 191 个文件的未提交主线收口成可评审的提交**；
2. **让 3 个红门真绿，并承认过去 CI 的假绿**；
3. **把 LLM 失败变成可复盘、可计费的证据**；
4. **跑通一条真端到端成片**；
5. **把“说话人是谁”从文本猜测升级为结构字段并落库**。

这五件事做完，项目才从“能跑”进入“能发”；在此之前，任何质量宣称都只是离线假设。

---

### 附：本轮证据索引（可复查）

| 证据 | 路径 |
|---|---|
| 门禁实况 | 本轮 `npm run test:core` 输出（5/8） |
| CI 假绿自证 | `.github/workflows/ci.yml` 12-08 注释 |
| LLM 失败 trace | `data/logs/llm/llm_angles_ultra_short_hook_1208_144039.json` |
| 说话人空字段 | `data/data.db` → `episode_analysis.characters`（44/44 空） |
| 作业残留 | `jobs` 表 2 条 running；`episodes` 10 条 `analyzing` |
| 零出片 | `data/data.db` → `export_jobs=0`、`narration_plans=0` |
| 基线读数 | `docs/research/2026-12-07-r5-0-baseline.md`、`data/eval/r5_0_baseline_v1/summary.json` |
| 九模式标准 | `docs/2026-12-07-九模式专项方案.md` |
| 成片质量缺口 | `docs/2026-12-07-成片质量与使用体验评审.md` |