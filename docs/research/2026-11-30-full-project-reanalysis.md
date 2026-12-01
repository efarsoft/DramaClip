# DramaClip 全项目重新分析（2026-11-30）

> 分析对象：`D:\PersonProjects\DramaClip`
> 已提交基线：`main` @ `51db349bf90737126bccc35f1474b6b306f10059`
> 上一轮审计基线：`1183ac15c1314afa7827df3d874a58f5cf2d760d`
> 工作树：存在大量并行未提交改动；本报告把 **HEAD 行为**、**当前脏树行为**、**文档漂移** 分开记录
> 方法：源码/配置/测试/文档/Git 历史复核、独立 28 项复核、提示词与追踪链专项审计、质量门复跑
> 边界：只做分析与报告；未实施业务修复，未提交、推送、发布、打 tag，未调用付费云端模型

---

## 0. 一页结论

**项目已从“功能能不能跑通”进入“提交边界、运行时真值和规模化质量能不能闭环”的阶段。**

1. **真实修复已经落地一批，不是只改了提交标题。** 旧审计后的 20 个提交覆盖了进度尾值、握手版本、通知契约、取消、CSV 原子导入、模型落位恢复、TTS 试听缓存、设置页与轮询恢复、trace/工具产物轮转等。旧 28 项中已有 **5 项闭环、20 项部分完成、3 项未完成、0 项不适用**。
2. **当前最大交付风险是“代码能力”和“已提交能力”不一致。** StorySpine、复述反馈、15 类题材、确定性文案修复、prompt_eval、rule_coverage、LLM 打点等主要在脏树；它们尚未进入 `51db349`，不能写成 HEAD 已交付。
3. **剩余问题不是继续堆功能，而是先把不可信状态修掉。** 真实 Router 写入缺集成证据、force download 仍可能先删旧资产、Agent 生产链不等分析也不出片、内部异常仍回传原文、静音探针失败仍可能被解析成“无静音”、narration 导出 TTS 缓存身份不完整。
4. **质量证据有实质进步，但还不能宣布稳定基线。** 第四批 M0 得到首轮/终稿复述均 6/6、硬违反 0/6；但 rubric 与前三批不同、每批角度不同、n=6，且属于单批脏树结果，不能与历史批次直接排序。
5. **下一阶段顺序：R0 发布止损 → R1 安全边界 → R2 运行时真值 → R3 取消与长集资源 → R4 恢复与文档 → R5 质量增长。** 内容自进化不应抢在发布止损之前。

---

## 1. 基线与证据口径

### 1.1 Git 增量

| 项目 | 数值 |
|---|---:|
| 旧审计基线 | `1183ac15c1314afa7827df3d874a58f5cf2d760d` |
| 当前 HEAD | `51db349bf90737126bccc35f1474b6b306f10059` |
| 区间提交数 | 20 |
| 已提交文件变化 | 82 files |
| 已提交代码变化 | +1698 / -228 |
| 当前 tracked diff（取证时） | 51 files，+1654 / -2049 |
| staged diff（取证时） | 0 |

最近五个已提交修复：

- `51db349`：trace 与 tools 产物启动期轮转，按保留期和文件数封顶。
- `22f6bb2`：Agent 网关请求体上限、并发闸、纯读方法走只读 Router。
- `c91d83f`：结算 CSV 限额与单事务。
- `86b768c`：模型导入落位失败恢复旧资产、删除失败诚实报告。
- `19b1569`：长任务取消贯穿，取消时杀子进程。
- `3d23a2e`：随迁 `029_plan_defects` 迁移。

### 1.2 状态定义

- **完成**：核心行为已在 HEAD 或代码/单测层闭环；仍存在的真机验证项单独列出，不冒充已完成。
- **部分**：主路径已修，但仍有可指出的残余缺口，或实现只在脏树、或缺真实 Router/故障注入证据。
- **未完成**：主行为仍未实现，或现有实现与目标契约明显不符。
- **不适用**：当前产品边界下确实无需做。本轮没有项目落入该档。

### 1.3 快照纪律

并行会话在同一棵树上持续修改文件。取证期间 tracked diff 从 53 files / +1590 / -2048 变为 54 files / +1592 / -2049，说明“审计期间工作树仍在移动”。因此：

- 所有源码结论都按最终读取时的内容复核；
- 质量门结果必须附带终轮工作树快照；
- 若终轮前后快照不一致，结果只能标为 provisional；
- 本报告不覆盖、不清理、不暂存任何外来改动。

---

## 2. 项目现状：哪些已经成立

### 2.1 产品链

当前主链已经完整：

```text
项目/剧集导入
  → ASR / OCR / 场景 / 音频 / 视觉分析
  → 转写精炼与语义增强
  → 解说规划 / 复述 / 局部重写
  → TTS / BGM
  → FFmpeg 两阶段渲染
  → 导出 / 自检 / 发布数据回流
```

- 桌面端：Electron 44.2、React 19.2、TypeScript 5.9 strict、Ant Design 6、Zustand 5、Vite 8、Vitest 5。
- 服务端：Python sidecar、JSON-RPC 2.0、loopback TCP + NDJSON、SQLite WAL、线程池、jobs、notifications、取消事件。
- 契约：schema / TS / Python RPC 三方各 100 个方法，集合完全相等。
- 通知：`progress.update`、`log.append`、`models.download_progress`、`models.sizes_ready` 四方集合完全相等。
- 分析模型：raw 与 semantic 签名已分离；LLM 变化不再必然触发昂贵 raw 重算。
- ASR 裁决：raw 签名故意不包含 ASR 引擎/模型/热词；ASR 配置变化通过显式“重转写选中”应用。旧验收口径已失效，不能据此重新判缺陷。

### 2.2 工程质量底子

值得保留的现有设计：

- 显式只读 RPC allowlist，禁止按前缀/后缀猜副作用。
- 读写连接分离，查询池与工作池分开；`system.ping` 走读线程内联，避免心跳饿死。
- SQLite 单写、WAL、迁移事务化、启动清扫中断任务、删除先进 `.trash`。
- 进度通知 500ms 合窗，并有定时尾值补偿与终态 flush。
- 导出链已有 Phase A/Phase B、loudness、BGM、AIGC 的取消接线。
- 质量政策明确：影响内容质量的降级禁止；速度/可用性降级必须可见；`unknown != ok`。
- 行帽棘轮、契约同步、文案真值、提示词结构与快照测试正在形成可回归防线。

---

## 3. 已提交 HEAD 的重点变化

### 3.1 运行时可观测性

- `transport/notify.py:55-120`：进度窗口内有定时器补发尾值；终态 `tracked()` 强制 flush 并撤 timer。
- `infra/jobs.py:252-276`：终态迁移前先把节流缓存尾值落库，失败/取消不再出现 DB 进度倒退。
- `desktop/main/services/pipe-server.ts:138-165`：握手已比较协议版本。
- 通知契约测试已改为 AST 收集全部 `_emit(...)`，不再依赖三个手写样本。

**判断：** P1-6、P1-10 已闭环；P1-9 主行为已修，但仍缺完整握手矩阵，故为部分。

### 3.2 写入、模型与资源恢复

- `service_app.py:45-91`：显式纯读 allowlist；写方法不会因前缀误入查询池。
- `service_app.py:269-282`：只读 Router 已注入 AgentGateway，纯读方法走只读连接。
- `importer.py`：落位异常会恢复旧 backup；删除失败不再无条件 `ok=True`。
- `api/export.py::import_settlement_csv`：2MiB、10000 行、单字段 200 字上限；`set_publish_data_many()` 单事务提交。
- `api/tts.py`、`api/tools.py`：试听与长文缓存已加入 API key/model/device 身份。
- `llm_trace.py`、`api/tools.py`、`service_app.py`：启动期清理 LLM trace 与 tools 产物，保留期和文件数双重封顶。

**判断：** P2-3 在代码/单测层闭环；P1-13 仍部分，原因见 §6；P2-6 仍部分，原因见 narration 导出缓存；P2-4 的保留策略已闭环，但脱敏、原子写与并发命名仍未完成。

### 3.3 取消与 UI 恢复

- `19b1569` 后，encoder Phase B、loudness、AIGC 等阶段已有取消接线。
- `loudness.py` 用短 `communicate(timeout=0.5)` 轮询，取消时杀 ffmpeg。
- BGM 取消落 `cancelled`，曲库目录使用 `context.data_dir / "bgm"`。
- `SettingsPage.tsx` 已有首屏失败态与 retry。
- `JobsFeed.tsx` 已有 in-flight guard。

**判断：** 取消和 UI 恢复都有实质进展，但最终完成竞态、不可取消阶段、effect 重建后的旧请求、BGM 中段合成/转码仍未闭环。

---

## 4. 当前脏树：提示词与自进化链

### 4.1 已出现的实现

| 能力 | 当前状态 | 作用 |
|---|---|---|
| LLM trace 打点 | 脏树 | `LlmClient` 记录 prompt hash、token usage、calls |
| 15 类题材 | 未跟踪新模块 | 单一真相源，派生分类、表达重点、样式映射 |
| 确定性文案修复 | 未跟踪新模块 | 数字中文化、剥元叙述前缀、段内完全重复句合并 |
| StorySpine | 脏树 | 主角/目标/对手/交易/转折/悬念，带原文证据 |
| retell feedback | 脏树 | 以原文锚点反馈“没记住/误记”，最多局部重写 3 槽 |
| prompt_eval | 未跟踪新工具 | 冻结样本、生产出稿、A/B 盲评、双向呈现、独立裁判 |
| rule_coverage | 未跟踪新工具 | AST 对照规则原文、Finding、模板占位与确定性后处理 |
| fusion 分块对齐 | 脏树 | 超过 800 万格预算后按时间窗与字流积分块，短输入仍走整集 NW |
| prompt 结构/快照/唯一性测试 | 未跟踪新测试 | 守硬软规则、自检、措辞、规则重复与相似度 |
| trace 轮转 | HEAD `51db349` | 启动期按保留期/文件数清理 LLM trace 与 tools 产物 |

### 4.2 数据流

```text
SPECS + settings 覆盖
  → prompts RPC
  → UI 编辑
  → prompt 渲染
  → LlmClient
  → ContextVar(trace_id / usage / prompt)
  → logs/llm/*.json
  → narration RPC
  → 原始 JSON / plan_data
```

题材分类落 `episode_analysis.genre`，首集题材会注入整轮解说重点。当前 UI/TS 对 `spine`、`role`、`defects` 的展示仍不完整：后端存了，前端没有完整消费。

### 4.3 必须保留的风险判断

1. **交付状态**：上述能力大多未提交，不能算 HEAD 能力。
2. **trace 写盘**：`llm_trace.py:128` 仍直接 `path.write_text`，无原子替换、无锁、无脱敏；`OSError` 仍可能静默吞掉。`51db349` 已解决“留多久”，但没解决“写得安全”。
3. **并发命名**：脏树 retell 文件名已加入 trace_id，但无 trace_id 时仍可能覆盖；缺并发回读测试。
4. **上下文残留**：提示词审计指出 `_PROMPT_KEY` 可能跨调用残留；需要在嵌套/异常路径补测试。
5. **规则门禁**：`rule_coverage --strict` 仍忽略 `unplaced_rules`，严格模式没有覆盖全部登记规则。
6. **StorySpine 文档漂移**：M0 文档称六项非空，代码 `_SPINE_REQUIRED` 只强制 protagonist/goal/counterpart/cliffhanger；transaction/turn 默认“没有”。
7. **复述门边界**：ungrounded confusion 只留痕；缺失/空 transfer 本身不会导致 fail；retell 是软信号，不阻塞 export。这是产品口径，不是隐藏硬门。
8. **题材泛化**：首集 genre 代全 run 是否合适需要产品确认；关键词规则也可能重复，需用跨题材样本验证。
9. **prompt_eval 成本**：工具会调用付费 LLM；本轮未执行，后续必须单独授权。
10. **fusion 分块边界**：脏树新增 300 秒窗与 800 万格预算，30 项 fusion 单测通过；但预算常量没有真机峰值证据，跨窗字幕的佐证范围会变窄，单条超预算仍放行，且没有取消检查。不能据此宣称长集资源已闭环。

---

## 5. M0 质量基线：进步与证明边界

### 5.1 首批基线

- 10 集，full/cross，K=3，共 6 条方案。
- 模型：DeepSeek `deepseek-flash`。
- 硬违反：0/6。
- 首轮复述通过：2/6；终稿：4/6。
- 总 token：195,319；单方案：32,553；每个通过方案：48,830。

### 5.2 第四批反馈基线

- job：`9a4468441ba7403faead7a6388f39138`
- DB：`data/eval/tmp_baseline4/data.db`
- run：`data/eval/tmp_baseline4/eval/runs/20261130_122458/`
- 首轮复述：6/6；终稿：6/6；重写触发：0。
- 硬违反：0/6；非空 defects：0/6。
- 总 token：158,480；单方案：26,413。
- full：3/3，61,904 token；cross：3/3，96,576 token。

### 5.3 不能越过的结论边界

第四批 rubric 从 `has_goal/has_suspense` 改成四个 `answers` 与 grounded confusions，且每批角度不同。因此：

- 6/6 是好信号，但不能直接与前三批比较后宣布“提升 33%”；
- n=6 不是稳定统计基线；
- 这是单批脏树结果，不是 HEAD 结果；
- 仍缺跨剧、跨题材、跨模型、重复批次与人工复核；
- 下一步应冻结样本、裁判与 rubric，再做同口径重复 A/B。

---

## 6. 旧 28 项整改复核矩阵

| 编号 | 状态 | 当前证据与残余缺口 |
|---|---|---|
| P0-1 | 部分 | 显式只读分类已在 HEAD；仍缺真实 `_on_message → executor → router` 写集成测试；force download 仍先删旧资产。 |
| P0-2 | 完成 | 旧字幕集成阻断已消除；mypy 通过。当前 ruff 失败来自另一条新增 fusion 测试，见 §8。 |
| P1-1 | 完成 | raw/semantic 签名已拆；只改 LLM 不再触发 raw 重算。 |
| P1-2 | 部分 | cloud→local 与 runtime 配置标识重建已实现；旧 transcriber worker 未安全回收，`AsrEngine` 无 `close()` 契约。 |
| P1-3 | 部分 | 关于页已区分本地媒体与可选云端；README 第 8 行仍有“素材不出本机”绝对表述。 |
| P1-4 | 未完成 | produce_chain 不等待 analysis 终态，不出片；只返回两个 job_id。 |
| P1-5 | 部分 | 部分网络错误已脱敏；Router 内部异常仍回传 `str(exc)`，流式错误未统一。 |
| P1-6 | 完成 | 定时尾值补偿与终态 flush 已实现。 |
| P1-7 | 部分 | ffmpeg 失败有 degraded note；但 `check=False`，非零退出仍可能被解析成“无静音”，没有 `pass=None` 检查项。 |
| P1-8 | 部分 | 脏树 retell 文件已加 trace_id；无 trace_id 仍可能覆盖，缺并发测试。 |
| P1-9 | 部分 | 握手已比较版本；缺 1/2/缺失/字符串脏值完整矩阵。 |
| P1-10 | 完成 | schema/TS/Python 通知集合相等，测试遍历真实 Notifier。 |
| P1-11 | 部分 | 多数长 subprocess 已接取消；render 完成到 `mark_completed()` 间无最终 cancel check，segment cleanup 只在成功路径。 |
| P1-12 | 部分 | CosyVoice 有 watchdog/锁恢复进展；仍需假 worker 不输出 ready/应答的完整超时与重建验证。 |
| P1-13 | 部分 | 删除诚实、落位异常恢复已实现；verify 返回 false 不恢复、新 child 可能残留、restore 失败只记日志。 |
| P1-14 | 未完成 | 同大小已存在文件直接信任，未本地校验内容哈希。 |
| P1-15 | 部分 | 脏树 fusion 已加时间窗/分块预算，30 项单测通过；OCR 仍整片 1fps 抽帧落盘，fusion 无取消，单条超预算仍放行，缺真机内存峰值与边界质量证据。 |
| P2-1 | 部分 | 预览已同时考虑原路径与 realpath；IPC 仍无 sender/frame/origin 校验，shell 通道仍接受任意路径，openExternal 无 scheme allowlist。 |
| P2-2 | 部分 | 已有 2MiB body 上限、并发 8、纯读走只读 Router；仍先排干超大声明 body，无 timeout/rate limit，且直接 `Router.dispatch` 未走统一执行池。 |
| P2-3 | 完成（代码/单测层） | CSV 限额与单事务已实现；真实 Router 路径仍依赖 P0-1 的集成证据。 |
| P2-4 | 部分 | HEAD 已有 trace/tools 轮转；仍无 trace 脱敏、原子写、并发命名保证。 |
| P2-5 | 部分 | BGM 取消落 cancelled、曲库目录改 context；合成/转码中段不可中断，`bgm_runtime_status()` 仍用全局 data dir。 |
| P2-6 | 部分 | 试听/工具缓存已补服务身份；narration 导出缓存仍只含 text/engine/voice/speed，不含 key/model/device。 |
| P2-7 | 部分 | 坏 JSON 仓储已降级不炸；前端 `planCards.ts`、`PlanCard.tsx` 仍直接访问 `narration_texts`。 |
| P2-8 | 部分 | 设置页已可 retry；JobsFeed guard 是 effect-local，drawer/fast 变化会重建 effect，旧请求未 abort。 |
| P2-9 | 部分 | Windows service CI 仍只跑 quality_eval；release 不要求完整绿色 CI；quality_eval 自对齐且 unknown 在 `--check` 退 0。 |
| P2-10 | 部分 | 数据模型仍写 K=1、迁移 015；README 模式数与主 ASR 路径漂移；多个模型许可仍待复核，且错误声称仓库无 LICENSE。 |
| P2-11 | 未完成 | SenseVoice hotwords 未转发，丢弃字级时间戳并合并为单段；设备真值仍需按引擎核实。 |

**汇总：5 完成 / 20 部分 / 3 未完成 / 0 不适用。**

---

## 7. 剩余风险按影响排序

### R0：发布止损与证据门

1. **force download 的数据可用性风险**：`api/models.py` 仍先 `delete()` 再建下载任务；失败可能留下“旧模型已删、新模型未就绪”。
2. **真实写路由缺集成证据**：allowlist 源码正确，但生产入口 executor/router/readonly 的完整链路没有一条真实集成测试钉死。
3. **narration 导出 TTS 缓存身份不完整**：`synthesis.py:56-63,82-83` 的缓存键和内容寻址只含 text/voice/engine/speed；切换云端账号、密钥、模型或设备后可能复用旧音频。
4. **本地运行时下载信任缺口**：`downloader.py:322-330` 同大小文件直接完成，不本地校验内容哈希。
5. **模型导入回滚不完整**：`importer.py:526` 的 restore 无法覆盖新引入 child；`post["ok"] == False` 不进入异常恢复。
6. **发布绿灯证明边界**：release 不依赖完整 CI；Windows 后端测试覆盖不足；`quality_eval` 的算法夹具不等于真实模型质量。

### R1：安全与输入边界

1. **内部异常泄露**：`transport/rpc.py:84-85` 把 `str(exc)` 作为内部错误返回。
2. **Electron 边界**：IPC 无 sender/frame/origin 校验；`shell:copyFiles`/`shell:reveal` 接受任意路径；`openExternal` 无 scheme allowlist；`sandbox=false`。
3. **Agent 网关资源边界不完整**：413 前排干巨大 body；无请求超时/限流；未复用统一执行池。
4. **trace 隐私与完整性**：无脱敏、无原子写、写失败可能静默；轮转不能替代这些保障。

### R2：运行时真值

1. **Agent produce_chain 名实不符**：不等待分析、不导出，只返回 job_id；新项目会立刻规划失败，旧项目可能使用旧分析。
2. **静音探针误报**：ffmpeg 非零退出仍可能被解析为“没有静默”。
3. **导出最终取消竞态**：渲染完成后、标记完成前没有最终取消检查；失败/取消的临时段清理不完整。
4. **坏 plan 前端崩溃**：仓储已容错，UI 仍直接假设 `narration_texts` 存在。
5. **轮询重叠**：effect-local guard 在依赖重建时失效，旧请求未 abort。

### R3：取消与长集资源

1. **OCR 全片落盘**：`subtitle_ocr.py:352` 仍按 1fps 抽帧并保存全部帧，无预算、无保证 finally 清理。
2. **融合矩阵分块但未闭环**：脏树 `fusion.py:273-386` 已按 300 秒窗与 800 万格预算分块；单条超预算仍放行，无取消，跨窗对齐质量与真实峰值未验证。OCR 整片抽帧落盘仍是独立缺口。
3. **BGM 不可取消中段**：合成与转码只能等阶段结束。
4. **SenseVoice 能力边界**：hotwords 未转发，字级时间戳丢失，无法发挥 OCR 融合优势。

### R4：文档与恢复

- `README.md:8`：绝对数据边界话术。
- `README.md:14`：10-mode badge，与九模式 UI 不一致。
- `README.md:92`：仍把 paraformer 当主 ASR 路径。
- `docs/service/04-数据模型.md:141-143,355`：迁移仍引用 015，默认 K=1；当前 migration 029、默认 K=3。
- `docs/model_licenses.md:24-36`：多个现役模型待复核；声称仓库无 LICENSE，但根 `LICENSE` 存在。
- M0 文档 §9：StorySpine 六项非空说法与代码四项强制不一致。

---

## 8. 质量门与验证证据

### 8.1 终轮结果

最后一轮门禁启动时 HEAD 为 `51db349`，完整工作树内容摘要为 `0980dd06da9ff424d18ed81c1a744e94b76176adbd3a985aee7b051f0bdf82ce`（HEAD + tracked/staged binary diff + 全部未跟踪文件内容）。并行会话在审计期间写入过 fusion 分块实现与测试，因此下表按实际命令结果记录，不把中途结果冒充稳定终态。

| 门禁 | 结果 | 证据 |
|---|---|---|
| 后端 ruff | **失败** | `test_fusion.py:369,395` 使用 `pytest.MonkeyPatch` 但未导入 `pytest`，2 个 F821 |
| 后端 mypy | 通过 | 209 个源文件无问题 |
| 后端全量 pytest | 通过 | 1 skipped；两条依赖弃用警告 |
| fusion 专项 pytest | 通过 | 30 项 |
| Desktop typecheck | 通过 | app/node 两个 tsconfig |
| Desktop build | 通过 | client/electron/preload 均构建 |
| Desktop lint | 通过（有警告） | 0 errors，10 warnings |
| Desktop vitest | **失败** | 111 files：110 passed / 1 failed；874 tests：873 passed / 1 failed |

ruff 的失败点是新增未提交测试，不是 HEAD 回归；但它确实是当前工作树红门，不能写成“后端全绿”。文档收尾后会再次扫描本轮两份文档并记录最终内容摘要。

### 8.2 已知的非业务失败

Desktop `copyTruth.test.ts` 会扫描 `docs/research/**`。当前失败来自两份更早的未跟踪报告：

- `docs/research/2026-11-25-full-project-reanalysis.md:533`
- `docs/research/2026-11-26-optimization-review.md:125`

本报告没有修改这些外来文档；它们是既有工作树事实，不是本次新增回归。

### 8.3 证明边界

- 单测绿灯不等于真机 DoD。
- 离线 `quality_eval` 不等于真实 ASR/CER/词界/选段质量。
- 静态安全审计不等于已经证明可被远程利用，也不等于边界可以长期不设。
- 脏树通过不等于 HEAD 通过；HEAD 通过也不代表脏树新能力已交付。

### 8.4 独立复核与裁决

本轮另有两条独立审计：一条按旧 28 项逐条复核，一条专查提示词/trace 链；两者基线早于当前 HEAD，本报告已把其结论回读到当前源码。三处判定分歧裁决如下：

- **P1-2 维持部分**：独立复核建议完成，但旧 transcriber worker 仍无 `close()` 契约；raw 签名不含 ASR 配置是既定裁决，不重开。
- **P1-13 维持部分**：独立复核建议完成，但 verify 返回 false、新 child 残留与 restore 失败处理仍未闭环。
- **P2-6 维持部分**：试听/工具缓存已补身份，但 narration 导出缓存仍缺 key/model/device。
- **P1-15 从未完成调整为部分**：脏树新增分块对齐且 30 项单测通过，但 OCR、取消、峰值与边界质量仍未闭环。

---

## 9. 未验证 / 需真机验证

### 9.1 本轮未执行

- 真实云端 LLM/ASR/TTS/VL 调用。
- 完整安装包构建、NSIS 安装/升级/卸载、sidecar 冒烟。
- 真实长集 OCR/fusion 内存峰值与取消时间。
- 真实模型许可逐字复核与商业法律结论。
- 真机 GPU/CPU 设备回执、TTS 自然度、BGM 节拍与响度。
- 高 DPI、键盘导航、焦点顺序、屏幕阅读器、200% 缩放。

### 9.2 下一步真机验收重点

1. Windows 中文路径、权限、杀软、Electron/sidecar 启动与强杀边界。
2. NVIDIA CUDA 与非 N 卡 CPU 回执；ASR/TTS/VL 实际设备与性能。
3. 接近或超过 2 小时样本的 OCR 抽帧、fusion、磁盘峰值和取消。
4. FFmpeg 硬编码/软编码回退、concat、AIGC remux、selfcheck 端到端结果。
5. 云端启用前的告知、计费提示、关闭方式与实际外发内容类别。
6. 九模式在真实成片上的内容、叙事、技术质量与平台适配。

---

## 10. 最终判断与路线图

当前项目不需要再证明“有没有完整产品形态”。它需要证明：

1. **已提交版本可信**：写路由、模型回滚、缓存身份、异常脱敏、发布门都有可复核证据。
2. **运行时状态可信**：取消、进度、检查结果、Agent 链、worker 生命周期都不说假话。
3. **长任务有界**：OCR/fusion/BGM/网关在坏输入和长集下不会无限占用资源。
4. **质量提升可测**：prompt/trace/retell 先冻结同口径基线，再决定 T5/T6/T7 与批三投入。

执行顺序与任务拆分见：

- `docs/superpowers/plans/2026-11-29-remediation-priority-roadmap.md`

**建议第一切片：** R0-1 真实写路由与 force 回滚 → R0-4 模型导入完整回滚 → R0-5 下载内容校验 → R0-6 CI/release 证据门 → R0-7 许可门 → R0-8 narration 导出缓存身份。它们直接决定下一版是否可发布，且不依赖提示词内容决策。
