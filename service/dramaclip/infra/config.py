"""设置：代码默认值 + DB 覆盖。DB 为唯一读取源（docs/service/03 第 2 节）。
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping

from dramaclip.infra.storage.repos import engine_configs as engine_configs_repo
from dramaclip.infra.storage.repos import settings as settings_repo

_LOGGER = logging.getLogger(__name__)

# 单一真相源（docs/04 §5.2）：以下数值只在此处定义一次，别处一律 import 不再各写一份。
# 放在 infra 而非渲染层，是因为依赖方向恒为 engines → infra——
# 反过来让 encoder 当设置的源会成环，所以设置的默认值与渲染几何同源读这里。
# 画布**上限**而非成片尺寸：成片画幅跟随首集源等比确定（encoder.resolve_canvas，
# 长边贴这里的长边），横屏源出 16:9、竖屏源出 9:16，不足处补黑 —— ADR-010。
# settings 键 export.width/height 可改，设置页「出片」分区有输入框。
EXPORT_WIDTH = 1080
EXPORT_HEIGHT = 1920
DEFAULTS: dict[str, str] = {
    # 首扫集数 ≤ 此值自动全量精转；超过则只自动精转按集序连续的前 N 集，
    # 其余保持待分析，由用户手动「全部精转 / 选集分析」。
    "analysis.full_threshold": "15",
    "analysis.ocr_enabled": "1",
    # OCR 算力档：auto=优先 DirectML 通用 GPU 后端，初始化/推理
    # 失败自动回 CPU（OCR 是可降级增强通道，不做显式 gpu 硬承诺）；cpu=强制 CPU。
    "analysis.ocr_device": "auto",
    # OCR 长集资源预算：1fps 抽帧到 2h 帽即停；字符到帽停止后续帧，ASR 仍全量覆盖。
    "analysis.ocr_max_frames": "7200",
    "analysis.ocr_max_chars": "200000",
    # OCR 单集内帧识别并发：0=自动（每 4 核 1 个、1~4，决策在
    # compute_budget.ocr_workers）；显式 1~4。DML 下多个 Run 多在同一命令队列竞争，
    # 显卡档建议 1~2；与 ORT 会话内部线程叠加，过高可能不升反降。
    "analysis.ocr_workers": "0",
    # 分析批次收尾自动沉淀人物：规则与云端 AI 的 high 置信候选直接写入映射，
    # 不覆盖已有异名；中低置信保留为页面建议，但不阻塞自动链。
    # 0=只保留手动「全剧命名与档案」。
    "analysis.auto_naming": "1",
    # 已配置云端大模型时，允许每个分析作业收尾自动跑一次 AI 全篇角色消解；
    # 未配置/失败/关闭都静默降级为仅本地规则，不阻断分析。0=AI 消解保持手动。
    "analysis.auto_character_ai": "1",
    "asr.engine": "audiocpp",
    # 本地识别候选（一个组合 = 转写模型 + 伴随模型）：kind=asr、engine=audiocpp 的 model_id。
    # 引擎由候选决定（当前候选都走 audio.cpp），所以「选为生效」必须写具体候选而不是引擎名。
    "asr.model": "audiocpp-moss-asr",
    # 云端转写模型走专属键：本地 audio.cpp 不读它，切回本地零影响。
    "asr.cloud_model": "",
    # 本地 audio.cpp 设备意图（auto / gpu / cpu），原样透传给 audio.cpp 选后端。
    "asr.device": "auto",
    "asr.language": "zh",
    # 转写前人声分离（0.2.8 S 线）：短剧全程压 BGM，先剥人声再转写能少出幻觉字。
    # 默认关：CPU 上 RTF≈2，一集 3 分钟要多花约 6 分钟，必须用户自己开；
    # 失败/时长对不上会回退原音轨并留痕，不阻断分析。
    "asr.separate_vocals": "0",
    # 视觉轨档位（P2b）：kind=vision 的 model_id（qwen3-vl-2b/4b/8b）；空 = 视觉轨关闭（分档语义）
    "vision.model": "",
    # 本地视觉轨设备（llama-server）：auto=构建暴露出 CUDA 设备且显存够就整模型卸载，
    # 起不来回退 CPU 并记账；gpu=承诺，失败即报错（llama.cpp 只有 CUDA 构建，gpu 在
    # 视觉轨语义上即 CUDA）；cpu=逃生口（卸载出问题时强制 CPU）
    "vision.device": "auto",
    # 画面理解采样档位：full=16 帧/640px（默认，封面与开场选帧最准）；fast=8 帧/448px
    # （分析明显提速，选帧精度略降，以真机对拍为准）；off=分析不跑画面理解（frames
    # 为空，watch_score/封面最优帧/开场画面分不可用，分析页有降级提示）。改档参与
    # 源签名的画面 stamp：下一轮分析按新档位补跑画面理解，转写/OCR/场景不陪跑。
    "vision.quality": "full",
    # 停顿切分（P1 本地 ASR 基础设施）：能量检测找句间停顿，按停顿切片段逐段转写；"0"=整条直喂
    "asr.pause_split": "1",
    # 人工热词兜底已改**剧级**（2026-11-12 业主裁决）：键同名挂在 projects.settings
    # （分析页「本剧热词」编辑），分析时只读本项目——全局键曾是跨剧泄漏源（一部剧
    # 点的人名喂进下一部剧），全局行由迁移 028 清除，不再登记在 DEFAULTS。
    # P1 云端引擎凭据（按量计费；空 = 云端引擎不可用，本地引擎不受影响）
    "asr.api_key": "",
    # 地址是云端 ASR 的形态开关：留空=百炼 SDK 固定端点（qwen-audio 系）；
    # 填了=标准 OpenAI 音频转写端点（/audio/transcriptions，兼容 Whisper 系
    # 或只回文本的 SenseVoice 服务）。不登记会让切端点后旧引擎单例继续被读。
    "asr.base_url": "",
    "tts.api_key": "",
    "tts.base_url": "",
    # 云端 TTS 模型名：tts_cloud 域启用即由 engine_configs 镜像写入（同 llm.model）。
    # 不登记在这里，读它的地方就只能靠猜——工厂的 "cosyvoice-v2" 默认值会替业主选模型。
    "tts.model": "",
    # 本地 audio.cpp 配音候选（kind=tts、engine=audiocpp 的 model_id）；空 = 按音色类型
    # 与安装顺序自动选家族（旧行为）。引擎中心「选为生效」写这个键。
    "tts.audiocpp_model": "",
    # 说话人分离三态：auto=有通道的引擎才做（audio.cpp MOSS / 云端 qwen-audio-3.1 系），
    # true=强制（做不到的引擎直接失败，不静默丢标签），其余=关。
    "asr.diarization": "auto",
    "subtitle.default_preset": "conflict-impact",
    "subtitle.smart_match": "true",
    "llm.base_url": "",
    "llm.api_key": "",
    "llm.model": "",
    # 空 = 各调用点自带默认（chat 60s / 文案更长）。不登记就没人能设：
    # settings.update 拒未知键，实测本仓 2026-10-06 之后一直是「代码能读、界面上写不进」。
    "llm.timeout_s": "",
    # 视觉云端会话（OpenAI 兼容端点）：tts/image 域之外由 engine_configs 的 image
    # 域启用即镜像写入（见 api/engine_configs._MIRROR）。原先这四个键只存在于库里、
    # DEFAULTS 里没有——`vision.cloud_api_key` 因而不是「已登记的设置键」，
    # settings.get 的脱敏判据也就没覆盖到它（实测明文回显，本次修）。
    "vision.cloud": "",
    "vision.cloud_base_url": "",
    "vision.cloud_api_key": "",
    "vision.cloud_model": "",
    "tts.engine": "edge",
    # 本地 TTS 设备：auto=能力+运行时都过才用 GPU，失败回退并记账；gpu=承诺走本机
    # 最优 GPU 线路（cuda/xpu/dml 择优），失败即报错；存量值 cuda 归一为 gpu
    "tts.device": "auto",
    # 音色按引擎独立成键：两引擎音色体系互不相通（audio.cpp 音色名 / 微软官方名）
    "tts.voice.audiocpp": "zf_xiaobei",
    "tts.voice.edge": "zh-CN-XiaoxiaoNeural",
    # 语速（"1.1" 这类倍率字符串）：空 = 引擎默认。同 tts.model 的口径——
    # 读它的代码存在，键就必须在这里有名字。
    "tts.speed": "",
    # 云端 BGM（Fun-Music）：engine 是本地/云端分支开关，其余三键由云端引擎消费。
    # 同 tts.model 的口径——读它的代码存在，键就必须在这里有名字。
    "bgm.engine": "acestep",
    "bgm.base_url": "",
    "bgm.api_key": "",
    "bgm.model": "",
    "narration.style_id": "auto",
    # 风格种子（同剧不同人声口差异化）：空=每次规划随机抽声口（默认）；
    # "off"=关（M0 对拍基线）；其它任意串=钉死（确定性抽取，跨次复现）。
    "narration.style_seed": "",
    # 选段偏移："1"=选题避开全剧最著名桥段、往次级冲突/支线偏移（默认关——
    # 与钩子吸引力有张力，是用户权衡项不是出厂裁决）。
    "narration.angle_shift": "",
    # 选题证据（spine.evidence 引文接地）严格度：
    # strict=逐句接地（相似度阈值/最少句数用内置默认），不达标重掷直至判失败；
    # loose=放宽字面相似度阈值（ASR 错字/虚词差异更易回填），句数要求不变；
    # warn=按严格口径判定但不阻断，接不上的引文降级为方案警告（证据待核）继续出片。
    # 自定义阈值/句数留空=跟随档位；非法值由 engines.narration.angles 解析时回退。
    "narration.evidence_mode": "loose",
    "narration.evidence_match_threshold": "",
    "narration.evidence_min_quotes": "",
    # 字幕烧录开关：关（"false"）=成片不含生成的台词/旁白字幕（原声窗的原片台词
    # 字幕不受影响，照常烧）。默认开=现状零变化；存量 "1" 同样按开处理。
    "subtitle.burn": "true",
    # 每模式的方案数 K（规格 §4.3「方案数 K 」的全局默认；项目级覆盖走 projects.settings）。
    # 默认 3（2026-11-18 业主裁决·开箱即用）：方案卡批量+评分排序+避重三件套全为
    # K>1 服务——K=1 时候选择优整层闲置；与前端 DEFAULT_K 兜底对齐（曾三处矛盾）。
    "narration.variants_per_mode": "3",
    # 同一角度的多稿竞争：每条角度产 N 稿、全部过复述/质量门，按确定性三键
    # （grade 三态 → L1 数 → 缺陷总数）取最优落库，其余只进 trace。默认 2=每角度
    # 产两稿择优；设 1 退回单稿；按 N 倍增加写稿 token（用户自带 Key 承担），
    # 硬顶见 flows/draft_race.MAX_DRAFTS。
    "narration.drafts_per_variant": "2",
    # 回流建议进规划提示词：'1'=把本剧历史回流里中位完播最高的模式/母题写成一行参考
    # 附到写稿提示词（只作参考、不改判据）；默认关（样本少时那行反而是噪声）。
    "narration.performance_hint": "0",
    # 复述测试（软质检）：无上下文观众闭卷复述度量可懂度，结论进 trace；"0"=关闭
    "narration.retell_check": "1",
    # 复述驱动重写：初稿不达标带卡点重写一轮，重写稿达标才换血；"0"=关闭（只测不重写）
    "narration.rewrite_loop": "1",
    # 有效增量自检档位：off=关闭 / advisory=只评分与重写建议（默认） / strict=未达门槛进质量门
    "narration.increment_level": "advisory",
    # 剧本硬规则内联审查：生成→audit→带 prompt 原句重掷，soft 只进 trace；"0"=关闭
    "narration.script_audit": "1",
    # 整篇叙事试验线开关（W6）：'1'=flow 线（自由文本+锚定铺轴），'0'=槽位/剧本链
    "narration.flow_style": "0",
    # 整篇线复述闸（W8）：交稿前闭卷复述质检，缺口分类退稿重写；"0"=关闭
    "narration.flow_retell": "1",
    # 整篇线六维语义评审（W7/W8）：≥8 干净 / 7~8 批注 / <7 拒稿走语义预算；"0"=关闭
    "narration.flow_judge": "1",
    # 整篇线「按号选段」：'1'=先把候选表（真实段落+编号）喂给模型，回来按号落位；
    # '0'=旧引文链（模型自己报时间戳，落位常漂出集尾）。候选阈值见 candidates.py
    "narration.flow_candidates": "1",
    # 规划收官后自动预合成配音（C1）：'1'=方案一落库就把配音缓存热好；'0'=不自动跑。
    # 默认 0（2026-12-10 业主裁决）：方案还没经用户确认就开跑配音不合适——预热的是
    # 本批**全部**方案，用户多半只挑一条，中间还可能改稿/重掷/精修（缓存键随文案变），
    # 预热大半白烧，且占着 GPU 不让位。关掉后出片照常真合成，功能不受影响。
    "narration.presynth_auto": "0",
    # 双人对谈 A/B 角色音色：本地克隆存参考音频路径，云端存服务商音色 ID。
    # 空值不代表必然同色：已知云端模型会按代际给默认男女声；无法推断时出片留痕。
    "tts.voice.audiocpp.a": "",
    "tts.voice.audiocpp.b": "",
    "tts.voice.cosyvoice_cloud.a": "",
    "tts.voice.cosyvoice_cloud.b": "",
    "tts.voice.openai_compat.a": "",
    "tts.voice.openai_compat.b": "",
    "download.hf_mirror": "https://hf-mirror.com",
    "download.ms_base": "https://modelscope.cn",
    # 成片响度目标（EBU R128）：Phase C 整片两遍 loudnorm 收口，见 engines/exporter/loudness.py
    "export.loudness_target_lufs": "-14",
    "export.loudness_true_peak_dbtp": "-1.5",
    "export.encoder": "auto",
    # 单条导出内部并行编码的片段数：0=自动（当前保守取 2）；1~4 显式。
    # 软编按并发数均分每段 ffmpeg 线程；parallel 不进段缓存签名，调它不使已渲段失效。
    "export.segment_parallel": "0",
    # libx264 编码档（仅软编路径；NVENC/AMF/QSV 硬编不吃此键）：medium=画质优先
    # （默认，同 CRF 观感优于 veryfast，编码时间约两倍）；fast/veryfast 换渲染速度，
    # CRF 随档 20/19/18 补偿。fast 渲染约快四成，交付观感以对比样片为准。
    "export.x264_preset": "medium",
    "export.width": str(EXPORT_WIDTH),
    "export.height": str(EXPORT_HEIGHT),
    # AI 生成标注（业主裁决 2026-10-15）：默认关闭；开启后成片右上角烧「AI 生成」
    # 字样（engines/exporter/ai_label.py，loudness 之后的独立 drawtext 遍）。
    # 平台标注要求因平台而异，是否标注由使用者按发布平台自行决定——不强制、不代决。
    "export.ai_label": "false",
    # AIGC 隐式标识（业主裁决 2026-11-09）：默认关、用户可开，与显式烧录各自开关。
    # 开启后最终交付遍写 GB 45438-2025 元数据（属性/提供者编码/内容编号）进 comment；
    # 提供者编码是法定必填项，空值在 submit 即拒。
    "export.aigc_metadata": "false",
    "export.aigc_producer_code": "",
    # 剧名常驻层（业主裁决 2026-11-09）：默认关、用户可开；开启后每段左上角
    # 烧剧名（项目名），与右上角 AI 标注避让。出品方要求推广切片全程带剧名。
    "export.drama_name_layer": "false",
    # BGM 床总开关（C 项接线，默认开）：曲库空/该模式不该铺时自动无 BGM＝现状出片，
    # 开着不改变无曲用户的行为——「无曲可用＝逐字节一致」是 selector 的硬验收。
    "export.bgm": "1",
    # 允许未质检方案出片：默认关——质量门 untested 不等于通过，自动链默认不
    # 放行；项目显式打开后，仅未测（非未达标）的 ready 方案可走自动导出。
    "export.allow_untested_quality": "0",
    # 旁白人声统一链（0.2.8 E3，默认开）：highpass → 250Hz 轻减 → 轻压缩，挂在段级
    # 混音的人声路上（engines/exporter/voice_chain.py），不进 TTS 段缓存。关掉=旁白
    # 按合成原样混入；它在段签名里，切换会让已渲的段重渲一次（音频确实变了）。
    "audio.voice_chain": "1",
    # BGM 床形态（0.2.8 E1）：cue=按段情绪分段（默认），single=整片一床（旧行为，
    # 留给 A/B 与回退）。只在有 BGM 时才起作用；单一情绪的计划仍走 single 路径，
    # 保证「一片一床」时代的成片逐字节不变。
    "audio.bgm_mode": "cue",
    # 转场音效（0.2.8 E2，默认关）：只在三个位置响一声——开场、金句/CTA（末段起点）、
    # 情绪床切换点；素材随包（resources/sfx/，tools/make_sfx.py 合成，−26 LUFS），
    # 缺素材时整条不配音效并在回执里点明，不做别的降级。**没有音量项**：要改响度
    # 就重生成素材，多一个运行期旋钮只会多一种「这版声音为什么不对」。
    "audio.sfx.enabled": "0",
    # 逐片段微扰动（默认关，2026-11-18 业主裁决）：微变速/微缩放/亮度对比微抖——
    # 对「素材包同内容多达人出片」有真实场景，但全域低幅扰动是平台判重算法公开
    # 打击的规避模式，可能反成限流诱因；默认=产品立场不替用户做规避动作，确有
    # 需要的用户看完风险提示后显式打开，开启与否如实记进自检成绩单（可自证）。
    "export.dedup_jitter": "false",
    # TTS 回环校验（默认关）：旁白音频过本地 ASR 与文案比对字错率——有真实耗时
    # （合成后多一遍 ASR）且依赖本地引擎，由用户显式开启；云端 ASR 时自动跳过不计费。
    "export.tts_verify": "0",
    # 断点续跑（2026-12-05 稳定性专项）：重启后把「服务中断」的导出自动重新入队。
    # 只认启动清扫写下的那个原因——用户自己失败/取消的活绝不复活。关掉则回到
    # 旧行为：中断的导出留在失败态，等用户在成片详情里手动重试。
    "export.auto_resume": "1",
    # 自定义成片导出根目录（空＝数据目录 outputs）。export_render 拼输出路径时经
    # paths.outputs_root 唯一消费；仍按 project_id 分子目录，已生成成片位置不迁移。
    # settings.update 校验必须是绝对路径且不能是已存在的文件。
    "export.output_dir": "",
    # 导出终态系统通知开关（桌面渲染层消费，非 Python）：窗口在后台时导出完成/失败
    # 发操作系统通知。登记在 DEFAULTS 是因为 settings.update 拒未知键、设置备份也要带走。
    "desktop.notify_export_done": "1",
    # 无人值守链召回通知（桌面渲染层消费）：窗口在后台且自动链转入待人工/致命/完成时
    # 发系统通知。与逐条导出通知分开：用户可能嫌成片提示频繁，却仍要被硬阻断叫回。
    "desktop.notify_autopilot": "1",
    "hardware.max_parallel_jobs": "2",
    # 重分析作业并发闸（flows/analysis.py 信号量）：0=自动（8 核起
    # 2 槽，compute_budget.analysis_slots）；1~4 显式。与 max_parallel_jobs 是两层：
    # 后者是全部作业（分析/导出/配音）的线程池，本键只闸 ASR/OCR 精转作业。进程启动
    # 时读取，改后重启服务生效；单剧内多集仍串行（全剧热词需先汇总），不是集间并行。
    "hardware.analysis_parallel": "0",
    # 配音并行槽位（2026-12-05 效率专项，真机实测后默认 1=串行）：本地克隆引擎一个
    # 槽位一个常驻 worker 进程。8C/16T 实测——1 槽位 RTF 15.8、2 槽位（每槽 8 线程）
    # 只快 7%（4 段）/ 稳态吞吐约 1.2×，代价是双份模型内存；indexTTS 在 CPU 上
    # 本来就吃满整机，并行换不来算力。取值：1=串行（缺省）；>1 显式开槽位；
    # 0=自动（按核数与可用内存算、上限 4，唯一决策点在 infra/compute_budget.py）。
    # 默认不给 0：实测自动档换来的一点吞吐抵不过双份内存，要用自动得自己填。
    "hardware.tts_parallel": "1",
    # 云端 TTS 不常驻本地模型，等待主要发生在 HTTP；默认 0=按轻量连接自动取 1~4，
    # 仍受各云端治理器并发和服务商限流约束。auto 回退链可能落到本地引擎，不走此键。
    "hardware.cloud_tts_parallel": "0",
    # Agent 网关（本机 127.0.0.1 HTTP 工具面：外部 agent 调用审查/出稿；api/agent_gateway.py）
    "agent_gateway.enabled": "false",
    "agent_gateway.port": "8340",
    # 空 = 首次启用时自动生成并写回（偏好设置页可见）
    "agent_gateway.token": "",
    # 无人值守自动链总开关与成本闸（唯一解析/钳制在 flows/autopilot.py）。默认开：
    # 扫集后自动建立生产链并按预算推进分析与规划、配音与渲染；预算上限、连续失败
    # 熔断与全局推进闸继续生效，可在设置里显式关闭总开关。编排器按这几个值决定
    # 每批提交数、单剧累计帽与连续失败熔断。计数以 exports 持久记录为准，不放在
    # 编排进程内存里。
    "autopilot.enabled_global": "true",
    # 单次自动导出提交名额；服务端绝对硬顶与 export.auto_batch 入参校验共用同一常量。
    "autopilot.batch_exports": "10",
    # 单项目自动导出累计受理上限（跨批次，按 exports 记录重算，重启后续算）。
    "autopilot.max_exports_per_project": "100",
    # 连续非致命提交失败达到该数即熔断暂停；额度/鉴权/磁盘等致命错误不受阈值限制。
    "autopilot.max_consecutive_failures": "3",
    # 整批质量门拒稿后，自动换角度重新规划的最大轮数；0 表示直接转人工。
    "autopilot.max_auto_replans": "1",
    # 全局推进闸（kill switch）：为 true 时后台对账器不再发起新的分析续段、规划、
    # 导出提交与渲染推进；已经在跑的作业由执行器自然跑完，链状态保持不变，关闭后
    # 从持久现状幂等续跑。与 enabled_global 正交：后者只决定扫集后是否自动建链。
    "autopilot.global_pause": "false",
    # 导入即走的默认规划规模：该开关打开且默认模式非空时，扫集自动 enroll 把
    # 模式/K 快照进链 settings.plan；默认携带主力剧情解说模式与每模式一条候选，
    # 让新剧无需逐剧确认即可进入规划；显式关闭后全新剧停在规划前等待规模确认。
    # 模式为逗号分隔的模式 id，K 为每模式候选方案数；由首次授权弹窗勾选同步写入。
    "autopilot.default_plan_enabled": "true",
    "autopilot.default_plan_modes": "dialogue_narration",
    "autopilot.default_plan_k": "1",
}

Settings = dict[str, str]

#: 设置键三分类（与 `settings.update` 的白名单对齐：只有 USER 键可经 RPC 写）：
#: - USER_SETTING_KEYS：登记在 DEFAULTS 的全局用户设置键；
#: - SYSTEM_SETTING_KEYS：系统内部键，由 API/流程自身读写（提示词覆盖、模式配置、
#:   一次性迁移标志、草稿引擎覆盖），不经 settings.update；
#: - PROJECT_SETTING_KEYS：项目级键，只活在 projects.settings（不进 DEFAULTS，
#:   也不进 settings.update）。
LEGACY_SETTING_KEYS: frozenset[str] = frozenset({"tts.voice"})
SYSTEM_SETTING_KEYS: frozenset[str] = frozenset({
    "modes.meta_json",
    "modes.templates_json",
    "modes.global_baseline_json",
    "voice.migrated_v1",
    "tts.draft_engine",
})
PROJECT_SETTING_KEYS: frozenset[str] = frozenset({
    "asr.hotwords_extra",
    "tts.pronunciation",
    "speaker.mapping",
    "speaker_alias_table",
    "publish.cta_id",
    "mode_recommendation",
    "last_plan_batch",
    "analysis.transcribe_tier",
})
#: 说话人真名映射的项目级设置键（flows / api 共用同一常量）。
SPEAKER_MAPPING_KEY = "speaker.mapping"
#: 全局角色别名/称谓到规范名的项目级设置键（别名 JSON 对象）。
CHARACTER_ALIASES_KEY = "character.aliases"
#: TTS 读音词典的项目级设置键（原词→读法 JSON 对象；合成前替换，字幕仍烧原文）。
PRONUNCIATION_KEY = "tts.pronunciation"


#: 提示词与槽位 brief 覆盖键（`prompt.*` / `brief.*`，由 prompts/modes API 自身读写）。
PROMPT_SETTING_PREFIXES: tuple[str, ...] = ("prompt.", "brief.")


def is_prompt_setting_key(key: str) -> bool:
    return key.startswith(PROMPT_SETTING_PREFIXES)


def is_known_setting_key(key: str) -> bool:
    """该键是否属于三类登记面之一（用户键 / 系统键 / 遗留只读键 / 项目级键 / 提示词键）。"""
    return (
        key in DEFAULTS
        or key in SYSTEM_SETTING_KEYS
        or key in LEGACY_SETTING_KEYS
        or key in PROJECT_SETTING_KEYS
        or is_prompt_setting_key(key)
    )

#: 这些键的明文只存在于运行时 settings 快照；DB 真相源是 engine_configs。
ENGINE_SECRET_KEYS: dict[str, str] = {
    "llm.api_key": "llm",
    "asr.api_key": "asr_cloud",
    "tts.api_key": "tts_cloud",
    "vision.cloud_api_key": "image",
    "bgm.api_key": "music_cloud",
}


#: 旧版 settings 里每个域的地址键、模型键，以及「当时是否正在用这个域」。
#: 用于把旧密钥接进 engine_configs（见 `_absorb_legacy_secret`）。
_LEGACY_DOMAIN_SOURCE: dict[str, tuple[str, str, Callable[[Settings], bool]]] = {
    "llm": ("llm.base_url", "llm.model", lambda _s: True),
    "asr_cloud": (
        "asr.base_url",
        "asr.cloud_model",
        lambda s: s.get("asr.engine") in ("dashscope_cloud", "openai_compat_asr"),
    ),
    "tts_cloud": (
        "tts.base_url",
        "tts.model",
        lambda s: s.get("tts.engine") in ("cosyvoice_cloud", "openai_compat"),
    ),
    "image": (
        "vision.cloud_base_url",
        "vision.cloud_model",
        lambda s: s.get("vision.cloud") == "1",
    ),
    "music_cloud": ("bgm.base_url", "bgm.model", lambda s: s.get("bgm.engine") == "music_cloud"),
}


def _absorb_legacy_secret(
    conn: sqlite3.Connection, settings: Settings, domain: str, legacy: str
) -> None:
    """旧版 settings 里的密钥先接进 engine_configs，调用方随后才删旧副本。

    该域已有配置 → 旧副本是陈账（引擎中心启用时真值已写进配置库），不用动。该域
    一条配置都没有 → 迁成一条配置：迁移 007 只迁了 LLM，asr/tts/vision 的密钥
    2026-10-10 才进设置表、当时还没有各自的配置域——跳版本升级的用户第一次启动时，
    这里原先直接把密钥当旧副本删掉，密钥无处可去。

    迁成已启用还是未启用，看旧设置当时的引擎选择：正在用这个域就保持启用；否则
    迁成未启用——不替用户切换引擎（云端按量计费）。
    """
    if engine_configs_repo.list_by_domain(conn, domain):
        return
    base_url_key, model_key, was_active = _LEGACY_DOMAIN_SOURCE[domain]
    created = engine_configs_repo.create(
        conn, domain, "迁移自旧版设置",
        settings.get(base_url_key, ""), legacy, settings.get(model_key, ""),
    )
    if was_active(settings):
        engine_configs_repo.set_enabled(conn, domain, str(created["id"]))


def _overlay_engine_secrets(conn: sqlite3.Connection, settings: Settings) -> None:
    """用启用中的 engine_configs 覆盖运行时密钥，并清理旧版 settings 密钥副本。"""
    for key, domain in ENGINE_SECRET_KEYS.items():
        legacy = settings.get(key, "")
        if legacy:
            _absorb_legacy_secret(conn, settings, domain, legacy)
            # 旧版镜像可能是密文；get_all 已解密，这里只负责删副本，不再落明文。
            settings_repo.delete_value(conn, key)
        enabled = engine_configs_repo.get_enabled(conn, domain)
        settings[key] = (
            engine_configs_repo.get_secret(conn, str(enabled["id"])) if enabled else ""
        )


#: 旧版 `asr.model` 存的是 faster-whisper 档位名；退役后该键只认 audio.cpp 候选 id。
#: 旧档位值启动时归回默认候选——否则 missing_assets 判「不在本地清单里」直接拦分析。
_LEGACY_ASR_TIERS = frozenset({
    "tiny", "tiny.en", "base", "base.en", "small", "small.en",
    "medium", "medium.en", "large-v1", "large-v2", "large-v3",
    "large-v3-turbo", "turbo",
    "distil-large-v3", "distil-medium.en", "distil-small.en",
})


def _normalize_legacy_asr_model(conn: sqlite3.Connection, settings: Settings) -> None:
    """旧 faster-whisper 档位值 → 默认 audio.cpp 候选（幂等，只认已知旧档位名）。"""
    value = str(settings.get("asr.model", "") or "").strip()
    if value not in _LEGACY_ASR_TIERS:
        return
    default = DEFAULTS["asr.model"]
    settings_repo.set_value(conn, "asr.model", default)
    settings["asr.model"] = default
    _LOGGER.warning("asr.model 旧档位 %r 已退役，归回默认识别候选 %s", value, default)


def load(conn: sqlite3.Connection) -> Settings:
    """缺省键全量落库，返回完整设置（默认值 + 用户覆盖 + 引擎密钥运行时覆盖）。"""
    stored = settings_repo.get_all(conn)
    for key, value in DEFAULTS.items():
        if key not in stored:
            settings_repo.set_value(conn, key, value)
            stored[key] = value
    _normalize_legacy_asr_model(conn, stored)
    _overlay_engine_secrets(conn, stored)
    return stored


def get_int(settings: Mapping[str, str], key: str) -> int:
    """按 int 读取；缺失/非法回退默认值（docs/service/03 第 2 节约定）。"""
    try:
        return int(settings[key])
    except (KeyError, ValueError):
        return int(DEFAULTS.get(key, "0"))


def get_float(settings: Mapping[str, str], key: str) -> float:
    """按 float 读取；settings 里缺失或脏值回退 DEFAULTS。
    """
    try:
        return float(settings[key])
    except (KeyError, ValueError, TypeError):
        return float(DEFAULTS[key])


def get_bool(settings: Mapping[str, str], key: str) -> bool:
    """按 bool 读取；缺省回退 DEFAULTS，真值集 {"1","true","on","yes"}（大小写不敏感）。"""
    return str(settings.get(key, DEFAULTS.get(key, ""))).strip().lower() in {
        "1",
        "true",
        "on",
        "yes",
    }
