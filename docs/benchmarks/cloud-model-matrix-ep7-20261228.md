# EP7 云端 ASR / VL 多模型横评

- 日期：2026-12-28
- 样本：《工地回旋镖》EP7，101.471s，16 个 VL 抽帧
- 方式：只读请求百炼模型，不写业务库、不切换生产引擎、不改变正式 `engine_configs.enabled`
- 原始结果：`data/benchmarks/cloud_matrix_ep7_summary.json` 与同目录 ASR/VL 响应

> 说明：以下耗时是单集云端模型请求/当前云端 Session 口径，包含抽音或抽帧等少量本地预处理，不等同完整 analysis job 墙钟；未回收真实账单和 VL token usage。

## 结论

1. **短剧单集（当前样本 1–2 分钟）ASR 首选 `qwen-audio-3.1-asr-flash`。**
   EP7 为 6.712s，返回 39 句、337 个文本字符，句级和字级均有 `speaker_id=0..3`，可直接复用现有时间轴和说话人映射链路。

2. **`qwen-audio-3.0-asr-flash` 不能直接替代当前模型做人物分离。**
   它能返回字级时间戳，但所有 `speaker_id` 均为 `null`；响应使用 `output.sentence` 单对象而不是 `output.sentences` 数组，现有解析器会退化成一整段。若未来只做无说话人字幕，可再适配该 schema，但不适合当前“人物/故事线自动归属”主目标。

3. **`qwen-audio-3.1-asr-flash-filetrans`、Fun-ASR 是另一套非实时文件转写协议。**
   同步 multimodal base64 入口返回 `InvalidParameter url error`。官方文档要求 `input.file_urls`，分离开关为 `diarization_enabled`，结果位于 `transcripts[].sentences`。它适合长音频、批量转写、热词/上下文增强；要接入需要文件上传或 OSS URL + 异步任务轮询适配器。当前 1–2 分钟单集不是必需。

4. **`qwen-audio-3.1-captioner` / `qwen-audio-3.1-understanding` 不是当前 ASR 适配器的即插即用替换。**
   Captioner 在同步入口同样要求文件 URL；Understanding 要求文本指令与音频同时输入，且参数 schema 与 ASR 不同。它们更适合作为音频理解/声学事件补充，而不是直接产出标准字幕时间轴。

5. **VL 当前首选仍是 `qwen3-vl-plus`。**
   同窗口复测 32.249s；此前一次为 35.119s。三个更新/更便宜的候选均未更快：`qwen3.8-flash` 53.231s、`qwen3.7-flash` 74.212s、`qwen3.5-plus` 99.865s。四个模型都返回 16/16 帧所需字段，`mood` 均未退化为数字。`watch_score` 均值只能作为输出分布，不能替代选景/故事质量 A/B。

## ASR 实测

| 模型 | 结果 | 耗时 | 句数/字数 | 说话人 | 备注 |
|---|---:|---:|---:|---|---|
| `qwen-audio-3.1-asr-flash` | 成功 | 6.712s | 39 句 / 337 字 | 句级、字级均为 0–3 | usage：duration=98s，input=1269，output=994 |
| `qwen-audio-3.0-asr-flash` | 部分兼容 | 14.748s | 原始 193 个词；现有解析为 1 段 | 全部为空 | 有字级时间戳；`output.sentence` schema 不同 |
| `qwen-audio-3.1-asr-flash-filetrans` | 协议不兼容 | - | - | 文档声明支持 | 需 `file_urls` + 异步文件转写/轮询 |
| `fun-asr` | 协议不兼容 | - | - | 未验证 | 同步入口报 URL 参数错误；标准 multipart 尝试连接被重置 |
| `qwen-audio-3.1-captioner` | 协议不兼容 | - | - | 未验证 | 同步入口报 URL 参数错误 |
| `qwen-audio-3.1-understanding` | 协议不兼容 | - | - | 未验证 | 需要文本指令且参数 schema 不同 |

模型市场标价（仅元数据，不代表最终账单）：

- `qwen-audio-3.1-asr-flash` / `filetrans` / `captioner`：`asr_input_token=0.8 元/百万 tokens`。
- `qwen-audio-3.0-asr-flash` / `fun-asr`：`content_duration=0.00022 元/秒`。
- `qwen-audio-3.1-understanding`：`asr_input_token=6 元/百万 tokens`。

## VL 实测

| 模型 | 耗时 | 帧数 | 必填字段完整率 | 数字 mood | 平均动作描述长度 | watch_score 均值 | 市场输入价 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `qwen3-vl-plus`（复测） | 32.249s | 16 | 100% | 0 | 22.0 | 8.19 | 1 元/百万 tokens |
| `qwen3.7-flash` | 74.212s | 16 | 100% | 0 | 22.1 | 7.69 | 0.2 元/百万 tokens |
| `qwen3.8-flash` | 53.231s | 16 | 100% | 0 | 21.4 | 7.19 | 0.8 元/百万 tokens |
| `qwen3.5-plus` | 99.865s | 16 | 100% | 0 | 21.9 | 7.06 | 0.8 元/百万 tokens |

首次 `qwen3-vl-plus` 结果为 35.119s、平均动作描述 23.0 字。云端 VL 复用了本地抽帧、分组、提示词和 JSON 解析，组并发为 3；耗时包含抽帧，不代表纯模型 TTFT。

## 与本地基线对比

EP7 历史结构化指标中：

- 本地 ASR `asr_transcribe` 约 523.66s；云端 3.1 flash 本次约 6.7s（仅模型转写请求口径）。
- 本地 VL stage 约 330.19s；云端 `qwen3-vl-plus` 约 32–35s（同一云端 Session 口径）。

这说明老 Quadro M4000 上的 ASR/VL 推理确实是主要等待点之一；但云端结果尚未经过完整作业、说话人映射、OCR 融合、故事/高光下游质量 A/B，不能直接把端到端提速倍数等同于成片质量无变化。

## 建议的产品化顺序

1. **先做 EP9 或 EP6–8 单集云端 A/B**：启用现有 `asr_cloud`（`qwen-audio-3.1-asr-flash`），保留本地引擎回退；对比句边界、字级时间戳、speaker 映射、人物草稿和故事线。
2. **补 `image` / 云端 VL 配置域**：当前 `engine_configs` 只有 ASR/TTS/LLM，没有持久化 VL Key/模型；应按现有加密配置边界新增，而不是写临时脚本或明文 settings。
3. **暂不实现 filetrans 异步适配器**：除非出现单集超过 4–5 分钟、需要批量离线转写、热词增强或云端长音频稳定性问题。实现时再支持文件上传/OSS、任务轮询、`diarization_enabled` 和 `transcripts[].sentences` 解析。
4. **VL 不追新切换到 3.7/3.8 Flash**：本次延迟更高；若要换模型，应使用同一集跑下游选景/故事质量 A/B，而不是只看字段完整率。
