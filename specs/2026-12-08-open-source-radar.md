# 开源雷达：DramaClip 可用的项目与产品

- 日期：2026-12-08
- 性质：选型清单，不含实施
- 配套：`specs/2026-12-08-audiocpp-feasibility-and-benefit.md`（audio.cpp 迁移与分工）
- 口径：star 数是 2026 年 10–12 月各来源的近似值，只用于判断体量，不要当精确指标；许可一律以仓库当日 LICENSE 为准，本表标注"待核"的必须自己看一遍

## 0. 选型原则

1. **许可先行**：任何"权重开源但附加条款"的模型，先过商用红线再谈质量。本仓已有 restricted 登记，不要绕过。
2. **不造双栈**：同一个能力，只允许一个栈在跑（详见配套文档 §11）。
3. **本地优先但不迷信本地**：本地解决的是隐私与边际成本，不是绝对质量；质量不达标就云端兜底，别硬扛。
4. **抄设计不抄代码**：同类产品最大的价值是数据模型与交互，而不是可以直接 vendor 的实现。

## 1. 邻近产品（读设计，优先级最高）

| 项目 | 是什么 | 为什么值得我们花时间 | 许可 | 动作 |
|---|---|---|---|---|
| **AutoClip**（zhouxiaoka/autoclip） | 长视频→多平台竖版切片：自动转写、挑高光、说话人跟重重构 9:16、字幕模板、封面标题、发布包；桌面 + CLI + MCP 同一管线 | **与我们产品形态最接近的一个**。值得学的三处：①"一条链接→发布包"的产物结构（封面/标题/描述/话题）；②能把结果**导出成剪映/Premiere/达芬奇工程**——这是我们目前没有的能力；③本地渲染 + 桌面/CLI/MCP 三入口共用一套管线。**它的跟重重构不适用**（我们保持原片比例，见配套文档 §12.2） | MIT，约 21k star，v1.6.x 仍活跃 | P0：读工程导出与管线结构；不引代码 |
| **NarratoAI** | 现成影视/剧集→解说二创：脚本、剪辑、配音、字幕一条龙 | 与我们的"解说"模式完全同题，可对拍它的节奏控制与镜头选择策略 | MIT，约 11k star，2026-09 仍更新 | P0：作为解说模式的对标基线 |
| **OpenDub** | 开源桌面配音工作台：分离→转写→对齐→聚类→IndexTTS2.5 生成→时间轴 | 配音页的分段编辑、音色/情绪参考、同步试听，几乎就是我们的下一步 | 待核 | P0：读交互与时间轴模型 |
| **Toonflow** | 小说→动画短剧，无限画布，ScriptAgent + ProductionAgent | 资产/分镜的数据模型（角色、场景、镜头节点）比我们现在的表结构更完整 | 待核，约 23k star | P1：对比资产模型 |
| **ViMax**（HKU） | 导演/编剧/制片三 agent 编队，idea→video、script→video、novel→video | 多 agent 分工与"人类闸门"的位置设计，参考价值大于代码 | 待核 | P1：读架构 |
| **MoneyPrinterTurbo** | 主题→成片（脚本/素材/配音/字幕/合成），WebUI + API + 批量 | 不是我们的品类（它拼 stock 素材），但 WebUI + REST + 批量三入口的工程形态值得抄；也提醒我们"素材来源"是产品差异点 | MIT，约 12–14 万 star | P2：只看工程形态 |
| **TranscrIA** | 会议转写平台：转写 + 聚类 + 本地 LLM 纠错 | "LLM 纠正 ASR 输出"的产品化样本，可借鉴到我们的精修段 | 待核 | P2 |
| **Jellyfish / ArcReel / lumenx / huobao-drama** | 剧本→分镜→镜头一致性→成片的各流派实现 | 若将来做"AI 生成短剧"而不只是二创，这批是起点；现阶段与我们"原片二创"路线不同 | 各家不同，待核 | P2：观察 |

## 2. 配音与对白 TTS（按许可分级，别按榜单排）

| 模型 | 语言/能力 | 许可 | 我们的用法 | 优先级 |
|---|---|---|---|---|
| **CosyVoice 3（0.5B）** | 9 语种 + 18 种中文方言，跨语种克隆，流式 ~150ms | **Apache-2.0（干净）** | 安全牌；方言与跨语种场景首选 | P0 |
| **Qwen3-TTS（0.6B / 1.7B）** | 10 语种；三档：VoiceDesign（文字描述造音）、CustomVoice（9 预置音色 + 指令控风格）、Base（3 秒克隆） | **Apache-2.0** | 许可最干净的"音色设计"路线，适合做角色声线库；llama.cpp 侧也已支持 | P0 |
| **IndexTTS2**（现役） | 中英为主；情绪与音色解耦、**时长控制** | Apache-2.0 **+ 禁止用于改进其他 AI 模型** | 时长控制是它对口型/字幕对齐的独门优势，不要为了迁移而放弃 | 保留 |
| **Fish Audio Drama 3** | 83 语种，情绪指令极强（哭腔、隐忍、强笑），发音稳健性基准第一 | Fish Audio Community License v1.0：年收入 <50 万美元免费商用；超限或对外提供 TTS 服务需授权；禁止未授权克隆真人 | 最贴"短剧对白"气质；先过法务再试点 | P1（法务前置） |
| **MOSS-TTSD** | 8B，speaker-tagged 对话 TTS，逐角色克隆 | 待核 | "双人对谈"一次成，不用两段拼接 | P1 |
| **VibeVoice** | 长时多人语音，audio.cpp 0.9.2 已带流式 | 待核 | 长旁白/多角色叙事的一致性 | P1 |
| **Kokoro 82M** | 8 语种，轻量快 | Apache-2.0 | 试听/草稿档，保持现状 | 保留 |
| **Chatterbox** | 23 语种 | MIT，但社区反馈**已停更** | 不建议新接入 | — |

**明确不碰**：XTTS v2（Coqui 许可，非商用）、Fish Speech S2 Pro（Research License）、Voxtral 4B（CC BY-NC）、Breeze TTS 2（研究/非商用）。

## 3. 识别、对齐、说话人

| 项目 | 价值 | 许可 | 动作 |
|---|---|---|---|
| **FunASR（Paraformer / SenseVoice）** | 现役中文主力，CPU 友好 | 待核（现役已用） | 保持 |
| **Qwen3-ASR（0.6B / 1.7B）** | 多语种、流式、audio.cpp 一等公民 | 待核（随 audio.cpp 家族许可） | 迁移候选，与 Paraformer A/B |
| **Nemotron 3.5 ASR** | 100+ 语种提示码，流式；第三方基准显示同 WER、约 1/4 墙钟 | 待核 | 若做外语剧集再评估 |
| **Qwen3-Forced-Aligner（0.6B）** | 精确文本→词级时间戳，zh/yue/en | 待核 | 字幕对齐的主候选 |
| **WhisperX / stable-ts** | 基于 faster-whisper 的强制对齐与时间轴修正 | BSD/Apache 系，待核 | 若不想再引对齐模型，可作 B 计划 |
| **Sortformer v2.1 / Nemotron 3 Diar** | 4 人 / 8 人说话人聚类，到达序输出 | 待核（v2.1 待再分发授权） | 中文短剧上先测 DER |
| **3D-Speaker / pyannote** | 中文聚类 / 通用 diarization | 3D-Speaker 多为 Apache-2.0；pyannote 权重在 HF 需接受条款 | P2：3D-Speaker 更适合中文，pyannote 有商用门槛 |

## 4. 音频处理（分离、降噪、母带）

| 项目 | 价值 | 许可 | 动作 |
|---|---|---|---|
| **BS-RoFormer / Mel-Band RoFormer** | 人声分离质量档，优于 HTDemucs | 权重各自许可，待核 | P1：一集真实素材上测分离质量与残留 |
| **MossFormer2 / TF-GridNet** | 两人重叠语音分离 | 待核 | P2：只在"多人抢话"场景试 |
| **DeepFilterNet2 / GTCRN / ZipEnhancer** | 降噪与增强，audio.cpp 内置 | 待核 | P1：素材预处理先上，不进主链 |
| **Matchering** | 自动母带匹配参考曲 | **GPL-3.0**（工程集成要注意传染性） | P2：若只做离线处理可作为外部工具调用 |
| **pyloudnorm / ffmpeg loudnorm** | 响度归一（EBU R128） | MIT / LGPL | P0：混音出口应有统一响度，这个成本最低收益最直接 |

## 5. 画面与 OCR

| 项目 | 价值 | 许可 | 动作 |
|---|---|---|---|
| **PaddleOCR-VL / DeepSeek-OCR / HunyuanOCR** | 专用 OCR，硬字幕识别比通用 VL 稳 | 各家不同，待核 | P1：与现役 Qwen3-VL 同帧对拍，直接影响挖词质量 |
| **TransNetV2 / PySceneDetect / AutoShot** | 镜头切分 | 均为宽松许可（待核） | P2：现役 ffmpeg 场景检测够用时不必换 |
| **Real-ESRGAN / GFPGAN** | 老片超分与人脸修复 | BSD-3 / 待核 | P2：画质救场，非主链 |
| **OpenTimelineIO** | 时间轴的通用交换格式（Apache-2.0） | Apache-2.0 | P1：如果要做"导出到剪映/PR/达芬奇"，这是最省事的中间层 |
| **SAM2 / ByteTrack** | 主体分割与跟踪 | 待核 | P2：说话人跟重重构时才需要 |

## 6. 工程侧（低成本高回报）

| 工具 | 用途 |
|---|---|
| `jiwer` | WER/CER 对拍，ASR 迁移的验收工具 |
| `torchmetrics`（DER / SI-SDR） | 聚类与分离的量化验收，别只靠耳朵 |
| `pytest-benchmark` | RTF/首包/显存的回归基线，替代"我印象里变快了" |
| `uv` + `ruff` | 已在用，保持 |
| `ffprobe -show_streams` | 音频参数（采样率/位深/声道）逐段校验，TTS 输出最容易在这里翻车 |

## 7. 黑名单（省时间用）

- **ShortGPT**：2025-02 之后无提交，86 个 open issue，管线类项目停更即负债。
- **MoneyPrinterV2**：AGPL-3.0，产品化会被传染。
- **YuE2 / Audio8-ASR / Voxtral / XTTS v2**：非商用或 CC-BY-NC。
- **IndexTTS2 用于训练/蒸馏其他模型**：许可明文禁止，别拿它生成训练数据。

## 8. 我的取舍建议（如果只能选三件）

1. **AutoClip 的工程导出与发布包结构**——纯读设计，零集成成本，直接补上我们"交付物"的短板（重构不借，我们保持原片比例）。
2. **CosyVoice 3 + Qwen3-TTS 做双音色库**——两家都是 Apache-2.0，许可干净，能覆盖"方言/跨语种"和"音色设计"两条现在缺的路。
3. **jiwer + torchmetrics 建对拍基线**——任何 ASR/聚类/分离的迁移，没有量化基线就只能是拍脑袋。