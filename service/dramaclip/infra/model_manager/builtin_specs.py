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


# whisper 四档挂 ModelScope 镜像（pengzhendong/faster-whisper-*）：hf-mirror.com
# 在部分网络被 HTTPS 中间人拦截（真机 2026-11-13：CERTIFICATE_VERIFY_FAILED，
# 同机 ModelScope 可达），只有 HF 系源的机器 ASR 模型完全装不了。镜像逐文件
# 对账过（2026-11-14）：model.bin 的 MS Sha256 == HF lfs.oid（四档全同），
# 小文件下载比对逐字节相同且 MS API Sha256 即内容哈希（download_file 校验
# 直接可用）；MS 多一个平台自带的 configuration.json（56B，运行期不读，无害）。
# ms 源无 git 提交号：走 snapshots/main 落盘 + 体检报「无从对账」（设计内，
# 权重齐仍可用）。
_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        model_id="faster-whisper-base",
        kind="asr",
        engine="faster_whisper",
        repo_id="Systran/faster-whisper-base",
        ms_repo="pengzhendong/faster-whisper-base",
        placement="asr/faster-whisper",
        name="Whisper Base（CPU 快速转写）",
        required=True,
        notes="目录形如 models--Systran--faster-whisper-base/snapshots/<hash>",
        size_label="~145MB",
        tier="fast",
        speed=4,
        quality=3,
        desc="快速转写，日常够用",
    ),
    ModelSpec(
        model_id="faster-whisper-small",
        kind="asr",
        engine="faster_whisper",
        repo_id="Systran/faster-whisper-small",
        ms_repo="pengzhendong/faster-whisper-small",
        placement="asr/faster-whisper",
        name="Whisper Small（更准，稍慢）",
        notes="约 480MB",
        size_label="~480MB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="速度与准确度的平衡点",
    ),
    ModelSpec(
        model_id="faster-whisper-medium",
        kind="asr",
        engine="faster_whisper",
        repo_id="Systran/faster-whisper-medium",
        ms_repo="pengzhendong/faster-whisper-medium",
        placement="asr/faster-whisper",
        name="Whisper Medium（高准确度）",
        size_label="~1.5GB",
        tier="accurate",
        speed=2,
        quality=4,
        desc="更准，CPU 上较慢",
    ),
    ModelSpec(
        model_id="faster-whisper-large-v3",
        kind="asr",
        engine="faster_whisper",
        repo_id="Systran/faster-whisper-large-v3",
        ms_repo="pengzhendong/faster-whisper-large-v3",
        placement="asr/faster-whisper",
        name="Whisper Large-v3（最高精度）",
        size_label="~3GB",
        tier="accurate",
        speed=1,
        quality=5,
        desc="精度天花板，建议 GPU",
        # 这一带的是 vocabulary.json，不是其余三档的 vocabulary.txt（2026-12-08 逐仓核对
        # 官方仓与 ModelScope 镜像的文件清单，两源同形）。按引擎级判据一律要 .txt 时，
        # 新用户下完 3GB 会被判「缺文件」：界面显示不完整、选不了生效，手动导入也识别不出。
        required_files=("config.json", "model.bin", "tokenizer.json", "vocabulary.json"),
    ),
    # iic 系五模型（SenseVoice/Paraformer/VAD/CAM++/CosyVoice-300M）只挂 ModelScope
    # 单源：它们在 HuggingFace 的仓库已私有/下架（匿名 API 回 401「Invalid username
    # or password」，真机 2026-10-21 对照实证，公开仓同刻 200）——死链不入册，
    # 下载气泡不再展示必失败选项。若上游恢复公开，登记回 repo_id 即恢复双源。
    ModelSpec(
        model_id="sensevoice-small",
        kind="asr",
        engine="sensevoice",
        repo_id="",
        ms_repo="iic/SenseVoiceSmall",
        placement="asr/iic/SenseVoiceSmall",
        name="SenseVoice Small（含情绪标签）",
        notes="约 900MB；需安装 ml 依赖组（torch/funasr）",
        size_label="~900MB",
        tier="balanced",
        speed=4,
        quality=4,
        desc="含情绪标签，需 ml 依赖组",
    ),
    ModelSpec(
        model_id="kokoro-82m",
        kind="tts",
        engine="kokoro",
        repo_id="hexgrad/Kokoro-82M-v1.1-zh",
        # 魔搭镜像（ai-modelscope 搬运，2025-02 提交）：config.json / 权重 / voices
        # 与 HF 逐字节一致——2026-12-10 对账 pth 327247856B sha256 b1d8410f…、
        # voices 103 个共 53903301B、zf/zm 分布 55/45 全同。没有它只能走 hf-mirror
        # 逐个拉 107 个文件，国内实测 10 分钟都没下完。
        ms_repo="AI-ModelScope/Kokoro-82M-v1.1-zh",
        # 带一层子目录：引擎（engines/tts/factory.py::_local_dir）与体检/导入
        # （registry._REQUIREMENTS["kokoro"]）都以 tts/kokoro/Kokoro-82M-v1.1-zh
        # 为模型根。从前写成 tts/kokoro，下载器把 config.json 与权重平铺在上层，
        # 下完引擎照样报「缺模型」（2026-12-10 新装实测）；存量机器本来就是带
        # 子目录的旧布局，改回来零迁移。
        placement="tts/kokoro/Kokoro-82M-v1.1-zh",
        name="Kokoro 82M 中文（本地 TTS）",
        notes="约 350MB；需安装 kokoro 依赖组（含 espeak-ng）",
        size_label="~350MB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="中文离线配音",
    ),
    ModelSpec(
        model_id="indextts2",
        kind="tts",
        engine="indextts2",
        repo_id="IndexTeam/IndexTTS-2.5",
        ms_repo="IndexTeam/IndexTTS-2.5",
        placement="tts/indextts2",
        name="IndexTTS-2.5（音色克隆+情绪控制）",
        notes="约 5.1GB；建议 N 卡 4GB+ 显存；时长控制+情感解耦，RTF 较 2 提速 2.28 倍",
        size_label="~5.1GB",
        tier="accurate",
        speed=2,
        quality=5,
        desc="B站开源，零样本音色克隆，情绪可自然语言控制",
    ),
    ModelSpec(
        model_id="fun-cosyvoice3-0.5b",
        kind="tts",
        engine="cosyvoice3",
        repo_id="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        ms_repo="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        placement="tts/funcosyvoice3",
        name="Fun-CosyVoice3 0.5B（当前开源第一梯队）",
        notes="约 9.75GB（含 RL/base 双底座）；PyTorch 路线老卡可跑；与 300M 共用隔离 venv 桥",
        size_label="~9.75GB",
        tier="accurate",
        speed=2,
        quality=5,
        desc="阿里 FunAudioLLM 最新：零样本克隆、多情感、多语言、流式",
    ),
    ModelSpec(
        model_id="cosyvoice-300m",
        kind="tts",
        engine="cosyvoice",
        repo_id="",
        ms_repo="iic/CosyVoice-300M",
        placement="tts/cosyvoice300m",
        name="CosyVoice 300M（轻量克隆）",
        notes="约 5.4GB；阿里开源（Apache-2.0）；与 IndexTTS 共用 tts-venv（配音页可修复）",
        size_label="~5.4GB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="轻量零样本克隆，支持方言与情感控制",
    ),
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
        model_id="paraformer-large",
        kind="asr",
        engine="paraformer",
        repo_id="",
        ms_repo="iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
        placement="asr/paraformer",
        name="Paraformer-large（FunASR 旗舰）",
        notes="约 880MB；funasr 同栈；CPU RTF ~0.3",
        size_label="~880MB",
        tier="balanced",
        speed=4,
        quality=4,
        desc="阿里 FunASR 旗舰，中文准确率高、自带标点、CPU 友好",
    ),
    ModelSpec(
        model_id="fsmn-vad",
        kind="asr",
        engine="paraformer",
        repo_id="",
        ms_repo="iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
        placement="asr/fsmn-vad",
        name="FSMN-VAD（语音活动检测）",
        notes="约 1MB；说话人分离的前置（嵌入按语音区间提取，无 VAD 没有输入窗）",
        size_label="~1MB",
        tier="fast",
        speed=5,
        quality=4,
        desc="切出有语音的区间；paraformer 说话人分离必需",
        required_files=("config.yaml", "model.pt"),
    ),
    ModelSpec(
        model_id="campplus-sv",
        kind="asr",
        engine="paraformer",
        repo_id="",
        ms_repo="iic/speech_campplus_sv_zh-cn_16k-common",
        placement="asr/campplus",
        name="CAM++（说话人分离/角色聚类）",
        notes="约 28MB；funasr 内置聚类自动判人数（1~15），asr.num_speakers 可指定",
        size_label="~28MB",
        tier="fast",
        speed=5,
        quality=4,
        desc="声纹嵌入+聚类，把台词按角色聚类并标注说话人（角色A/B…）",
        required_files=("campplus_cn_common.bin",),
    ),
    # AC 形态（2026-12-07 决策）：Nano 不进主转写链路，只在业主手动点「精修本集」时
    # 按需下载并跑一遍，只替换疑似串字符/幻听的段。实测干净段上它会把「到哪儿」抹成
    # 「到哪」（LLM 解码偏书面化），全片替换是负收益；脏段上则明显更好。
    # 源只有 ModelScope：HF 官方仓库匿名 API 不可用（2026-12-07 实测）。
    ModelSpec(
        model_id="fun-asr-nano-gguf",
        kind="asr",
        engine="fun_asr_nano",
        repo_id="",
        ms_repo="FunAudioLLM/Fun-ASR-Nano-GGUF",
        placement="asr/fun-asr-nano",
        name="Fun-ASR-Nano（转写脏段精修）",
        notes="约 910MB；两段式：FunASR 编码器 + Qwen3-0.6B 主干；"
        "不参与主转写，只在手动「精修本集」时按需下载并运行；"
        "需配合 llama-funasr 运行时（约 10MB，另一个下载口）",
        size_label="~910MB",
        tier="accurate",
        speed=3,
        quality=5,
        desc="LLM 式识别：串字符/幻听段清理明显更强；主转写仍走 Paraformer",
        required_files=(
            "funasr-encoder-f16.gguf",
            "qwen3-0.6b-q4km.gguf",
            "fsmn-vad.gguf",
        ),
        # 权重仓里只有编码器与 LLM 两类 GGUF（官方仓、ModelScope、HF 镜像三处文件表
        # 一致，2026-12-08 核对）。VAD 不在其中：上游的下载脚本是从
        # FunAudioLLM/fsmn-vad-GGUF 另行拉取的（约 1.7MB），所以登记成同址附件。
        # 从前把它列进权重仓白名单：下载静默跳过它并报「完成」，精修一跑就报权重缺失。
        download_files=("funasr-encoder-f16.gguf", "qwen3-0.6b-q4km.gguf"),
        companions=(("FunAudioLLM/fsmn-vad-GGUF", ("fsmn-vad.gguf",)),),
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
    # ---- 配乐域（music）：ACE-Step 1.5 本地 BGM 生成四件套。目录名（placement 尾段）
    # 与 worker junction 的映射目标都必须精确对齐上游硬编码（config_path 注册表键、
    # <checkpoints>/vae、<checkpoints>/Qwen3-Embedding-0.6B、LM 注册名）——改名即断链。
    # 生成是引擎中心的显式动作（离线批量入库），运行时走独立 music-venv（不占 tts-venv）。
    ModelSpec(
        model_id="acestep-v15",
        kind="music",
        engine="acestep",
        repo_id="ACE-Step/acestep-v15-sft",
        ms_repo="ACE-Step/acestep-v15-sft",
        placement="music/acestep-v15-sft",
        name="ACE-Step v1.5 DiT（BGM 生成主模型）",
        # 必需：本地生成缺它直接起不来。这个标记是「引擎中心 · 配乐 BGM」把
        # 四件套分成「必需 3 件 / 可选 1 件」的唯一依据——用户不知道自己该下
        # 哪几个，界面就不能只按清单顺序平铺。
        required=True,
        notes="约 4.8GB；MIT；纯器乐 BGM 生成主干，需配合 VAE/文本编码器与 music 运行环境",
        size_label="~4.8GB",
        tier="accurate",
        speed=2,
        quality=5,
        desc="文字到音乐主干（SFT 版）：时长/BPM/调式元数据可控，[Instrumental] 出纯器乐",
        # silence_latent.pt：上游装载主模型时必读，缺了直接抛 FileNotFound——它和权重一样是硬需求
        required_files=("model.safetensors", "config.json", "silence_latent.pt"),
        download_files=(
            "model.safetensors",
            "silence_latent.pt",
            "config.json",
            "apg_guidance.py",
            "configuration_acestep_v15.py",
            "modeling_acestep_v15_base.py",
        ),
    ),
    ModelSpec(
        model_id="acestep-v15-vae",
        kind="music",
        engine="acestep",
        repo_id="ACE-Step/Ace-Step1.5",
        ms_repo="ACE-Step/Ace-Step1.5",
        placement="music/acestep-vae",
        name="ACE-Step v1.5 VAE（音频解码器）",
        required=True,
        notes="约 337MB；MIT；diffusers Oobleck 格式（潜变量→48kHz 波形），BGM 生成必需；"
        "取自主仓 vae/ 子目录（stable-audio 训练格式仓喂不进 AutoencoderOobleck）",
        size_label="~337MB",
        tier="fast",
        speed=5,
        quality=4,
        desc="音频解码器：潜变量→48kHz 波形，与主模型配套",
        required_files=("vae/config.json", "vae/diffusion_pytorch_model.safetensors"),
        download_files=("vae/config.json", "vae/diffusion_pytorch_model.safetensors"),
    ),
    ModelSpec(
        model_id="acestep-text-encoder",
        kind="music",
        engine="acestep",
        repo_id="ACE-Step/Ace-Step1.5",
        ms_repo="ACE-Step/Ace-Step1.5",
        placement="music/acestep-text-encoder",
        name="ACE-Step 文本编码器（Qwen3-Embedding 0.6B）",
        required=True,
        notes="约 1.2GB；MIT；caption 编码必需"
        "（上游按 <checkpoints>/Qwen3-Embedding-0.6B 硬编码查找）",
        size_label="~1.2GB",
        tier="balanced",
        speed=5,
        quality=4,
        desc="Qwen3-Embedding 0.6B：把风格描述编码给 DiT，BGM 生成必需",
        # config.json / tokenizer.json：上游 AutoModel / AutoTokenizer 从本地目录装载时必读
        required_files=(
            "Qwen3-Embedding-0.6B/model.safetensors",
            "Qwen3-Embedding-0.6B/config.json",
            "Qwen3-Embedding-0.6B/tokenizer.json",
        ),
        download_files=(
            "Qwen3-Embedding-0.6B/added_tokens.json",
            "Qwen3-Embedding-0.6B/chat_template.jinja",
            "Qwen3-Embedding-0.6B/config.json",
            "Qwen3-Embedding-0.6B/merges.txt",
            "Qwen3-Embedding-0.6B/model.safetensors",
            "Qwen3-Embedding-0.6B/special_tokens_map.json",
            "Qwen3-Embedding-0.6B/tokenizer.json",
            "Qwen3-Embedding-0.6B/tokenizer_config.json",
            "Qwen3-Embedding-0.6B/vocab.json",
        ),
    ),
    ModelSpec(
        model_id="acestep-lm-06b",
        kind="music",
        engine="acestep",
        repo_id="ACE-Step/acestep-5Hz-lm-0.6B",
        ms_repo="ACE-Step/acestep-5Hz-lm-0.6B",
        placement="music/acestep-5Hz-lm-0.6B",
        name="ACE-Step LM 0.6B（生成质量增强，可选）",
        notes="约 1.4GB；MIT；可选：不装也能生成，装了结构/和声更稳（<8GB 显存档推荐）",
        size_label="~1.4GB",
        tier="balanced",
        speed=3,
        quality=4,
        desc="可选语言规划器：按描述规划结构后再渲染，低显存档的增强件",
        required_files=("model.safetensors",),
        download_files=(
            "model.safetensors",
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "vocab.json",
            "merges.txt",
            "added_tokens.json",
            "special_tokens_map.json",
            "chat_template.jinja",
        ),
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
