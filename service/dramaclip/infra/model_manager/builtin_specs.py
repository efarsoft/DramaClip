"""内置模型登记表（registry 的数据层）：ModelSpec 全量清单。

从 registry.py 外置（2026-10-16 债务偿还）：265 行纯数据表独立成文件，
registry 只留类型与查询逻辑。新增模型 = 在 ``_SPECS`` 里加一条 ModelSpec。
"""

from __future__ import annotations

from dramaclip.infra.model_manager.registry import ModelSpec

# 视觉档位的双文件组（主模型 GGUF + mmproj 视觉编码器）：登记/白名单/体检三处共用一份事实。
_VL2B_FILES = ("Qwen3VL-2B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf")
_VL4B_FILES = ("Qwen3VL-4B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf")
_VL8B_FILES = ("Qwen3VL-8B-Instruct-Q4_K_M.gguf", "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf")

_SPECS: tuple[ModelSpec, ...] = (
    # audio.cpp 引擎（GGUF 单文件，运行时另由 audio_assets 管）：按家族各登记一款，目录名
    # 即家族名，引擎就地扫 tts/audiocpp/<family>/**/*.gguf。上游同仓几十个家族、每个家族
    # 多档量化，只按白名单拉目标文件。ModelScope 官方同名镜像与 HF 逐文件同大小同 sha256。
    ModelSpec(
        model_id="audiocpp-indextts2",
        kind="tts",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="tts/audiocpp/index_tts2",
        name="IndexTTS-2.5 GGUF（克隆+情绪）",
        notes="约 4.5GB；单文件 GGUF；权重受 bilibili Model Use License 约束；"
        "需 audio.cpp 运行时（另一个下载口）",
        size_label="~4.5GB",
        tier="accurate",
        speed=2,
        quality=5,
        desc="audio.cpp 版 IndexTTS-2.5：零样本克隆、情绪向量、定时长",
        required_files=("IndexTTS2.5-GGUF/index-tts2_5-f16.gguf",),
        download_files=("IndexTTS2.5-GGUF/index-tts2_5-f16.gguf",),
    ),
    ModelSpec(
        model_id="audiocpp-qwen3-tts",
        kind="tts",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="tts/audiocpp/qwen3_tts",
        name="Qwen3-TTS 1.7B GGUF（克隆）",
        notes="约 4.2GB；单文件 GGUF；Apache-2.0；需 audio.cpp 运行时（另一个下载口）",
        size_label="~4.2GB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="audio.cpp 版 Qwen3-TTS Base：零样本克隆，多语言",
        required_files=("Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-bf16.gguf",),
        download_files=("Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-bf16.gguf",),
    ),
    ModelSpec(
        model_id="audiocpp-kokoro",
        kind="tts",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="tts/audiocpp/kokoro_tts",
        name="Kokoro 82M GGUF（预设音色）",
        notes="约 212MB；单文件 GGUF；Apache-2.0；需 audio.cpp 运行时（另一个下载口）",
        size_label="~212MB",
        tier="fast",
        speed=5,
        quality=4,
        desc="audio.cpp 版 Kokoro：轻量预设音色，中文含男女声",
        required_files=("Kokoro-82M-GGUF/kokoro-82m-bf16.gguf",),
        download_files=("Kokoro-82M-GGUF/kokoro-82m-bf16.gguf",),
    ),
    ModelSpec(
        model_id="audiocpp-cosyvoice3",
        kind="tts",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="tts/audiocpp/cosyvoice3",
        name="CosyVoice3 GGUF（克隆+风格）",
        notes="约 7GB；单文件 GGUF（F32 非量化；另提供 Q8 小档未登记）；Apache-2.0；"
        "需 audio.cpp 运行时（另一个下载口）",
        size_label="~7GB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="audio.cpp 版 CosyVoice3：零样本克隆、风格指令，中文含粤语",
        required_files=("CosyVoice3-GGUF/cosyvoice3-f32.gguf",),
        download_files=("CosyVoice3-GGUF/cosyvoice3-f32.gguf",),
    ),
    ModelSpec(
        model_id="audiocpp-moss-asr",
        kind="asr",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="asr/audiocpp/moss_transcribe_diarize",
        name="MOSS-Transcribe-Diarize GGUF（audio.cpp 转写+说话人）",
        required=True,
        notes="约 1.7GB；单文件 bf16 GGUF；Apache-2.0；联合转写+说话人分离+时间戳；"
        "需 audio.cpp 运行时（另一个下载口）",
        size_label="~1.7GB",
        tier="accurate",
        speed=3,
        quality=5,
        desc="audio.cpp 版 MOSS：50+ 语言，单模型同时输出文本、说话人与时间戳",
        required_files=("MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf",),
        download_files=("MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf",),
    ),
    # ---- 视觉轨（vision）：Qwen3-VL 三档，GGUF+mmproj 双文件（运行时 = engines/vision 的
    # llama-server 会话；耗时数字是 2026-11-12 真机实测，只写量过的档）----
    ModelSpec(
        model_id="qwen3-vl-2b",
        kind="vision",
        engine="qwen3_vl",
        repo_id="Qwen/Qwen3-VL-2B-Instruct-GGUF",
        ms_repo="Qwen/Qwen3-VL-2B-Instruct-GGUF",
        placement="vl/qwen3-vl-2b",
        name="Qwen3-VL 2B（视觉·轻量档）",
        notes="主模型 + mmproj 视觉编码器双文件；由 llama.cpp 运行，N 卡可整模型卸载",
        size_label="~1.6GB",
        tier="fast",
        speed=5,
        quality=2,
        desc="逐集画面理解·轻量档：16GB 内存机器可跑，弱机/尝鲜",
        required_files=_VL2B_FILES,
        download_files=_VL2B_FILES,
    ),
    ModelSpec(
        model_id="qwen3-vl-4b",
        kind="vision",
        engine="qwen3_vl",
        repo_id="Qwen/Qwen3-VL-4B-Instruct-GGUF",
        ms_repo="Qwen/Qwen3-VL-4B-Instruct-GGUF",
        placement="vl/qwen3-vl-4b",
        name="Qwen3-VL 4B（视觉·均衡档）",
        notes="主模型 + mmproj 视觉编码器双文件；由 llama.cpp 运行，N 卡可整模型卸载",
        size_label="~3GB",
        tier="balanced",
        speed=4,
        quality=3,
        desc=(
            "逐集画面理解·均衡档：默认推荐候选；"
            "实测 CPU 约 14 分钟/集，Quadro M4000 卸载 4.5~5.5 分钟/集"
        ),
        required_files=_VL4B_FILES,
        download_files=_VL4B_FILES,
    ),
    ModelSpec(
        model_id="qwen3-vl-8b",
        kind="vision",
        engine="qwen3_vl",
        repo_id="Qwen/Qwen3-VL-8B-Instruct-GGUF",
        ms_repo="Qwen/Qwen3-VL-8B-Instruct-GGUF",
        placement="vl/qwen3-vl-8b",
        name="Qwen3-VL 8B（视觉·高配档）",
        notes="主模型 + mmproj 视觉编码器双文件；由 llama.cpp 运行，N 卡可整模型卸载",
        size_label="~5.8GB",
        tier="accurate",
        speed=3,
        quality=4,
        desc="逐集画面理解·高配档：32GB+ 内存机器；显卡卸载需约 8GB 空闲显存",
        required_files=_VL8B_FILES,
        download_files=_VL8B_FILES,
    ),
    ModelSpec(
        model_id="audiocpp-ace-step",
        kind="music",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="music/audiocpp/ace_step",
        name="ACE-Step 1.5 Turbo Q8 GGUF（audio.cpp 配乐）",
        required=True,
        notes="约 5.8GB；单文件 q8 GGUF；MIT；需 audio.cpp 运行时（另一个下载口）",
        size_label="~5.8GB",
        tier="accurate",
        speed=3,
        quality=5,
        desc="audio.cpp 版 ACE-Step：纯器乐或歌词成歌，时长与 BPM 可控",
        required_files=("ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-q8_0.gguf",),
        download_files=("ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-q8_0.gguf",),
    ),
    ModelSpec(
        model_id="audiocpp-ace-step-bf16",
        kind="music",
        engine="audiocpp",
        repo_id="audio-cpp/audio.cpp-gguf",
        ms_repo="audio-cpp/audio.cpp-gguf",
        placement="music/audiocpp/ace_step_bf16",
        name="ACE-Step 1.5 Turbo BF16 GGUF（audio.cpp 配乐·高精度可选）",
        required=False,
        notes="约 9.4GB；单文件 bf16 GGUF；MIT；更高精度备选，显存占用更大；"
        "默认使用 Q8，按需下载后可在配乐页切换",
        size_label="~9.4GB",
        tier="accurate",
        speed=2,
        quality=5,
        desc="audio.cpp 版 ACE-Step 高精度权重：支持 BF16 的显卡/较慢 CPU 可选",
        required_files=("ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf",),
        download_files=("ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf",),
    ),
    ModelSpec(
        model_id="dashscope-cloud-asr",
        kind="asr",
        engine="dashscope_cloud",
        repo_id="",
        ms_repo="",
        placement="asr/dashscope-cloud-asr",
        name="百炼语音识别（云端）",
        notes="需 API Key（asr.api_key）；按音频时长计费；说话人分离跟随 asr.diarization；"
        "本地音频切片同步转写（单次≤5分钟，自动上传）；模型可换 fun-asr（无分离）；需联网",
        size_label="—（云端）",
        tier="accurate",
        speed=5,
        quality=5,
        desc="云端 qwen-audio-3.1-asr-flash：无 GPU/弱机的 ASR 跃升路径，句级时间戳+说话人分离",
    ),
    ModelSpec(
        model_id="openai-compat-asr",
        kind="asr",
        engine="openai_compat_asr",
        repo_id="",
        ms_repo="",
        placement="asr/openai-compat",
        name="兼容端点语音识别（云端）",
        notes="需 API Key（asr.api_key）与接口地址（asr.base_url，"
        "/audio/transcriptions 形态）；"
        "按服务商计费；Whisper 系可给字级时间戳，SenseVoice 等只回文本、时间轴按停顿切片；"
        "标准协议无统一说话人字段，不做分离；需联网",
        size_label="—（云端）",
        tier="balanced",
        speed=5,
        quality=4,
        desc="标准 OpenAI 音频转写兼容：Groq/SiliconFlow/自建 whisper.cpp 等改地址与模型即接入",
    ),
    ModelSpec(
        model_id="cosyvoice-cloud",
        kind="tts",
        engine="cosyvoice_cloud",
        repo_id="",
        ms_repo="",
        placement="tts/cosyvoice-cloud",
        name="百炼语音合成（云端）",
        notes="需 API Key（tts.api_key）；按字符计费；音色传云端音色/克隆 id（按模型代际，"
        "CosyVoice v2/v3 与 Qwen-Audio-TTS 三族音色互不相通）；需联网",
        size_label="—（云端）",
        tier="balanced",
        speed=5,
        quality=4,
        desc="云端 cosyvoice-v2 / v3 系 / qwen-audio-tts：弱机不装 TTS 运行环境，Key 直出",
    ),
    ModelSpec(
        model_id="openai-compat-tts",
        kind="tts",
        engine="openai_compat",
        repo_id="",
        ms_repo="",
        placement="tts/openai-compat",
        name="兼容端点语音合成（云端）",
        notes="需 API Key（tts.api_key）与接口地址（tts.base_url，/v1/audio/speech "
        "形态）；按服务商计费；模型/音色按服务商填（SiliconFlow 系统音色=模型名:音色，"
        "克隆音色=speech: uri）；需联网",
        size_label="—（云端）",
        tier="balanced",
        speed=5,
        quality=4,
        desc="通用兼容端点：SiliconFlow CosyVoice2 等任一 OpenAI 兼容服务商，改配置即换模型",
    ),
)


def builtin_specs() -> list[ModelSpec]:
    """内置模型全量清单（只读，返回副本）。"""
    return list(_SPECS)
