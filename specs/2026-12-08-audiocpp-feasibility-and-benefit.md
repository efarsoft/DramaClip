# audio.cpp 迁移：可行性调研与收益评估

- 日期：2026-12-08
- 性质：调研 + 方案（**不含实施**；代码零改动）
- 上游方案：`specs/2026-10-22-audiocpp-full-audio-migration.md`（D1–D6 已拍定）
- 证据分级：【实测】本机/本仓实测　【文档】上游 v0.9.2 文档核实　【上游自报】厂商声明未复现　【待实测】必须真机出数

## 0. 结论

**可行性：成立，且接入成本比方案原文估计的更低。** audio.cpp 的服务面（`audiocpp_server` + OpenAI 兼容端点 + `server.json`）与我方现成的 llama-server 会话模式同构，适配器可用 `subprocess + urllib` 写出来，**不引入任何新的 Python 依赖**；不需要它家的 model manager，我方的注册表/下载器/进度面照用。

**收益是"结构性的"，不是"速度性的"。** 能确定拿到的：

| 收益 | 量 | 确定性 |
|---|---|---|
| 干掉隔离 Python 运行时 | 本机 `data/runtimes/tts-venv` **6,734MB / 55,869 个文件**（其中 torch 4,755MB）→ 换成 CPU+Vulkan 二进制 27.5MB 级（CUDA 443MB 按需） | 【实测】+【文档】高 |
| 依赖/维护面收缩 | 删掉 4 个常驻 worker、隔离 venv 编排、`VenvWorker` 桥：`engines/tts` 3,616 行 + `engines/analysis/asr` 1,963 行 + `tts_runtime.py` 837 行 + `worker_bridge.py` 200 行 | 【实测】高 |
| 本地加速覆盖扩到 AMD / 老 N 卡 | 现役只覆盖 N 卡 sm≥7.0 与 Intel Arc/Ultra，其余全 CPU（ADR-013）；audio.cpp 有 Vulkan/HIP | 【文档】中（RDNA1 有崩溃先例，须真机） |
| 单一常驻进程 + 锁 tag | 一个 server 管 TTS/ASR/VAD/分离，周更风险用 tag 钉死 | 【文档】中 |

**拿不到（或不确定）的**：速度提升是**条件收益**——上游宣称 CUDA TTS 比 Python 参考快 1.8–8×、Q8 再快 1.53×，但那是对着各自 Python 实现测的，不是对着我方 IndexTTS2 管线测的【上游自报】。我方现役基线是 M4000 CUDA RTF 2.7–3.1（首段另加 34s 加载）、CPU RTF 12–15【实测，docs/06 §5】；迁移后能落到多少，**只有真机能回答**。

**建议：不要按原计划"一次全量"。先做 1–2 周 spike 拿真机数，再决定是否全量；且 TTS 先迁、ASR 后置。** 理由见 §5。

## 1. 现状量化（迁移要付的代价与要换掉的东西）

### 1.1 运行时与资产【实测，本机 2026-12-08】

| 项 | 体积 | 文件数 |
|---|---|---|
| `data/runtimes/tts-venv`（TTS+ASR 共用的隔离 Python） | 6,734 MB | 55,869 |
| ├─ `site-packages/torch` | 4,755 MB | 11,882 |
| ├─ `site-packages/funasr` | 9 MB | 870 |
| `data/runtimes/cosyvoice-src` + `indextts-src` | 52 MB | 878 |
| `data/models` 全量（含视觉/配乐） | 43,392 MB | 374 |

现役本地音频模型（`builtin_specs.py` 登记值）：Kokoro 82M ~350MB、IndexTTS-2.5 ~5.1GB、Fun-CosyVoice3 ~9.75GB、CosyVoice-300M ~5.4GB、Paraformer-large ~880MB、FSMN-VAD ~1MB、CAM++ ~28MB、Whisper 145MB–3GB。

### 1.2 代码面【实测】

| 模块 | 规模 |
|---|---|
| `engines/tts`（含 4 个 worker） | 24 文件 / 3,616 行 |
| `engines/analysis/asr` | 10 文件 / 1,963 行 |
| `infra/model_manager`（含 tts_runtime 837 行） | 13 文件 / 4,241 行 |

### 1.3 现役硬件覆盖【代码核实】

`tts_runtime._gpu_variant()`：N 卡算力 ≥7.0 → cu128；Intel Arc/Ultra → XPU 轮；**其余一律 CPU**。ADR-013 已明确不为老 N 卡加 cu126 支腿。结论：**AMD 显卡（含 RX 5000/6000 系）与 Maxwell/Pascal 老 N 卡在我方本地音频链上没有加速通道**，只能 CPU 或云端。

## 2. audio.cpp 能力核实（v0.9.2 文档，2026-12-08 核对）【文档】

方案原文的事实基础基本无误，补三条落代码时才知道的细节：

1. **服务配置是"注册制"**：`server.json` 里每个模型要显式给 `id / family / path / task / mode`，请求里的 `model` 是这个 `id`。一个进程可同时注册 TTS + ASR + aligner，`lazy_load` + `max_loaded_models` 控制驻留，`/v1/tasks/unload_models` 卸显存。→ 我方 `ModelSpec` 需新增 `family` / `task` 两列（GGUF 路径、family 名），其余照旧。
2. **TTS**：`POST /v1/audio/speech`，JSON `{model, input, voice|voice_ref, reference_text, speed, options}`，默认回 `audio/wav` 字节流；`voice` 可指向 `voice_dir` 的参考音频库（有 `prompt_text` 映射），正好对上方案里「`voices/<name>.pt` → 音色库 ID」的语义映射。
3. **ASR 两段是可拼的，但形态受限**：
   - `POST /v1/audio/transcriptions`（JSON 传 server 本地路径，或 multipart 上传）只回 `text` + `timing`；
   - `POST /v1/audio/transcriptions/details` 才回 `words`，且是 **sample 偏移 + `sample_rate`**，不是秒；
   - 独立的 `task: "align"` 模型（family `qwen3_forced_aligner`）走 `POST /v1/audio/alignments`，**只能 multipart**，必须带**精确 transcript** 和 `language`（如 `Chinese`）。
   - → 方案里「transcriptions → alignments」两段管线可行，但第二段要把第一段的文本原样回传；中文对齐粒度取决于 aligner 切词方式，**未文档化**【待实测】。
4. **热词通道只有在 `prompt` 字段被吃的地方才成立**：multipart 的 `prompt` 在批量/实时端点有明确说明，单条转写端点是否透传 `prompt` **文档未写死**【待实测】——这直接决定「人名命中率 ≤ 现役」这条验收线能不能测。
5. **无鉴权**：只绑 `127.0.0.1` + 随机端口，与我方 llama-server 会话同款处置。

## 3. 收益评估（分三档，避免把"厂商声明"当收益）

### 3.1 确定收益（不依赖质量与真机）

- **安装/体检体感**：一次安装从 6.8GB / 5.6 万文件降到 27.5MB 级二进制 + 模型权重。杀软扫描、首次落盘、增量升级都按这个比例改善。**注意**：模型权重不会因此消失多少（GGUF Q8 通常是原权重的一半上下），省的是 Python 运行时这一坨固定成本。
- **维护面**：~6,600 行引擎/桥/编排代码进入删除清单；四常驻 worker（kokoro/cosyvoice/indextts/funasr）退役；`uv sync`、torch 变体判定、PYZ 瘦身断言一整套编排归零。
- **故障面**：现役「装错 torch 轮 → 静默落 CPU」「venv 断点自愈」「PYZ 缺包」这类事故类型整体消失。

### 3.2 条件收益（必须真机出数，不许预设）

| 项 | 现役基线【实测】 | 迁移后可能区间 | 判定门槛 |
|---|---|---|---|
| TTS 速度（N 卡） | IndexTTS2 / M4000 / CUDA：RTF 2.7–3.1，首段 +34s | Q8 + 内核差异，乐观 1.3–1.6×；CD 未在 M4000 上验过 sm_52 | RTF ≤ 现役 ×0.8 才算过 |
| TTS 速度（CPU） | RTF 12–15 | 上游称 Supertonic 类在 CPU 有 6× 实时，但 IndexTTS2 GGUF 未给 CPU 数 | 不设承诺，只记录 |
| 显存峰值 | 未单独记账 | 上游称 Q8 峰值显存 -37% | 4GB 卡能否跑起来是硬指标 |
| 老卡/AMD | 只能 CPU（ADR-013） | Vulkan 可用即"从 CPU 逃生"，不可用如实回执。**修正（见 §8.4）**：上游把 Vulkan/CPU/Metal/HIP 定位为"可移植与测试"路径，CUDA 才是优化路径；Windows 上的 AMD 只有社区 HIP 包（第三方 fork），不能按官方支持面计入 | 任一后端跑通即达标 |
| 首段加载 | +34s（每作业一次） | 常驻 server 跨作业复用，可省到"进程存活期内一次" | 与现役同口径比 |

### 3.3 成本与负收益

- **一次性工程**：批1 适配器 + 会话（TTS/ASR/VAD）+ 注册表加列 + 许可登记，估 5–8 人日；批2 重 TTS/分离/降噪 4–6 人日；验收 + 焚烧 3–5 人日。合计 **3–4 周单人**（估算，非承诺）。
- **磁盘短期反升**：迁移期新旧两套并存，`data/models` 会先 +几个 GB，验收后才回收。
- **许可**：IndexTTS2（bilibili 自定义许可，restricted）与 HTDemucs（权重研究条款）是既有受限项，迁移不解决；**GGUF 转换件是新的分发形态，必须重新登记 `model_licenses.json`**，否则发布门禁会拦。
- **周更破坏**：上游 23 个 release、🚨 破坏性标记常态化，锁 tag 是必须项，不是优化项。

## 4. 风险登记（按"会不会吃掉收益"排序）

| 风险 | 影响 | 处置 |
|---|---|---|
| 中文词级对齐粒度未知，且「中文×字级时间戳×热词」交集=0（97 模型审计） | ASR 迁移可能让字幕对齐精度回退 → 直接伤成片观感 | ASR 后置；先测 p50/p95 段起点偏差 vs paraformer 基线；B 计划=词内均匀插值 + llm_refine 窗口兜底（已在方案 §2） |
| 单条 transcribe 是否吃 `prompt` 未定 | 热词效力无处安放，人名错漏可能超现役 | spike 里先测这一个字段，不行就双通道（prompt + OCR 融合加权） |
| M4000（sm_52）CUDA 未验；RDNA1 Vulkan 有崩溃先例 | 老卡加速收益可能为零，只剩 CPU | 三态探测 + CPU 兜底；spike 必测 M4000 与 5500XT |
| 量化听感退化（q8_0） | 配音音色/情绪是产品卖点 | 同文本同参考 A/B，业主真机过目；不过就升 bf16 |
| ASR 准确性换模型 | Paraformer 中文是现役强项 | 大明热词集 A/B，人名错漏 ≤ 现役才放行 |

## 5. 推荐方案

### 5.1 为什么不是"按原计划全量一步到位"

原方案的排期假设是「方向已定、照着做」，但今天核到的两件事改变了风险结构：

1. **收益的大头（体积/依赖/维护）在 TTS 一侧就已经全部拿到**，ASR 带来的额外体积收益很小（Paraformer 880MB + VAD/CAM++ 不到 1GB），却带来最大的质量风险（字级时间戳与热词）。
2. **速度收益是条件的**，取决于 sm_52 与否、Vulkan 是否稳定——这些今天没有一条真机数据，先把 3–4 周工程押上去，等于用一个未验证的前提去换一个已验证的痛点。

### 5.2 三阶段（推荐）

**阶段 0：Spike（1–2 周，唯一目的是出数，不出产品代码）**
- 拉 v0.9.2 Windows 包（CPU+Vulkan），装 Kokoro GGUF 与 IndexTTS-2.5 GGUF；
- 用大明素材跑 A/B：RTF、首段加载、显存峰值、听感（业主过目）、M4000 CUDA 是否起得来、5500XT Vulkan 是否崩；
- 顺带钉两个未知：单条 `transcriptions` 的 `prompt` 是否生效、`alignments` 对中文的切词粒度。
- **出口判据**：TTS RTF ≤ 现役 ×0.8 且听感不退 → 进阶段 1；否则只保留「体积/维护」收益，降级为「Kokoro 轻档单点替换」。

**阶段 1：TTS 先行（批1 收敛为 TTS-only）**
- 新增 `engines/audio/`：`AudioCppSession`（Popen + 随机端口 + `/health` + `unload_models` + 三态后端回执）、`AudioCppTtsEngine`；
- `ModelSpec` 加 `family` / `task`；`server.json` 由注册表机械生成（一个进程注册多个模型）；
- 旧引擎路径零改动，设置里新增引擎 ID，默认档不动；`tts.voice.*` 值域接 `voice_dir` 音色库；
- 出口：大明十集 e2e 绿 + 听感过目。

**阶段 2：ASR 与其余任务（原方案批2）**
- 两段管线（Qwen3-ASR + Qwen3-Forced-Aligner）、VAD/分离/降噪走 `/v1/tasks/run`；
- 每项各自过验收线才切默认，不打包放行。

**并行支线（与上面三阶段无依赖，见 §12）**
- 工程导出 + 量化基线 + 双音色库。这三件事**不依赖 audio.cpp**，用现役栈就能做，收益确定，应该和迁移同时排，而不是排在迁移后面。
- 竖屏重构图**已否决**（2026-12-08，保持原片比例，见 §12.2）；只借用其工程技巧，不做出画重构。

**阶段 3：焚烧**（原方案第三步，照旧：验收过即删，设置回退兜底保一个版本）。

### 5.3 若只做一件事

做阶段 0。它花 1–2 周，能把「3–4 周工程 + 一次全链回归」的决策从猜测变成数据；即使结论是"不迁"，也拿到了老卡/AMD 的真实边界，写进 ADR 就结束。

## 6. 待拍板

1. 是否接受「TTS 先迁、ASR 后置」的分批（与原方案「批1 含 ASR」不同）。
2. Spike 的验收阈值是否就用 §3.2 那三条（RTF ≤ 0.8×、听感不退、任一后端可用）。
3. IndexTTS2 GGUF 的许可复核由谁在 spike 前完成（restricted 项重登记是发布门禁的前置）。

## 7. llama.cpp 版本钉点与升级回归清单

### 7.1 现在的钉法（代码事实）

| 项 | 值 | 落点 |
|---|---|---|
| tag | **b12376**（日更 b 号，不是 semver） | `infra/model_manager/llama_assets.py` |
| CUDA 包 | `llama-b12376-bin-win-cuda-12.4-x64.zip`，319,401,664 B + `cudart-llama-bin-win-cuda-12.4-x64.zip`，391,443,627 B | 同上，字节数与 SHA256 均逐字登记 |
| CPU 包 | `llama-b12376-bin-win-cpu-x64.zip`，25,116,197 B | 同上 |
| 落位 | `data/tools/llama.cpp/`，解压扁平化（exe 与 DLL 必须同层） | `llama_assets.tool_dir()` |
| 变体判据 | N 卡且驱动 CUDA 主版本 ≥12 → cuda124，否则 cpu | `variant_for()` |
| 已装标记 | `llama.cpp.asset.json`（tag / variant / files），无标记按 unknown | `marker_state()` |
| 启动参数 | `-m / --mmproj / --port / -c 12288 / --threads 8 / --device / -ngl 99` | `engines/vision/runtime.py:443` |

**为什么钉 b 号而不钉 v1.x**：v1.0.0（2026-11-13）起才有语义化版本，而稳定 tag 常常只挂一个 7 字节的 `nightly-tag.txt`、不带预编译包；真实二进制始终在 b 号 tag 下。钉 semver 等于钉一个没有资产的指针。

**钉点必须三处同源**：下载 URL（含 tag）、归档字节数、SHA256。任何一处改了而另外两处没改，都会变成运行期才炸的坏包。升级 = 改这三处 + 改 `marker` 里的 tag + 跑 §7.2。

### 7.2 升级回归清单（每条都要留下证据，不能只勾"通过"）

1. **两变体都能装**：CPU 包与 CUDA 12.4 包分别在干净目录解压，`llama-server.exe` 与随包 DLL 同层、能直接执行（不带参数打印版本）。
2. **/health 就绪**：空模型启动会失败属正常；带最小模型起服务，`/health` 在超时内转绿，进程不留半死状态。
3. **视觉三件套识别不变**：主 gguf / mmproj 前缀 / exe 的判定在升版后仍成立（`_local_pieces` 依赖 `mmproj` 前缀，若上游改命名会静默判缺）。
4. **同素材 OCR 对拍**：固定一集真实素材、固定 prompt、固定温度，比对输出差异；视觉轨是我们唯一在跑的 llama.cpp 路径，这是主回归面。
5. **启动参数兼容**：`-c / --threads / --device / -ngl / --mmproj` 语义未变；已知新版翻过默认值（`--timeout` 600→3600、`--mlock/--mmap/--direct-io` 改 `-lm/--load-mode`）——参数虽仍收，但默认值变化会改长任务行为。
6. **KV 状态版本**：新版改过 KV 状态版本（旧 cache 不兼容）。我们不持久化 KV，但要确认重启后无异常、长上下文不退化。
7. **MMQ/flash-attn 类默认变更**：不改配置直接跑，记录显存峰值与首段加载时间；与 b12376 基线比，恶化即阻断。
8. **退出清理**：关层调用后进程确实退出、端口释放，重复开关 10 次不积进程。
9. **体积登记**：新包字节数与 SHA 重抄进 `llama_assets.py`，并确认 `docs` 里的资产数字同步（下载链与实际字节对不上是本仓历史踩过的坑）。
10. **许可与来源**：只从 `ggml-org/llama.cpp` releases 取，抄 digest；不用第三方镜像的"同名 zip"。

### 7.3 何时才升

只在三种情况下升：新模型家族必须新引擎（如要用某 VL 新架构）、上游修复命中我们已记录的故障、我们要用某个新后端能力。**不因为"有新版本"而升**；每次升级都是一次视觉轨全量回归，代价约半天到一天。

## 8. audio.cpp 产品与技术研究（细化）

### 8.1 它到底是什么

不是"一个 TTS 引擎"，而是**跑在 ggml 上的原生音频推理框架 + 服务层**：`audiocpp_cli`（任务式 CLI）、`audiocpp_server`（HTTP + 内嵌 WebUI）、C API（有 .NET 10 绑定）。Windows / Linux / macOS，覆盖 NVIDIA、AMD、Apple Silicon 与纯 CPU。

规模与节奏（README 自述 + release 记录）：**110+ 模型家族、190+ 变体**，19 类任务标签（TTS / Clone / VC / S2S / ASR / Classify / Wake / Align / VAD / Diar / Codec / Sep / MIDI / Music / SFX / Video / Edit / Design / Dialogue / Ctrl）；家族数从 0.7 的 62 → 0.8 的 80+ → 0.9 的 100+ → 0.9.2 的 110+，大约每月一个次版本、且几乎每个版本带 🚨 破坏性标记。

### 8.2 对短剧产品的任务对位

| 我们的环节 | audio.cpp 里的家族 | 备注 |
|---|---|---|
| 主转写 | `qwen3_asr`（0.6B / 1.7B，含 zh/yue） | 多语种，流式 |
| 字幕时间戳 | `qwen3_forced_aligner`（0.6B，zh/yue/en…） | 需精确 transcript，词级输出 |
| 转写+角色一次出 | `moss_transcribe_diarize`（50+ 语种，带 speaker 标签） | 可能省掉"先转写再聚类"两段 |
| 角色聚类 | `nemotron_3_diar`（8 人到达序）、`sortformer_diar`（4 人，en） | 中文实测空白 |
| 人声分离 | `bs_roformer`、`mel_band_roformer`、`htdemucs`、`mossformer2`、`tf_gridnet` | 质量档比现役 HTDemucs 更高 |
| 降噪/增强 | `builtin_audio_utils`：RNNoise、DeepFilterNet2、GTCRN、ZipEnhancer、FlashSR | 原片脏音、BGM 干音都能用 |
| 配音 | `cosyvoice3`、`kokoro_tts`、`chatterbox`、`zipvoice`、`fish_audio`、`voxcpm2` | 音色克隆多家可选 |
| **对谈/多角色** | `moss_ttsd`（speaker-tagged dialogue）、`minimax_h3`（Dialogue） | 直接对上"双人对谈"模式 |
| 配乐 | `ace_step` 1.5、`stable_audio` 3、`minimax_music3`、`yue2` | 我们的 BGM 生成 spike 可并到这里 |
| 音效 | `controlfoley`、`midashenglm_gen` | 转场音效可批量出 |
| 音频修复 | `audiosr`（超分）、`meanvc2`/`seed_vc`（变声） | 老素材救场 |

这张表的含义：**audio.cpp 覆盖的不只是"本地配音"，而是我们"统一音轨"路线里除混音外的几乎全部环节。**

### 8.3 性能证据的口径（必须限定，否则会自欺）

- 官方性能段自注：数字是**首发时**在 Ubuntu + CUDA + RTX 5090 上对着**各自的 Python 参考实现**测的，且部分来自框架 API 调用而非 CLI 全链路。
- 可见的具体数字：VibeVoice 1.5B 生成 93.9 分钟播客用 18.2 分钟（约 5.15× 实时）；Supertonic 3 在 5090 上 3 分钟出 10 小时音频（CUDA 200×+ 实时、CPU 6×+、流式 47ms 首包）；ASR 侧在 TranscrIA 的真实会议法语基准上，Nemotron 3.5 与其它实现同 WER、墙钟约 1/4。
- 结论：这些数字证明"上限存在"，**不能**当成我们在 M4000 / 4GB 卡 / 中文短剧素材上的下限。我们的基线仍是 RTF 2.7–3.1（CUDA）、12–15（CPU）。

### 8.4 后端现实（这一条修正了本文件 §3.2 的乐观）

README 明确写：**CUDA 是优化路径；CPU / Vulkan / Metal / HIP 是"可移植与测试"用途，性能与模型覆盖可能更低。** 官方预编译包：Windows x64（CPU / Vulkan / CUDA 12.4 / 13.3）、Ubuntu（CPU / Vulkan）、macOS（Metal）。**Windows 的 AMD 走 HIP，只有社区维护的第三方 fork 包**（ROCm 6.4 覆盖 RX 7600/gfx1102，ROCm 7.1 面向 RDNA4），不在官方支持面内。

因此"迁移后 AMD 也有加速"要降级成风险项：可以试，但不能写进承诺；产品侧仍按"AMD → CPU 或云端"设计。

### 8.5 工程形态对分发的价值

- 支持**按家族裁剪编译**（`--model-set custom --models qwen3_asr,cosyvoice3,...`），理论上自编一版只带我们用的 6–8 个家族，体积与启动都更可控；代价是我们自己要维护一条 Windows 构建链。
- 服务层有 `lazy_load`、`max_loaded_models`、`/v1/tasks/unload_models`，多模型驻留/卸载语义比现在的四个常驻 worker 更细。
- 内嵌 WebUI + Voice Library 属于"白送的能力"，我们不必用，但说明其模型管理面已经产品化。

### 8.6 成熟度证据（不是自述，是别人在用）

同赛道已有产品把它当底座：**OpenDub**（桌面配音工作台：分离 → 转写 → 对齐 → 说话人聚类 → IndexTTS2.5 生成 → 时间轴导出）、**TranscrIA**（会议转写 + 聚类 + LLM 纠错）、**pyVideoTrans**（视频翻译配音）、**GuideAnts**；Unsloth 也接了它的语音路径。

其中 **OpenDub 与我们的配音页几乎是同一个问题**，值得单独看它的交互与时间轴模型。

### 8.7 产品级局限（写进决策依据）

- 迭代快 + 破坏性标记常态化：任何"跟着升级"的想法都要按 §7.2 的强度做回归。
- 社区 port 质量参差，且部分模型**只允许本地转换、不能分发**（如 `audio8_asr` 是 CC-BY-NC；`sortformer_diar_v2` 待再分发授权）。
- Pipeline（JSON 工作流）仍是 experimental，别指望它替我们编排业务流。
- 服务无鉴权，只适合绑 127.0.0.1。
- 中文 diarization、中文长文本韵律、方言，官方与社区都没有可信实测，属于我们自己要补的空白。

## 9. 其它值得看的项目/产品（按对我们模式的直接价值排序）

| 项目 | 是什么 | 对 DramaClip 的具体用处 | 建议动作 | 优先级 |
|---|---|---|---|---|
| **OpenDub** | 开源桌面配音工作台（Windows/Linux/macOS） | 配音页的交互范式：分段编辑、音色/情绪参考、同步试听、时间轴导出；技术栈与我们要走的路线同源 | 只做产品研究，读其分段/时间轴模型，不引代码 | P0（研究） |
| **MOSS-TTSD** | 8B 对话式 TTS，带 speaker 标签与逐角色克隆 | "双人对谈"模式可以一次出两人对话，而不是两段拼接 | spike 里加一组对谈样例，比现役两段拼接的自然度 | P0（试点） |
| **VibeVoice（MS）** | 长时多人语音生成，audio.cpp 0.9.2 已带流式 | 长旁白/多角色叙事，一个作业出十几分钟不漂 | 与 IndexTTS2 做长文本一致性 A/B | P1 |
| **BS-RoFormer / Mel-Band RoFormer** | 人声分离质量档（音乐分离 SOTA 系） | 原片人声/背景分离，比现役 HTDemucs 更适合"留人声去 BGM" | 用一集真实素材测 SI-SDR 与听感 | P1 |
| **Nemotron 3 Diar / Sortformer v2.1** | 多语种 8 人 / 4 人 diarization | 替代 CAM++ 聚类，解决"角色数估错" | 中文短剧对白上测 DER；不达标就继续 CAM++ | P1 |
| **DeepFilterNet2 / GTCRN**（audio.cpp 内置） | 实时降噪/增强 | 原片脏音、手机录音、BGM 干音净化 | 先在"素材预处理"试，不进主链 | P1 |
| **ACE-Step 1.5** | 文生音乐（我们 spec 里已提过） | BGM 生成替代部分曲库采购 | 若走 audio.cpp 就顺带解决，不再单开栈 | P2 |
| **PaddleOCR-VL / DeepSeek-OCR** | 专用 OCR 的 VL 模型（llama.cpp 已支持） | 硬字幕 OCR 比通用 Qwen3-VL 更准，直接影响"挖词/热词"质量 | 与现役 OCR 做同帧对拍 | P2 |
| **Silero VAD** | 极小 VAD（audio.cpp 已 bundled） | 替换 FSMN-VAD，减少一个模型下载口 | 顺带替换，零额外成本 | P2 |

排序原则：能直接改**成片质量**或**交互形态**的排前面（对谈、分离、聚类），只是"更省事"的排后面（VAD、降噪）。

> 更宽的选型清单（邻近产品、TTS 许可分级、识别/对齐/聚类、音频处理、工程工具、黑名单）见 `specs/2026-12-08-open-source-radar.md`。

## 10. llama.cpp 版本升级调研

### 10.1 版本体系：两套轴，且承诺范围比想象窄

| 轴 | 形态 | 节奏 | 有没有预编译包 |
|---|---|---|---|
| 稳定版 `vX.Y.Z` | 人工发布，标注对应的 b 号 | 慢（v0.1.0 2026-08-17 → v1.0.0 11-13 → v1.1.0 11-26） | **没有**。v1.0.0 的 release 页只放了一个指向 b12359 的文本文件 |
| 日更 `bN` | 每次合并自动打 tag | 90 天约 100 个（约每天 1 个以上，单日可多个） | 有，30+ 个平台/后端变体 |

两条轴的对应关系：**v1.0.0 = b12359（2026-11-13）**；我们钉的 **b12376** 是 v1.0 之后十几个提交；截至 2026-12-04 日更是 b12897。

语义化承诺的边界（这是本节最重要的一条）：

| 变更类型 | 版本位 | 是否覆盖我们的用法 |
|---|---|---|
| `./include/llama.h` 公开 C API 破坏性变更 | MAJOR | ❌ 我们是 HTTP + CLI 客户端，不链接 C API |
| 向后兼容功能、后端更新、模型支持、API 新增 | MINOR | — |
| 无 API 变更的 bug 修复 | PATCH | — |
| **CLI 参数改名/删除** | 不承诺 | ✅ 命中：v1.0.0 删了 `--defrag-thold` |
| **HTTP 路由/字段变化** | 不承诺 | ✅ 命中：新增 `/v1/audio/speech`、`/models`、`/models/sse`、`/v1/chat/completions/control` |
| **GGUF 格式** | 不承诺 | ✅ 命中：KV 状态版本随版本变 |

结论：**版本号对我们几乎没有保护作用。**社区里那句吐槽是对的——"你以前下的是 v0.1.12360，现在叫 v1.0.0"。我们不能靠"没有 MAJOR 变动"判断安全，只能靠 §7.2 的行为回归。

### 10.2 b12376 → 现在，已经发生的实质性变化

- v1.0.0：删 35 个废弃函数、`llama_set_warmup` 移除、`--defrag-thold` 移除、NextN/推测解码 API 移进 `llama.h`、`llama_set_embd_state_src` 改名；新增 FP8 KV cache、MoE 专家缓存、`llama-server` 的 `/v1/audio/speech`。
- v1.1.0（11-26）：`--target-size` / `--target-bpw` 按目标体积量化；DFlash 拆成多种草稿法；`llama_batch` 弃用改 `llama_batch_ext`；WebUI 更名 Llama Chat。
- 期间另有一批默认值翻转（`--timeout` 600→3600、`--spec-draft-n-max` 16→3 等）、`--mlock/--mmap/--direct-io` 改 `-lm/--load-mode`、多模态加视频输入、音频"highly experimental"标注撤掉。

对我们的直接影响：**目前没有一条是必须升级的理由**。视觉轨用的是 1.0 时代的行为，b12376 已经吃到 v1.0 的收益；再往前只剩"新模型家族/新后端能力/命中我们的 bug"三类动机。

### 10.3 升级策略（结论）

1. **钉 b 号，不钉 semver**。semver 指向的 tag 没有包，钉它等于钉空指针。
2. **不跟日更**。周更已经意味着每天多次变更；按月评估一次足够。
3. **升级触发三条件**：需要新模型架构（视觉/OCR 换档）、上游修复命中我们记录过的故障、需要新后端能力（如 Vulkan/MTP）。满足其一才排期。
4. **升级即全回归**（§7.2），预算半天到一天；升级窗口放在版本发布之外，不与音频迁移同期。
5. **永远保留回滚**：升级前把旧 `llama.cpp` 工具目录整体改名备份，marker 一并留；回滚就是换回目录 + 改 marker。
6. **绝不用会移动的 tag**：`ghcr.io/.../server-cuda` 这类镜像每天重建，今天的 `latest` 明天就是另一个 build，不可复现。

### 10.4 一个容易被忽略的细节

`llama-server` 默认按模型的最大上下文（如 262144）预留显存，9B 的 5.7GB 权重能吃掉 13.9GB 显存；要按空闲显存定上下文得显式给 `-c` 或用 `--fit`。我们已经写死 `-c 12288`，属于正确姿势；但**升级后要复核这个值在新版本里的语义没变**（新版有 `--kv-unified-per-slot` 等新开关，容易与既有参数叠加出意外）。

## 11. 与 audio.cpp 的协作与分工

### 11.1 硬约束：两个进程，两套 ggml，两份 CUDA 运行库

- 两者都是"自带 vendored ggml 的独立二进制"，**不能共享进程、内存或模型文件**，只能通过 HTTP 协作。
- Windows 上 CUDA 运行库各带一份：我们的 llama 包把 `cudart` 单独 391MB 放进来，audio.cpp 也要求把 `cudart` 解压到二进制旁边。**两套会各占一份磁盘**，除非统一到同一 CUDA 主版本并做目录复用。
- 端口互不冲突（都是随机空闲端口）；但**显存会互相挤**：视觉 `-ngl 99` 与音频 TTS/ASR 同时驻留时，4GB 卡必炸。

### 11.2 分工原则：按"谁独占数据形态"切，不按"谁能跑"切

关键背景：**能力是重叠的**。llama.cpp 1.0 加了 `/v1/audio/speech`，多模态文档里也带 Qwen3-ASR、Voxtral、Qwen3-TTS；audio.cpp 反过来也能做音频理解（`firered_audio`）甚至视频生成（`minimax_h3`）。所以分工不是技术限制，是**必须人为定死的边界**——否则会出现两套栈做同一件事，回归面积翻倍、显存翻倍。

| 能力 | 归属 | 理由 |
|---|---|---|
| 编剧/文案/评审（文本 LLM） | **llama.cpp** | 已在跑，文本是它的主场 |
| OCR、画面理解、分镜描述（视觉） | **llama.cpp** | 已在跑 Qwen3-VL + mmproj，迁移动机为零 |
| ASR、字级对齐、TTS/克隆、分离、降噪、配乐、音效 | **audio.cpp** | 音频专用框架，同进程共享模型驻留 |
| 带说话人标签的转写（`moss_transcribe_diarize`） | **audio.cpp** | 音频侧的复合任务，别拆到两边 |
| llama.cpp 的 `/v1/audio/speech`、Qwen3-ASR/Voxtral | **不使用**（明令） | 双栈音频 = 双份回归与双份显存，收益为零 |
| audio.cpp 的音频理解/视频生成家族 | **不使用** | 与我们产品无关，或由 llama.cpp 的 VL 覆盖 |
| embedding / rerank（若将来需要） | **llama.cpp** | 文本语义侧，与视觉共用一套批处理 |

一句话版本：**llama.cpp 管"看得见和读得懂"，audio.cpp 管"听得清和说得出"。任何一侧跨界的现成能力，都按"不使用"处理，直到有明确的产品理由推翻它。**

### 11.3 资源协调（同机并发是真实场景）

| 冲突点 | 现状 | 建议 |
|---|---|---|
| 显存 | 视觉会话按需拉起；音频若常驻会挤压 | 音频 `max_loaded_models=1`（配音时只驻留当前 TTS，识别时只驻留 ASR），作业结束调 `/v1/tasks/unload_models` |
| 启动时机 | 视觉是"按作业拉起 + 关停" | 音频也用同一生命周期，不做跨作业常驻；省下的显存比省下的加载时间值钱 |
| 端口/进程清理 | 视觉已有半死进程防护 | 音频沿用同一套：`/health` 就绪 + 关停幂等 + 10 次开关不积进程 |
| CUDA 运行库 | 两套各 391MB 级 | 统一到 CUDA 12.4 构建；若字节完全一致可做目录复用，否则接受两份并记账 |
| 回执 | `ComputeReport` 已统一 | audio.cpp 的 backend 三态（cuda/vulkan/cpu）必须走同一套 requested/resolved/actual 语义，不许自己造词 |

### 11.4 发布与回归的分工

- **两条独立回归线**：视觉（llama.cpp 升级触发）/ 音频（audio.cpp 迁移或升级触发）。互不阻塞。
- **一条联合冒烟**，每次发版必跑：同机同时开一路视觉 OCR 与一路配音，验证不争卡、不互杀、退出干净。这条是双栈方案唯一的额外成本，不能省。
- **升级不同期**：llama.cpp 升版与 audio.cpp 迁移不得安排在同一版本，否则出问题无法归因。

### 11.5 这套分工的代价（诚实记录）

- 磁盘：两套运行时 + 两份 CUDA 运行库 + 两套模型权重，短期比现状更大（现状只有一套 Python 栈）。
- 心智：两条版本线、两套模型管理格式（`ModelSpec` 与 audio.cpp 的 `server.json`）、两种"就绪"判定。
- 但换来的是：视觉轨零风险（完全不碰），音频轨可独立回滚，且不需要为了音频去升级一个正在稳定工作的引擎。

## 12. 并行支线方案：工程导出 / 量化基线 / 双音色库（附竖屏重构否决记录）

### 12.1 为什么单独成支线

这几件事**不吃 audio.cpp，也不吃 llama.cpp 升级**，用现役栈就能做；收益是"当下就能改进成片"，不是"迁移之后才有"。把它们挂在迁移排期后面，等于用一次高风险工程去抵押几件低风险收益——顺序是错的。

支线原则：各自独立发版、独立回滚；与迁移唯一共享的是一个联合冒烟（§11.4）。其中竖屏重构图已被否决（§12.2），剩下三项照常推进。

### 12.2 竖屏重构图：否决，保持原片比例（2026-12-08）

**决定**：不做说话人跟重的竖屏重构。成片画幅**跟随源**，等比适配、不足补黑、不裁不拉——与 ADR-010 一致，本次是重申而非新例。已登记为 **ADR-014**（`docs/00-架构决策记录.md`）。

**否决理由**（记下来，免得三个月后又被提起来）：

1. **与既有 ADR 冲突**：ADR-010 明确"成片画幅跟随源"，竖屏重构是它的反面，改这一条要连带改渲染链、预览、字幕坐标三套东西。
2. **它是通用短视频的逻辑，不是短剧的逻辑**：访谈/播客需要"追人"，因为我们看的是说话本身；短剧的画面是导演排过的构图，裁掉左右 2/3 等于重新剪辑一遍，还会切掉对手戏。
3. **收益不确定、成本确定**：5–8 人日只是分析器，检测失败的兜底、人工修正界面、跨镜头一致性都还没算。

**不作废的部分：技巧可以借，落到三个地方**

| 借来的技巧 | 落点 | 价值 |
|---|---|---|
| 分析与渲染分离（先出 JSON 决定，再按段渲染） | 字幕/贴纸/角标的时间轴生成 | 一切"位置随时间变化"的图层都该走这条路；逐帧表达式一律不用 |
| 稳定窗口 + 死区 + 过渡（最短 1.2s、±40px 不动、0.15s 过渡） | 字幕换行、角标位置切换、画面轻微推拉（若将来做） | 消除"元素跟着文字抖"的廉价感，这恰恰是我们现在的问题 |
| 安全区硬编码（顶 12% / 底 25% / 右 18% / 字幕带 0.72–0.85） | 字幕与贴纸布局；封面/标题卡 | 直接解决字幕被平台 UI 压住，零成本，且与画幅无关 |
| 兜底要记录原因，不许静默降级 | 所有位置/布局决策 | 与仓库既有"如实回执"纪律一致 |

**唯一新增工作量**：把安全区与稳定窗口做成布局层的一个小模块（约 1–2 人日），供字幕、贴纸、封面共用。原 5–8 人日的重构器不做。

### 12.3 工程导出（P0，7–10 人日，分两档）

**为什么要做**：现在交付的是 mp4，用户想改一句字幕只能回到我们这儿重出。能导出工程 = 把"最后一公里"交给用户，是留存能力，不是技术炫技。

**canonical 模型：OpenTimelineIO**（Apache-2.0），内部时间轴先转 OTIO，再由适配器出各家格式——避免为每个 NLE 写一套。

| 档位 | 格式 | 覆盖 | 风险 |
|---|---|---|---|
| 一档（先做） | **FCP7 XML**（`otio-fcp` 适配器） | Premiere、达芬奇可直接导入，剪映不支持 | 低：格式稳定十几年 |
| 二档（后做） | **剪映草稿** `draft_content.json` | 剪映专业版 | 高：结构随版本变，路径为绝对路径，字体缺失会替换 |
| 兜底 | 素材包 + EDL + CSV 清单 | 任意工具 | 低，但不"可编辑" |

**轨道模型**（固定五轨，避免每次导出结构漂移）

| 轨 | 内容 | 备注 |
|---|---|---|
| V1 | 主片（已裁切/已重构图） | 若导出"可再编辑"，给原始素材 + 裁切参数而不是烧死 |
| V2 | 叠加层（标题/贴纸/转场） | 现阶段为空也要建轨，保持结构稳定 |
| A1 | 原声 | 保留原始音轨，便于用户重混 |
| A2 | 配音 | 分段切片，每段带文本 metadata |
| A3 | BGM | 带淡入淡出关键帧 |

**验收**：剪映打开不报错、时间轴误差 ≤1 帧、五轨齐全、字幕文本可编辑；PR 导入 FCP7 XML 后素材可重链。剪映档每次剪映大版本更新后必须重跑一次，纳入季度维护。

### 12.4 量化基线（P0，3–5 人日，所有迁移的前置）

没有基线，后面每一次"换模型/换引擎"都只能靠感觉。

| 指标 | 工具 | 语料 | 门槛 |
|---|---|---|---|
| 字错率 CER / WER | `jiwer` | 大明固定 3 集 + 20 段脏音 | 迁移后不得高于基线 +5% 相对 |
| 说话人 DER | `torchmetrics`（或 pyannote.metrics） | 10 段双人/三人对白，人工标注 | 不得高于基线 |
| 分离质量 SI-SDR | `torchmetrics.audio` | 5 段有人声/BGM 重叠 | 报告即可，不设门槛 |
| RTF / 首包 / 显存峰值 | 自建计时 + `nvidia-smi` | 固定 10 段文本 | RTF ≤ 基线 ×0.8 才算"更快" |

落地：语料冻结进 `service/tests/fixtures/audio_eval/`，脚本进 CI nightly，超阈值即红。门槛一旦定了就不许为通过而改门槛——要改必须写进 ADR。

### 12.5 双音色库（P1，5–8 人日）

| 引擎 | 补什么 | 许可 |
|---|---|---|
| CosyVoice 3 | 方言（18+）、跨语种克隆 | Apache-2.0 |
| Qwen3-TTS | VoiceDesign：文字描述造声线，做"角色声线库" | Apache-2.0 |

接口约束：统一走现有 `TtsEngine`，音色 ID 加命名空间（`cosy:<id>` / `qwen3tts:design:<hash>`），禁止在业务层判断引擎分支；许可先登记进 `model_licenses.json` 再写代码。

### 12.6 四周并行排期（建议）

| 周 | 迁移线 | 支线 |
|---|---|---|
| W1 | 阶段 0 spike（冒烟 + 真机数） | 量化基线落地（12.4） |
| W2 | 迁移适配器（若 spike 过线） | 布局层：安全区 + 稳定窗口（12.2 借用项，1–2 人日） |
| W3 | 迁移接线与回归 | 工程导出·一档 FCP7 XML（12.3） |
| W4 | 联合冒烟 + 结论 | 双音色库（12.5）＋ 工程导出·二档评估 |

若 W1 冒烟失败，迁移线整个让位，支线照常推进——这就是支线独立排期的价值。