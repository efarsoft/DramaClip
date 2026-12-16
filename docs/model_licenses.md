# 模型与运行时资产许可台账

## 1. 范围与唯一真相源

- **根 LICENSE**：仓库根目录 [LICENSE](../LICENSE) 为 **MIT License**，只覆盖 DramaClip 本项目代码。
- **模型许可**：第三方模型权重、GGUF 转换件、运行时源码与下载资产按各自上游许可执行；根 MIT 不覆盖它们。
- 机器可校验的唯一真相源是 [model_licenses.json](model_licenses.json)。本文件为人读摘要；两者冲突时以 JSON 台账为准并立即修正文档。
- 发布前门禁：`python service/tools/verify_model_licenses.py`。缺结论、`pending`、受限模型缺业主裁决或重估条件，均阻断 CI/release。

## 2. 状态口径

| 状态 | 含义 | 发布门 |
|---|---|---|
| `approved` | 已核对官方模型卡/仓库许可，当前分发方式允许 | 放行 |
| `restricted` | 自定义/受限许可；已有书面业主裁决与重估触发条件 | 仅在裁决范围内放行 |
| `pending` | 许可未核实或结论不足 | **阻断** |

新增本地模型必须先登记 JSON 台账；上游改许可、模型换源或产品定位变化时重新核对。云端端点不随安装包分发模型权重，适用各服务商条款，不纳入本地模型门。

## 3. 现役本地模型

| 模型 | 许可 | 状态 | 依据/备注 |
|---|---|---|---|
| faster-whisper-base / small / medium / large-v3 | MIT | approved | [Systran HF 模型卡](https://huggingface.co/Systran/faster-whisper-base) |
| SenseVoice-Small | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/iic/SenseVoiceSmall) |
| Kokoro-82M | Apache-2.0 | approved | [HF 模型卡](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh) |
| CosyVoice3-0.5B / CosyVoice-300M | Apache-2.0 | approved | [CosyVoice3 HF](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)、[CosyVoice-300M HF](https://huggingface.co/FunAudioLLM/CosyVoice-300M) |
| Paraformer-large | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch) |
| Fun-ASR-Nano-GGUF | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/FunAudioLLM/Fun-ASR-Nano-GGUF)、[上游 Fun-ASR](https://github.com/QwenAudio/Fun-ASR) |
| FSMN-VAD | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/iic/speech_fsmn_vad_zh-cn-16k-common-pytorch) |
| CAM++ SV | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/iic/speech_campplus_sv_zh-cn_16k-common) |
| Qwen3-VL 2B / 4B / 8B GGUF | Apache-2.0 | approved | [2B ModelScope](https://modelscope.cn/models/Qwen/Qwen3-VL-2B-Instruct-GGUF)、[4B HF](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF)、[8B HF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF) |
| ACE-Step v1.5 DiT / VAE / LM | MIT | approved | [ModelScope](https://modelscope.cn/models/ACE-Step/acestep-v15-sft) |
| ACE-Step 文本编码器（Qwen3-Embedding-0.6B） | Apache-2.0 | approved | [ModelScope](https://modelscope.cn/models/qwen/Qwen3-Embedding-0.6B) |
| IndexTTS-2.5 | bilibili-model-license | restricted | [HF 模型卡](https://huggingface.co/IndexTeam/IndexTTS-2.5)、[上游 LICENSE](https://github.com/index-tts/index-tts) |
| audio.cpp GGUF：IndexTTS-2.5 F16 | bilibili-model-license | restricted | [audio.cpp-gguf](https://huggingface.co/audio-cpp/audio.cpp-gguf) 转换件，随上游权重许可，与 IndexTTS-2.5 同裁决 |
| audio.cpp GGUF：Qwen3-TTS 1.7B Base / Kokoro 82M / CosyVoice3 | Apache-2.0 | approved | [audio.cpp-gguf](https://huggingface.co/audio-cpp/audio.cpp-gguf) README 逐族标注原模型许可 |
| demucs / HTDemucs | 代码 MIT；权重研究条款 | restricted | [demucs 仓库](https://github.com/facebookresearch/demucs)、[MUSDB18](https://sigsep.github.io/datasets/musdb.html) |
| UVR_MDXNET_KARA_2.onnx | MIT + 署名 | approved | [UVR 官方 LICENSE 说明](https://github.com/Anjok07/ultimatevocalremovergui#license) |

## 4. 运行时源码与子模块

| 资产 | 许可 | 状态 | 备注 |
|---|---|---|---|
| IndexTTS 源码 | bilibili-model-license | restricted | 与 IndexTTS-2.5 同裁决 |
| CosyVoice 源码 | Apache-2.0 | approved | 固定 revision LICENSE |
| Matcha-TTS | MIT | approved | CosyVoice 内嵌子模块 |
| ACE-Step 源码 | MIT | approved | 权重许可见对应模型条目 |
| PyWorld | MIT | approved | CosyVoice 内嵌子模块；当前推理链不安装 |
| audio.cpp 运行时 | Apache-2.0 | approved | 官方 Windows 预编译包与源码同许可；权重按各自上游许可 |

## 5. 受限模型裁决与重估触发

### IndexTTS-2.5 / IndexTTS 源码

- 业主 2026-11-13 裁决：DramaClip 当前定位为免费开源、非商用工具；按自定义许可的非商业定位使用，并保留许可文本。
- 自定义许可含下游约束、署名/许可保留、衍生说明与高风险场景限制。
- **触发重估**：产品商业化（收费、商用分发、代运营服务）、达到上游单独商业授权门槛、上游许可变更。商业化前必须重新评估或取得书面授权。

### demucs / HTDemucs

- 业主 2026-11-13 裁决：当前按免费开源、非商用定位使用。
- demucs 代码为 MIT；HTDemucs 权重训练于 MUSDB18，商业化前需深核权重条款。
- **触发重估**：产品商业化、更换分离权重、上游条款变更。

## 6. 维护记录

- 2026-11-13：首核 IndexTTS-2.5 与 demucs，业主按当时非商用定位裁决。
- 2026-12-05：全量复核现役本地模型与运行时资产，建立 JSON 机器台账与发布门；修正根许可缺失的过时说明。
- 2026-12-07：补登记 Fun-ASR-Nano-GGUF 精修模型，上游 Fun-ASR 按 Apache-2.0 分发。
- 2026-12-16：补登记 audio.cpp 运行时（Apache-2.0）与四款 GGUF 模型包（IndexTTS-2.5 受限、Qwen3-TTS / Kokoro / CosyVoice3 为 Apache-2.0）；旧 PyTorch 配音模型仍按原结论在册，退役时同步移出台账。
