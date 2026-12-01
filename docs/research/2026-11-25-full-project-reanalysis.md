# DramaClip 全项目重分析报告（2026-11-25）

> 分析日期：2026-11-25  
> 分析对象：`D:\PersonProjects\DramaClip` 当前工作树，而非仅干净 HEAD  
> HEAD：`6bce4507685ad4d438facc9967a5049b3f01a441`（`6bce450 docs: 更新微信群二维码——裁剪自最新群聊分享码，README 与关于页两处同步`）  
> 分支：`main...origin/main`  
> 工作树：**不干净**。存在并行会话的未提交改动；本报告没有清理、暂存、提交或重置任何内容。  
> 分析边界：只读源码/配置/测试/Git 历史研究，唯一写入是本报告。测试针对当前脏工作树；未启动真实导出、未调用真实付费模型、未写业务数据库、未跑完整安装包构建、未做真机 GPU 验收。并行未提交文件只作为“当前工作树状态”分析，**不算 HEAD 已交付能力**。  
> 路径约定：下文 source pointer 除特别说明外均相对于仓库根；行号以本次分析时的工作树为准。

## 0. 执行摘要

DramaClip 当前已不是简单的“本地转写 + 模板剪辑”原型，而是一个以 Electron 桌面壳、Python sidecar、SQLite 和 JSON-RPC 为核心的完整本地优先生产工具。当前版本为 `0.2.6`，主链路覆盖项目/剧集扫描、OCR/ASR/场景/音频分析、LLM 语义与 narration、TTS/BGM、FFmpeg 两阶段渲染、自检、作品与发布数据回流、任务队列和 Agent 网关。版本与依赖见 `package.json:4-17`、`desktop/package.json:4-45`、`service/pyproject.toml:5-67`。

本次最重要的结论如下：

1. **存在已复现的 P0 路由缺陷**：`jobs.*`、`models.*` 前缀和显式清单中的 `export.import_settlement_csv` 被送入只读 SQLite 连接。清理任务、模型下载/安装/导入、结算 CSV 写入会失败；force 下载还可能先退役旧模型再因建任务失败而中断。证据与临时数据库复现见 §5.2、§11.1。
2. **当前工作树不能通过 Python 质量门**：Vitest、TypeScript、pytest 均通过，但 ruff 与 mypy 失败，全部来自并行未提交的字幕拆行/Edge 词界线，其中未跟踪 `narration_lines.py` 有 3 个未定义 `replace`。这不是 HEAD 的已提交失败，但当前工作树不可直接合入/发版。见 §9.2、§11.2。
3. **“全本机、素材不上传”的产品话术与默认实现冲突**：默认 TTS 是微软 Edge 云端，另有 Dashscope 云端 ASR/TTS 和 OpenAI 兼容云端 VL/LLM。README 与关于页仍写全部本机，可能在用户不知情时外发旁白文本、音频分片或画面帧。见 §6.2、§11.4。
4. **协议方法集合一致，但运行时契约仍有缺口**：schema/TS/Python 三方均为 100 个 RPC 且集合完全相等；然而握手不校验协议版本，Router 不按 JSON Schema 校验参数，`models.sizes_ready` 已实际使用但未进入通知 schema，现有通知契约测试因此假绿。见 §4。
5. **测试规模很大，但证明边界必须说清**：前端 108 个文件/849 个 Vitest 用例通过；Python 2345 passed/1 skipped。Windows service CI 只跑离线 `quality_eval --check`，该夹具的 CER 与词界是自对齐，不能证明真实 ASR/选段质量；release workflow 也不直接运行完整 CI 测试矩阵。见 §9。

---

## 1. 研究方法、仓库约束与历史对照

### 1.1 仓库约束

- 未发现项目级 `AGENTS.md` 或 `qoder.md`；唯一 Glob 命中来自 `node_modules/recharts/AGENTS.md`，与本仓库无关。
- 已读 `README.md`、`service/README.md`、`protocol/README.md`、`docs/00-架构决策记录.md`、`docs/02-总体架构与文档地图.md`、`docs/03-IPC协议规范.md`、`docs/04-代码质量规约.md`，以及 desktop/service 设计文档。
- 旧 `docs/research/2026-11-09-*` 只用于历史对照，没有把旧报告结论直接当作当前事实。
- 本次没有调用项目知识卡检索，没有派生子代理。

### 1.2 Git 基线与工作树

本次执行了 `git rev-parse HEAD`、`git status --short --branch`、`git diff --stat`、`git diff --numstat`、`git log` 和范围 diff。当前已跟踪修改为 5 个文件，250 insertions/124 deletions：

- `service/dramaclip/api/export_render.py`
- `service/dramaclip/engines/subtitle/ass_generator.py`
- `service/dramaclip/engines/tts/engines/edge.py`
- `service/tests/engines/subtitle/test_ass_burn.py`
- `service/tests/engines/subtitle/test_subtitle.py`

未跟踪文件 5 个：

- `service/dramaclip/engines/subtitle/narration_lines.py`
- `service/tests/tools/test_copy_ab.py`
- `service/tools/copy_ab.py`
- `service/tools/copy_ab_core.py`
- `service/tools/copy_ab_score.py`

已跟踪改动的主要内容是 Edge 显式请求 `WordBoundary`、ASS 按词界/句界拆行，以及导出旁白行从 `.cues.json` 取真实词时；`export_render.py` 已引用未跟踪的 `narration_lines.py`。因此**干净 HEAD 不具备这项完整能力**，不能用当前工作树的该功能描述 HEAD。未跟踪 `copy_ab*` 未纳入交付能力判断。

### 1.3 相较 2026-11-09 的真实增量

历史基线取 `def0f4e244cb0f4e1752920ea799f5e2da263d78`（2026-11-09）。`git diff --stat def0f4e...HEAD` 为 **335 files changed, 27173 insertions(+), 5108 deletions(-)**。代表性已提交增量：

- 版本升至 0.2.6：`bcb3b969`、`a8bf6d5d`。
- 首页零配置试跑与首启模型安装：`8f5bba3e`、`31ceb430`、`bb68115a`。
- 发布数据五维对账、结算 CSV、作品报告：`18d19a40`、`e8b2ffb6`、`8f647ba0`、`1da4b329`。
- narration 整篇叙事试验线及复述/画面预算/去重/钩子/评审闸：`5d385375`、`ba6b31b7`、`d2304d65`、`b0175607`。
- BGM 首拍起播、干音电平、TTS 运行环境与 ASR 多引擎拆分：`74e7b571`、`80c89558`、`a8552e54`、`0c39fefd`。
- 模型下载后真加载/推理自检与 VL 自检：`f3179ab6`、`1c86b6c2`。
- 查询池/只读连接、WAL 维护、通知节流意图、日志闭环：`defa210b`、`839c6af9`、`3f20e320`。
- 存储迁移事务化、只读 URI 转义、备份轮转：`0e143b10`。
- FFmpeg UTF-8 解码、试跑编排、集 ID 错键与成绩单读数修复：`629de48d`、`f17c1de4`。
- 微扰动默认关闭及缓存签名修复：`b2c091aa`、`e105756c`。

这些增量说明产品能力确实大幅前进；但新增能力也引入了新的契约、资源和隐私边界，不能把提交数量直接等同于可靠性。

---

## 2. 当前产品与技术架构

### 2.1 系统分层

| 层 | 当前实现 | 主要证据 |
|---|---|---|
| 桌面宿主 | Electron 44.2.0、React 19.2、TypeScript 5.9 strict、Ant Design 6、Zustand 5、Vite 8、Vitest 5 | `desktop/package.json:16-45` |
| 主进程 | 窗口、IPC、自定义媒体协议、sidecar 进程管理、存储迁移 | `desktop/main/index.ts:19-173`、`desktop/main/ipc.ts:74-200` |
| 本地传输 | Electron 监听 `127.0.0.1:0`，Python 作为 TCP 客户端；NDJSON + JSON-RPC 2.0；单连接 | `desktop/main/services/pipe-server.ts:1-70,104-153`、`service/dramaclip/transport/connection.py` |
| 握手 | 随机 64 hex token；10 秒握手超时；心跳失败退避重启 | `desktop/main/services/service-manager.ts`、`pipe-server.ts:94-153` |
| 服务端 | Python >=3.12、Pydantic v2、ThreadPoolExecutor、Router、AgentGateway | `service/pyproject.toml:5-19`、`service/dramaclip/service_app.py:154-266` |
| 重模型运行时 | 主 sidecar 打包态零 torch；FunASR/Kokoro/IndexTTS/CosyVoice 在独立 `tts-venv`（Python 3.11）worker 执行 | `service/pyproject.toml:28-67`、`scripts/build-service.py:31-71,158-191`、`service/dramaclip/infra/model_manager/tts_runtime.py:1-22` |
| 存储 | Python 独占 SQLite，WAL、外键、busy timeout；写连接串行化，查询独立只读连接 | `service/dramaclip/infra/storage/db.py`、`service_app.py:235-253` |
| 媒体 | FFmpeg/ffprobe、ASS/SRT、硬编码探测、loudnorm、selfcheck、AIGC remux | `service/dramaclip/engines/exporter/*`、`service/dramaclip/infra/ffmpeg/*` |

### 2.2 启动与打包边界

- `service/dramaclip/__main__.py` 在导入业务模块前设置 `HF_HUB_OFFLINE=1`，将 stdout/stderr 重配置为 UTF-8；地址或 token 缺失时退出码 2。
- `service_app.py:154-244` 的启动顺序为：日志 → SQLite 连接 → 备份 → 迁移 → CUDA DLL → settings → 任务/集/导出/项目残留清扫 → trash 30 天轮转 → WAL 维护 → GPU/模型/runtime 预热 → 执行池 → Router/AgentGateway → serve。
- 开发态 sidecar 优先 `service/.venv`，再根 `.venv`，再 PATH Python；打包态使用 `resources/dramaclip-service/dramaclip-service.exe`。spawn 继承主进程环境并注入地址/token/data/resources。
- `scripts/build-service.py:96-150` 使用 PyInstaller onedir，收集 `dramaclip`、jieba、faster-whisper 数据和 TTS worker 源码；构建后读取 CArchive/PYZ TOC，发现 torch 系或读不到 TOC 都拒绝发布。
- `desktop/electron-builder.yml:16-34` 将 renderer/main/preload 放入 asar，ffmpeg/fonts/face-detect/selftest/字幕预设/narration styles/sidecar 放在 asar 外白名单；模型不随包。字体 OFL 文本显式纳入 files（`:19-22`）。
- Windows 产物为 NSIS + zip、x64、perMachine false；卸载可选删除模型与运行环境（`:35-49`）。

### 2.3 设计决策落实情况

- ADR-002 的环回 TCP 已在代码落实；`service/README.md:3-4` 和 `protocol/schemas/common.json:46-50` 仍写命名管道/Unix socket，属于文档漂移。
- ADR-006 的 SQLite 由 Python 独占基本落实；Electron 只通过 RPC 访问，存储迁移前检查 active jobs（`desktop/main/ipc.ts:145-170`）。
- ADR-009 的只读资源/运行数据分离基本落实：资源在 `resources/`，运行数据在 userData/data 或开发态 `DRAMACLIP_DATA_DIR`。
- ADR-010 的“画幅跟随首集、等比适配补黑、不裁不拉”在 `encoder.resolve_canvas()` 落实（`engines/exporter/encoder.py:234-280`）。
- ADR-008 的内置字幕预设只读、用户预设入库方向与现有一致。

---

## 3. 核心业务链路、数据模型与同步/异步边界

### 3.1 项目与剧集摄入

`service/dramaclip/api/project.py` 提供 create/list/get/delete/rename/update_settings/duplicate/scan_episodes/dashboard_summary/ensure_covers/reorder_episodes。

- `project.create` 只校验 name/source_path 非空且目录存在。
- `scan_episodes` 同步遍历目录、自然排序、逐集 ffprobe、全量替换 episodes、截项目/集封面，然后按阈值自动分析或预筛；没有显式总时间预算。
- 默认 `analysis.full_threshold=15`：≤15 集全量分析，>15 集先预筛（`infra/config.py:20-23`、`api/analysis.py:69-87`）。
- `ensure_covers` 有 8 秒预算，死路径跳过并返回 remaining，前端可涓流续拍。
- `reorder_episodes` 校验 ids 与项目集一致。

### 3.2 分析链路

真实入口是 `analysis.start` / `analysis.prescreen`，两者都创建 job 后投递工作池（`api/analysis.py:113-137,212-250`）。

1. 全局 `threading.Semaphore(2)` 限制同时两个分析任务；同项目另有 active ingest 守卫，防止两个任务写同名中间 wav（`api/analysis.py:37-38,90-110`）。
2. 默认纳入 pending/prescreened/failed/analyzing，以及源签名失配的 done 集（`:217-226`）。
3. 单集第一层：提取 16k wav → ASR → 场景 → 音频特征；OCR 提供字幕带/逐行框/驻留窗，视觉会话可选（`engines/analysis/pipeline.py:77-120`、`api/analysis_job.py`）。
4. ASR/OCR 融合的裁决是**文本取 ASR，时间与分行取 OCR，置信度不参与裁决**（`engines/analysis/fusion.py:1-18,124-163`）。
5. 第一层产物先落库；语义层完成才 mark_done。语义失败可保留 raw 续跑；单集失败不中断其余，全部失败才把 job 标 failed。
6. OCR/视觉/LLM 精炼失败多为降级留痕，不阻断主分析；转写时间轴坍缩时丢弃 speaker 标签，避免错误人物关系进入 LLM。
7. `analysis.update_asr` 拒改 analyzing 集；`speaker_mapping` 存项目 settings，避免跨剧泄漏；`resync_semantic` 只重跑语义。

分析签名当前由文件 path/size/mtime_ns、OCR 通道和 LLM stamp 组成（`analysis_job.py:80-125`、`pipeline.py:60-74`）。这导致两类问题：只改 LLM 配置也会失去 raw 续跑；改 ASR 引擎/模型却不进入签名。详见 §11.3。

### 3.3 narration 规划

`service/dramaclip/api/narration.py` 与 `narration_plans.py` 是入口，`engines/narration/*` 是规则、LLM 和质检实现。

- 九种模式：`raw_clip`、`intro_narration`、`cross_narration`、`ultra_short_hook`、`dialogue_narration`、`full_narration`、`subtitle_flow`、`dual_host_chat`、`inner_monologue`。
- `raw_clip`、`subtitle_flow` 不生成 TTS；其余模式需要 LLM 和配音链。
- 默认每模式 3 条方案（`infra/config.py:84-88`）；`plan_variants` 校验模式、K 1~8、已完成分析集，建 narration job 并持久化 last_plan_batch。
- 角度选题 → 逐条成稿 → 同取材/重叠闸 → 落库评分；包含跨稿避重、策略卡、复述测试、评分建议和一轮重写。
- 连续 3 条方案失败停批；鉴权/额度/磁盘类首错停批；模式间固定 `time.sleep(3)`，取消只在循环边界检查。
- 复述测试是**软质检**，失败/未配置/关闭均不阻断出片（`engines/narration/retell.py`、`copy_audit.py`）。
- `generate_titles` 是同步 RPC，会注入视觉帧、逐窗台词、剧名/角度/取材集；`publish_pack` 只读组装标题/文案/标签/人工自查清单。
- `plan_trace` 用 basename 防穿越，只允许 `.json`；`llm_traces` 最多 100 条。

### 3.4 TTS、BGM 与渲染

- `engines/tts/factory.py:18-25` 支持 edge、cosyvoice_cloud、kokoro、indextts2、cosyvoice、cosyvoice3。
- Edge 和 Dashscope 是云端；Kokoro/IndexTTS/CosyVoice 是本地运行时。默认 `tts.engine=edge`（`infra/config.py:74-83`）。
- 导出入口 `export.submit` 一条方案一个 export/job，重复 plan_id 去重；坏方案逐条拒绝，好方案一起提交。
- 提交前检查低盘、LLM 额度、AIGC producer、可渲染性和配音可行性；retry 仅允许 failed，复用 export_id，并用 CAS 防并发双跑。
- 导出 job 的 LLM 等待预算为 30 分钟；TTS 占 0~35%，渲染占 35~100%。顺序为 `_ensure_voiced` → `_ensure_titles` → 可选 TTS-by-ASR → `render_export` → 清段文件 → 完成。
- `engines/exporter/encoder.py:691-810` 是两阶段导出：Phase A 逐段并行编码，Phase B concat；段级默认并行 2，最终 concat 前逐段验盘。
- 画幅跟随首集；帧率跟随首集并近似到已知白名单；段级音频统一 48k/stereo；原声/旁白混合有 sidechain 避让。
- 段缓存签名包含源文件身份、台词保护区、字幕/配音内容、微扰动开关等；tmp+replace 原子写 signature（`engines/exporter/signatures.py:22-133`）。
- 默认响度目标 −14 LUFS、−1.5 dBTP；先测量，预测真峰可承受时走确定性 gain，否则 loudnorm 两遍法（`infra/config.py:103-105`、`engines/exporter/loudness.py`）。
- BGM 床目标 −28 LUFS，首拍 0.2~20s 时提前 0.05s 起播；循环优先多副本 acrossfade，副本上限 8，尾淡出 1.2 秒（`engines/exporter/bgm_bed.py:26-42,63-132`）。
- AI 显式标注与 AIGC 元数据是两个独立开关；前者默认关，后者开启时 producer code 必填（`infra/config.py:109-120`、`engines/exporter/ai_label.py:49-86`、`aigc_metadata.py:27-58`）。

### 3.5 作品、发布数据与报告

- `export.set_publish_data` 校验平台、非负播放/点赞/分享、0~100 留存、有限非负结算金额、作品 ID 冲突；`published_at` 目前只做字符串，没有严格日期校验。
- `import_settlement_csv` 按作品 ID 匹配，匹配不到跳过，不新建发布记录；缺少明显的行数/大小上限，也没有账号字段的手工录入同款长度上限。
- `list_works` 支持 passed/failed/partial/unchecked；非法 state 静默不筛。
- `publish_report` 做五维聚合、中位数、离群点和健康线；阈值明确是初始值。
- A/B 报告要求同项目同平台、3 天窗、>=500 播放、5pp 阈值，并明确“方向性，非统计显著”。
- `delete_export` 先把成片/封面/SRT 移入 `.trash/<日期>` 再删 DB 行；文件系统与 DB 没有原子事务。
- 降级账同时写通知和 export job 的 `degraded_notes`；但静音体检自身失败当前直接 return，用户无法区分“通过”和“没检查”（`api/export_audit.py::_probe_silence_quality`）。

### 3.6 同步/异步与失败/取消语义

| 类型 | 典型方法 | 当前边界 |
|---|---|---|
| 同步 RPC | project.create/scan_episodes、settings.*、engine_configs.test、narration.generate_titles、tools.rewrite/tts | 占用工作池线程；桌面 RPC 超时只 reject Promise，不取消 Python 对端 |
| 异步 job | analysis.start/prescreen、narration.plan_variants、export.submit/retry、models 下载/安装/导入、tools.extract_start/asr_start | job 状态 pending/running/completed/failed/cancelled；进度 DB 节流 2 秒，通知独立 |
| 独立线程 | bgm.generate | daemon thread，不占统一 executor；取消当前标 failed，与统一 cancelled 不一致 |
| 可取消 | FFmpeg runner、部分 narration 分段、job 检查点 | runner 每 50ms 检查 cancel 并 kill；很多长路径没有传入 cancel |
| 不可取消/仅检查点 | 模型导入、uv 当前安装阶段、ASR、OCR 抽帧、loudness、BGM 后处理、concat、AIGC、selfcheck | 可能继续跑到完成或直到 subprocess timeout |

`jobs.cancel` 对不可中断任务诚实返回 `cancelling=False/reason`；`analysis.cancel` 即使没有可取消事件也返回 `{"ok": True}`，两者口径不一致。启动时 `sweep_interrupted()` 将 pending/running 复位为 failed，并按任务类型给出续跑提示（`infra/jobs.py:239-261`）。

---

## 4. 协议、类型与契约

### 4.1 RPC 方法集合

本次用只读脚本解析 `protocol/schemas/*.json` 的 `x-methods`、`protocol/ts/index.ts` 的 `METHOD_NAMES` 和 Python `router.register` 字面量：

- Schema：100
- TypeScript：100
- Python API 注册：100
- 三方集合完全相等

命名空间分布：analysis 11、bgm 4、engine_configs 6、engines 2、export 13、jobs 4、models 21、narration 10、project 11、prompts 3、settings 2、subtitle 2、system 3、tools 5、tts 3。

权威声明在 schema 的 `x-methods`；`Router` 注释也要求一致（`transport/rpc.py:61-74`）。IPC `rpc` 通道用 `METHOD_NAMES` 白名单拦截未知方法（`desktop/main/ipc.ts:74-82`）。

### 4.2 已落实的优点

- JSON-RPC 2.0 信封、错误码分段、通知模型集中在 `transport/rpc.py:11-58`。
- NDJSON 单行上限 16MiB；Python 响应超限时返回明确错误，不再因一次大结果杀服务（`pipe-server.ts:10`、`service_app.py:367-384`）。
- 主进程单连接、认证前只接受 hello、错误 token 拒连、迟到 close 不清掉新连接（`pipe-server.ts:77-153,185-203`）。
- 查询/工作池分类有协议全覆盖测试，避免新 RPC 漏归类（`tests/test_service_app_pool.py`）。

### 4.3 契约缺口

1. **握手不校验协议版本**：`pipe-server.ts:135-153` 只检查 token、service_version 是字符串、protocol_version 是数字，没有比较 `PROTOCOL_VERSION`。`docs/03-IPC协议规范.md:154-155` 声称版本不匹配拒绝启动，当前代码未落实。
2. **Router 不按 JSON Schema 做运行时参数校验**：`RpcRequest` 只校验信封和 params 是 dict，具体参数由各 handler 手写校验（`transport/rpc.py:31-37,76-86`）。schema 与 handler 仍可能漂移。
3. **通知 schema 漂移**：实际 `Notifier.sizes_ready()` 发 `models.sizes_ready`（`transport/notify.py:103-105`），TS `NOTIFICATION_NAMES` 和 `useEnginesData.ts:73-82` 已消费，但 `protocol/schemas/common.json:65-82` 未声明。`tests/transport/test_contract_sync.py:62-88` 只调用旧的 3 个通知，因此没有发现。
4. **TS 调用端不够“强类型契约”**：`desktop/src/services/client.ts` 的 `rpc<T>(method: string, params)` 是泛型薄封装，方法名不是编译期字面量联合；主要靠协议测试和运行时白名单。
5. **内部异常原文回传**：`transport/rpc.py:84-85` 将 `str(exc)` 作为 -32603 消息，可能带本机路径、端点或上游敏感信息，与 `docs/service/00-服务总体设计.md:65-70` 的“不回传承包内部异常”承诺冲突。
6. **文档传输口径旧**：`service/README.md:3-4`、`protocol/schemas/common.json:46-50` 仍写 named-pipe/unix-socket。

---

## 5. 存储、任务、通知与数据可靠性

### 5.1 SQLite 与仓储

- 写连接使用 `SerializedConnection`，`check_same_thread=False`；`_call_lock` 防驱动层并发误用，`_tx_lock` 标记写事务归属并允许同线程重入；失败回滚。
- `_ResultCursor` 在锁内物化所有行，避免共享连接游标被其他线程重置。
- WAL、foreign_keys、busy_timeout=5000；只读 URI 已修复 `#`/`?`/`%` 转义（`infra/storage/db.py:174-188`）。
- 每个迁移脚本和 `schema_migrations` 插入在同一 `BEGIN ... COMMIT` 中；当前迁移到 `028_hotwords_project_level.sql`。
- 启动在线备份保留最近 7 份，普通启动最小间隔 10 分钟；迁移前另有快照（`infra/storage/backup.py`）。
- `exports` 仓储对坏 JSON 返回 None，不演成可用证据；`narration_plans._row_to_dict()` 对 JSON 列直接 `json.loads`，没有同样降级。
- `settings_repo.set_value()` 每条 UPSERT 后 commit；多键 settings.update 不是整体事务。`exports_repo.set_publish_data()` 也逐条 commit，CSV 中途失败可能形成部分导入。

### 5.2 P0：只读路由承载写 RPC

`service_app.py:43-75,98-108` 将 `jobs.`、`system.`、`models.` 前缀以及显式清单视为 light query；`:245-253` 为它们构建只读 context/router；`:349-352` 送入 2 线程 query executor。

已确认受影响：

- `jobs.clear_finished` → `JobStore.clear_finished()` 执行 `DELETE FROM jobs`（`api/jobs.py:68-70`、`infra/jobs.py:230-237`）。
- `models.download`、`install_*`、`import_commit`、`llama_install` 等创建/更新 job；force download 在 `api/models.py:167` 先 delete 现有资产，再在 `:171` 建任务。
- `export.import_settlement_csv` 被显式列为 light（`service_app.py:56`），最终调用会 commit 的 `exports_repo.set_publish_data()`（`api/export.py:432-500`）。
- `models.verify`、`models.relayout` 等长同步操作也进入只有 2 个线程的 query pool，存在查询饥饿风险。

本次在 `tempfile.TemporaryDirectory()` 中用真实 `db.connect`/`db.migrate`/`db.connect_readonly` 和 `JobStore` 复现，未触碰业务数据库：

```text
clear_finished_readonly= OperationalError attempt to write a readonly database
jobs.clear_finished_light= True
models.download_light= True
export.import_settlement_csv_light= True
```

现有 `tests/test_service_app_pool.py:28-68` 只检查方法分类完整，不断言 light 方法真的只读；`test_jobs_clear.py`、`test_settlement_csv.py` 直接注入可写 memory_db，因此没有覆盖生产路由。

### 5.3 任务进度与通知

- 非终态进度 >=100 钳到 99，完成才写 100；DB 进度写节流 2 秒。
- `Notifier.progress()` 的 500ms 窗口内只缓存最新值；窗口外每次调用立即发送，**没有定时 flush**（`transport/notify.py:59-67`）。只有 `tracked()` 在任务结束时发缓存尾值（`:69-82`）。
- 安全复现：2000.0 发 10，2000.1 缓存 55，之后没有新更新时输出仍只有 `('progress.update', 10)`，55 永不发送。
- `JobStore._transition()` 注释称终态前刷尾值，实际先 `pop` 缓存再 `get()`（`infra/jobs.py:263-284`）；`flush_stale_progress()` 全仓没有调用点。
- 安全复现：缓存 77/tail 后失败，DB 终态仍为 10.0/first。

### 5.4 日志、trace 与保留

- `infra/logging.py:36-42` 只对 `backend.log` 做 10MB × 5 份轮转。
- `engines/llm_trace.py:20-31` 将 system/user/原始响应写入 `<data>/logs/llm`，没有统一脱敏或轮转，写失败静默。
- trash 30 天轮转；tools 提取产物保留完整 wav、copy.txt、copy.srt、meta.json，未找到自动保留期。
- OCR/analysis work_dir 在失败/取消时没有统一 finally 清理证据；整集 16k wav 也可能残留。
- UI 通知日志仅会话内滚动 200 条；持久账在 jobs/exports 的 degraded_notes（`desktop/src/stores/jobs.ts:35-55,93-104`）。

---

## 6. 安全、隐私与合规

### 6.1 已落实的控制

- sidecar 仅环回监听、随机 token 握手、单连接、认证前只接受 hello。
- Agent 网关默认关闭，仅监听 `127.0.0.1`，除 `/health` 外要求 Bearer token；生产链有方法白名单，不含 settings.update/system.shutdown（`api/agent_gateway.py:32-53,222-255`）。
- IPC `rpc` 通道有 `METHOD_NAMES` 白名单；renderer 唯一系统能力桥为 preload 暴露的 `window.dramaclip`（`desktop/main/preload.ts:5-41`）。
- 预览协议有媒体扩展名白名单、无 Range 整读 1GiB 上限、Range 4MiB 流式分块、`path.relative` 防目录穿越（`preview-protocol.ts:17-84,161-229`）。
- FFmpeg runner 使用参数列表而非字符串拼接，显式 UTF-8/errors=replace，stderr 只保留尾 30 行（`infra/ffmpeg/runner.py`）。
- 模型下载相对路径拒绝绝对路径、盘符和 `..`；归档解包拒绝路径穿越、tar 非常规成员和软/硬链接（`model_manager/downloader.py:542-571`、`tts_runtime.py`）。
- `settings.get` 对尾段为 api_key/token 的键回掩码；engine_configs 出参不回明文 key（`api/settings.py:20-46`、`repos/engine_configs.py:17-36`）。
- 受控源码敏感信息扫描未发现可见的真实密钥字面量；严格正则只命中测试假值，未复制其值。该结论不外推为“整台机器不存在密钥”。

### 6.2 云端外发与产品话术冲突

当前默认值和实现：

- 默认 `tts.engine=edge`（`infra/config.py:74`）；`engines/tts/engines/edge.py:1,23,41-49,88-126` 明确连接微软云端合成。
- 可选 Dashscope 云端 TTS（`engines/tts/engines/dashscope.py:18,87-110`）。
- 可选 Dashscope 云端 ASR，SDK 自动上传本地 wav 分片，按音频时长计费（`engines/analysis/asr/cloud.py:20-31,68-93,127-151`）。
- 可选 OpenAI 兼容云端 VL，将采样帧 base64 后发到端点（`engines/vision/runtime.py:53-87,223-291`）。
- LLM 请求体可包含用户剧集转写、narration、画面描述或工具文案（`engines/semantic/llm_client.py`）。

但 `README.md:173` 写“数据不出本机……LLM 是唯一可选的外部依赖”，`README.md:410` 和 `desktop/src/features/about/AboutPage.tsx:18-22,101` 写“媒体处理全部在本机完成，素材不上传/全在本机完成”。这与默认 Edge 和云端 ASR/VL 直接冲突。引擎中心 UI 虽已标注“云端/按量计费/需联网”，但没有系统说明具体外发内容类别，也没有统一的首次云端调用前告知。

### 6.3 Electron 权限与路径面

- BrowserWindow 为 `contextIsolation:true`、`nodeIntegration:false`、`sandbox:false`；自定义 `dramaclip` 协议有 `bypassCSP:true`、`stream:true`、`supportFetchAPI:true`（`desktop/main/index.ts:19-55`）。
- IPC handler 未见 sender/frame/origin 校验；`shell:copyFiles` 只检查字符串非空，可复制 renderer 提供的任意路径到任意目标目录；`shell:reveal` 同样接受任意存在路径（`desktop/main/ipc.ts:98-118`）。
- 所有 `window.open` 都直接 `shell.openExternal(url)`，没有 scheme/host 白名单（`desktop/main/index.ts:75-79`）。
- 预览根包含 dataDir 和 `project.list` 返回的全部 source_path；`project.create` 只校验目录存在。renderer 若失陷，可主动登记任意目录扩大预览面。
- 预览围栏当前是“原路径或 realpath 任一在界内即放行”（`preview-protocol.ts:188-198`）。原路径在界内但 realpath 越界的符号链接/junction 场景需要安全评审。
- 当前 renderer 是本地受信页面，全 `desktop/src` 未发现 `dangerouslySetInnerHTML|innerHTML|eval|new Function|document.write`，因此不能简单断言可被远程利用；但自定义协议、外部链接和未来 XSS 会放大影响。

### 6.4 密钥、日志与上游错误

- 密钥明文存 SQLite settings/engine_configs；RPC 出参脱敏不等于静态加密。
- `llm_client` 有 `redact_secrets()`，但只用于部分 429/网络错误；HTTP detail、SSE error message、部分网络重试日志没有统一脱敏。
- `Router` 内部异常原文回传可能泄露路径/端点/上游信息。
- LLM trace 保存完整 system/user/原始响应，没有脱敏、轮转或明确保留期。

### 6.5 AI 标识、版权与模型许可

- 显式“AI 生成”标注由用户开关控制，默认关闭；开启后每段右上角烧录，字体缺失硬失败（`infra/config.py:109-112`、`engines/exporter/ai_label.py:1-14,49-86`）。
- AIGC 元数据默认关闭；开启时 producer code 必填，submit 拒绝缺失；最终 `-c copy` remux 写 MP4 comment（`infra/config.py:113-117`、`aigc_metadata.py:27-58`）。
- 微扰动默认关闭，neutral 参数为恒等；开启时成绩单如实记录（`infra/config.py:124-131`、`engines/dedup/params.py:33-50`）。
- 素材授权由用户承担；README/关于页明确不承诺规避原创性检测。
- 根 `LICENSE:1-21` 已存在，项目代码为 MIT；`docs/model_licenses.md:36` 仍写“仓库暂无 LICENSE 文件”，是过期记录。
- IndexTTS-2.5 为自定义 bilibili-model-license，当前按免费开源非商业工具定位使用；商业化必须重新评估。demucs/HTDemucs 代码 MIT，但权重训练数据涉及 MUSDB18 研究条款，商业化需深核（`docs/model_licenses.md:17-22,33-36`）。
- CosyVoice/CosyVoice3、SenseVoice、paraformer、fsmn-vad/campplus 仍标“待复核”（`:24-31`），不能把“行业通识”当已完成许可审查。

### 6.6 供应链

- `tts_runtime.py:48-59,145-168` 固定 uv/IndexTTS/CosyVoice/Matcha revision 和精确字节数，但直接下载时没有传 SHA256 或签名；`fetch.py:68-86` 本身支持 SHA256/blob 校验，`_fetch_first` 未使用。
- uv 首先从 `gh-proxy.com` 下载并立即执行；第三方源码归档也优先经代理。相同字节数不能证明内容真实。
- PyPI/镜像和版本 pin 较完整，但 uv 当前安装阶段的 cancel 不能杀死正在运行的子进程。

---

## 7. 性能、并发与资源

### 7.1 线程池与并发闸

- 工作池默认 `max_parallel_jobs + 2`，默认 4；查询池固定 2（`service_app.py:216-221`）。
- `system.ping` 在读线程内联执行，避免长任务占满池导致心跳饿死（`:344-348`）。
- 分析全局并发 2，同项目仅一个 ingest；导出段级默认并行 2；BGM 生成独立 daemon thread；OCR 4 worker；Agent HTTP 每请求一线程。
- 每 60 秒 faulthandler 输出全线程栈；每 300 秒在无 pending/running job 时 `wal_checkpoint(TRUNCATE)`，每日 `ANALYZE`（`service_app.py:111-139,223-234`）。
- 退出时 `executor.shutdown(wait=True)` 没有代码层 5 秒上限；桌面端 3 秒宽限后会强杀（`service_app.py:276-288`、`service-manager.ts`）。旧文档“等待上限 5s”不成立。

### 7.2 SQLite 并发

- 写连接串行化 + 查询只读分离的方向正确，WAL 下读写天然并发。
- 事务锁 60 秒等待后会强制重置，属于自愈但可能破坏仍在运行事务的争议设计。
- 只读路由分类错误使部分写操作必然失败，见 §5.2。
- 设置逐键 commit、CSV 逐条 commit 增加部分成功风险。

### 7.3 长任务、取消与超时

- FFmpeg runner 支持 timeout/cancel/进度解析，cancel 由后台线程每 50ms 检查并 kill（`infra/ffmpeg/runner.py:89-162`）。
- 以下路径没有统一接入 cancel：loudness（直接 `subprocess.run(timeout=600)`）、BGM bed、film_assembly concat、AIGC remux、selfcheck、OCR 全片抽帧、uv 当前安装阶段、部分 ASR/视觉/工具提取。
- `VenvWorker` 有 600s 启动、900s 请求看门狗；IndexTTS 也有看门狗。
- CosyVoice 桥声明 900s 超时常量，但 `_synth_one()` 直接 `readline()`，worker 卡死可永久占 `_IO_LOCK`（`engines/tts/engines/cosyvoice.py:252-273`）。
- 桌面 RPC 超时只 reject Promise，不取消 Python 对端执行（`pipe-server.ts:205-223`）。

### 7.4 OCR/融合的长集风险

- OCR 以 1fps 对整集抽帧，先全部写入 `ocr_frames/f%04d.jpg`，再按数字序号排序；抽帧 subprocess 600s timeout，但没有 cancel（`engines/analysis/subtitle_ocr.py:22-37,339-361`）。
- OCR 消费时逐帧删除，但抽帧失败、识别异常或取消没有统一 finally 清理。
- OCR×ASR 融合对整集执行一次 Needleman-Wunsch，建立完整 Python 二维矩阵（`engines/analysis/fusion.py:267-301`），时间/内存约 O(n×m)，没有长集预算或分块。
- 以上是有源码证据的风险，未用真实长集测量峰值。

### 7.5 模型与媒体资源

- `AnalysisRuntime` 只缓存一个 transcriber，不比较当前 ASR 设置；切换引擎后仍复用旧实例。安全 mock 复现：设置从 faster_whisper 改为 dashscope_cloud 后 `same_instance=True`、`build_calls=1`。
- VenvWorker 串行、按 request id 配对，close 等待 10s 后 kill；没有把统一 cancel event 接入 worker request。
- IndexTTS `_AUX_READY`/`_RUNTIME_OK` 为全局缓存，不按模型目录/重装状态细分，重装后可能保留旧成功结论。
- FFmpeg stderr drain 线程先 append 全部行，最后才切尾；超长 stderr 理论上仍可能占较多内存。
- 主 sidecar 打包态零 torch 的 PYZ 断言较强，但独立 tts-venv 会按需下载大量 CPU/CUDA/XPU 依赖；磁盘预算和取消边界仍需真机验证。

### 7.6 设备真值

- CosyVoice worker 可返回 XPU，但桥 `compute()` 把非 CUDA 实际设备一律报 CPU（`cosyvoice.py:194-208`）。
- SenseVoice/Paraformer 的 worker hello 也把 XPU 归为 CPU。
- `_gpu_variant()` 以 D3D 适配器为准，无 NVIDIA 或算力读不出时保守装 CPU，方向合理；真实 XPU/CUDA/DML 行为仍需真机探针。

---

## 8. 桌面端结构、体验与可访问性

### 8.1 结构与状态

- HashRouter；HomePage 与 DramaShell 首屏直接加载，其余页面 lazy；未知路径回首页；Suspense fallback 只有“加载中…”（`desktop/src/app/router.tsx:9-42,44-83`）。
- renderer 唯一 IPC 出口是 `services/client.ts`，组件禁止直接调用 `window.dramaclip`。
- `useUiStore` 只保存 serviceState/currentProjectId/analysisProgress/modelDownloads；域内状态留 feature（`desktop/src/stores/ui.ts:24-64`）。
- `useJobsStore` 区分 `available=false` 与真空列表，保存服务端 `serverTime_ms`；fast 消费计数 >0 时 JobsFeed 2 秒轮询，否则 10 秒（`desktop/src/stores/jobs.ts:44-90`、`features/jobs/JobsFeed.tsx:20-41`）。
- `theme.ts` 是设计 token 单一真相源：深色主题、六档字阶、间距、颜色、焦点环、动效、布局度量集中管理；有静态 token/对比度/样式契约测试。
- 默认窗口 1680×1050，最小 1024×680，无边框；contextIsolation 开、nodeIntegration 关、sandbox 关（`desktop/main/index.ts:34-55`）。

### 8.2 错误、空态与加载态

已做得较好的部分：

- 成品页刷新失败保留旧数据时显示“可能已过期”并提供重试；真空与加载态分开（`features/works/WorksPage.tsx:80-107`）。
- JobsDrawer 服务不可用有明确 Alert；取消和重试有 catch；不可取消任务展示原因（`features/jobs/JobRow.tsx:216-245`、`JobDrawer.tsx:79-87`）。
- Workbench 对预筛未覆盖集有明确警告；分析启动错误有 message.error。
- SelfCheckSection 使用三态徽章，保留读数原文，微扰动关闭时显示“未施加”。
- 引擎中心已标注云端、计费和联网要求。

当前缺口：

- `SettingsPage.tsx:55-63,106-110` 首次 `settings.get` 失败没有 catch/error/retry；`void load()` 可能产生未处理拒绝，页面永久停在“加载中…”。
- `JobsFeed.tsx:20-41` 与 `ToolsPage.tsx:42-68` 轮询均无 in-flight 防重入；RPC 慢于 interval 时可堆叠请求。
- `JobRow.tsx:83-95` 清空终态任务没有局部 catch/成功刷新，依赖后续轮询；该 RPC 当前还会踩只读 P0。
- 路由 chunk 加载失败没有错误边界/重试入口，只有通用 Suspense 文本。

### 8.3 可访问性

- 全 `desktop/src` 显式 `aria-*|role=|tabIndex=|htmlFor=|alt=` 约 20 处/13 文件；Ant Design 提供部分语义，不能只按数量断定不可访问。
- 没有发现专门 a11y 测试；键盘可达、焦点顺序、屏幕阅读器、对比度和动态缩放到 200% 仍需真机/辅助技术验证。
- 自定义无边框窗口和复杂数据密集页面尤其需要真实 Windows 高 DPI/键盘验收。

---

## 9. 质量与测试

### 9.1 本次实际执行结果

所有结果均针对当前脏工作树，不是干净 HEAD。

| 命令 | 工作目录 | 退出码 | 结果摘要 |
|---|---|---:|---|
| `npm run lint` | repo root | 0 | 0 errors，10 warnings；主要 react-refresh/only-export-components，另有 Hook dependency warning |
| `npm run typecheck` | repo root | 0 | app/node 两个 tsc 配置均通过 |
| `npm test` | repo root | 0 | Vitest 108 files、849 tests passed，约 138.63s |
| `service/.venv/Scripts/python.exe -m ruff check .` | service | 1 | 11 errors：8 E501 + 3 F821，全部位于并行未提交文件 |
| `service/.venv/Scripts/python.exe -m mypy dramaclip` | service | 1 | 3 errors，均在未跟踪 `narration_lines.py`；checked 195 source files |
| `service/.venv/Scripts/python.exe -m pytest --maxfail=25` | service | 0 | 2345 passed、1 skipped、2 warnings，约 400.91s |
| `service/.venv/Scripts/python.exe service/tools/quality_eval.py --check` | repo root | 0 | 离线夹具 all=pass；CER/词界为自对齐 0；selection recall@5=0.6 |

补充只读核验：

- 动态 RPC 集合：schema/TS/Python 各 100，集合完全相等。
- 临时 SQLite：只读连接执行 clear_finished 得到 `attempt to write a readonly database`。
- 通知节流：窗口内尾值在没有后续更新时不发送。
- JobStore 终态：缓存尾值被丢弃。
- ASR runtime：设置变更后仍返回同一实例，构建次数为 1。
- engine_configs local：清启用后运行时 `asr.engine` 仍为 `dashscope_cloud`。

### 9.2 当前工作树质量门状态

- ruff 的 8 个 E501 位于已修改的 `export_render.py`、`ass_generator.py`、`test_subtitle.py` 和未跟踪 `narration_lines.py`。
- ruff/mypy 的 3 个 F821 均为 `narration_lines.py:114,122,123` 的未定义 `replace`。
- pytest 通过不代表 ruff/mypy 通过，也不代表该未跟踪模块的所有运行时分支都被覆盖。
- 因此当前脏工作树存在明确集成阻断；不能把它写成“HEAD 已提交失败”，也不能写成“项目整体质量全绿”。

### 9.3 测试规模与覆盖印象

- Python：252 个 `test_*.py`，静态 2221 个 test 函数；参数化后 pytest 实际 2345 passed。
- 前端：静态 102 个测试文件、785 个测试声明；Vitest 实际 108 files/849 tests。
- 未跟踪 Python 测试：`service/tests/tools/test_copy_ab.py`。
- 覆盖了协议同步、池分类、存储迁移、只读 URI、分析、narration、导出、字幕、模型管理、TTS worker、桌面 UI 契约等大量路径。
- 主要缺口是：生产路由与只读连接的真实集成、真机 GPU/模型、完整安装包、云端 API、长集资源、无障碍、故障注入下的取消/回滚。

### 9.4 CI 与 release 门

- `.github/workflows/ci.yml:9-25`：Windows 前端 lint/typecheck/Vitest。
- `:27-55`：Ubuntu Python 3.12，ruff/mypy/pytest；不是 Windows 全量 pytest。
- `:57-69`：Windows 只跑 `quality_eval.py --check`。
- `.github/workflows/release.yml:29-82`：tag 版本一致、行帽棘轮、sidecar 构建、PYZ 零 torch、sidecar 冒烟、Electron 打包；**没有直接串行运行完整 CI 测试矩阵**。
- 因此必须区分“CI 测试门”和“发布构建门”，不能把 draft release 构建成功解释为所有测试通过。

### 9.5 质量黄金集的证明边界

`service/tools/quality_eval.py:170-213` 从 `review_fixtures/transcript.json` 和 `script_run.json` 装配：

- `:192` 将 `word_pred` 直接复制 `word_gold`。
- `:241-245` 默认 `hypotheses = refs`。
- `:329-330` 在 `--check` 下只有 all=fail 才退 1，unknown 也退 0。

本次输出 CER 0.0、词界 median/p95/max 0.0、aligned=5、dropped=0、selection recall@5=0.6、all=pass。它证明离线算法夹具自洽，**不证明真实 ASR 精度、词界质量或选段质量**。

### 9.6 文档与代码规模纪律

- 现行红线为单文件 <=800 行、单函数 <=120 行（`docs/04-代码质量规约.md:17-18`、`desktop/eslint.config.mjs:25-26`）。
- `docs/desktop/01-渲染层设计.md:49` 仍写 300/60，是旧口径。
- `encoder.py:3-7` 明确登记为唯一超 800 行门禁豁免件。
- `docs/02-总体架构与文档地图.md` 部分 desktop 文件名与实际文件不符。
- `docs/service/04-数据模型.md` 迁移清单停在 015、设置默认值仍写 K=1，落后于当前代码。
- `service/pyproject.toml:98-118` 声明 mypy strict，但 `ignore_missing_imports=true` 是全局设置，与文档“按模块登记”的纪律存在张力。
- `README.md:92` 仍描述 paraformer 为主，当前默认是 faster_whisper（`infra/config.py:24-25`）。

---

## 10. 当前并行未提交改动专题

### 10.1 已跟踪修改

- `engines/tts/engines/edge.py`：`Communicate(..., boundary="WordBoundary")`，目的是让 `.cues.json` 可生成真实词界。
- `engines/subtitle/ass_generator.py`：新增词界/句界/切点、jieba 边界、均匀切分、避头尾和助词/连词规则；`split_subtitle_text()` 从 spans 切片。
- `api/export_render.py`：引用未跟踪 `narration_lines.py`；有 cue 时使用真实词时，无 cue 回退字数比例。
- `test_subtitle.py`：增加词界均匀切行、避头尾、spans/text 一致性测试。
- `test_ass_burn.py`：顶格安全区测试改为直接 `_RUN[:cap]`。

### 10.2 未跟踪文件与交付判断

- `narration_lines.py` 是当前导出链路的新依赖，含未定义 `replace`，ruff/mypy 已红。
- `copy_ab.py`、`copy_ab_core.py`、`copy_ab_score.py`、`test_copy_ab.py` 未跟踪，本次没有把它们当作已交付能力。
- 这些改动可能来自并行会话；本报告没有判断其作者、意图或完成度，只记录工作树事实。
- 在合并/发版前，必须把新依赖及测试一并纳入受控文件，并重新跑完整质量门。

---

## 11. 改进优先级

成本为相对估算：S ≈ 0.5~1 人日，M ≈ 2~5 人日，L ≈ 5 人日以上；不含真机等待和外部审批。

### 11.1 P0-1：废除“前缀即只读”的 RPC 路由

- **当前证据**：`service_app.py:43-75,98-108,245-253,349-352`；`api/jobs.py:68-70`；`api/models.py:140-210,503-539`；`api/export.py:432-500`；`db.py:174-188`；临时 DB 已复现 readonly error。
- **影响**：清理完成任务、模型下载/安装/导入、结算 CSV 写入在生产路由失败；force download 可能先删旧资产再因建任务失败而中断。
- **建议**：使用显式纯读 allowlist，按副作用分类；所有写 RPC 走工作池+写连接。force download 先建可回滚任务、暂存新资产，验证成功后再提交删除/切换。
- **验收方式**：临时文件 DB 上对 `jobs.clear_finished`、`models.download`、`export.import_settlement_csv` 做真实 Router 集成测试；断言写成功且未使用 readonly；注入 force 失败，断言旧资产仍可用。
- **成本**：M。

### 11.2 P0-2：修复当前未提交字幕线的集成阻断

- **当前证据**：ruff 11 errors、mypy 3 errors；未跟踪 `narration_lines.py:114,122-123` 使用未定义 `replace`；`export_render.py` 已依赖该模块。
- **影响**：当前工作树不能通过 Python 质量门；相关运行时分支会触发 NameError。该问题属于并行未提交改动，不是 HEAD 已交付缺陷。
- **建议**：明确并实现 intended replacement 语义或移除错误调用，补齐该模块的导入/拆行/导出集成测试，并把依赖文件一并纳入受控变更。
- **验收方式**：ruff/mypy 零错误，目标 pytest 与完整 pytest 通过，干净工作树重复通过。
- **成本**：S。

### 11.3 P1-1：拆分 raw 与 semantic 分析签名

- **当前证据**：`analysis_job.py:80-125` 将 LLM stamp 拼入总签名；`:187-211,524-550` 又要求总签名相同才复用 raw。安全复现：只改 LLM 配置后 `raw_reusable_after=False`。
- **影响**：换 LLM 模型或冲突/题材提示词时重复 ASR/OCR/场景/音频计算，耗时和潜在费用上升，与“保留贵步骤”的注释承诺冲突。
- **建议**：raw source signature 与 semantic signature 分列；raw 只含文件身份、OCR 通道和 ASR 配置，semantic stamp 单独存并只触发语义重跑。
- **验收方式**：首次分析后只改 `llm.model`/prompt，断言 ASR 调用次数不增、语义重跑；改 ASR 配置则 raw 失效。
- **成本**：M。

### 11.4 P1-2：让“切回本地/切换 ASR 引擎”真正生效

- **当前证据**：`api/engine_configs.py:137-143` local 分支只清启用；`repos/engine_configs.py:109-112` 不改 `asr.engine`/`tts.engine`/`vision.cloud`。安全复现 local 后运行时仍为 dashscope_cloud。`AnalysisRuntime.transcriber()` 只判 None（`runtime.py:24-44`），settings.update 原地改 dict（`settings.py:49-67`），mock 复现设置变更后实例不变。源签名也不含 ASR 引擎/模型（`pipeline.py:60-74`）。
- **影响**：UI 显示本地但实际继续云端，产生隐私/费用风险；待分析集可能继续用旧引擎，done 集可能不重析。
- **建议**：local enable 在同一事务/快照中恢复本地设置并刷新 context；ASR runtime 按有效配置摘要失效重建；raw 签名纳入 ASR 引擎/模型/设备等产物相关配置。
- **验收方式**：各域 cloud→local 集成测试断言运行时工厂选择 local；pending 集用新引擎；done 集按 ASR 配置失配重析；重建时旧 worker 安全回收。
- **成本**：M。

### 11.5 P1-3：修正隐私话术并建立云端外发告知

- **当前证据**：`README.md:173,410`、`AboutPage.tsx:18-22,101` 与 `config.py:74`、Edge/Dashscope/ASR cloud/VL runtime 实现冲突。
- **影响**：用户可能在不知情时把旁白文本、音频分片、画面帧发往第三方。
- **建议**：区分“本地媒体编码”和“可选云端推理”；修正 README/关于页；首次云端调用前展示外发内容、服务商、计费、关闭方式和本地替代。
- **验收方式**：文案真值测试 + 云端引擎 UI 告知测试；默认路径不再出现“全部本机”的绝对表述。
- **成本**：S~M。

### 11.6 P1-4：Agent produce_chain 不应假装已串起来

- **当前证据**：`api/agent_gateway.py:56-96` 调 `analysis.start` 后不等待 job，立即调 `narration.plan_variants`。
- **影响**：新项目规划失败，旧项目可能静默使用旧分析；“一条龙”名不副实。
- **建议**：要么明确返回“分析已启动，完成后重试”，要么真正等待 analysis job 终态再规划；不要暗示 export 已执行。
- **验收方式**：新项目、半完成项目、已完成项目三类契约测试。
- **成本**：M。

### 11.7 P1-5：内部异常脱敏与稳定错误码

- **当前证据**：`transport/rpc.py:84-85` 回传 `str(exc)`；LLM HTTP/SSE/网络错误没有统一 redaction。
- **影响**：可能泄露本机路径、端点、key/token 或上游敏感信息。
- **建议**：内部异常返回稳定通用错误码和关联 id，详情只落日志；统一 secret redaction。
- **验收方式**：故障注入断言响应无路径/key/token，日志有完整详情和关联 id。
- **成本**：M。

### 11.8 P1-6：修复通知节流与 JobStore 终态尾值

- **当前证据**：`transport/notify.py:59-82` 无定时 flush；`infra/jobs.py:263-284` 先 pop 缓存；两项均已复现。
- **影响**：长任务进度长期不刷新；失败/取消时 DB 进度倒退。
- **建议**：按 job 定时 flush 最新缓存，终态强制 flush；完成仍 100，失败/取消保留真实尾值。
- **验收方式**：模拟窗口内多次进度、跨窗口无新进度、终态迁移，断言最后可见值与 DB 一致。
- **成本**：S。

### 11.9 P1-7：静音体检失败必须留痕

- **当前证据**：`api/export_audit.py::_probe_silence_quality` 的 except 直接 return。
- **影响**：无法区分“检查通过”和“根本没有检查”。
- **建议**：返回 `pass=None` + reason，并写 degraded note/通知。
- **验收方式**：ffmpeg 故障注入，断言灰项和 degraded_notes 有记录，不冒充通过。
- **成本**：S。

### 11.10 P1-8：复述 trace 并发覆盖

- **当前证据**：`api/narration_plans.py` 使用固定 `retell_{round_index}.json`。
- **影响**：并发规划任务互相覆盖审计证据。
- **建议**：文件名加入 plan_id/job_id/round。
- **验收方式**：两个并发任务生成不同 trace 且可回读。
- **成本**：S。

### 11.11 P1-9：握手校验协议版本

- **当前证据**：`pipe-server.ts:135-153` 只检查类型，不比较 `PROTOCOL_VERSION`；现有测试没有版本 2 拒绝用例。
- **影响**：主进程与 sidecar 漂移仍继续通信，错误可能在业务层才爆发。
- **建议**：握手比较协议版本，不匹配明确拒绝并受控重启/升级提示。
- **验收方式**：版本 1/2/缺字段/字符串脏值测试。
- **成本**：S。

### 11.12 P1-10：补齐通知 schema 并让契约测试覆盖真实 Notifier

- **当前证据**：`notify.py:103-105`、`protocol/ts/index.ts:1204-1209`、`useEnginesData.ts:73-82` 已用 `models.sizes_ready`；`common.json:65-82` 未声明；`test_contract_sync.py:62-88` 未调用。
- **影响**：线协议权威定义不完整，契约测试假绿。
- **建议**：补 schema，并自动覆盖 Notifier 全部实际通知，而不是手写三个样本。
- **验收方式**：schema/TS/Python 通知集合相等，`sizes_ready` 有实际发送测试。
- **成本**：S。

### 11.13 P1-11：统一长任务取消与临时文件清理

- **当前证据**：loudness/BGM/concat/AIGC/selfcheck subprocess 未传 cancel；OCR 抽帧、uv 当前阶段也不能立即取消；tools extract 不检查 cancel event 且不 finally pop（`api/tools.py`）。
- **影响**：取消后仍长时间占 CPU/磁盘/网络，桌面强杀可能中断收尾；临时帧/wav 可能残留。
- **建议**：所有长 subprocess 统一接 cancel，取消时杀子进程；关键目录 finally 清理；不可取消阶段明确提示。
- **验收方式**：各阶段注入慢进程，取消后 1~2 秒退出且无半成品记为完成、无临时目录残留。
- **成本**：M。

### 11.14 P1-12：CosyVoice worker 读超时与锁恢复

- **当前证据**：`cosyvoice.py:36-37` 有 900s 常量，但 `:260,:271` 直接 readline。
- **影响**：GPU stall/OOM 挂起可永久占 `_IO_LOCK`，阻塞后续试听和出片。
- **建议**：复用 IndexTTS/VenvWorker 的 watchdog 与按 id 配对；超时杀进程并允许重建。
- **验收方式**：假 worker 不输出 ready/应答，断言超时后锁释放、下次可重建。
- **成本**：S~M。

### 11.15 P1-13：模型导入/删除的原子与诚实收尾

- **当前证据**：`importer.py:455-490` 先 retire 旧资产再 land 新资产；`api/models.py:503-539` 使用 `shutil.rmtree(..., ignore_errors=True)` 后仍返回 ok。
- **影响**：落位失败时 active 模型暂时缺失；删除失败仍显示成功。
- **建议**：staging 完整验证后再切换，失败自动恢复 backup；删除逐项报告未删路径，不静默 ok。
- **验收方式**：注入复制失败/权限失败，断言旧 active 可恢复、响应列出失败项。
- **成本**：M。

### 11.16 P1-14：本地运行时下载增加内容哈希/签名

- **当前证据**：`tts_runtime.py:48-59,145-168,632-640,922-933` 只传 size/cancel；`fetch.py:68-86` 支持 SHA256 但未用；uv 首先从 gh-proxy 下载并执行。
- **影响**：相同字节数不能证明内容真实，存在供应链劫持风险。
- **建议**：固定并校验 SHA256/签名，uv 优先官方源；revision 作为附加身份。
- **验收方式**：篡改同长度归档/二进制必须拒绝；升级版本时同步更新哈希。
- **成本**：S~M。

### 11.17 P1-15：OCR/融合增加长集资源预算

- **当前证据**：`subtitle_ocr.py:22-37,339-361` 1fps 全片落盘、无 cancel；`fusion.py:267-301` 全二维矩阵。
- **影响**：长集可能产生大量临时帧、CPU/GPU 压力和 O(n×m) 内存峰值。
- **建议**：流式抽帧/分块对齐或线性内存算法；设字符数/帧数预算与取消；finally 清理。
- **验收方式**：构造超长字符流与慢 ffmpeg，断言内存有界、取消及时、无残留。
- **成本**：M~L。

### 11.18 P2-1：Electron IPC/预览协议纵深加固

- **当前证据**：IPC 无 sender/frame 校验；copyFiles/reveal 接受任意路径；openExternal 无 scheme 白名单；sandbox=false；预览 OR 围栏和 project.source_path 扩面（`main/index.ts`、`main/ipc.ts`、`preview-protocol.ts`）。
- **影响**：renderer 失陷时本机文件/外部协议风险放大；当前未证明可被远程利用。
- **建议**：校验 sender/frame/origin；限制 shell 通道到明确根目录；openExternal 只允许 http/https；评估 sandbox；预览同时约束原路径与 realpath。
- **验收方式**：恶意 renderer 模拟用例，断言越界复制/打开/预览被拒；合法媒体回归通过。
- **成本**：M。

### 11.19 P2-2：Agent HTTP 请求上限与执行池边界

- **当前证据**：`api/agent_gateway.py:253-255` 按 Content-Length 全读，无显式上限/限流；`_dispatch` 直接调 Router，绕过 service_app 的池分类。
- **影响**：本机恶意/失控客户端可消耗内存和线程，或绕过查询池隔离。
- **建议**：请求体上限、并发上限、超时和速率限制；复用统一分发/执行池策略。
- **验收方式**：超大 body、慢请求、并发请求故障注入。
- **成本**：M。

### 11.20 P2-3：CSV 导入限额与整体事务

- **当前证据**：`api/export.py:432-500` 缺明显行数/大小/字段长度上限；`set_publish_data` 逐条 commit。
- **影响**：超大 CSV 可耗尽资源；中途失败留下部分导入，用户难以判断。
- **建议**：流式解析 + 限额；先全量校验再在单事务提交，或返回明确部分成功清单。
- **验收方式**：坏行/超限/中途异常测试，断言原子或诚实部分成功。
- **成本**：M。

### 11.21 P2-4：trace/日志/tools 保留与脱敏策略

- **当前证据**：`infra/logging.py` 只轮转 backend.log；`engines/llm_trace.py` 不脱敏不轮转；tools 保留完整 wav/文本且无自动清理。
- **影响**：敏感内容和临时媒体可能长期累积，磁盘与隐私风险上升。
- **建议**：统一 trace 脱敏、大小/保留期/条数轮转；tools 产物提供清理策略和容量提示。
- **验收方式**：超限轮转测试、secret 注入测试、清理任务测试。
- **成本**：M。

### 11.22 P2-5：统一取消语义与 BGM 数据目录

- **当前证据**：`analysis.cancel` 不可取消也返回 ok；BGM 取消标 failed（`api/bgm.py:100-103`）；`api/bgm.py:28-33` 使用全局 `resolve_data_dir()` 而非 context.data_dir。
- **影响**：UI 对取消结果理解不一致；测试/自定义 context 可能读错曲库。
- **建议**：统一 `cancelling/at_checkpoint/not_cancellable` 回执；BGM 取消标 cancelled；数据目录从 context 注入。
- **验收方式**：各类型任务取消契约测试；两个 data_dir 的 BGM 隔离测试。
- **成本**：S。

### 11.23 P2-6：TTS 缓存加入端点身份

- **当前证据**：`api/tts.py:276-281` 试听缓存 key 只含 engine/voice/text/device/model；tools TTS 内容缓存也不含 API key/base_url。
- **影响**：切换云端端点后可能复用旧音频，用户听到的不是当前服务结果。
- **建议**：缓存 key 加入规范化 endpoint 和配置版本，不把明文 key 写入文件名/哈希源日志。
- **验收方式**：同文本同模型不同 endpoint 生成不同缓存；轮换 key 不泄露。
- **成本**：S。

### 11.24 P2-7：narration_plans 坏 JSON 降级

- **当前证据**：`infra/storage/repos/plans.py::_row_to_dict` 直接 json.loads；exports 仓储有坏 JSON→None 的降级。
- **影响**：历史脏数据可能让整个方案列表/详情报错。
- **建议**：与 exports 统一解析策略，坏字段标记不可用并允许删除/重规划。
- **验收方式**：注入坏 JSON，断言列表仍可用、坏方案明确不可渲染。
- **成本**：S。

### 11.25 P2-8：设置页与轮询的 UI 恢复能力

- **当前证据**：`SettingsPage.tsx:55-63,106-110` 首次加载失败永久“加载中…”；JobsFeed/ToolsPage 轮询无 in-flight；清空任务无局部 catch。
- **影响**：瞬时服务故障可让页面不可用或造成请求堆积。
- **建议**：error/retry 状态；串行轮询或 AbortController；清空任务局部反馈与刷新。
- **验收方式**：RPC 失败/慢响应 UI 测试，断言可恢复且无重叠请求。
- **成本**：S。

### 11.26 P2-9：补强 CI/release 与真实质量门

- **当前证据**：Windows service CI 只跑 quality_eval；release 不直接跑完整 CI；quality_eval 自对齐且 unknown 退 0（`ci.yml:57-69`、`release.yml:29-82`、`quality_eval.py:192,241-245,329-330`）。
- **影响**：绿灯可能被误解为 Windows Python 全量通过或真实模型质量通过。
- **建议**：release 前要求完整 CI 成功；增加 Windows 关键 pytest 矩阵；quality_eval 区分算法夹具与真实模型跑分，unknown 在严格模式失败。
- **验收方式**：构造 unknown 夹具严格模式退 1；release 无绿色 CI 时拒绝打包。
- **成本**：M。

### 11.27 P2-10：修正文档漂移与许可治理

- **当前证据**：service README/common schema 传输方式旧；desktop 设计 300/60 旧；数据模型迁移/K 默认旧；model_licenses 称无 LICENSE 但根 LICENSE 存在；多个模型许可待复核。
- **影响**：新贡献者和用户按文档得到错误架构/质量/合规结论。
- **建议**：以当前源码为准修文档；把许可待复核项纳入发布检查；保留 IndexTTS/demucs 商业化重估触发条件。
- **验收方式**：文档真值/文件存在性测试；新增模型无许可结论时阻止上架。
- **成本**：S~M。

### 11.28 P2-11：设备真值与 SenseVoice 融合边界

- **当前证据**：CosyVoice/SenseVoice/Paraformer 把 XPU 报 CPU；SenseVoice 最终合并为一个 AsrSegment 且无 words（`asr/sensevoice.py:142`），通常无法满足 fusion 的字级对齐条件。
- **影响**：用户看到错误设备徽标；SenseVoice 可能失去 OCR 分行/时间优势而回落纯 ASR。
- **建议**：统一实际设备真值；为 SenseVoice 提供字级时间戳或明确产品能力边界。
- **验收方式**：XPU/CUDA/CPU worker hello 测试；SenseVoice + OCR 融合契约测试。
- **成本**：M。

---

## 12. 已验证 / 未验证 / 需真机验证

### 12.1 已验证

- 当前 HEAD、分支、dirty worktree 和 2026-11-09 后的 Git 增量。
- 当前技术栈、启动/打包边界、Python 独占 SQLite、环回 TCP + NDJSON + JSON-RPC。
- schema/TS/Python RPC 三方各 100 个且集合完全相等。
- 当前工作树前端 lint/typecheck/Vitest 通过；Python pytest 通过；ruff/mypy 失败全部位于并行未提交文件。
- 只读路由承载写 RPC 的源码路径和临时 DB 复现。
- 通知节流、JobStore 尾值、ASR runtime 缓存、engine_configs local 切换的安全复现。
- 默认 Edge 云端与“全本机”话术冲突；AI 标识/AIGC/微扰动默认值与主要守卫。
- 受控源码未发现可见真实密钥字面量。
- `quality_eval --check` 离线夹具通过，但属于自对齐算法基线。

### 12.2 未验证

- 干净 HEAD 的完整质量门：当前工作树有并行改动，本次没有创建额外 worktree 或修改/暂存内容。
- 完整 `npm run dist`、PyInstaller 构建、NSIS 安装/升级/卸载、sidecar 冒烟：本次只做静态阅读，没有写构建产物。
- 真实云端 LLM/ASR/TTS/VL：未调用付费外部服务。
- 真实业务数据库迁移、备份恢复、长期运行 WAL/磁盘/日志轮转。
- 真实长集 OCR/融合的内存峰值和取消时间。
- 全部模型许可的逐字复核与商业使用法律结论。
- `copy_ab*` 未跟踪工具的功能与交付状态。

### 12.3 需真机验证

- Windows 打包态中文路径、权限、杀软、Electron/sidecar 启动与 3 秒强杀边界。
- NVIDIA CUDA、Intel XPU、DML/CPU 的 ASR/TTS/VL 实际设备、性能和 fallback 真值。
- 真实 ASR CER、词界误差、OCR 融合、TTS 自然度/克隆、BGM 节拍与响度。
- 长集（接近或超过 2 小时）OCR 抽帧、O(n×m) 融合、磁盘峰值和取消。
- FFmpeg 硬编码/软编码回退、concat、AIGC remux、selfcheck 的端到端结果。
- 高 DPI、键盘导航、焦点顺序、屏幕阅读器和 200% 缩放的桌面可访问性。
- 云端调用前的用户告知、计费提示、关闭方式与真实外发内容类别。

---

## 13. 最终判断

当前项目已经具备较完整的产品形态和相当大的自动化测试覆盖，近期 Git 增量也对准了真实用户链路。最需要优先处理的不是继续堆功能，而是三件事：

1. 先修生产路由的只读/写入分类，避免基础写操作在当前版本必然失败或产生破坏性中间态。
2. 把当前并行字幕改动纳入受控集合并通过质量门，明确区分 HEAD 与工作树能力。
3. 修正云端隐私话术和引擎切换语义，确保用户知道数据去向、费用来源，以及“本地”开关真正切到本地。

随后应按 §11 的验收方式逐项关闭契约、取消、资源、供应链和 UI 恢复缺口。任何“真实模型质量”“Windows 全量 Python 测试”“完整安装包可用”的结论，都必须有对应的真机或 CI 证据，不能由当前离线夹具或静态分析替代。
