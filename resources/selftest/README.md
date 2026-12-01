# selftest — 引擎能力层自检的随包样例

`sample_zh.wav`：`engines.selftest`（ASR 分支）真转写用的固定样例，16 kHz 单声道
PCM，约 14 秒 / 450 KB。

## 来历（诚实备案）

- 2026-09-22 在开发机上由 Windows SAPI（Microsoft Huihui Desktop，zh-CN）朗读
  本项目自撰文案合成：「欢迎使用短剧切片工具。这是一段用于引擎自检的样例音频，
  如果你能完整识别出这句话，说明本机的语音转写引擎工作正常。」
- 经随包 `resources/ffmpeg/ffmpeg.exe` 转成 16 kHz 单声道 pcm_s16le。
- 用本仓库 faster-whisper small（CPU/int8）实测：识别出 56 字、耗时 8.4 s——
  「文件在且能被真实引擎认出字」是量出来的，不是假设。

## 纪律

- 只进安装包、不进 `data/`；任何修复动作都不许碰它。
- 换样例必须重跑上面的实测并在本文件更新数字——样例认不出字，自检就成了假绿灯。

## `sample_ref_voice.wav`（2026-09-29 增）

克隆引擎（IndexTTS-2.5 / CosyVoice 系）能力自检用的参考音频：本机 Kokoro
`zf_001`（Apache-2.0 模型）合成，24 kHz 单声道，约 5.9 秒 / 278 KB。文案：
「短剧的高光，值得被更多人看见。这是一段用于能力自检的样例人声。」
业主未在配音页选择参考音色时，`run_tts` 以它顶上（`selftest.sample_ref_voice`）。

## `ping_zh.wav`（2026-12-01 增，ASR 云端连通测试专用）

`engine_configs._test_asr` 走百炼云端 ASR 时用的短样例，16 kHz 单声道
PCM，约 9.1 秒 / 285 KB（291,808 字节）。它只用于「测试连接」，
不替代 `sample_zh.wav` 的本地 ASR 能力层自检——后者要跑完整推理链，
样例长一点更能暴露加载/解析问题。

### 来历（诚实备案）

- 2026-12-01 在开发机上由 Windows SAPI（Microsoft Huihui Desktop，zh-CN）
  朗读合成：「欢迎使用短剧切片工具。这是一段用于语音识别连通测试的样例，
  识别正常。」
- 先试 edge-tts，`speech.platform.bing.com` 在当前网络被重置，改用本机 SAPI；
  随后经随包 `resources/ffmpeg/ffmpeg.exe` 转成 16 kHz 单声道 pcm_s16le。
- 用本仓库 faster-whisper small（CPU/int8）实测：2 段，识别为
  「欢迎使用短句切片工具。这是一段用于语音识别联通测试的样例,识别正常。」
  ——有同音误识（短剧→短句、连通→联通），但出字非空，足够证明音频里有
  清晰人声；连接测试只要求「能出字」，不要求逐字准确。

### 随包

`desktop/electron-builder.yml` 的 `extraResources` 已整目录复制
`../resources/selftest → app-resources/selftest`，新增文件无需再改白名单。

## `selftest-ref-*.wav`（2026-10-06 增，EdgeTTS 生成 4 条）

克隆引擎（IndexTTS-2.5）自检/出片的**备用参考音色**（当业主未选参考时，
`run_tts` 用这些顶上，让「引擎能不能出声」与「业主配没配过音色」分开）：

- `selftest-ref-female.wav` — XiaoxiaoNeural（女声），39KB
- `selftest-ref-male.wav` — YunjianNeural（男声），31KB
- `selftest-ref-2.wav` — XiaoyiNeural（女声），37KB
- `selftest-ref-3.wav` — YunyangNeural（男声），33KB

全部由 edge-tts 按需生成（免费无需 API Key），24kHz 单声道，3~5 秒。
另有 `sample_ref_voice.wav`（Kokoro zf_001 生成，284KB）同一用途。
