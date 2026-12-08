# DramaClip 项目深度分析 & 相关开源项目 / 产品调研

> 生成日期：2026-12-04　｜　分析对象：`D:\PersonProjects\DramaClip`（v0.2.7，MIT）
> 方法：只读复核项目源码 / 文档 / Git 历史，并联网核查同类开源项目与产品的最新公开信息。
> 证据分级：**【项目内】**= 取自本仓库文档/代码；**【联网核实】**= 公开一手页面（GitHub README/releases、官网、应用商店、法规原文）核实，标注访问日期 2026-12-04；找不到一手来源的标 **【未核实】**。GitHub 星标/版本均以访问当日页面为准，会漂移。
> 边界：本报告只做分析与调研，未改动任何业务代码，未提交、推送、发布。

---

## 0. 一页结论

1. **DramaClip 的定位是"短剧推广达人的本地优先全链路出片工具"**，不是通用切片器，也不是画面生成器。它的护城河不在"能不能一键出片"，而在**面向短剧这个特定场景的三层纵深**：跨集故事编排、角色真名 + 原声克隆的解说人格、以及一套写进代码门的"宁可失败不出次品"质量纪律。
2. **开源赛道上，通用切片已高度拥挤且被头部项目定义标准。** `zhouxiaoka/autoclip` 已涨到约 2 万星（自述"开源版 OpusClip"），`NarratoAI` 约 1.2 万星，`openshorts` 约 1 万星，`HotClip` 约 5 百星——它们共同收敛出"本地切片 + 高光评分 + 证据链 + 逐平台发布包 + MCP/CLI"的功能集。DramaClip（约 80 星）**在通用切片维度上没有数量优势，但在"短剧跨集叙事 + 反幻觉文案 + 本地角色原声"这个垂直切口上没有直接对手**。
3. **商业侧的主要压力来自两头**：一头是**剪映（CapCut）**把"智能解说粗剪 / 文字成片 / 剪映 Hub + Agent"做成平台级能力，另一头是**出海译制与矩阵工厂**（鬼手剪辑、EveryBuddy、北斗智影、智剧工坊等）用批量化 + 分佣变现把"量"这一端吃干。DramaClip 的窗口在**质量纵深 + 数据私有 + 单机可跑**，而不是拼产能或拼平台分发。
4. **当前项目自身最大的风险不是功能，而是"已提交能力"与"脏树能力"的落差**，以及一批运行时真值/取消/资源边界问题（详见 §1.7）。发布止损优先于继续堆功能。
5. **下一步最该做的三件事**：① 把发布止损（写路由证据、模型回滚、缓存身份、异常脱敏、CI/release 证据门）做实；② 补"质量分而非通过/失败"的量化黄金集与分层（smoke/baseline/claim）评测纪律；③ 把差异化能力（复述质检、叙事母题、角色真名、A/B 实验闭环）做成可量化、可回流的闭环，而不是继续加模式。
6. **Agent Skills 已成为独立分发生态**（2026-12-04 新增调研）：SKILL.md 标准已由 Anthropic 移交 Agentic AI Foundation 厂商中立化，视频/短剧方向的技能包已经成建制出现（`video-recap-skills`、`drama-skills`、`chengfeng-videocut-skills`、AiToEarn 等）。DramaClip 自带 3 个 skill 但未进主流分发渠道——这是"无人值守"之外第二条几乎零成本的生态位，详见 §2.5。

---

# 第一部分 · DramaClip 项目理解

## 1.1 定位与目标用户

**【项目内】** 项目定位（`docs/02-总体架构与文档地图.md` §1）：

> **本地优先（local-first）的短剧自动高光剪辑工具，面向短剧推广达人（短剧 CPS 从业者）。核心能力：导入短剧视频 → AI 智能分析 → 自动生成多种风格的推广短视频。**

关键规格：
- 输入：一部多集短剧（1~N 集，README 描述到"80 集"量级）；
- 输出：**一面墙**可直接分发的竖屏推广短视频（多种模式 × 每模式 K 条卖点互异方案）；
- 边界：**不生成画面**（不做 AI 文生/图生视频），只对**已有的短剧素材**做分析与再创作；
- 用户：短剧 CPS 推广者 / 二创解说号运营者，而非电影长片或播客创作者。

这与通用切片工具（AutoClip 面向播客/访谈/课程/游戏直播）和生成工具（Toonflow 等"小说→动画短剧"）在**赛道**上区分明确。

## 1.2 产品形态：四阶段流水线

**【项目内】** 界面顶部阶段条即四步，可点击直达、缺什么写明：

| 阶段 | 机器在做什么 | 人在做什么 |
|---|---|---|
| ① **进素材** | 扫描目录、按集登记、探测时长与分辨率 | 选目录、勾选要处理的集 |
| ② **分析** | 停顿切分 + ASR 转写 + OCR 硬字幕融合 + LLM 断句校对 + 画面理解（视觉轨）+ 场景切割与冲突峰打分 | 等，可边等边翻逐集转写与画面轨 |
| ③ **规划** | LLM 跨集编排方案：每个模式产出多条角度互异的卖点方案 | 逐条读文案，选中或重掷 |
| ④ **出片** | 段级切割 → 拼接 → 字幕烧录 → 混音归一 → 响度复核 | 点开始，看队列，收片 |

**九种出片模式**【项目内】：剧情解说（主打）、交叉解说、片头解说、超短钩子、全片解说、双人对谈、内心独白、纯原片剪辑、字幕金句流。其中七个模式的文案由编剧模型产出；未配 LLM 时**逐条失败并写明原因**，不拿规则糊弄（与下文"质量优先"哲学一致）。

## 1.3 技术架构

**【项目内】** 三端结构（`docs/02` §2-§4）：

```
Electron 应用（desktop/）
  React 渲染层 ──preload typed API──▶ 主进程（薄壳）
                                      ├─ 窗口/对话框/文件系统
                                      ├─ pipe-server（TCP 服务端）
                                      └─ ServiceManager（进程管理）
                127.0.0.1 环回 TCP │ NDJSON + token
┌──────────────────────────────────▼──────────────────────────┐
│ Python 服务（service/，包名 dramaclip）                        │
│  transport → api → engines → infra                           │
└──────────────────────────────────────────────────────────────┘
```

三条职责铁律：**渲染层不碰系统**（只走 preload typed API）、**主进程保持薄壳**（业务逻辑为零）、**Python 服务独占数据与业务**（SQLite/WAL，服务独占写入）。服务端依赖方向单向 `transport → api → engines → infra`。

技术栈【项目内】：
- **桌面端**：Electron 44、React 19 + TypeScript 5.9（strict）、Ant Design 6、Zustand 5、Vite 8、Vitest 5；
- **服务端**：Python 3.12+、**JSON-RPC 2.0 over 环回 TCP + NDJSON**（token 握手 + 心跳自动重启）、**SQLite（WAL）**、PyInstaller sidecar；
- **AI/ML**：paraformer-large（funasr）主转写、Qwen3-VL（GGUF + llama.cpp）画面理解、RapidOCR 硬字幕、PySceneDetect + librosa 场景/音频分析、jieba 分词、Kokoro/edge-tts/IndexTTS-2.5/CosyVoice 多路配音、OpenAI 兼容 LLM；
- **媒体管线**：FFmpeg 8.1.1（随包内置）、EBU R128 loudnorm；
- **契约**：`protocol/` 是 schema / TS / Python RPC 三方唯一真相源。

数据流（分析链）【项目内】：
```
素材 → 停顿切分 → ASR 转写 + OCR 字幕窗 → 融合（文本归 ASR、时间/分行归字幕）
     → LLM 断句精炼（护栏对齐）→ 说话人分离（CAM++ 角色聚类）
     → 场景检测 + 冲突峰打分 → 视觉轨（可选，Qwen3-VL 16 帧/集）
     → 跨集编排（LLM）→ 方案（K 条互异角度）→ 复述质检 + 定向重写
     → 配音（多引擎池 + 段级缓存）→ 两阶段 FFmpeg 渲染 → 响度收口 → 自检
```

## 1.4 核心能力（差异化清单）

**【项目内】** 我把它归成五个"别人少有"的点：

1. **OCR × ASR 融合转写（三代目）**：短剧自带硬字幕是片方人工校对过的金标准。分工实测：真机 207 字人工标注，**ASR 独对率是字幕的 2 倍、字幕抄写 CER 41%**，于是"文本归 ASR（同音错保词形）、时间与分行归字幕"；再用 LLM 断句 + 语境纠错，输出逐字对回原字流过**护栏**（丢字还原 / 非近音回退 / 无据插入丢弃）。
2. **说话人分离 + 角色真名**：CAM++ 声纹聚类分角色，编剧 LLM 从台词推断真名——文案里是「小明 / 姐姐」而不是「角色A」。对比 FunClip/MOSS 官方明示"只给匿名说话人标签、不做身份识别"，这是明确的上位点。
3. **跨集编排 + 十二叙事母题库**：LLM 通读全部已分析集数的转写与冲突峰，跨集串出完整故事线；12 张叙事母题卡（先扬后揭 / 复仇清算 / 马甲揭晓 …）带三段结构指令随角度注入成稿。**"一部剧一次出一面墙"的 K 条卖点互异方案**是全行业最适合做本地 A/B 的结构。
4. **复述质检 + 重写循环**：无上下文"闭卷复述"度量文案可懂度；不达标带卡点**只重写出问题的那几句**（至多 3 句），重写稿复述达标才换血，否则保原稿。
5. **本地角色原声克隆 + 源硬字幕擦除**：IndexTTS-2.5/CosyVoice 拿剧集角色原声克隆解说嗓，参考音频一键人声分离剥 BGM（实测信噪比 10.7dB → 26.1dB）；RapidOCR 逐行检测原字幕 → delogo 逐行擦除，花字/道具字不误伤。

配套的"剪辑不翻车"硬规则【项目内】：**台词保护区避让**（每行 `[开始-0.2s, 结束+0.15s]` 为禁区，命中自动外移）、**剪口两级吸附**（先台词边界、再镜头切点）、**语音避让混音**（解说段原声压至 10%、全程衬底 8%，amix 关归一化 + 限幅器收口）、**EBU R128 默认 −14 LUFS 归一**、**段级断点续跑**（复用判据逐项核对声明输入，任一项变了不许用旧段）。

## 1.5 设计哲学（三条铁律 + 质量优先）

**【项目内】** 这是理解本项目最关键的部分，也是与多数竞品分野的地方：

1. **本地优先**：视频文件永不上传，切分/渲染/字幕烧制在本机；ASR/TTS/OCR/场景检测可本地推理，云端 LLM/VL/配乐可选。**数据边界"诚实标注"**：每个云端选项标服务商与计费，默认 Edge 免费云端配音也会明说"解说文本会发送至微软"。
2. **反幻觉高于文风**：解说文案铁律"转写里没有的情节/数字/人名一律不写"；文案经"复述质检 + 确定性修复 + 硬闸"三道拦截。
3. **降级容错**：LLM 失败全程降级不抛出；但**影响内容质量的降级被改成失败**——文案空、配音缺、响度不过门、时间轴对不上源片，该条方案直接标失败并给"重掷此条"入口，而不是交一版能跑但不行的片子。
4. **质量优先 / 三态读数**：任何质量读数只有 `达标 / 不达标 / 未知`，取不到数就写"未知"，绝不用默认值倒推绿灯；界面阶段灯"宁灰勿假绿"。
5. **真机回归门禁**：`scripts/verify_modes.py` 把九种模式各跑一部真剧，逐条核对响度 LUFS、真峰值、语音避让深度、源片段对齐、时长对账、配音覆盖率——不是单测里的假 ffmpeg。

## 1.6 工程规模（量化快照）

**【项目内】** 本地实测（2026-12-04）：

| 维度 | 数值 |
|---|---|---|
| Python 服务包（`service/dramaclip`） | 231 个 `.py`，约 **47,663** 行 |
| 桌面渲染层（`desktop/src`） | 308 个 `.ts/.tsx`，约 **42,226** 行 |
| 桌面主进程（`desktop/main`） | 约 2,705 行 |
| 契约 schema（`protocol/schemas`） | 17 个 JSON schema；RPC 方法三方各约 **100** 个 |
| 测试 | Python 测试文件 297 个；桌面测试文件 109 个 |
| Git 提交 | **1,109** 个 |
| 版本 | v0.2.7（package.json）；git tag 到 v0.2.6 |
| SQLite 迁移 | 到 `029_*` 代际 |
| 出片模式 | 9 |
| README 规模 | 约 32 KB |

代码门禁【项目内】：TypeScript strict + `noUncheckedIndexedAccess`、禁 `any`、单文件 ≤800 行 / 单函数 ≤120 行；Python ruff + mypy strict；另有**文案真值扫描**（界面/门面/文档/源码四个扫描面各自的合规红线词表，未实现的能力不许写）。

## 1.7 已知风险与工程演进路线

**【项目内】** 摘自 `docs/research/2026-11-30-full-project-reanalysis.md`（最新全项目复核）与 `docs/2026-12-03-工程演进路线图-v2.md`，我不复述全部，只列对判断有用的：

- **最大交付风险 = "代码能力"与"已提交能力"不一致**：StorySpine、复述反馈、15 类题材、确定性文案修复、prompt_eval、rule_coverage 等主要在脏树，未进 HEAD，不能写成"已交付"。
- **R0 发布止损**：force download 仍可能"先删旧资产再下载"；真实写路由缺集成证据；narration 导出 TTS 缓存身份不完整（换账号/密钥/模型/设备可能复用旧音频）；本地运行时下载同大小文件不校验内容哈希；模型导入回滚不完整。
- **R1 安全边界**：内部异常仍可能回传 `str(exc)`；Electron 边界（IPC sender/frame/origin 校验、`openExternal` scheme allowlist）；Agent 网关资源边界。
- **R2 运行时真值**：Agent `produce_chain` 名实不符（不等分析、不导出）；静音探针 `check=False` 仍可能被解析成"无静音"；导出完成→标记完成间无最终取消检查。
- **R3 取消与长集资源**：OCR 全片 1fps 抽帧落盘无预算；融合分块但未闭环；BGM 中段不可取消；SenseVoice hotwords 未转发、字级时间戳丢失。
- **质量证据边界**：M0 第四批"首轮/终稿复述均 6/6、硬违反 0/6"是好信号，但 **n=6、rubric 与前三批不同、单批脏树**，不能与其他批次直接排序，更不能宣布稳定基线。
- **路线图当前排序**：先收 SQLite 写路径极端故障 → 拆 `analysis_job.py` / `export_render.py`（均已完成）→ 大查询分页等真实证据再动 → 覆盖率/指标/nightly/Electron sandbox 归后续质量批。

> 一句话：**项目已完成"功能能不能跑通 + 完整产品形态"的证明，正在过"提交边界、运行时真值、规模化质量能否闭环"这一关。**

---

# 第二部分 · 相关开源项目调研

> 本部分为 2026-12-04 联网核实，星标/版本会漂移。先给地图，再逐个点评"强在哪、对 DramaClip 意味着什么"。

## 2.0 赛道地图（谁和谁是一类）

| 圈层 | 代表项目 | 与 DramaClip 的关系 |
|---|---|---|
| **① 同赛道（短剧/解说二创）** | NarratoAI、JJYB 智剪、VideoAutoClip(azoyang)、剧枢 Dramaxis、playlet-clip、shortPlayClip、DramaAgent | 直接可比：都做"短剧 → 解说/切片成片" |
| **② 通用切片（长视频/直播）** | AutoClip(zhouxiaoka)、HotClip、openshorts、clips-studio、artbyjazi/autoclip、openclip、VideoHighlighter | 功能重叠但不分短剧：高光评分、字幕、竖屏、发布包 |
| **③ 相邻（字幕/翻译/通用短视频）** | FunClip、MoneyPrinterTurbo、VideoLingo、ShortGPT、superAIAutoCutVideo、ai-highlight-clip、ai-mixed-cut | 单点可借鉴，整体不同赛道 |
| **④ 生成侧（短剧生产，非剪辑）** | Toonflow、huobao-drama、waoowaoo、ViMax、ArcReel… | 不重叠：他们生成画面，DramaClip 剪已有素材 |
| **⑤ 工程/架构参考** | motlab、agentnativeinc/v2、AutoClip 的评测方法论 | 借鉴"怎么把事做对"，不搬产品 |
| **⑥ 资源索引** | zhaotoday/awesome-ai-video | 行业全景入口 |

## 2.1 同赛道重点对象

### ⭐ AutoClip（`zhouxiaoka/autoclip`）
**【联网核实】** 约 **20,000 星**、2,853 fork，MIT，最近版本 **v1.6.3（2026-11-27）**。定位自述为"The open-source OpusClip alternative — local-first AI clipping & MCP server, zero subscriptions"。面向播客/访谈/课程/游戏直播回放，**不是短剧源片剪辑**。
- 强在：**MCP Server + CLI + Skill**（`uvx autoclip-mcp`、`npx skills add zhouxiaoka/autoclip`）、36 套模板 + AI Style Cloner（克隆爆款 Short 的排版/配色/动效）、6 路直播回放源（OBS WebSocket 下播自动出片）、一链接多平台一键出片、逐平台画幅/时长/包装。
- 工程方法论（项目内文档已吸收）：**证据分级**（golden case 如实写 `golden_verified/missing_evidence`）、**provider 分层门槛**（PR 跑 mock / 夜间 2-3 条 / 发版 5 家各 2 条，fail-closed、预算硬顶）。
- 对 DramaClip 的意义：**它是"通用切片"这条路的标杆与推手**，DramaClip 若在通用维度正面竞争会吃亏；但它**没有**短剧跨集编排、角色真名、复述质检。其 **MCP/CLI/Agent 化**是 DramaClip 的明确差距项（项目内 G8）。

> ⚠️ **易混淆提醒**：`AutoClip`（zhouxiaoka，2 万星，长视频高光切片，OpusClip 开源替代）与 `VideoAutoClip`（azoyang，小项目，短剧推广视频）**不是同一个项目**，名称相近、赛道不同，对比时勿混。

### NarratoAI（`linyqh/NarratoAI`）
**【联网核实】** 约 **11,955 星**、1,629 fork，MIT，最新 **v0.8.6（2026-07-16）**，官网 `narratoai.cn`，另有云托管版。定位"一站式 AI 影视解说 + 自动化剪辑"。
- 强在：**短剧解说 prompt 全家桶**、`short_drama_narration_validation.py` **先确定性校验、再把具体错误喂给 repair prompt**（项目内文档已吸收）；支持 TwelveLabs Pegasus 原生视频理解、Qwen2-VL、剪映草稿导出、Fun-ASR 一键转录、语音克隆、可选 AI 配乐（Sonilo）。
- 官方有"谨防被骗"须知（有人改名后售卖），并声明与 `NarratorAI / AI 解说大师` 非同一项目——**名称辨析本身就是这个赛道的常见坑**。
- 对 DramaClip 的意义：解说链路的直接同构对手，但其**无跨集编排、无角色真名绑定、无复述质检重写**；DramaClip 的"结构连续性校验"（连续原声/跨集无桥）可借鉴其校验先行思路。

### VideoAutoClip（`azoyang/VideoAutoClip`）
**【联网核实】** 用户曾深入分析的同类小项目（短剧推广视频定位）。本次通过 nerq.ai 目录确认 `azoyang/VideoAutoClip` 存在，但仓库正文未能取到（页面为 JS 壳），**具体实现细节未在本轮重新核实**。另有**同名**但不同作者的 `lemondy/VideoAutoClip`（4 星，C#/WinForms，"视频自动剪辑，带 UI 界面"，2023 年起）。
- 提醒：`azoyang/VideoAutoClip`（短剧推广）、`lemondy/VideoAutoClip`（通用视频自动剪辑）、`zhouxiaoka/autoclip`（AutoClip）三者名字高度相近，检索与引用时必须带 owner 消歧。

### JJYB 智剪（`jianjieyiban/JJYB_AI_VideoAutoCut`）
**【联网核实】** 约 **1,310 星**、223 fork，分支 `videoautocut`，最新 **v3.4.10（2026-11-29）**。**许可证是"源码公开的个人使用许可"，明确禁止商用**（不是标准开源许可）。
- 强在：原创解说完整工作流（`SmartShotSegmenter` 深度分镜 + OpenCV 降级、12 种叙述风格、`PuppetSyncEngine` 逐段配画面 **明确"不生成 freeze、不重复镜头、不用定格补时长"**）、智能混剪（librosa 节拍卡点）、声音复刻（IndexTTS2 本地 + 多家云端）、AI 封面、**剪映草稿导出**、六维文案质检、断点恢复。
- 版本历史里本身就是一部"诚实失败"教材：v3.4.2 曾"素材不足按 95% 出片"，v3.4.5 才改为**明确拒绝、不再静默缩短**；BGM `-shortest` 把 180s 截成 0.16s 的四层防护。
- 对 DramaClip 的意义：**几乎同赛道、正在向 DramaClip 的"诚实失败/真机回归"哲学收敛**，但**无新的上位能力**；其"断点恢复粒度"与"六维软排序"可参考。⚠️ 借鉴机制不抄代码（许可禁商用）。

### HotClip（`xixihhhh/hotclip`）
**【联网核实】** 约 **544 星**、90 fork，**AGPL-3.0**，最新 **v0.36.0（2026-11-30）**。本地 AI 直播切片/长视频切条工作台（Electron，Win/macOS/Linux）。
- 强在（项目内文档 2026-11-09 已详录，本轮确认仍在迭代）：
  - **九路证据链爆点检测**（弹幕热度 / 表情峰值 YuNet+FER+ / 镜头密度 / 运动峰值 / 复评质量门 / 参考爆款 / 省钱漏斗 / 商品模式），**LLM 只挑"哪段"并引用原文，时间戳由逐字稿反向对齐——不让 AI 猜时间**；
  - **发布反馈台账 + 本地 A/B 实验中心**（同平台、72h、≥500 播放才比较，四态判定）；
  - **逐平台发布包**（封面按平台重裁、文案按上限适配）；
  - **语音感知气口跳剪**（无词+声学静默+本地 VAD 三重门防误删）；
  - **出片后视频级自我质检 + 安全自修复**；
  - **MCP Server / Headless CLI / 录播监听 7×24 无人值守**；
  - **质量黄金集 `quality:eval`**（CER/WER、词界误差、爆点 recall@k）。
- 对 DramaClip 的意义：**HotClip 是"发布侧 + 质量工程侧"差距清单的主源**（G1~G9），但它是**直播切片赛道**、且 AGPL-3.0（传染性许可，只能借鉴机制不抄代码）。DramaClip 已有本地网关但只暴露文本四件套，**整片生产链无人值守**是明确差距。

### 其他同赛道小项目
**【联网核实】**
- **剧枢 Dramaxis**（约 467 星）：本地优先影视解说/二创工作台，多智能体写解说、多轨对齐，**可导出剪映草稿**；是 `fablr 剧工`（159 星，已停更）的后继项目。
- **playlet-clip**（约 261 星）：按集批量处理短剧素材；CosyVoice/Edge-TTS、原声保留、模糊背景。
- **shortPlayClip**（`chomeso3o`，约 65 星）：短剧自动化剪辑 + AI 配音 + 字幕 + 去重（Python，Apache-2.0，2025-03 起）。
- **DramaAgent**（`AskTheWay/drama-agent-system`，约 5 星）：LangGraph 短剧投流素材剪辑方案生成（学习项目），有**质量评分 <70 自动回溯重试**、双模 RAG、人工审核 HITL、**投流效果回传的数据飞轮**——工程参考价值 > 产品价值。

### 通用切片赛道（Long-form）重点
**【联网核实】** `openshorts`（约 10,092 星，长视频→9:16，人脸跟踪，Docker + MCP/API）、`clips-studio`（约 768 星，"本机 Opus Clip 替代"，对话改时间线）、`artbyjazi/autoclip`（约 612 星，Whisper+Ollama 可全离线）、`openclip`（约 586 星）、`VideoHighlighter`（约 520 星，本地 Ollama 视觉检索/自动高光）、`ai-highlight-clip`（约 108 星，Whisper + LLM 评分，PyQt5）、`ai-mixed-cut`（约 94 星，爆款结构解构→重构）。

## 2.2 相邻赛道可借鉴单点

**【联网核实】**
- **FunClip**（modelscope，约 6,652 星，MIT）：FunASR 转写 + LLM 辅助切片 + Gradio。最值得抄的是**词级区间字幕裁剪 + 累计偏移重定基**（项目内 A6）；MOSS 说话人感知切片仅匿名标签。
- **MoneyPrinterTurbo**（harry0703，约 1.3 万星级）：文案→库存/AI 素材→成片的通用生成器。可借**逐字字幕弹跳动画**、**原生停顿标签 `[pause: 2s]`**、VoxCPM 参考音频克隆（继承节奏/情绪）。
- **VideoLingo**（Huanshere，v3.1.1，2026-09-27）：主赛道是翻译。可借**本地 HTTP API 取代 Excel 批处理**、**ASR 按内容+设置缓存复用**、**配音失败可见可恢复**（塞不下的行落清单）。
- **ShortGPT**：已停滞（最后 commit 2025-02），不再跟踪。

## 2.3 工程/架构参考（"怎么把事做对"）

**【联网核实 + 项目内】**
- **motlab**（staryone/motlab）：**"预览和成片必须由同一份场景代码渲染"**——画面是时间的纯函数，预览/静帧/导出走同一套绘制；审片器可画框/点选/批注，批注结构化落到 `selection.json`。启示：DramaClip 缺**低清草稿预览**与**结构化审片批注**（批注落到 `plan_id + slot_id + 时间点`，重掷直接变 `target_ids`）。
- **agentnativeinc/v2**：**"配方进 git、素材进内容仓、版本只增不改"**。启示：DramaClip 的重掷**缺血缘**（应记 `parent_plan_id`、`change_note`、`prompt_trace_id`、产物哈希），产物应按内容哈希登记而非路径。
- **AutoClip 的评测分层**（见 2.1）：smoke / baseline / claim 三档，`model / prompt_hash / input_hash / sample_size / cost / pass@1 / missing` 全记录。

## 2.4 与项目内既有调研的交叉核对

**【项目内 + 联网核实】** 项目内 `docs/research/2026-11-09-competitor-refresh.md` 与 `2026-12-01-nine-projects-lessons.md` 已完成一轮高质量竞品拆解，本轮联网核对后**结论仍然成立**，仅更新数字与动态：
- **AutoClip 星标从约 9k 涨到约 2 万**（约半年翻倍），说明"通用切片 + MCP/Agent 化"需求极旺；
- **NarratoAI 稳定在约 1.2 万星**，迭代放缓（最新 2026-07）；
- **HotClip 从约 0.3k 涨到约 0.5k**，v0.28→v0.36 持续密集发布，**发布反馈/A-B/黄金集**仍是其护城河；
- **JJYB 到 v3.4.10**，新增"本机整集解说、不回退云端"——正在向 DramaClip 的本地化与诚实失败收敛。
- 新增发现：`awesome-ai-video`（zhaotoday）是极好的行业索引；`openshorts` 已到约 1 万星；短剧**生成侧**（Toonflow 约 2.3 万星、huobao-drama 约 1.8 万星）是相邻但不重叠的巨大赛道。

## 2.5 Agent Skills 生态调研（2026-12-04 新增）

### 2.5.1 标准与治理：SKILL.md 已成厂商中立开放标准

**【联网核实】**
- **格式**：一个技能 = 一个含 `SKILL.md` 的目录（YAML frontmatter 必填 `name`/`description`）+ 可选 `scripts/`、`references/`、`assets/`；规范短到十分钟可读完。
- **渐进式披露**：启动只加载 name+description（每技能约 100 token），任务匹配才读正文——装很多技能几乎零上下文成本。
- **治理**：2026-10-22，Anthropic 把 Agent Skills 的名称/logo/GitHub 组织/agentskills.io 域名与规范本体移交 **Agentic AI Foundation**（Linux Foundation 域），Anthropic/Google/OpenAI 工程师以个人身份共同维护；**文件格式零变化**，变的是所有权与后续版本流程。
- **规模**（Anthropic 自述）：标准 2025-12 发布以来 **70+ 平台集成、约 100 万技能发布、接近 2.8 亿次安装**；点名 ChatGPT、Cursor、GitHub Copilot、VS Code 已集成。
- **跨客户端约定**：Codex 扫 `.agents/skills` 与 `$HOME/.agents/skills`；Claude Code 扫 `.claude/skills` 与 `~/.claude/skills`；社区约定**共享副本放 `.agents/skills`**，Claude Code 侧用 symlink；跨客户端共享副本只用规范六字段（`name`/`description`/`license`/`compatibility`/`metadata`/`allowed-tools`），产品专属扩展留在共享 frontmatter 之外。

### 2.5.2 分发渠道

| 渠道 | 形态 | 备注 |
|---|---|---|
| skills.sh | `npx skills add owner/repo` | 公开安装计数，是当前最轻的分发入口 |
| Claude Code 插件市场 | `.claude-plugin/marketplace.json` + `/plugin install` | 可同时带 hooks 与 MCP server |
| Codex Plugin | `codex plugin marketplace add` | chengfeng-videocut 走这条路 |
| SkillsMP / Pencil0 / aiskillstore | 索引与市场 | Pencil0 收录 **193 个**短剧/影视技能（2026-11-22 更新），**明示不做安全审计**；aiskillstore/marketplace（约 508 星）主打安全审计后上架 |

### 2.5.3 视频/短剧方向的技能包（重点对象）

| 技能包 | 规模/许可 | 定位 | 与 DramaClip 的关系 |
|---|---|---|---|
| **zenstory-ai/video-recap-skills** | 约 660 星，MIT | 视频解说技能包：拉片看图→叙事剪辑→配音测时→混音→字幕→物理质检→剪映/CapCut 草稿导出；`timeline.json` 单一交付物；零第三方 Python 依赖、默认纯本地 | **最直接的"skill 形态同类"**：工艺与 DramaClip 高度同构（旁白 10–25s 整段推进 + 原声 5–15s 完整保留的配比、按实测配音时长排镜头不做变速挤压、-14 LUFS、硬性错误阻断 vs `review_hints` 复核提示），但**无跨集编排/角色真名/复述质检/K 方案互异** |
| **zenstory-ai/drama-skills** | 约 5,370 星，MIT | AI 短剧/漫剧生产 12 技能：原著分析→分集剧本→视觉设定→图片/视频提示词→**确认后生产**→剪辑成片→审查；五份 Markdown 记创作决定；软门禁 | 生成侧相邻；其"先预览确认再花钱生成"与"软门禁（确定性 ERROR / 启发式 WARNING）"、"连戏锁/锁定词防跨镜穿帮"可借鉴 |
| **chengfeng-videocut-skills**（Agentchengfeng） | 约 3,293 星，Apache-2.0，21 skills / 3.6K 安装 | 口播剪辑 Codex Plugin：剪口播/字幕/画面/导出/工作台操作/检查更新/上报 Bug | **工程纪律标杆**：SKILL.md 写明"不切媒体"边界、阶段合同、事故簿（lessons.md）、revision CAS 提交、能力门禁，以及**三级结论分级（API/readback PASS / visual frame PASS / human listening UNVERIFIED）**——与 DramaClip 三态读数同构 |
| **yikart/AiToEarn**（`generating-drama-recaps` 等 45 skills） | 约 2.6–2.85 万星，MIT | 一站式创作→剪辑→发布→变现平台；短剧解说 skill = 提交 VID→云端任务→轮询→URL，字幕擦除默认开 | **云端托管形态**（视频上传平台），与本地优先对立；但其**多客户端插件矩阵**（Claude Code/Codex/Trae/豆包/千问/Kimi Work/DeepSeek Harness 各一条安装路径）是分发打法的范本 |
| **melvynx/video-agent-skills** | 26 skills / 3.79 万安装 | 英文向 short-editing/clips/broll/publish/steal/outliers | 安装量证明"剪辑技能"是真实需求面 |
| **appergb/ClipSkills** | — | 剪辑知识内核 12 册（软件无关）+ 按软件路由到独立子 Agent（Palmier Pro MCP / FFmpeg+Remotion / 剪映·Premiere·达芬奇） | "判断逻辑与软件操作分离"的组织方式值得借鉴 |
| openclip-app/agent-skills | 10 skills / 895 安装 | clipping/captions/repurpose/UGC ads | 同上 |
| HyperFrames（HeyGen）/ OpenMontage / video-use | repo 约 8.6 万 / 8.1 万 / 3.1 万星 | HTML→视频框架 / 分阶段流水线技能文件 / 对话剪辑 | 相邻基础设施 |
| 项目内既有记录 | — | AutoClip `skills/autoclip/SKILL.md`、HotClip Agent Skill、AI 解说大师 SKILL.md、jianying-editor-skill、火山 mediakit Skill 文档 | 已在 2026-11-09 调研与 §3 覆盖 |

### 2.5.4 DramaClip 自家的 skill 现状（项目内核实）

`skills/` 下已有三个，能力面已经覆盖"文案 + 生产链"：

| skill | 内容 |
|---|---|
| `dramaclip-agent` | 部署引导（桌面客户端 / 源码两条路线）→ 起本机 Agent 网关 → HTTP 调 `audit_script` / `audit_copy` / `draft_titles` |
| `dramaclip-narration` | 文案方法论 + 工具；**规则真相源是引擎常量**，`references/prompt-cards.md` 由 `service/tools/export_skill.py` 自动导出，漂移被 `test_export_skill.py` 拦 |
| `dramaclip-produce` | `produce_chain` 一条龙 + 各阶段任务状态查询；分析幂等；免文案两模式（`raw_clip`/`subtitle_flow`）提示 |

**评价**：结构已达行业最佳实践水平（单一真相源、自动导出、测试拦截、诚实失败话术），且**早于生态爆发就存在**。缺口不在内容，在**分发与契约**：

1. **未进主流分发渠道**：skills.sh / SkillsMP / 插件市场里搜不到，生态曝光为零；
2. **契约名实不符直接暴露在 skill 使用面**：`dramaclip-produce` 写"一条龙跑完"，而 `produce_chain` 实际不等分析终态、不导出、只返回两个 job_id（项目内 R2-5）——用户按 skill 指引跑完会发现"出片"没发生；
3. **未按跨客户端约定落位**：未放 `.agents/skills` 共享副本（六字段规范），Claude Code / Codex 双端加载未验证；
4. **skill 侧缺数据边界告知话术**：生态里对手（video-recap-skills 的远程调用披露、AiToEarn 的授权引导）都写了，自家 skill 未写。

### 2.5.5 对 DramaClip 的机会（已并入实施计划**轨道 E**）

- **分发**：三个 skill 规范化（六字段 + `.agents/skills` 共享副本）→ 发 skills.sh / SkillsMP / 申请 Pencil0 收录；一次编写、Claude Code 与 Codex 双端加载，成本几乎为零。
- **契约**：先修 R2-5 让 `produce_chain` 名实相符，再推 skill——否则分发越多，"假一条龙"的负口碑越多。
- **差异化在 skill 形态下依然成立**：video-recap-skills 无跨集叙事/角色真名/复述质检；AiToEarn 是云端托管（素材上传）；chengfeng 面向口播不是短剧——**"本地优先的短剧跨集解说"在 skill 生态里仍是空位**。
- **风险**：第三方 skill 无审计（Pencil0 明示）；自家 skill 带脚本，同样要按"当依赖审查"的口径维护（最小权限、密钥不进 skill 目录）。

---

# 第三部分 · 相关产品调研

> 2026-12-04 联网核实。区分"通用剪辑平台 / 出海译制 / CPS 矩阵工厂 / 云厂商 API / 生成侧"。

## 3.1 全球标杆：OpusClip
**【联网核实】** `opus.pro`，商业 SaaS，2026-10 定价核实：Free（60 分钟/月、带水印、3 天保留）、Starter $15/mo（150 分钟）、Pro $29/mo 或 $174/yr（300 分钟/月，年度 3600 分钟立即到账，2 席位）、Max（1500 分钟/月，经 Agent Opus）、Business（定制）。
- 能力：**ClipAnything**（付费档读画面物体/声音/情绪/题材，可自然语言重新提示）、**ReframeAnything**（说话人/物体跟踪竖屏重构）、**Virality Score**（0-99，Hook/Flow/Trend）、Auto Edit Recipes（动效/清音/调色/眼神）、AI B-Roll、配音/译制、**导出 Premiere/DaVinci XML**、社媒排期、API/MCP/Hosted MCP/Claude connector。
- 对 DramaClip 的意义：**Funcional 上的"应有尽有"，但完全云端、按分钟计费、以横版长视频（播客/访谈）为主**。DramaClip 的差分在：短剧跨集叙事、本地私有、角色真名与原声克隆。OpusClip 的 **NLE 导出（Premiere/DaVinci）** 与 DramaClip 的"永不导出草稿，只交成品"是**哲学对立**（项目内已立锁不追）。

## 3.2 国内大厂通用平台
**【联网核实】**
- **剪映（CapCut）**：最大压力源。
  - 2026-06-10 升级 **AI 文字成片**：一句话生成脚本→分镜→智能配音，"文字一键成剧"，新增 13 款短剧/漫剧画风，并**支持外部短剧草稿一键导入剪映多轨道精修**；
  - 2026-09-20 发布会：推出**剪映 Hub**（无限画布 + 多轨编辑器）、**智能创作 Agent「剪映助手」/移动端「小映」**（对话式剪辑、素材整理、口播删减、字幕纠错、视频包装、**支持自定义 Skills**）、"剪同款"模板升级；
  - 常驻能力：**智能解说粗剪**（AI 生成解说词并粗剪）、**智能剪口播**、数字人、文本朗读/音色克隆、人声分离、响度统一、AI 音效。
  - 意义：剪映把"单素材→解说词+粗剪"做成了平台免费能力，**但无跨集编排、无卖点互异多方案、无复述质检重写、无角色原声克隆、且是云/端混合不保证私有**。
- **度加 AI（百度）**：从"度加剪辑"升级为**创作 Agent**（原度咔剪辑→度加剪辑→2026-08 度加AI）。多智能体"一人创作公司"、对话式创作、**定时托管 7×24 自动创作**、热点推荐、数据中心；能力含 AI 成片、AI 故事/剧本/动漫、**高光剪辑**（长视频自动识别精彩片段）、数字人（50+ 免费）、**10 秒声音克隆**。绑定百家号生态。定价：免费 500 积分/月，专业版 39 元/月（3000 积分）。
- **快影（快手）**：AI 文案成片（含 DeepSeek）、智能配音、语音加字幕、画质增强/插帧、创作中心。
- **必剪（B站）**：花生 AI（文案/口播匹配素材成片）、批量粗剪、游戏高光识别、数字分身 + 音色定制、一键发布 B 站。
- **腾讯智影**：**【联网核实】已退场**——2025 年公告 6-30 起暂停服务并删除用户数据，官网不可达（云剪辑一站式路线收缩信号）。

## 3.3 出海译制 / 短剧本地化
**【联网核实】**
- **鬼手剪辑（GhostCut，`jollytoday.com`）**：短剧出海译制 SaaS 头部，自述**市占率 >80%、200 万+ 创作者、日均处理译制短剧 30 万+ 集**，**低至 0.2 元/分钟**。核心：字幕提取/打轴、**无痕字幕擦除**、大模型翻译（Trans Agent 多 Agent 协同）、多角色语音克隆 + 高情感配音、音画对齐；**AI 实验室免费提供 AI 封面（8 张候选）+ AI 解说（5 种模式）**。2026-10-28 与腾讯云签战略合作。**这是"量"这一端的极致代表**。
- **腾讯云 MPS / 阿里云 IMS / 火山引擎 AI MediaKit / 百度智能云 VOD**：云厂商把"高光拆条 / 高燃混剪 / 短剧高光智剪"做成 API。火山有专门的**「高光智剪-短剧」**（识别高冲突/强情绪段落自动成片，按故事线提取高光混剪成投流视频）与 **Skill 文档**（给 Claude/Codex 当工具）。**BytePlus LAS「爆款素材剪辑」**：多集短剧批量生成顺剪/跳剪方案、非正片清洗、分镜语义、**剧本还原**、短剧三要素渲染、精彩前置。

## 3.4 CPS 短剧矩阵 / 投流工厂
**【联网核实】**
- **EveryBuddy（moscreen.cloud）**：混剪 + 差异处理 + 多平台适配 + 账号矩阵管理 + **短剧 CPS 分佣挂载 + 收益按号归因**，"1 人管上百账号"。
- **北斗智影（flow.inbeidou.cn）**：AI 选剧 + 云端剪辑 + AI 策略分发 + 增长复盘，海外社媒分发。
- **智剧工坊 ClipPiper（watcha.cn / 观猹）**：短剧漫剧二创，"一句话三步出片"；**爆款学习**（拆解参考爆款结构套到自己素材）+ **矩阵铺量**（一变多版本）；25 分钟出 80 分钟（20 集）成片；支持私有化部署。
- **裂裂 lielie（ninemethod.com）**：短剧解说 / 小说推文 AI 剪辑棚，"3 小时→5 分钟"，爆点识别 + 多风格文案 + 矩阵批量产出。
- **CutGist**：面向短剧矩阵的批量解说成片供应。
- **AI 解说大师（NarratorAI，varoo.cn）**：影视解说垂直，"六脉神剑多风格"、100+ 语种译制、情感配音、黄金三秒、**CLI + Agent Skill**、剪映工程导出、点数计费；与 NarratoAI 开源项目**非同一项目**。
- **推剧助手 / 剧说 / 剧小通**（CPS 专用 App，项目内 2026-11-09 已录）：验证"短剧推广一键解说"是真实付费赛道，能力停留在"模板风格 + 一键生成"，**无一家宣称跨集编排/卖点互异/质检重写/角色原声克隆/本地不出机**。

## 3.5 短剧生成侧（相邻，非竞争）
**【联网核实】** `awesome-ai-video` 显示"小说/剧本→动画短剧"是独立的大赛道：Toonflow-app（约 2.3 万星）、huobao-drama（约 1.8 万星）、waoowaoo（约 1.5 万星）、ViMax、Jellyfish、ArcReel、LocalMiniDrama 等。剪映 2026-06 的"文字一键成剧"、鬼手剪辑的"AI 漫剧译制"都指向此处。**DramaClip 明确不做生成画面**，与之不冲突，但目标用户（短剧推广者）未来可能同时用生成侧的"AI 剧"当素材来源。

---

# 第四部分 · 竞争格局与差异化判断

## 4.1 格局三圈层

```
        【通用切片层】AutoClip 2万星 / openshorts 1万星 / HotClip / clips-studio
               ↑ 功能全、生态强（MCP/CLI/Agent）、跨品类，但不分短剧
        【短剧解说层】NarratoAI 1.2万星 / JJYB 1.3千星 / Dramaxis /    【DramaClip】
               ↑ 解说链路同构，缺跨集叙事/角色真名/复述质检      ← 垂直纵深在这里
        【平台/矩阵层】剪映 Hub+Agent / 度加 / 鬼手剪辑 / EveryBuddy / 北斗智影
               ↑ 拼平台分发、批量产能、分佣变现；质量纵深浅
```

## 4.2 DramaClip 的相对位置

**竞品做了、但 DramaClip 明确更强（防盲目跟进，项目内已成表）：**

| 能力 | 竞品形态 | DramaClip 更强在哪 |
|---|---|---|
| 说话人→角色 | FunClip/MOSS 仅匿名 `spkS01`，官方明示不做身份识别 | CAM++ 分离 + **角色真名**绑定，文案直接称名 |
| 解说编排 | 剪映智能解说粗剪=单素材；推剧助手/剧说=模板一键生成 | **跨集**编排、每模式 K 条卖点互异、十二叙事母题、复述质检+重写 |
| 声音克隆 | 度加 10s 云端克隆；VideoLingo Fish Audio 云 API | IndexTTS-2.5/CosyVoice **本地角色原声克隆** + 参考音频人声分离 |
| BGM | HotClip 云配乐（Atlas 按张计费）；NarratoAI Sonilo 云 | **ACE-Step 本地生成** + 曲库铺底，零云成本零外传 |
| 源硬字幕 | NarratoAI 遮罩/moviepy 路线；推剧助手云工具箱 | ffmpeg **delogo 本地擦除** + 台词保护区两级吸附 |
| 诚实失败 | JJYB v3.4.2 曾"按 95% 出片"，v3.4.5 才改明确拒绝 | 三态读数 / 宁可失败 / 真机门禁**先行且成体系** |
| 响度混音 | HotClip EBU R128 -14 LUFS + BGM 闪避 | 同形（行业共识，非差距） |
| 硬编回退 | HotClip/JJYB 探测+透明回退 x264 | 与三厂商真试编+运行时回退同构，已落地 |

**竞品有、DramaClip 没有（差距，按优先级）：**
1. **发布侧闭环**（HotClip）：发布反馈对账 + 本地 A/B 实验中心 + 逐平台发布包 + 字幕安全区预览 + 隐式 AIGC 元数据标识 + 敏感词音频静音。
2. **生产链无人值守**（HotClip/AutoClip/VideoLingo）：Headless CLI / MCP Server / 目录监听；DramaClip 有网关但只暴露文本四件套。
3. **质量量化评测**（HotClip/AutoClip）：黄金集 CER/WER/词界/recall@k + 分层门槛；DramaClip 门禁多为"通过/失败"而非"分数漂移"。
4. **出片后视频级自检**（HotClip）：黑屏/冻结帧/半词切点复检。
5. **方案版本血缘 + 结构化审片批注 + 低清预览**（v2 / motlab）。
6. **气口跳剪 / 逐字字幕动画 / 停顿标签**（HotClip / MoneyPrinterTurbo）——听感与节奏表现力。
7. **Agent Skills 生态位**（2026-12-04 新增）：视频/短剧方向的技能包已成建制（§2.5），`video-recap-skills` 已把"解说成片"做成可分发技能包并支持剪映导出；DramaClip 自带 3 个 skill 但未进 skills.sh / SkillsMP 等主流分发渠道，且 `produce_chain` 契约名实不符会直接暴露在 skill 使用面。

**撞锁不追（项目内已明确记录，防止误立项）**：剪映草稿导出 / EDL 时间线交接、内容去重与规避重复判定类卖点、多语翻译、yt-dlp 下载器、`-c copy` 关键帧对齐切片、云 AI 封面/云配乐、HDR→SDR 等。

## 4.3 一句话定位判断

> **通用切片赛道已被 2 万星的 AutoClip 和 1 万星的 openshorts 定义标准，DramaClip 不该在该维度正面竞争；生成侧是另一个万亿级赛道，DramaClip 也不该跨界。DramaClip 唯一可守且已被撕开的缝，是"短剧这一垂直品类里，把叙事质量与本地私有做到最深的那一个"——它的对手不是 AutoClip，而是"用户觉得剪映够用"以及"矩阵工厂觉得质量不重要"。**

## 4.4 商业模式与收入分析（2026-12-04 补充）

> 说明：本节分析"这些竞品怎么赚钱、哪些机制值得借鉴"。标价为访问日快照，会漂移；行业分成数据多为二手攻略，**未独立验证**，仅作量级参考。

### 4.4.1 八类收入模式盘点

| # | 模式 | 代表 | 关键机制 |
|---|---|---|---|
| 1 | **订阅 + 源分钟积分** | OpusClip | credits 按**源片分钟**计（不是按成片）；月付积分 60 天过期、年付 3600 分钟立即到账且 12 个月过期——现金流前置 + 用量锁定 |
| 2 | **订阅 + AI 积分** | CapCut/剪映国际版 | Pro $19.99/月含 1200 AI credits；生成按秒计（Seedance 2.5 $0.12/秒起）；**170 个地区差异化定价**（折算约 ¥50–245/月） |
| 3 | **免费 + 会员/积分** | 剪映国内、度加 | 剪映会员连续包月 ¥25、SVIP ¥59（App 内购，官网不卖）；度加免费 500 积分/月，专业版 ¥39/月（3000 积分），加速包 ¥98/268/858（180 天） |
| 4 | **纯按量积分（代充模型费）** | AiToEarn | $1≈100 积分，承诺**不高于官方价**、任务失败全额退积分；逐模型列价差——账单透明当卖点 |
| 5 | **按分钟计价的处理费** | 鬼手剪辑、AiToEarn | 鬼手译制 0.2 元/分钟起；AiToEarn 视频解说 **$2/分钟（按成片时长）**、高光剪辑 $0.15/分钟（按输入）、视频理解 $0.015/分钟 |
| 6 | **平台抽成 / 任务撮合** | AiToEarn 任务市集 | 出海短剧推广佣金比例 66%；CPE/CPM 按量计费**设封顶金额**；提现满 ¥10； MIT 开源控制台 + 官方中继凭据 |
| 7 | **订阅制 App** | 推剧助手（月 78 元档）、剧说（月卡+积分） | CPS 垂直工具直接订阅收费，验证了付费意愿 |
| 8 | **许可授权 / 开源双轨** | JJYB（源码公开+商用授权费）、NarratoAI（开源+云端托管版）、AutoClip（MIT 纯免费）、drama-skills 等（MIT 免费当工作室门面） | JJYB 靠授权费；NarratoAI 开源吃口碑、云端收效率钱；MIT 纯免费靠生态位与品牌 |

### 4.4.2 定价锚点对照（含 DramaClip 自身成本口径）

| 工具 | 折算锚点 | 备注 |
|---|---|---|
| OpusClip | **$0.10 / 源分钟**（Starter）、$0.096（Pro）、年付 $0.048 | 计费口径=输入源片，非输出 |
| AiToEarn 视频解说 | **$2 / 成片分钟**（≈¥14） | 3 分钟解说成片 ≈ ¥43；云端成本锚点 |
| 鬼手剪辑 | ≈$0.028 / 分钟（0.2 元起） | 全行业最低的处理费锚点 |
| AiToEarn 高光剪辑 | $0.15 / 输入分钟；视频理解 $0.015 / 分钟 | — |
| 剪映国内 | ¥25 / 月（会员）、¥59（SVIP） | 官网不卖只走内购 |
| 度加 AI | ¥39 / 月 = 3000 积分；1 元 = 10 积分 | 免费档 500 积分/月 |
| **DramaClip（现状）** | **0 元软件费**；单方案 LLM 消耗 26,413–48,830 token（M0 实测【项目内】），本地 TTS 免费档（Kokoro）与 Edge 免费云端 | 按主流国产模型百万 token 元级定价估算【估算】，单方案成本约在分到角级；**对高频用户相对云端解说有 10–100x 成本优势**——这是定价叙事的锚点，对外表述需带口径 |

### 4.4.3 用户侧收入经济学（DramaClip 目标用户怎么赚钱）

| 环节 | 数据 | 来源 |
|---|---|---|
| 微信官方 CPS 分账 | 版权方:推广者:平台 = **30% : 60% : 10%**，IAP 分成可设 60–70%；**Last Click 归因**、绑定关系 7 天有效、T+3 结算、任务有效期 1 年 | 微信官方文档【一手】 |
| 行业正规平台分润 | 官方直签 55–75%（T+7~15）；一级代理 50–65%（T+15~30）；黑中介虚标 85–95% 且扣量 30–50% | 行业攻略【二手，未独立验证】 |
| 出海短剧平台 CPS | DramaBox/ShortMax/Playlet 60%、GoodShort 65%、ReelShort 45%、DreameShort 70%（45%–70% 区间） | AiToEarn 官方文档【一手】 |
| 单笔到手 | 用户充值 39 元 × 50–75% ≈ **19.5–29.25 元/单** | 行业攻略【二手】 |
| 转化基准 | 切片 CTR 3–6%、充值 CVR 2–5%；防扣量靠"曝光 UV / 点击 UV / 订单数"三组数据对齐 | 行业攻略【二手】 |

**结论**：DramaClip 的用户赚的是"分佣流水"，不是工具订阅费——所以**对这类用户，工具的价值要用"多出片 × 出好片 × 不被限流"折算成预期分佣增量**来讲，而不是按功能收费。这也解释了为什么纯免费 + 本地优先的形态在这个人群里是强叙事。

### 4.4.4 优秀点提取（14 条：机制 → 可借鉴形态）

| # | 来源 | 机制 | 对 DramaClip 的可借鉴形态 |
|---|---|---|---|
| 1 | OpusClip | 积分按**源分钟**计费、年付积分立即到账、积分过期 | 若做云端增值：计费口径按源片分钟——成本可预测、用户好算账 |
| 2 | OpusClip | Free 档体验完整但 **3 天后不可导出** | 免费档开放全流程、收口在导出/批量——体验完整但交付收口 |
| 3 | CapCut | 170 地区差异化定价 + 内购为主 | 出海时按购买力平价分区定价 |
| 4 | AiToEarn | 逐模型列价差 + **任务失败全额退积分** | 云端增值若做：账单透明 + 失败退款写进条款（信任设计） |
| 5 | AiToEarn | "结果交付公司"定位 + CPE/CPM **封顶结算** | 从卖工具到卖结果；服务型交付按封顶计费控风险 |
| 6 | AiToEarn | **7 个宿主各一条插件安装路径**（Claude/Codex/Trae/豆包/千问/Kimi/DeepSeek Harness） | 轨道 E 的 skill 分发按宿主矩阵铺，把入口前置到用户的默认工作台 |
| 7 | 度加 | 免费 500 积分/月 + 每日刷新小额度 | 免费档给"完整跑通一次"的额度，而非功能阉割 |
| 8 | 度加 / 剧说 | 加速包/点数包 180 天有效期 | 不订阅也有高价低频购买路径（低频用户友好） |
| 9 | 鬼手 | **轻能力永久免费当钩子**（AI 封面/解说免费）+ 按量低价主营收 | 把"候选标题/发布物料"这类轻能力永久免费引流，主营按量或服务 |
| 10 | NarratoAI | 开源 + 云端托管**双轨** | DramaClip 天然适配：MIT 核心吃口碑，可选云收效率钱（需业主裁决） |
| 11 | JJYB | 源码公开 + 商业授权费 | ⚠️ **此路不可走**：DramaClip 已 MIT，不可反悔（见红线） |
| 12 | 微信官方 CPS | Last Click 归因 + 7 天绑定窗 + T+3 结算 | C3 反馈对账的归因口径参考（归因窗口与口径要明示） |
| 13 | 行业防扣量 | 三组数据对齐识别渠道异常 | C3 对账逻辑内置"曝光/点击/订单"交叉验证，防脏数据污染 A/B 结论 |
| 14 | 剪映 | 草稿生态免费承接全行业生成侧流量，靠会员变现 | DramaClip 反向定位：**"永不导出草稿、只交成品"**本身就是相对剪映的差异化卖点——剪映是"草稿起点"，DramaClip 是"成品终点" |

### 4.4.5 DramaClip 变现路径候选（供业主裁决）

| 优先级 | 路径 | 对标 | 判断 |
|---|---|---|---|
| **P0** | **生态引流**：skill / CLI / MCP 免费（轨道 E），转化桌面客户端用户 | AiToEarn 插件矩阵、chengfeng | 与定位零冲突、零成本，**不需要为它改任何业务代码**——轨道 E 就是执行件 |
| **P0** | **企业/团队服务**：MCN/出海团队的私有化部署、陪跑、定制题材包 | 智剧工坊、EveryBuddy、鬼手企业方案 | B 端预算真实存在（AiToEarn"超级个体"计划起聘 100 万起【一手】）；与本地优先定位兼容（部署的就是本机版） |
| **P1** | **云端增值双轨**：MIT 核心不变，可选云托管（云端 ASR/TTS/渲染）按源分钟计费 | NarratoAI 双轨、OpusClip 源分钟口径 | 技术面现成（引擎中心已支持云端引擎）；**与"本地优先"叙事有张力，需业主裁决**；若做，账单透明 + 失败退款学 AiToEarn |
| **P1** | **内容资产**：叙事母题扩展卡 / 题材风格包 / 发布模板作为可选购内容 | NarratoAI 90+ 风格、chengfeng 36 模板 | 提示词已界面可编辑，天然支持；注意别把 prompt 菜单做臃肿（与既有裁决一致） |
| **P2** | **CPS 平台对接**：与任务平台做 API/skill 级对接按撮合分成 | 右豹、洽立方、AiToEarn 任务市集 | 外部依赖大，需纪律评审；且与"素材不出本机"不冲突但引入新依赖 |
| **不可行** | JJYB 式"源码公开 + 商用授权费" | JJYB | **MIT 已承诺，不可反悔**；可走"支持服务/企业版"收费，不能收使用授权费 |

### 4.4.6 红线与表述约束

- **MIT 不可改**：商业化只能走服务/云/内容，不能走使用授权费。
- **成本/收益宣称必须带口径**：本项目文案真值门禁会拦无据话术；"省 XX%""成本优势 10–100x"这类叙事对外使用必须附计算口径（源片分钟、模型定价、token 实测）。
- **素材授权责任归用户**；不做平台规避类卖点（既有裁决不变）。
- 竞品标价是访问日快照，引用时以官方页为准。

---

# 第五部分 · 建议

## 5.1 第一优先：发布止损与可信度（不改产品主流程）
把项目内 R0 清单做实，它们决定下一版能否发布，且不依赖任何内容决策：
1. 真实写路由集成测试；`force download` 改为"新资产就绪后再替换旧资产"；
2. narration 导出 TTS 缓存键补齐 key/model/device；本地下载内容哈希校验；模型导入完整回滚；
3. 内部异常统一脱敏（只回稳定文案 + 关联号）；Electron IPC sender/frame/origin 校验与 `openExternal` scheme allowlist；
4. CI/release 证据门与许可门；文档漂移（README 模式数、迁移代际、主 ASR 路径）一次性校准。

## 5.2 第二优先：质量闭环可测（低代码、高价值）
1. **评测分层纪律**：把现有 run 补上 `model / prompt_hash / input_hash / sample_size / cost / pass@1 / missing`；把历史批次统一标成 `smoke`，不暗示质量结论；累计 3 个项目 × ≥6 条再谈"稳定"（借 AutoClip 方法论）。
2. **黄金集量化**：固定样本产出可复现的分数漂移（借 HotClip `quality:eval` 形态），进 CI 门禁。
3. **结构连续性软诊断**（借 NarratoAI）：`structure.original_run`、`structure.cross_episode_bridge`、`structure.cold_open` 先只报告不拦截。

## 5.3 第三优先：把护城河做成闭环（差异化兑现）
1. **方案版本血缘 + 结构化审片批注**（借 v2 / motlab）：`parent_plan_id`、产物内容哈希、批注落到 `plan_id + slot_id + 时间窗`，重掷只改被点名槽。
2. **发布反馈对账 + 本地 A/B 实验中心 + 逐平台发布包**（借 HotClip 形态）：DramaClip 的"K 条卖点互异方案"天然就是 A/B 实验组，把它从"手录回流"升级为统计闭环，是"自进化原料"的最短路径。
3. **合规与发布摩擦**：隐式 AIGC 元数据标识（与显式标注并存，走业主裁决）、字幕安全区预览、逐平台文案适配。

## 5.4 第四优先：产能与生态
1. **Headless CLI / MCP / 监听（生产链无人值守）**：复用现有 JSON-RPC 服务层包一层 CLI/MCP，让 80 集 × 九模式 × K 方案的矩阵产能被脚本/Agent 编排——这是赛道门票而非锦上添花。**分发侧（2026-12-04 补充）**：把自家 3 个 skill 规范化为六字段 + `.agents/skills` 共享副本，发 skills.sh / SkillsMP；先修 R2-5 让 `produce_chain` 名实相符再推，避免分发越多负口碑越多。
2. **出片后视频级自检**（黑屏/冻结/半词切点，先只读检测）。
3. **听感增强**：气口跳剪（三重门，只作用于旁白停顿、不得侵入台词保护区）、逐字字幕动画/停顿标签。

## 5.5 明确不做
继续加出片模式 / 跨品类通用化 / 画面生成 / 平台分发矩阵 / 内容去重规避类卖点——都会稀释"短剧叙事质量 + 本地私有"这一唯一护城河。

---

## 附录 A · 关键事实与来源

| 事实 | 来源 | 类型 |
|---|---|---|
| DramaClip 定位/架构/模式/哲学 | `README.md`、`docs/02`、`docs/service/*`、`docs/desktop/*` | 项目内 |
| DramaClip 工程现状与风险 R0-R3 | `docs/research/2026-11-30-full-project-reanalysis.md`、`docs/2026-12-03-工程演进路线图-v2.md` | 项目内 |
| DramaClip 竞品拆解与差距 G1-G14 | `docs/research/2026-11-09-competitor-refresh.md`、`2026-09-22-competitor-teardown.md`、`2026-12-01-nine-projects-lessons.md` | 项目内 |
| AutoClip 约 2 万星 / v1.6.3 / MCP | `github.com/zhouxiaoka/autoclip`、`/releases`、`skills/autoclip/SKILL.md` | 联网核实（2026-12-04） |
| NarratoAI 约 1.2 万星 / v0.8.6 | `github.com/linyqh/NarratoAI`、`/wiki` | 联网核实 |
| HotClip 约 544 星 / v0.36.0 / AGPL | `github.com/xixihhhh/hotclip`、`/releases` | 联网核实 |
| JJYB v3.4.10 / 个人使用许可 | `github.com/jianjieyiban/JJYB_AI_VideoAutoCut`、`/releases` | 联网核实 |
| 行业索引 | `github.com/zhaotoday/awesome-ai-video` | 联网核实 |
| 剪映 Hub/助手/文字成片 | `jianying.com`、新华网 2026-09-21、腾讯新闻 2026-06-10 | 联网核实 |
| 度加 AI 定价与功能 | `aigc.baidu.com/welcome`、`ducut.baidu.com`、App Store 描述 | 联网核实 |
| OpusClip 定价/能力 | `opus.pro/pricing`、`opus.pro/tools/ai-video-editor`、2026-10 评测页 | 联网核实 |
| 鬼手剪辑出海数据/战略合作 | `cn.jollytoday.com`、中国日报网 2026-11-10 | 联网核实 |
| 矩阵/投流工具 | EveryBuddy、北斗智影、智剧工坊、裂裂、CutGist、BytePlus LAS、AI解说大师 | 联网核实（部分为产品自述，**未独立验证**） |
| Agent Skills 标准治理（2026-10-22 移交 AAF、70+ 平台、100 万技能） | agentskills.io、hifox.com/blog/agent-skills-agentic-ai-foundation/、code.claude.com/docs、platform.claude.com/docs | 联网核实 |
| 商业模式与定价（OpusClip/CapCut/剪映/度加/AiToEarn/鬼手） | opus.pro/pricing、capcut.com/pricing、App Store 内购项（2026-11 核验）、aigc.baidu.com、aitoearn.ai/zh-CN/pricing、cn.jollytoday.com | 联网核实 |
| 用户侧 CPS 分账（微信 30/60/10、平台 CPS 表、分润区间） | 微信官方文档、docs.aitoearn.ai/zh/help/revenue-sharing、行业攻略（二手，未独立验证） | 联网核实 + 二手 |
| DramaClip 自身成本口径（单方案 token） | 项目内 M0 基线记录（docs/research/2026-11-30-full-project-reanalysis.md §5） | 项目内 |
| 技能包规模与定位 | `github.com/zenstory-ai/video-recap-skills`、`zenstory-ai/drama-skills`、`Agentchengfeng/chengfeng-videocut-skills`、`yikart/AiToEarn`、`skills.sh`、`pencil0.com/zh/resources/skills`、`skillsmp.com` | 联网核实 |
| DramaClip 自家 skill 内容与导出机制 | `skills/dramaclip-{agent,narration,produce}/SKILL.md`、`service/tools/export_skill.py` | 项目内 |

## 附录 B · 核查说明与不确定性
- **星标、版本、定价均为访问日快照**，会持续漂移；引用具体数字时请以官方页面为准。
- **产品自述数据（如鬼手剪辑"市占率 80%""30 万集/日"、智剧工坊"25 分钟出 20 集"）来自其官网/评测，未经独立验证**，仅作方向参考。
- **`azoyang/VideoAutoClip` 本轮未取到仓库正文**（页面为 JS 壳），其实现细节以项目内 2026-11-09 前的分析为准；检索时务必与 `lemondy/VideoAutoClip`、`zhouxiaoka/autoclip` 消歧。
- **项目内"脏树"能力未提交**，本报告不将其视为已交付；项目内文档的"完成/部分/未完成"判定沿用其原文口径。
- 本报告**未调用任何付费云端模型**，未改动业务代码，未执行 git 写操作。
