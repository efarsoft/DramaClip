# DramaClip 架构与模块审查（2026-12-09）

> 只读审查。分析期间未修改、回滚或提交任何业务代码；本报告是本轮唯一新增文件。
> 取证时间：2026-12-09 09:57–10:20（Asia/Shanghai），仓库 `D:/PersonProjects/DramaClip`。
> 落档位置：`docs/superpowers/**` 不在文案真值扫描面内（仓库约定 §1），故可引用真实行号与取舍。

---

## 0. 结论摘要

DramaClip 当前是一个**结构完整、约定密度很高**的本地优先桌面产品：协议层 111 个 RPC 方法、服务端 57.8k 行生产代码、渲染层 29.2k 行 + 主进程 1.9k 行、353 个 Python 测试文件 + 131 个前端测试文件，静态门禁（typecheck / ruff / mypy 全量无缓存 / lint）本轮**真跑全绿**。

真正的问题不在"能不能跑"，而在三处**结构性欠账**：

1. **契约形状是三处手写对齐，只校验方法名不校验字段形状**。`analysis.episode_detail` 新增的 `characters` 只活在 schema 与 TS 两处，服务端出参模型 `AnalysisEpisodeDetailResult` 完全不知道这个字段（`service/dramaclip/transport/result_models.py:169`）。方法名有门禁、字段形状没有门禁，所以这类漂移会静默通过。
2. **分层只写在文档里，实际有三条反向边**：`flows/` 整层没有进文档（`docs/02 §3`、`docs/service/00 §2` 都还是三层），而 `flows → api.context` 有 8 个模块、`flows/resume.py` 直接调用 `api.export.retry`（合计 9 个 flows 模块依赖 api），`infra → engines` 有 3 个模块。这不是"看得难受"，它直接导致两个后果：`AppContext`（依赖注入容器）想搬家要动 8 个 flows 模块加 api 侧几处；模型就绪判据与字体资产解析永远卡在 infra 里反向读 engines。
3. **同一条领域规则有 5–6 份实现**：`集号|角色标签 → 真名` 的解析规则同时存在于 `flows/narration_inputs.py:39`、`flows/speaker_identity_flow.py:261`、`flows/speaker_identity_flow.py:304`、`engines/narration/story_bible.py:72`，前端还有 `desktop/src/features/analysis/SpeakerMappingCard.tsx:21,26`。这违反 `docs/04 §5.2`「同一概念双处定义」的明文禁令，且**漂移已经在发生**（`docs/service/04:103` 里 characters 的形状还写着 W3 时代的 `[{name,role,relations}]`）。

另外有两项与"决策已定、实现未跟"有关：

- **OCR 固定 CPU 的裁决没有落到代码**：`docs/08 §2.1` 写明 2026-12-08 业主裁决「OCR 固定 CPU 档」，而 `engines/analysis/subtitle_ocr.py:624 _rapidocr_params()` 仍然在检测到 `nvidia-smi` 时传 `use_cuda=True`，并且有单测把这个行为钉死（`tests/engines/analysis/test_subtitle_ocr.py:440`）。同一份代码对算力**没有回执**（没有 `ComputeReport`），与「安装态 ≠ 运行态、一切以回执为准」的公理相反。
- **重读全量结果的旧路径还在前端主路径上**：分析页已按集分拆，但「完整文案」弹窗仍调用 `analysisApi.results`（`desktop/src/features/narration/PlanCard.tsx:294`），一次拖回全剧 ASR + 画面轨。这正是当初 16MB 传输上限问题的原始形态。

**优先级建议（详见 §4、§6）**：先做"收口与卫生"（半天，零行为变化）→ 契约形状与 OCR 决策对齐（1 天）→ 分层与去重回填（2–3 天）→ 性能与并发收口（1–2 天）→ 门禁加固（1 天）。**不建议**现在动"单连接拆数据面/控制面"这类架构级重构——并发面已经用削峰 + 拆锁 + 背压收敛住了，缺的是收口，不是重画。

---

## 1. 取证方法与门禁快照

### 1.1 本轮真跑的检查（不是引用历史绿灯）

| 检查 | 命令 | 结果 |
|---|---|---|
| 前端类型 | `npm run typecheck` | ✅ 0 错误（app + node 两套 tsconfig） |
| 服务端 lint | `ruff check dramaclip/ tests/` | ✅ All checks passed |
| 服务端类型（无缓存） | `MYPY_CACHE_DIR=/tmp/mypyfresh python -m mypy dramaclip/` | ✅ 266 source files, no issues |
| 前端 lint | `npm run lint` | ✅ 0 error，10 warning（全部是 `react-refresh/only-export-components`） |
| 前端核心回归 | `npm run test:core -- --frontend-only --skip-static` | ✅ 3/3（vitest 21.1s + skill 链接 + 文档引用） |
| 服务端核心回归 | `npm run test:core -- --service-only --skip-static` | ❌ 1 项红：`test_line_budget`，`dramaclip/api/analysis.py = 802 行（帽 800）` |

### 1.2 工作树时间线（重要：分析期间被并行会话改写过）

任务说明里预期的是"characters 相关未提交改动"，实际取证时工作树比预期大得多，并且在分析过程中被另一个会话收口了两次：

| 时间 | 事件 | 证据 |
|---|---|---|
| 09:57 | HEAD = `1330572e`，脏树 43 文件 / +1586 −174 | 首次 `git status` / `git diff --stat` |
| 09:58:57 | HEAD 变为 `294ddc15 feat(analysis): 本集人物表经 episode_detail 暴露并展示`（characters 链路整体提交） | `git log` |
| 10:04:46 | `9c43221 chore(quality): analysis.py 行帽记账 802`——把我 09:58 观测到的行帽红用记账方式收口 | `git log --stat` |
| 10:10 | 脏树缩到 36 文件 / +1415 −173，主题变为"音乐 worker 就绪 + 模型下载/打包护栏 + 网络层 HTTPS 修" | `git status` |

**结论**：`episode_detail/characters` 这条线已经落库入库，不再是"未提交风险"；真正还在脏树里的是**另一条并行主题**（`engines/music/**`、`infra/model_manager/**`、`infra/net.py`、`scripts/build-service.py`、`service/tests/infra/test_packaging_guard.py` 等）。本轮分析只读它们，不评价其设计，只在 §4-P0-1 说明收口边界。

另外发现一个纯卫生问题：加载项目技能会在仓库根生成 `.loomy-skill-learned-*/` 三个目录，而 `.gitignore` 没有相应条目（`.gitignore` 只忽略了 `.agents/`、`.claude/`）。一旦有人 `git add -A`，这三个目录会入库。见 §4-P0-1 第 3 条。

---

## 2. 架构总览

### 2.1 技术栈与进程拓扑

| 维度 | 实况 |
|---|---|
| 桌面前端 | Electron 44 + React 19 + antd 6 + zustand 5 + recharts 3，Vite 8 构建，vitest 5 |
| 协议层 | `protocol/schemas/*.json`（17 个文件、111 个 RPC 方法）+ `protocol/ts/index.ts`（1466 行手写 TS 类型） |
| 服务端 | Python 3.12，pydantic 2，SQLite（WAL + 单连接串行化），ThreadPoolExecutor 三池 |
| 推理 | faster-whisper / funasr / RapidOCR / IndexTTS2 / CosyVoice / llama.cpp（Qwen3-VL）+ 云端 LLM/ASR/TTS |
| 传输 | 127.0.0.1 环回 TCP，NDJSON 分帧，单连接，16MB 行上限，token 握手 |

```mermaid
flowchart TB
  subgraph Electron["Electron 应用（desktop/）"]
    R["React 渲染层<br/>features / stores"]
    P["preload typed API"]
    M["主进程（薄壳）<br/>ipc / pipe-server / service-manager / storage"]
  end
  subgraph Service["Python 服务（service/dramaclip）"]
    T["transport<br/>connection / dispatcher / notify / rpc"]
    A["api<br/>15 命名空间 / build_router<br/>（schema 17 文件）"]
    F["flows（未入文档的第 4 层）<br/>analysis_job / analysis_episode / narration / plan_runner<br/>speaker_identity_flow / story_bible_flow / resume"]
    E["engines<br/>analysis / narration / exporter / tts / subtitle / semantic / vision / music / bgm / dedup"]
    I["infra<br/>storage / model_manager / ffmpeg / config / jobs / compute_* / single_flight"]
  end
  R --> P --> M
  M -- "TCP NDJSON" --> T
  T --> A --> F --> E --> I
  A -. "直接调用（允许）" .-> E
  F -. "反向依赖：9 个模块" .-> A
  I -. "反向依赖：3 个模块" .-> E
```

图里两条虚线就是 §4-P1-2 要处理的分层倒置；`F` 这一层在 `docs/02 §3` 和 `docs/service/00 §2` 里都还不存在。

### 2.2 分层实况 vs 文档声明

| 文档声明 | 实际 | 差距 |
|---|---|---|
| `docs/02 §3`：`transport → api → engines → infra`，**禁止反向** | 多出 `flows` 层（3153 行，11 模块），且 `flows → api` 9 处、`infra → engines` 3 处 | 文档缺一层、禁令被违反 12 处 |
| `docs/service/00 §2`：违规示例点名 `infra import engines` | `infra/model_manager/registry.py:386,388`、`tts_runtime.py:413,785`、`ffmpeg/cover.py:146` | 同一文档自己举的违规例子正在发生 |
| `docs/04 §3`：跨端结构**只定义一次** | 同一 RPC 形状存在 3 份手写副本（schema / TS / pydantic），字段还不同步 | 缺形状级门禁 |
| `docs/04 §5.2`：禁止"同一概念双处定义" | `集号\|标签` 规则 5 处实现；episode 摘要 2 处 18 行重复 | 规则未被执行手段兜住 |
| `docs/04 §4`：引擎类模块单测覆盖率 ≥ 80% | `pyproject.toml [tool.coverage.run] source = api, flows, infra`——**engines 根本没被统计** | 规则与度量面不重叠 |

### 2.3 模块清单（按层）

| 层 | 目录 | 规模 | 职责 | 备注 |
|---|---|---|---|---|
| 协议 | `protocol/` | schemas 6.9k + TS 1.5k | 三端契约唯一真相源 | 方法名双向校验，字段形状无校验 |
| 传输 | `service/dramaclip/transport/` | 6 模块 | 连接/信封/路由/出参模型/通知 | 双合流实现并存（§4-P2-3） |
| API | `service/dramaclip/api/` | 35 文件 / 9024 行 | RPC 方法注册 + 参数守卫 + 长任务投递 | `analysis.py` 802 行、`models.py` 757 行压帽 |
| 流程 | `service/dramaclip/flows/` | 11 模块 / 3153 行 | 作业编排、批处理、跨集装配 | 文档缺失层；反向依赖 api |
| 引擎 | `service/dramaclip/engines/` | 10 子域 / ≈31k 行 | 纯业务算法 | narration 12866 行为最大头 |
| 基础设施 | `service/dramaclip/infra/` | 25 模块 / 3728 行 + storage + model_manager | 存储/配置/算力/任务/模型 | 3 处反向读 engines |
| 渲染层 | `desktop/src/` | 29.2k 行 | 页面/feature/store | engines 域 14.3k 行最重 |
| 主进程 | `desktop/main/` | 1.9k 行 | 窗口/管道/进程管理/存储迁移 | 薄壳，符合 ADR-006 |

前端 feature 体量分布（`*.ts*` 行数）：`engines 14349`、`narration 4696`、`analysis 4625`、`works 4286`、`home 4009`、`project 2271`、`jobs 1635`、`settings 1398`。

---

## 3. 核心链路解剖：`analysis.episode_detail` → 人物表

### 3.1 端到端映射（含每次跳转的落点）

```mermaid
sequenceDiagram
  participant UI as EpisodeDetail.tsx
  participant C as client.ts
  participant M as 主进程 pipe-server
  participant T as transport.dispatcher
  participant A as api/analysis.py
  participant R as repos/analysis.py
  participant S as speaker_identity_flow

  S->>R: set_characters(episode_id, JSON)  
  UI->>C: analysisApi.episodeDetail(id)
  C->>M: rpc('analysis.episode_detail', {episode_id})
  M->>T: TCP NDJSON（工作池，非轻查询）
  T->>A: dispatch → 参数校验 → handler
  A->>R: get(episode_id)
  R-->>A: record['characters'] (TEXT/JSON)
  A-->>T: {..., characters: [...]}
  T-->>M: pydantic 校验（AnalysisEpisodeDetailResult，不含 characters）
  M-->>C: 原样返回
  C-->>UI: EpisodeDetailResult
  UI->>UI: mergeEpisodeDetail → results.characters[episode_id]
  UI->>UI: EpisodeCastCard(cast)
```

| 环节 | 文件:行 | 形状/约束 | 评价 |
|---|---|---|---|
| 契约（权威） | `protocol/schemas/analysis.json:9`（`EpisodeCastMember`）、`:732`（`result.characters`） | `{label,name:string\|null,segments:int,sample}`，array | 定义清楚，`name` 允许 null 对应"宁可少猜不可乱猜" |
| TS 类型 | `protocol/ts/index.ts:369`（挂在 `AnalysisResults`）、`:394`（挂在 `EpisodeDetailResult`） | 手写副本 | **同一形状挂在两个类型上，其中一个对应的 RPC 根本不返回它** |
| 服务端出参模型 | `transport/result_models.py:169` | 无 `characters` 字段（`extra="allow"` 放行） | 新字段**完全未校验** |
| API | `api/analysis.py:745 episode_detail`、`:772` 返回 `characters` | `_loads_list` 坏 JSON 降级空表 | 容错口径与其它列一致，好 |
| 仓储读 | `infra/storage/repos/analysis.py:121 get` | SQL 显式列 `characters` | 列已进 SELECT |
| 仓储写 | `infra/storage/repos/analysis.py:78 set_characters` | 单列 UPDATE，不动 `analyzed_at`；`upsert` 不碰 characters | 双向不覆盖约定落实到位 |
| 生产者 | `flows/speaker_identity_flow.py:221 _write_characters` | 每集全量刷新；名字取「集号\|标签」再回落裸标签 | 规则与其它 4 处重复 |
| 触发点 | `flows/analysis_job.py:312 rebuild(only_missing=True)`；`api/analysis.py:509 rebuild_speakers` | 分析任务收尾跑一次 + 手动重建 | 合理，挂现有流程 |
| 前端合并 | `desktop/src/features/analysis/useAnalysisWorkspace.ts:97 mergeEpisodeDetail`（`:109` 并 characters） | `placed(..., detail.characters ?? [])` | 按集归位正确 |
| 前端渲染 | `EpisodeDetail.tsx:151 <EpisodeCastCard>`（`:180` 起为组件本体） | 只读、不改名 | 与"同一信息两处可改必然漂移"的取舍一致 |
| 测试 | `tests/api/test_analysis_resilience.py:484`（含坏 JSON 降级）、`tests/api/test_rebuild_speakers.py:156,218,235`、`desktop/.../episodeDetailLoading.test.tsx:84` | 覆盖空表/正常/坏列/人工裸名优先 | 覆盖到位 |

### 3.2 分层评估结论

**做得好的部分（不建议动）**

- 读写互斥（`upsert` 不碰 characters、`set_characters` 不碰转写）与"每集全量刷新"语义清晰，且有测试钉住；
- `episode_detail` 按集分拆的设计把 16MB 上限问题从根上消掉，`analysis.episodes` 只回摘要数字；
- 坏 JSON 降级为 `[]` 而不是 500，`_loads_list` 一处口径；
- 池分类显式清单 + 协议全覆盖测试（`tests/test_service_app_pool.py::test_every_protocol_rpc_is_classified`）是本项目最有价值的门禁之一。

**重复建模的部分**

- 同一 `EpisodeCastMember` 形状 declare 三遍（schema / TS / 无 pydantic），字段集合已经不同步；
- `AnalysisResults` 既是 `analysis.results` 的**返回类型**，又是前端**页面聚合状态**（含 `characters` 这种只有 detail 才产出的字段），一个类型背负两个契约；
- `集号|标签` 规则 5 处；
- `results` 与 `episodes` 两个 handler 里 18 行 episode 摘要构造完全重复。

### 3.3 写入链路的成本

`_write_characters` 在每次 `rebuild` 末尾对**全项目**每集执行：`analysis_repo.get` 逐集读 + `json.loads(asr_segments)` + 排序 + `set_characters` 逐集 `commit`。而 `rebuild` 前一步 `_write_mapping` 刚通过 `_texts_by_episode_label`（`speaker_identity_flow.py:168`）**完整扫过同一批 asr_segments**。也就是每轮人物重建 = 2 次全量转写反序列化 + N 次独立写事务。43 集量级约 86 次读、43 次 commit；百集剧翻倍。功能正确，成本可优化（§4-P2-2）。

---

## 4. 问题清单与优化方案

每条按任务的七要素给：问题与证据 / 建议做法 / 影响范围 / 成本 / 收益 / 风险与回滚 / 优先级理由。

### P0-1 工作树收口与仓库卫生（并行主题未提交 + 技能目录污染）

**问题与证据**

- 脏树 36 文件 / +1415 −173（10:10 快照），主题是并行会话的"音乐 worker 就绪 + 模型下载/打包护栏 + `net.py` HTTPS 修"，其中 `scripts/build-service.py` +320 行、`infra/net.py` 66 行、`tests/infra/test_packaging_guard.py` 全新增 167 行；
- 这条主题**不在本轮 `test:core` 的服务端清单里**：`scripts/verify_core_regression.mjs` 收了 `test_packaging_guard.py`/`test_ci_contract.py`，但**没有** `tests/infra/test_net.py`（该文件本轮被改 143 行）。本地核心门禁对 `net.py` 的改动是盲的，只有全量 `pytest`/CI 才覆盖；
- 仓库根出现 `.loomy-skill-learned-*` 三个未跟踪目录（技能加载副作用），`.gitignore` 未覆盖。

**建议做法**

1. 不碰并行主题的文件（`engines/music/**`、`infra/model_manager/**`、`infra/net.py`、`scripts/build-service.py`、`verify_sidecar.mjs`），由该会话按"音乐就绪 / 打包护栏 / 网络修复"三主题拆提交；
2. 把 `tests/infra/test_net.py` 加进 `scripts/verify_core_regression.mjs` 的服务端用例清单（它守护的是出片链路的网络基座，属于"核心"）；
3. `.gitignore` 增加 `.loomy-skill-learned-*/`（与既有 `.agents/`、`.claude/` 同段，注明"技能加载临时副本，真相源在技能包"）。

**影响范围**：仓库卫生、门禁清单；不动业务逻辑。
**成本**：S（≤0.5 天）。
**收益**：让工作树重新可评审；消除"本地绿、CI 红"与"临时目录入库"两类隐患。
**风险与回滚**：极低；改 `.gitignore` 与本清单都是加法，回滚即还原文件。
**优先级**：P0。理由：项目当前最大的交付风险是**多会话并行 + 脏树**，而不是任何单点代码缺陷；这一步零行为变化，却是后续所有改动的安全垫。

---

### P1-1 契约形状三处手写、只校验方法名（characters 已漂移）

**问题与证据**

- `transport/result_models.py:169 AnalysisEpisodeDetailResult` 没有 `characters` 字段，靠 `extra="allow"` 放行（`:14 model_config`）；`Router._check_result`（`:129`）因此对该字段零校验；
- TS 侧 `AnalysisResults.characters`（`protocol/ts/index.ts:369`）所在的 `AnalysisResults` 被用于 `analysisApi.results` 的返回类型（`client.ts:198`），但 `analysis.results` 的 schema 结果属性只有 `episodes/asr_segments/highlights/conflict_scores/visual_tracks/prescreen`（实测 schema 解析），服务端也从不返回 characters；
- 现有契约测试只比**方法名集合**：`tests/transport/test_contract_sync.py::test_router_matches_schemas`、`desktop/src/__tests__/contract.test.ts` 两条；`test_core_domain_read_methods_have_result_models` 只断言"方法有模型"，不断言"字段齐"。

**建议做法**

1. 短期（S）：给 `result_models.py` 加 `EpisodeCastMemberWire(label,name:str|None,segments:int,sample:str)` 与 `characters: list[EpisodeCastMemberWire] = []`，让新字段真正进校验；同步补一条 `tests/transport/test_rpc.py` 的形状用例（正确形状通过、`segments` 传字符串被拦）。
2. 短期（S）：前端拆类型——`AnalysisResultsWire`（= `analysis.results` 返回）与 `AnalysisPageState`（页面聚合，含 `characters`）。`useAnalysisWorkspace`/`EpisodeDetail` 改用后者，`client.ts` 的 `results()` 返回前者。渲染层 35 处引用、8 个文件（`grep -rn AnalysisResults src`），成本可控。
3. 中期（M）：加**形状门禁**——一条测试遍历 `RESULT_MODELS`，对每个有 schema 声明的方法断言 `set(required) ⊆ set(model_fields)`，并断言 schema 里声明的每个 `properties` 键都在模型字段里（或显式登记为开放字段白名单）。这样"加了字段忘同步 pydantic"会当场红，而不是等前端拿到未校验字段。
4. 长期（L，可选）：按 `protocol/README.md` 既有 backlog 做 codegen（schema → TS + pydantic），彻底消灭手写对齐。**不建议现在做**：先让形状门禁把漂移关住，成本收益比更好。

**影响范围**：`protocol/ts/index.ts`、`service/dramaclip/transport/result_models.py`、`desktop/src/services/client.ts`、`features/analysis/*`、三条测试。
**成本**：短期 S + 中期 M（合计约 1–1.5 天）。
**收益**：把"契约唯一真相源"从口号变成可执行约束；新增列/字段不再靠人记得改三处。
**风险与回滚**：中低。拆类型会触碰 8 个前端文件，但都是类型改名/收窄，`tsc` 会完整暴露编译错误；形状门禁若过严可先只覆盖 16 个核心读方法，逐步扩。
**优先级**：P1。理由：这是**唯一会静默产生错误数据**的类别（未校验字段），且刚刚在 characters 上发生过一次；不做的话，下一列落库会重演。

---

### P1-2 分层倒置：`flows → api`（8 模块 import context + 1 处行为调用）、`infra → engines`（3 模块）

**问题与证据**

- `flows/` 11 个模块里 9 个依赖 api：8 个 `from dramaclip.api.context import AppContext`（`analysis.py`、`analysis_episode.py`、`analysis_job.py`、`analysis_signatures.py`、`narration.py`、`narration_inputs.py`、`plan_runner.py`、`story_bible_flow.py`），第 9 个是 `resume.py` 的 `api.export`；
- `flows/resume.py:70` 不只是拿类型，而是**在流程层调用 API 处理器** `api.export.retry`（注释解释为"复用既有语义"，但结果是把 api 变成 flows 的下游依赖）；
- `api/context.py:11,18` 这个文件自身 import `api.agent_gateway` 与 `engines.analysis.runtime`，所以 `flows → api.context` 实际把 flows 拖进了 api 的整个依赖闭包；
- `infra/model_manager/registry.py:386,388`（读 `engines.tts.factory.supported` / `engines.analysis.runtime.supported` 判断"模型是否真接线"）、`infra/model_manager/tts_runtime.py:413,785`（定位 worker 脚本路径）、`infra/ffmpeg/cover.py:146`（读 `engines.subtitle.caption_font`）。`docs/service/00:28` 原文把 `infra import engines` 列为违规示例。

**建议做法**

1. `AppContext` 下沉：新建 `service/dramaclip/context.py`（或 `dramaclip/runtime/context.py`），把 `AppContext` 与 `llm_trace_dir` 原样搬过去；api / flows / service_app 改为从新模块 import。`context.py` 依赖 transport 与 engines 是合理的（它是装配层），不会再成环。**只改 import 行，不改类内容**，8 个 flows 模块 + api 侧 3–5 处。
2. `flows/resume.py` 的行为倒置：把"重试一条中断导出"的核心（守卫 + CAS 复位 + 投递失败回滚）下沉为 `flows/export_resume.py::retry_export(context, export_id)`，`api/export.retry` 变成薄包装（校验参数 → 调 flows）。方向恢复为 api → flows。
3. `infra → engines` 的两个真实耦合点分别处理：
   - registry 的"引擎是否接线"判据：改成**注册表数据**——`engines.tts.factory`/`engines.analysis.runtime` 在模块底部向 `infra/model_manager/registry` 注册"我支持这些 engine id"（或由装配层 `service_app` 注入），registry 只查表不 import；
   - `cover.py` 的字体路径：把 `caption_font()` 的**路径解析**下沉到 `infra/paths.py`（或 `infra/ffmpeg/fonts.py`），engines/subtitle 反过来用它；`tts_runtime` 的 worker 脚本路径同理落 `infra/paths.py`。
4. 文档同步：`docs/02 §3` 与 `docs/service/00 §2` 明确写出第 4 层 `flows`，并把依赖图改成 `transport → api → flows → engines → infra`，同时保留"api 可直接调 engines，但 flows 不得反向调 api"。

**影响范围**：`api/context.py`、9 个 flows 模块、`service_app.py`、`infra/model_manager/*`、`infra/ffmpeg/cover.py`、`engines/tts/factory.py`、`engines/analysis/runtime.py`、`engines/subtitle/caption_font.py`、两份文档。
**成本**：M（2–3 天；其中 context 下沉 S，registry 反转 M，resume 下沉 S）。
**收益**：分层从"文档口号"变成"import 图可验证"；后续任何"flows 想调 api"的冲动会被结构挡住；registry 反转后模型就绪判据可单测（现在必须 import 引擎才能测）。
**风险与回滚**：中。context 下沉是纯搬迁，风险低；registry 反转会触碰模型就绪语义，需要现有 `tests/infra/model_manager/test_registry.py`（本轮刚被并行会话改过 34 行）覆盖后再动，并且**等并行主题落地后再开工**，避免同文件冲突。
**优先级**：P1。理由：它不产生用户可见 bug，但它是"每次想改都要跨层"的根因，也是新人和 Agent 最容易踩错的地方；拖延成本会随模块数线性增长。

---

### P1-3 「集号|角色标签」规则五处重复（且前端也在维护一份）

**问题与证据**

| 位置 | 做什么 |
|---|---|
| `flows/narration_inputs.py:39 apply_speaker_mapping` | 先查 `集号\|标签`，再回落裸标签 |
| `flows/speaker_identity_flow.py:261 _write_characters` | 同上（写人物表） |
| `flows/speaker_identity_flow.py:304 _persons_of` | `key.partition("\|")` 反向拆键 |
| `engines/narration/story_bible.py:72` | 同一条回落规则 |
| `desktop/src/features/analysis/SpeakerMappingCard.tsx:21,26` | `scopedKey()` + `personsOf()` 再实现一遍 |

`docs/04 §5.2` 明文禁止"同一概念双处定义"。当前 5 处靠注释互相提醒（"与 apply_speaker_mapping 同口径"），这正是漂移的前兆：一旦有人把规则改成"带集号优先，其次同集裸标签，最后全局裸标签"，必须五处同步。

**建议做法**

1. 服务端：新建纯函数模块 `service/dramaclip/infra/speaker_keys.py`（零依赖、可被 flows/engines 共同 import，符合 engines → infra 方向）：
   - `scoped_key(episode_number, label) -> "N|label"`
   - `resolve(mapping, episode_number, label) -> str | None`（带集号 → 裸标签）
   - `split_key(key) -> (episode_number, label) | None`
   然后 5 个服务端调用点改为调用它，删掉各自的内联实现与解释性注释。
2. 前端：在 `@dramaclip/protocol` 暴露 `speakerKey(episodeNumber, label)` 与 `parseSpeakerKey(key)`（纯字符串函数，无运行时依赖），`SpeakerMappingCard` 改用它；`personsOf` 保留（它是排序/归并展示逻辑），但键的拆分走 `parseSpeakerKey`。
3. 补一条跨端一致性测试：Python 端 `scoped_key(9,"角色A") == "9|角色A"`，TS 端同断言；键格式写进 `docs/03` 或 `docs/service/04` 的一句话定义。

**影响范围**：5 个服务端文件 + 1 个前端文件 + `protocol/ts/index.ts`；行为不变。
**成本**：S（0.5 天）。
**收益**：把一条**有歧义风险的领域规则**收成单点；以后改规则只改一处。
**风险与回滚**：低。纯提取，行为等价；现有 `tests/api/test_rebuild_speakers.py::test_rebuild_characters_prefer_manual_bare_names` 与 `test_story_bible.py` 直接兜住。
**优先级**：P1（排在 P1-2 之后做，因为同属"去重回填"，可合并成一个 PR 评审）。

---

### P1-4 OCR 算力：裁决是固定 CPU，代码仍在请求 CUDA，且无回执

**问题与证据**

- 裁决：`docs/08 §2.1`「**OCR 固定 CPU 档（2026-12-08 业主裁决，实测定案）**」，并给了 A/B 读数（1191ms/帧 CUDA vs 1136ms/帧 CPU，0.95x）与证据文件 `data/_ab/res_cpu.json`、`res_cuda118.json`；
- 实现：`engines/analysis/subtitle_ocr.py:624 _rapidocr_params()` 在 `shutil.which("nvidia-smi")` 有值时返回 `{"EngineConfig.onnxruntime.use_cuda": True}`，`:647` 据此构造 `RapidOCR(params=...)`；
- 测试：`tests/engines/analysis/test_subtitle_ocr.py:440` 断言"N 卡在场就传 use_cuda"，把与裁决相反的行为钉死；
- 无回执：整条 OCR 链路没有任何 `ComputeReport`（`infra/compute.py` 定义的请求/解析/实际/回退/原因），UI 与日志都无法回答"这一集 OCR 到底跑了什么"。

**建议做法**

1. 代码对齐裁决：`_rapidocr_params()` 简化为恒 `None`（或删除函数，`RapidOCR()` 全默认），`_rapidocr()` 直接 `RapidOCR()`；删除 `shutil` 相关分支；
2. 同步改测试为「无论有无 nvidia-smi，都不传 use_cuda」，并把测试名改成表达意图（`test_ocr_pinned_to_cpu_tier`），避免下一个人"顺手修回去"；
3. 加一条**零成本回执**：OCR 结束时产出 `ComputeReport(component="analysis.ocr", requested="cpu", resolved="cpu", actual="cpu", reason="fixed-tier")` 落进 metrics/日志（不新起下载、不改包体积），让 `docs/08` 的"一切以回执为准"在 OCR 上也成立；
4. 如果业主其实想放开新卡 GPU（sm≥7.0），**那是改文档而不是改代码**：`docs/08 §2.1` 要重写并补新的逐帧证据，不能靠代码里保留旧分支来"兼容两种说法"。

**影响范围**：`engines/analysis/subtitle_ocr.py`、`tests/engines/analysis/test_subtitle_ocr.py`、`infra/metrics.py`（回执落点）、`docs/08 §2.1`（若反转）。
**成本**：S（0.5 天）。
**收益**：消除"文档说 A、代码做 B、测试钉 B"的三方矛盾；新卡用户不再白付一次 CUDA EP 检查与一条 cuDNN 9 告警日志（该告警正是 `docs/08` 里解释过、但用户仍会看到的噪声）。
**风险与回滚**：低。回滚就是把分支加回来；性能上按既有 A/B，CPU 档不劣于 CUDA 档。
**优先级**：P1。理由：这是**决策漂移**，比一般重构更危险——下一个人读代码会得出与业主相反的结论，并按代码继续加码。

---

### P1-5 全量 `analysis.results` 仍在「完整文案」弹窗主路径上

**问题与证据**

- 分析页已按集分拆：`useAnalysisWorkspace.loadAll` 调 `analysisApi.episodes`（摘要），选中集才 `episodeDetail`；
- 但 `desktop/src/features/narration/PlanCard.tsx:294` 的 `PlanCopyModal` 在打开弹窗时调 `analysisApi.results(plan.project_id)`，一次拉回**全项目** ASR + `visual_tracks` + 高光 + 冲突分；
- 服务端 `analysis.results`（`api/analysis.py:642`）仍是全量拼装，且它在**只读小池**（3 工人）里执行（`EXPLICIT_LIGHT_QUERIES`），单次占用 1/3 的读通道；`desktop/main/services/rpc-timeouts.ts:28` 为它单独给了 90s 预算——这条配置本身就是"它会慢"的自证。

**建议做法（先 S 后 M）**

1. 短期（S，不改协议）：`PlanCopyModal` 用 `analysisApi.episodes(projectId)` 拿摘要，再对 `plan.plan_data` 涉及的集**并发** `analysisApi.episodeDetail(id)`（一般 ≤ 全剧集数，弹窗只需要台词），用 `Promise.all` 合并；失败降级为纯旁白视图（保留现有 catch）。
2. 中期（M，若弹窗集数多）：新增 `analysis.transcripts`（`{project_id}` → `{episode_id: AsrSegment[]}`，不含 visual_tracks），按需登记进轻查询清单，并让 `analysis.results` 标注为兼容保留。
3. 顺带把 `analysis.results` 从 `EXPLICIT_LIGHT_QUERIES` 里移出或显式注明"仅兼容调用、未来移除"——它是最重的读，却占最小池。

**影响范围**：`desktop/src/features/narration/PlanCard.tsx`；可选 `protocol/schemas/analysis.json`、`protocol/ts/index.ts`、`service/dramaclip/api/analysis.py`、`service_app.py` 轻查询清单。
**成本**：S（短期）/ M（中期新增端点，含 schema+TS+池分类+测试，约 1 天）。
**收益**：弹窗首开从"全剧 MB 级"降到"KB 级 × 集数"；读池不再被一次重读长期占用，`project.list` 等首屏调用更稳。
**风险与回滚**：低。短期方案只改一个弹窗的数据源，失败自动降级；回滚即还原一处调用。
**优先级**：P1。理由：这是**已知事故形态（16MB / 首屏卡死）的唯一残留入口**，且修法便宜。

---

### P2-1 episode 摘要 18 行 ×2 重复 + `api/analysis.py` 撞破 800 线帽

**问题与证据**

- `api/analysis.py:676-694`（`results` 内）与 `:723-741`（`episodes` 内）逐行相同的 entry 构造（含 `genre`、`_audio_peak` 削顶、`prescreen_score`、`recommended`）；
- 该文件 802 行，已超 800 线帽；10:04 的 `9c43221` 用**记账**方式（`_FILE_RATCHET` 记 802）收口，而不是拆分。记账是允许的（"先合再还"），但这是明确的欠账。

**建议做法**

1. 提取 `_episode_summary(conn, episode) -> dict`（+ 复用的 `_prescreen_fields`），`results`/`episodes` 都调它 —— 直接消掉 18 行，并把"摘要形状"收成单点；
2. 按读/写职责拆文件：把 `results`、`episodes`、`episode_detail`、`export_transcripts`、`_loads_list`、`_scene_count`、`_audio_peak`、`_srt_ts`、`_safe_filename` 移到新 `api/analysis_reads.py`（约 330 行），`analysis.py` 留 `prescreen/start/status/cancel/speaker_mapping/story_bible/rebuild_speakers/refine_episode/resync_semantic`（约 480 行）。`api/__init__.py` 增加一行 register。
3. 拆完把 `_FILE_RATCHET` 里的 802 条目删掉（棘轮要求"还清即删键"）。

**影响范围**：`api/analysis.py`（及新文件）、`api/__init__.py`、`tests/infra/test_line_budget.py`；测试打桩面：现有测试通过 `analysis_api._analyze_one` 等 re-import 打桩，拆分时要保留同名 re-export 或同步改打桩目标（`api/analysis.py` 顶部已有一批 `noqa: F401` 兼容导出，照该模式办）。
**成本**：S–M（0.5–1 天，主要成本在测试打桩面搬迁）。
**收益**：消重复 + 还清行帽欠账 + 读接口与任务接口职责分开（后续按集分页/新增读端点不再堆进同一个文件）。
**风险与回滚**：低–中。纯搬迁 + 提取；风险集中在 monkeypatch 目标路径，`grep -rn "analysis_api\."` 可全量核对。
**优先级**：P2（但建议紧随 P1-1 做，因为 P1-1 要给 `episode_detail` 加形状校验，正好同文件）。

---

### P2-2 characters 落库：全量双扫描 + 逐集独立事务

**问题与证据**

- `speaker_identity_flow.rebuild`（`:36`）末尾依次调 `_write_mapping`（`:191`，内部 `_texts_by_episode_label` 全量读 asr_segments）与 `_write_characters`（`:221`，**再**全量读同一批 asr_segments + 逐集 `set_characters` → 每集一次 `commit`，`repos/analysis.py:78`）；
- 43 集约 86 次全量反序列化 + 43 次写事务；百集剧翻倍；每次分析作业收尾都会跑（`analysis_job.py:312`）。

**建议做法**

1. `_write_characters(context, project_id, texts)` 接收 `_write_mapping` 已算好的 `texts` 字典，不再二次读库；
2. 仓储加 `set_characters_many(conn, rows: list[tuple[episode_id, json]])`，一次事务内批量 UPDATE（既有 `SerializedConnection` 的 `_tx_lock` 天然保证归属）；
3. 顺带把"参与人物表的集"从"全部 done 集"收窄为"本轮有质心变化或新 done 的集 + 映射变更影响的集"；至少做到参数 `only_episode_ids` 可选，避免"改一个名字刷全剧"。

**影响范围**：`flows/speaker_identity_flow.py`、`infra/storage/repos/analysis.py`、`tests/api/test_rebuild_speakers.py`。
**成本**：S（0.5 天）。
**收益**：人物重建的 IO 与写事务降一个数量级；长时间持锁风险下降。
**风险与回滚**：低。写入语义不变（仍是全量刷新），只是合并事务；测试已覆盖"坏 JSON 跳过、人工裸名优先"。
**优先级**：P2。理由：当前规模（百集内）用户几乎无感，属于随规模放大的成本项。

---

### P2-3 并发合流两份实现并存（QueryCoalescer 生效、SingleFlight 近乎死路径）

**问题与证据**

- `transport/dispatcher.py:55` 的 `QueryCoalescer` 在**提交前**合流：重复请求挂名字、不占工人不占配额（`:58` 注释写明旧实现的问题）；
- `infra/single_flight.py` 的 `SingleFlight` 仍在 `execute_request` 里按同一个 key 再合流一次（`dispatcher.py:137`），而它是**在工人里等结果**的旧形态；
- 测试直接证明它已不生效：`tests/test_service_app_singleflight.py:73,106,140` 断言 `app._singleflight.joined_count == 0`（追随者都被 coalescer 接走了）；
- 但 Agent 的 `dispatcher.call()` 路径（`:266`）没有 coalescer，只有 SingleFlight —— 所以两份实现各有半条命。

**建议做法**

1. 明确单一机制：保留 `QueryCoalescer`（提交前合流，符合"削峰"原则），`call()` 路径也改走同一 key 合流（或显式声明"Agent 侧允许重复读"并删除 SingleFlight）；
2. 删除另一份实现与 `service_app._singleflight` 字段，同步改 `test_service_app_singleflight.py` 为"合流计数从 coalescer 读"；
3. `service_app._dispatch_and_reply`（`:546`，仅测试用）标注 `# test-only compat` 或迁进测试夹具，避免生产代码里留两条执行入口。

**影响范围**：`transport/dispatcher.py`、`service_app.py`、`infra/single_flight.py`（可能删除）、3 个测试文件。
**成本**：S（0.5 天）。
**收益**：并发面只剩一个心智模型；消除"改一份、另一份不生效"的排查陷阱。
**风险与回滚**：中。合流是并发敏感区，需在改后重跑 `test_service_app_singleflight.py` / `backpressure` / `pool` 三套。若 Agent 侧行为变化超预期，回滚为保留两份但加注释。
**优先级**：P2。理由：当前行为正确（coalescer 在前），只是冗余；但它是"并发问题排查时最容易误判"的地方。

---

### P2-4 文档漂移：分层图、数据模型 DDL

**问题与证据**

| 文档 | 漂移点 |
|---|---|
| `docs/02 §3` | 只有三层，缺 `flows`（3153 行/11 模块） |
| `docs/service/00 §2` | 同上；且把 `infra import engines` 列为违规，实际有 3 处 |
| `docs/service/04:103` | `characters TEXT -- JSON: [{name,role,relations}]（W3）`，与真实形状 `[{label,name,segments,sample}]` 不符；同表还漏了 `ocr_segments`（009）、`subtitle_band`（016）、`visual_track`（021）三列 |
| `docs/02` 文档地图 | 没有 `flows/` 任何说明，新人按文档读会在 `api → engines` 之间断层 |

**建议做法**

1. `docs/02 §3`、`docs/service/00 §2` 改为五层并给允许/禁止边表；
2. `docs/service/04` 的 `episode_analysis` DDL 与真实 schema 对齐（以 `migrations/001 + 009 + 016 + 021` 与 `repos/analysis.py:121 SELECT` 为准），characters 形状直接引用 `protocol/schemas/analysis.json#EpisodeCastMember`，**不再抄一份**；
3. 在 `docs/service/00` 增加一节"flows 层：作业编排与跨集装配"，把 `analysis_job / analysis_episode / narration / plan_runner / speaker_identity_flow / story_bible_flow / resume` 一句话职责列清（现有 docstring 已经很准，只需汇总）。

**影响范围**：3 份文档；不动代码。
**成本**：S（0.5 天）。
**收益**：降低新人/Agent 的误判成本；避免"按文档写代码反而违规"。
**风险与回滚**：极低。
**优先级**：P2。理由：文档不跑测试，但它决定了后续每一次改动的起点是否正确；建议与 P1-2 同批改。

---

### P2-5 门禁覆盖面：覆盖率不量 engines、核心门禁只跑 48/353 用例、无形状门禁

**问题与证据**

- `pyproject.toml [tool.coverage.run] source = ["dramaclip.api","dramaclip.flows","dramaclip.infra"]` —— **engines 被排除**，而 `docs/04 §4` 要求"引擎类模块单测覆盖率 ≥ 80%"；
- `scripts/verify_coverage.mjs:8` 明确"fail-under 不进硬门禁"，`docs/04 §7` 也把它归为趋势——所以这条 80% 规则**既没度量也没门禁**；
- `scripts/verify_core_regression.mjs` 的服务端清单是**精选 48 个文件**（对 353 个测试文件），本轮 `test_net.py` 的 143 行改动就不在清单内；
- 形状门禁缺失（见 P1-1），方法名门禁齐全。

**建议做法**

1. 覆盖率口径与规则对齐：`source` 加上 `dramaclip.engines`（或至少 `engines.analysis`、`engines.exporter`、`engines.narration` 三个高风险域）；
2. 上"棘轮式"阈值而不是一刀切 80%：按模块记录基线，只许降不许升（照 `test_line_budget.py` 的台账模式），先红后绿；
3. 把"本轮被改动文件对应的测试"纳入核心清单的手工维护规则，或加一条脚本：`git diff --name-only` 命中 `service/dramaclip/**` 时，要求其同名测试存在于 `test:core` 清单（否则提示）；
4. 形状门禁见 P1-1 第 3 条。

**影响范围**：`service/pyproject.toml`、`scripts/verify_coverage.mjs`、`scripts/verify_core_regression.mjs`、新增测试。
**成本**：M（1 天，含覆盖率基线盘点）。
**收益**：让"引擎质量"第一次真正被量化；核心门禁从"48 个文件的快照"变成"能感知改动的守门"。
**风险与回滚**：中。加 coverage 源会让首轮数字很难看（engines 分支多、平台分支多），必须按棘轮方式基线化，不要一上来 fail-under。
**优先级**：P2。理由：它保护的是"以后"，不影响当前交付；但拖得越久，基线越低。

---

### P2-6 两个"体量/参数"类小项

**A. `useAnalysisWorkspace` 364 行承担 7 类职责**

- 问题与证据：一个 hook 内同时做：设置读取与阈值解析、项目/集列表加载、选中集详情按需拉取 + 代际防抖、空转写重试、作业轮询与快进档登记、进度事件合并、启动/取消动作；
- 影响：改动任一环节都要通读全文；测试只能整 hook 挂载（`episodeDetailLoading.test.tsx` 已经在用 `renderHook` 全量挂）；
- 建议做法：拆 `useAnalysisLoad`（loadAll + 详情 + 代际）、`useAnalysisJob`（轮询 + 进度合并 + 快进档）、`useAnalysisActions`（start/prescreen/cancel），`useAnalysisWorkspace` 只做组合与返回；对外接口不变，`AnalysisWorkspace` 类型是稳定边界；
- 影响范围：`desktop/src/features/analysis/useAnalysisWorkspace.ts` 及新增 3 个 hook + 对应测试；
- 成本 S（0.5 天）；收益：单测可分别打桩；风险低（外部契约不变）；优先级 **P2**。

**B. OCR 并行度硬编码 4，未接算力预算**

- 问题与证据：`engines/analysis/subtitle_ocr.py:33 _OCR_WORKERS = 4`，固定值；而 TTS 侧有 `infra/compute_budget.py` 统一决定槽位（核数 + 内存扣预留）。分析闸允许 2 个作业并行 → 最多 8 个 OCR 线程，在 4 核机上会过度订阅；
- 建议做法：`_OCR_WORKERS` 改为 `max(1, min(4, cpu_count()//4))` 或复用 `compute_budget` 的核数口径（OCR 固定 CPU 档，不需要内存模型）；
- 影响范围：`engines/analysis/subtitle_ocr.py` 及其测试；
- 成本 S（2 小时）；收益：小机器不再空转；风险低（有 `analysis.ocr_max_frames` 封顶，帧级并行度只影响吞吐不影响结果）；优先级 **P2**。

两项合并为 P2，可按需插入阶段 3。

**风险与回滚**：两项都是纯前端/纯常量的局部改动，回滚即还原单文件；A 项回滚时把 3 个 hook 合回一个即可，B 项回滚为常量 4。

---

## 5. 优先级评估矩阵

收益/风险按 1（低）–3（高）打分；成本 S≈≤0.5 天、M≈1–2 天、L≈3 天以上。

| 编号 | 问题 | 成本 | 收益 | 风险(实施) | 优先级 | 依赖/顺序 |
|---|---|---|---|---|---|---|
| P0-1 | 脏树收口 + 技能目录污染 + `test_net.py` 未入门禁 | S | 3 | 1 | **P0** | 先做，其余全排在它之后 |
| P1-1 | 契约形状三处手写、characters 未校验 | S+M | 3 | 2 | **P1** | 依赖 P0-1（避免与并行会话同文件） |
| P1-4 | OCR 固定 CPU 裁决未落代码 + 无回执 | S | 2 | 1 | **P1** | 独立，可并行 |
| P1-5 | 全量 results 仍在弹窗主路径 | S(→M) | 3 | 1 | **P1** | 独立 |
| P1-2 | flows→api / infra→engines 分层倒置 | M | 3 | 2 | **P1** | 依赖 P0-1；registry 部分等并行主题落地 |
| P1-3 | 映射键规则 5 处重复 | S | 2 | 1 | **P1** | 与 P1-2 同批 |
| P2-1 | episode 摘要重复 + analysis.py 破帽 | S–M | 2 | 2 | **P2** | 与 P1-1 同文件，建议同批 |
| P2-2 | characters 落库全量双扫描 | S | 2 | 1 | **P2** | 独立 |
| P2-3 | 合流两份实现并存 | S | 2 | 2 | **P2** | 独立（并发敏感，需完整三套测） |
| P2-4 | 文档漂移（分层/DDL） | S | 2 | 1 | **P2** | 与 P1-2 同批 |
| P2-5 | 覆盖率不量 engines / 核心门禁盲区 | M | 3 | 2 | **P2** | 最后做（先有基线） |
| P2-6a | workspace hook 7 职责 | S | 2 | 1 | **P2** | 独立 |
| P2-6b | OCR 并行度硬编码 | S | 1 | 1 | **P2** | 与 P1-4 同文件 |

矩阵读数（问题 × 成本 × 收益）：

- **左上（低成本高收益）**：P0-1、P1-4、P1-5、P1-3、P2-1、P2-2 —— 合计约 3 天，是本轮"先做掉"的集合。
- **中成本高收益**：P1-1、P1-2、P2-5 —— 决定后半年的可维护性，按 1 周窗口排。
- **低成本中收益**：P2-3、P2-4、P2-6 —— 有空档就做，回滚都便宜。
- 没有"高成本低收益"项需要显式否决；**唯一要否决的是"单连接拆数据面/控制面"**（见 §7）。

---

## 6. 分阶段实施路线图

> 原则：先把工作树变成可评审状态，再做零行为变化的回填，最后才动需要重跑全量门禁的并发/覆盖。每阶段结束跑 `npm run test:core` 全量（含静态），并记录基线漂移。

### 阶段 0 — 收口与卫生（0.5 天，P0）

1. 并行会话按主题拆提交（音乐就绪 / 打包护栏 / 网络修复），本轮不介入其文件；
2. `.gitignore` 加 `.loomy-skill-learned-*/`；
3. `verify_core_regression.mjs` 服务端清单补 `tests/infra/test_net.py`（以及本轮新增且已稳定的 `test_doctor_script.py`、`test_verify_docs_gate.py`，按是否属于"核心链路"判）；
4. 验收：`git status` 干净或只剩明确主题；`npm run test:core` 全绿；`git log` 每提交可独立构建。

**回滚**：全部为加行/加文件，逐条 revert 无副作用。

### 阶段 1 — 契约与决策对齐（1 天，P1）

1. P1-1 短期：`EpisodeCastMemberWire` + `characters` 进 `AnalysisEpisodeDetailResult`；前端 `AnalysisResultsWire` / `AnalysisPageState` 拆分；补形状用例；
2. P1-4：OCR 回 CPU 档 + 回执 + 改测试名与断言；
3. P1-5 短期：`PlanCopyModal` 改用 summary + 按集 detail；
4. 验收：`test_rpc.py` 新增形状用例绿；`test_subtitle_ocr.py` 断言"恒不传 use_cuda"；`PlanCopyModal` 在 40 集项目上首开传输量从 MB 级降到 KB 级（本地抓一次 `analysis.results` 响应体大小作对比记录）。

**回滚**：三项彼此独立，可单独 revert；OCR 项回滚即恢复分支（但会重新引入与文档的矛盾，故回滚需同步改文档）。

### 阶段 2 — 分层与去重（2–3 天，P1/P2）

1. P1-2 第 1 步：`AppContext` 下沉到 `dramaclip/context.py`（纯搬迁）；
2. P1-2 第 2 步：`flows/export_resume.py` 承接 `retry_export`，`api/export.retry` 变薄包装；
3. P1-2 第 3 步：registry 的引擎接线判据改注册表；字体/worker 路径下沉 `infra/paths.py`（等并行主题提交后再动 `registry.py`）；
4. P1-3：`infra/speaker_keys.py` + 5 处调用点 + protocol TS helper；
5. P2-1：`_episode_summary` 提取 + `api/analysis_reads.py` 拆分 + 删 802 台账；
6. P2-4：三份文档同步；
7. 验收：`mypy` 全量无缓存绿；`test_line_budget` 无 `analysis.py` 键仍绿；`test_rebuild_speakers` / `test_story_bible` / `test_narration_*` 全绿；用一条 `grep -rn "from dramaclip.api" service/dramaclip/flows` 结果为空作为分层验收证据。

**回滚**：按 1–6 分 6 个提交，逐个可回；registry 反转为独立提交，出问题先回它。

### 阶段 3 — 性能与并发收口（1–2 天，P2）

1. P2-2：characters 写入复用 texts + 批量事务；
2. P2-3：合流单一化（先保留 coalescer），`call()` 路径对齐；`_dispatch_and_reply` 标注 test-only；
3. P2-6a/6b：workspace hook 拆分；OCR 并行度接核数；
4. P1-5 中期（可选）：`analysis.transcripts` 新端点 + 池分类 + 协议三处同步；
5. 验收：`test_service_app_singleflight` / `backpressure` / `pool` 三套绿；`test_rebuild_speakers` 在 43 集夹具上写入事务数从 43 降到 1（可在测试里数 `conn.total_changes` 或打桩 commit 计数）。

### 阶段 4 — 门禁加固（1 天，P2）

1. 形状门禁（schema required ⇄ pydantic fields ⇄ TS 类型键集合）；
2. 覆盖率源加 engines + 棘轮基线；
3. 核心门禁"改动文件→测试"提示（可选，先做提示不做拦截）；
4. 验收：故意删掉 `AnalysisEpisodeDetailResult.characters` 跑形状门禁，测试必须红；覆盖率报告首次包含 engines 并落基线文件。

---

## 7. 风险清单与明确不做的事

### 7.1 风险

| 风险 | 触发条件 | 影响 | 缓解 |
|---|---|---|---|
| 与并行会话冲突 | 改 `registry.py`、`model_manager/**`、`net.py`、`build-service.py` | 提交互相覆盖、门禁互相打红 | 阶段 2 第 3 步排在并行主题提交之后；其余阶段不碰这些文件 |
| 契约拆类型引入编译错误 | `AnalysisResults` 改名 | 8 文件/35 处引用 | `tsc` 全量类型检查即是安全网；先加新类型别名，再逐文件切换 |
| 合流改动引发 RPC 卡顿 | 合并 coalescer/singleflight | 首屏查询变慢/重复执行 | 三套并发测试必须全绿；变更单独提交，便于回滚 |
| 覆盖率基线首轮很难看 | 加入 engines | 团队对"质量下降"的误读 | 按棘轮记录基线、只许降不许升，不设 fail-under，报告注明"口径变化，非回归" |
| 工作树再次变脏 | 多会话并行 | 失去可评审性 | 阶段 0 的 `.gitignore` + 每个阶段结束做一次 `git status` 快照回写 §1 |

### 7.2 明确不做

1. **不拆单 TCP 连接的数据面/控制面**。并发问题已用"削峰（coalescer/聚合/缓存）→ 拆锁（探测出锁）→ 扩容+背压（配额 + busy + 只读池 3）"收敛（`service_app.py` 三池与配额可证），`test_service_app_pool.py` 把分类钉死。当下的瓶颈是"重读旧接口"（P1-5）而不是"通道不够"。
2. **不为了绿而放宽门禁**（`docs/04 §5` 第 5 条已制度化）：行帽、mypy strict、契约方法名校验都不动。
3. **不做 schema → 代码 codegen 的大迁移**（P1-1 第 4 条）：先用形状门禁关住漂移，等前端类型拆分稳定后再评估。
4. **不改 OCR 的云端/GPU 路线**：`docs/08` 的档位矩阵与 ADR-013 是业主裁决，本轮只做"代码对齐文档 + 回执"。

---

## 8. 附：本轮可复现的取证命令

```bash
# 1) 工作树与时间线
git status --porcelain; git diff --shortstat; git log --oneline -8

# 2) 静态门禁（全量、无缓存）
npm run typecheck
npm run lint
cd service && ./.venv/Scripts/python.exe -m ruff check dramaclip/ tests/
cd service && rm -rf /tmp/mypyfresh && MYPY_CACHE_DIR=/tmp/mypyfresh ./.venv/Scripts/python.exe -m mypy dramaclip/

# 3) 核心回归（分端跑，便于定位）
npm run test:core -- --frontend-only --skip-static
npm run test:core -- --service-only --skip-static

# 4) 分层取证
cd service && grep -rl "from dramaclip.api" dramaclip/flows          # 9 个（8 context + resume）
cd service && grep -rl "from dramaclip.engines" dramaclip/infra      # 3 个
cd service && grep -n "api import export" dramaclip/flows/resume.py  # 行为倒置

# 5) 重复建模取证
cd service && grep -rn 'partition("|")\|f"{number}|{label}"' dramaclip --include=*.py
cd desktop && grep -rn "scopedKey\|personsOf" src/features/analysis

# 6) 契约形状取证
python - <<'PY'
import json
d=json.loads(open('protocol/schemas/analysis.json',encoding='utf-8').read())
for m in d['x-methods']:
    if m['name'].startswith('analysis.') and 'result' in m:
        print(m['name'], list(m['result'].get('properties',{})))
PY
grep -n "class AnalysisEpisodeDetailResult" -A 8 service/dramaclip/transport/result_models.py

# 7) 算力口径取证
grep -n "OCR 固定 CPU" docs/08-算力与驱动统一方案.md
grep -n "_rapidocr_params" -A 12 service/dramaclip/engines/analysis/subtitle_ocr.py
```

---

## 9. 一句话收尾

这个项目的**判断质量高于结构质量**：每一条棘手取舍（按集分拆、双向不覆盖、池分类显式清单、行帽棘轮、回执公理）都有文档与测试兜底，这在同类项目里很少见。欠的是**把判断变成结构的最后一步**——契约形状、分层方向、领域规则各自收成单点。做完 §6 的阶段 0–2，这个仓库会从"很懂的人能维护"变成"照着结构就能维护"。