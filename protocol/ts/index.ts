/**
 * DramaClip RPC 协议类型（TS 侧）。
 *
 * 唯一真相源是 ../schemas/*.json —— 任何变更先改 schema 再同步本文件
 * （CI 契约测试校验 METHOD_NAMES 与 schema x-methods 集合相等）。
 * 规范全文：docs/03-IPC协议规范.md
 */

export type JsonRpcVersion = '2.0';

export interface RpcError {
  readonly code: number;
  readonly message: string;
  readonly data?: unknown;
}

export type MethodName = (typeof METHOD_NAMES)[number];

/** models.runtime_import_local 的组件名（契约取值，避免渲染层散落字面量）。 */
export const RUNTIME_COMPONENT_AUDIO = 'audio.cpp';
export const RUNTIME_COMPONENT_LLAMA = 'llama.cpp';

export interface RpcRequest {
  readonly jsonrpc: JsonRpcVersion;
  readonly id: string;
  readonly method: MethodName;
  readonly params?: Readonly<Record<string, unknown>>;
}

export interface RpcResponse {
  readonly jsonrpc: JsonRpcVersion;
  readonly id: string | null;
  readonly result?: unknown;
  readonly error?: RpcError;
}

export type NotificationName = (typeof NOTIFICATION_NAMES)[number];

export interface RpcNotification {
  readonly jsonrpc: JsonRpcVersion;
  readonly method: NotificationName;
  readonly params?: Readonly<Record<string, unknown>>;
}

/** system.ping 返回体 */
export interface PingResult {
  readonly service_version: string;
  readonly protocol_version: number;
}

/** 宿主显卡厂商类别（`infra/gpu.py` classify_vendor 的取值集合）。 */
export type GpuVendor = 'nvidia' | 'amd' | 'intel' | 'other' | 'none' | 'unknown';

/** 单张物理显卡（虚拟显示适配器已在后端剔除）。 */
export interface GpuAdapter {
  readonly name: string;
  readonly vendor: GpuVendor;
  readonly driver_version: string;
}

/** 健康检查扩展：GPU 探测结果（未就绪时 ready=false，服务端后台补测）。 */
export interface GpuInfo {
  readonly ready: boolean;
  readonly vendor: GpuVendor;
  readonly name: string;
  readonly driver_version: string;
  readonly max_cuda_version: string;
  /** 总显存 MiB（未检出为 0）。 */
  readonly memory_total_mb: number;
  /** 算力档 compute capability（如 "5.2"；老驱动查不到为空串）。 */
  readonly compute_cap: string;
  /** 本机全部物理显卡（旧服务不带此项）。 */
  readonly adapters?: readonly GpuAdapter[];
}

/** 单项 GPU 能力结论：ok=硬件够；ready=连运行时也装好即开即用。 */
export interface DeviceCap {
  readonly ok: boolean;
  readonly ready: boolean;
  readonly hint: string;
  /** 机器可读的不可用原因（界面只展示，不解析做控制流）。 */
  readonly reason: string;
}

export type DeviceCaps = Record<string, DeviceCap>;

/** 驱动引导：needed=true 时前端展示下载入口与原因。 */
export interface DriverGuidance {
  readonly needed: boolean;
  readonly url: string;
  readonly min_driver: string;
  readonly reason: string;
}

/** 设备档位与各引擎能力结论（system.health.device_profile，现算纯函数）。 */
export interface DeviceProfile {
  readonly gpu_name: string;
  readonly gpu_vram_mb: number;
  readonly gpu_vram_gb: number;
  readonly cuda: boolean;
  readonly visual_backend: string;
  readonly visual_ready: boolean;
  readonly caps: ReadonlyArray<string>;
  readonly summary: string;
  readonly cuda_runtime_installed: boolean;
}

/** system.health 返回体（扩展字段按需出现） */
export interface HealthResult {
  readonly status: string;
  readonly uptime_s: number;
  /** 本机 ffmpeg 自述版本；空串 = 渲染引擎不可用。 */
  readonly ffmpeg_version: string;
  readonly gpu?: string;
  readonly gpu_info?: GpuInfo;
  readonly device_profile?: DeviceProfile;
  readonly vram_free_mb?: number;
  readonly disk_free_gb?: number;
  readonly ram_total_gb?: number;
  readonly ram_free_gb?: number;
  readonly models_ok?: boolean;
}

/** system.recheck 返回体：一次取回本机健康读数（「重新检测」聚合入口）。 */
export interface RecheckResult {
  readonly health: HealthResult;
}

/** ---- project 命名空间 ---- */

export interface Project {
  readonly id: string;
  readonly name: string;
  readonly source_path: string;
  readonly status: string;
  readonly created_at: number;
  readonly episode_count: number;
  /** 阶段聚合（09-10 §6）：分析落库（status=done）集数；缺省 = 旧服务未供数，阶段灯降级宁灰勿假绿。 */
  readonly analyzed_count?: number;
  /** 阶段聚合：narration_plans 行数；缺省同上降级。 */
  readonly plan_count?: number;
  /** 过期对账（09-10 §3.1）：最近一次分析落库的服务毫秒；null/缺省 = 无从对账，金灯不点。 */
  readonly analyzed_at?: number | null;
  /** 过期对账：最近一次喂料的服务毫秒；晚于 analyzed_at = 加了素材没重跑分析。 */
  readonly last_episode_at?: number | null;
  /** 过期对账：最近一份方案快照的服务毫秒；早于 analyzed_at = 方案比转写旧。 */
  readonly latest_plan_at?: number | null;
  readonly cover_path?: string | null;
  /** 项目级参数覆盖（方案数 K/转写档位/解说风格/字幕预设等）；空对象=全部使用全局默认。
   *  schema 的 Project required 不含 settings（服务端可缺省），TS 同步为可选。 */
  readonly settings?: Record<string, unknown>;
}

export interface Episode {
  readonly id: string;
  readonly episode_number: number;
  readonly name: string;
  readonly source_path: string;
  readonly duration?: number;
  readonly status: string;
  readonly cover_path?: string | null;
  /** ffprobe 音轨判定；null/缺省 = 迁移前旧集尚未重扫（取不到 ≠ 没有，界面不发缺音轨告警）。 */
  readonly has_audio?: boolean | null;
}

export interface ScannedEpisode {
  readonly episode_number: number;
  readonly name: string;
  readonly source_path: string;
  readonly duration: number;
  readonly size_bytes: number;
  readonly has_audio: boolean;
}

export interface ProjectGetResult {
  readonly project: Project;
  readonly episodes: Episode[];
}

/** ---- analysis 命名空间（W2）---- */

export interface AsrSegment {
  readonly start: number;
  readonly end: number;
  readonly text: string;
  readonly speaker?: string;
  readonly emotion?: string;
  /** 文本来源：ocr_fixed=OCR 校对过；review=待人工复核；缺省=纯 ASR */
  readonly source?: string;
}

export interface EpisodeAnalysisResult {
  readonly episode_id: string;
  readonly episode_number: number;
  readonly status: string;
  readonly asr_segment_count: number;
  readonly scene_count: number;
  readonly highlight_count: number;
  readonly genre?: string;
  readonly error?: string;
  /** 源音频进仓已削顶：成片限幅只能压电平，不能把平顶长回来。 */
  readonly clipping?: boolean;
  readonly peak_dbfs?: number | null;
}

export interface HighlightSegment {
  readonly start: number;
  readonly end: number;
  readonly score: number;
  readonly reason?: string;
}

export interface ConflictScorePoint {
  readonly scene_index: number;
  readonly start: number;
  readonly end: number;
  readonly score: number;
  readonly reason?: string;
}

export interface AnalysisJobStatus {
  readonly job_id: string;
  /** 作业类型（如 analysis）：界面据此展示对应的进度文案。 */
  readonly job_type?: string;
  readonly status: string;
  readonly progress: number;
  readonly message?: string;
  readonly error?: string | null;
  readonly episodes?: ReadonlyArray<{ episode_id: string; status: string }>;
}

export type JobStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';

/** 本次任务实际用了什么算力：请求、解析、实际、是否回退与原因（服务端回执原文）。
 * requested 词汇：auto/gpu/cpu 是用户词汇（gpu=承诺走本机最优 GPU 线），
 * cuda/xpu/dml 是后端钉子（门禁/遗留设置值归一前的原文）。 */
export interface ComputeReport {
  readonly component: string;
  readonly requested: 'auto' | 'gpu' | 'cpu' | 'cuda' | 'xpu' | 'dml';
  readonly resolved: string;
  readonly actual: string;
  readonly fallback: boolean;
  readonly reason: string;
  readonly device: string;
}

export interface JobInfo {
  readonly id: string;
  readonly type: string;
  readonly ref_id: string | null;
  readonly status: JobStatus;
  readonly progress: number;
  /** 人读阶段文本（服务端字段就叫 label，见 protocol/schemas/jobs.json JobInfo）。 */
  readonly label?: string | null;
  readonly error?: string | null;
  /** 任务终态落库的算力回执；NULL/缺省 = 本次没有可报告的运行证据。 */
  readonly compute?: readonly ComputeReport[] | null;
  readonly created_at: number;
  readonly updated_at: number;
}

export interface TitleCandidate {
  readonly text: string;
  readonly selected: boolean;
}

/** 方案发布物料：caption 一句发布文案 + tags 话题标签（随候选标题同一次往返产出）。 */
export interface PublishMeta {
  readonly caption: string | null;
  readonly tags: string[];
  readonly cta_id?: string | null;
}

export interface SetCtaResult {
  readonly ok: boolean;
  readonly cta_id: string | null;
}

/** 平台 UI 安全区遮罩（subtitle.safe_zone）：比例相对 reference 画布，推断值待真机校验。 */
export interface SafeZoneMask {
  readonly reference: readonly [number, number];
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
  readonly note: string;
}

/** 逐平台发布包条目（narration.publish_pack）：规格与话题注入在服务端单持。 */
export interface PlatformPackEntry {
  readonly title: string;
  readonly title_fits: boolean;
  readonly caption: string | null;
  readonly tags: string[];
  readonly cover_ratio: readonly [number, number];
  readonly ai_declaration: string;
}

/** 发布前自查动作项：label 已带 ☑/☐ 前缀（服务端单持），satisfied 判满足，note 未满足时补充说明。 */
export interface ChecklistItem {
  readonly label: string;
  readonly satisfied: boolean;
  readonly note: string;
}

export interface PlatformPack {
  readonly title: string;
  readonly caption: string | null;
  readonly tags: string[];
  readonly cta_id: string | null;
  readonly cta_line: string | null;
  readonly cta_options: readonly { readonly id: string; readonly label: string }[];
  readonly platforms: Record<string, PlatformPackEntry>;
  /** 发布前自查五动作（服务端必带；授权/挂载/标题封面恒 satisfied=false，剧名层/话题组依配置如实判）。 */
  readonly checklist: readonly ChecklistItem[];
}

export interface JobsListResult {
  readonly jobs: JobInfo[];
  readonly server_time_ms: number;
}

/** 全部已分析集一次性导出（逐集 SRT + 合并全剧台词 TXT）。 */
export interface ExportTranscriptsResult {
  readonly ok: boolean;
  readonly dir: string;
  readonly txt_path: string;
  readonly files: string[];
  readonly exported: number;
  readonly skipped: number;
}

/** 视觉轨单帧描述（P2b）：t 为该集相对秒中点。 */
export interface VisualFrame {
  readonly t: number;
  readonly shot?: string;
  readonly scene: string;
  readonly people?: string;
  readonly action?: string;
  readonly mood?: string;
}

/** 视觉轨产物：逐集画面描述（qwen3-vl 离线推理，未跑视觉的集缺席）。 */
export interface VisualTrack {
  readonly contact_sheet?: string;
  readonly engine?: string;
  readonly frames?: readonly VisualFrame[];
}

/** `analysis.results` 的**线上返回**形状：服务端一次拼装全剧 ASR/高光/冲突/画面轨。
 *
 * 它**不**含 characters——人物表是随 `episode_detail` 按集补拉的（见 `EpisodeDetailResult`）。
 * 页面把人一点要的“线上返回 + 按集补拉”放在一起看，那用 `AnalysisPageState`。
 * 两个类型分开而不再混用一个：混着的时候 `characters` 会被当成 `analysis.results`
 * 真会返回的字段，服务端却从不返回（2026-12-09 审查 §4-P1-1 点名的漂移）。
 */
export interface AnalysisResults {
  readonly episodes: EpisodeAnalysisResult[];
  readonly asr_segments?: Readonly<Record<string, AsrSegment[]>>;
  readonly visual_tracks?: Readonly<Record<string, VisualTrack>>;
  readonly highlights?: Readonly<Record<string, HighlightSegment[]>>;
  readonly conflict_scores?: Readonly<Record<string, ConflictScorePoint[]>>;
}

/** 页面聚合状态：线上返回 + 按集补拉回来的字段（归位后按集号索引）。 */
export interface AnalysisPageState extends AnalysisResults {
  /** 本集自动识别的人物表（随 episode_detail 按集补拉）。 */
  readonly characters?: Readonly<Record<string, EpisodeCastMember[]>>;
}

/** 本集自动识别的一个人物（speaker_identity_flow 落库）：label 是集内簇标签，
 * name 是跨集取到的真名（证据不够为 null——宁可少猜不可乱猜），sample 是一段样例台词。 */
export interface EpisodeCastMember {
  readonly label: string;
  readonly name: string | null;
  readonly segments: number;
  readonly sample: string;
}

/** analysis.episode_detail：单集详情（按集分拆）。
 * 各项是**这一集自己的**列表/对象，不是 AnalysisResults 那种「集号 → 值」的映射——
 * 并进页面状态时要由调用方按 episode_id 归位（schemas/analysis.json 同名方法是真相源）。 */
export interface EpisodeDetailResult {
  readonly episode_id: string;
  readonly asr_segments: AsrSegment[];
  readonly highlights: HighlightSegment[];
  readonly conflict_scores: ConflictScorePoint[];
  /** 该集没跑视觉轨（或没有帧）为 null。 */
  readonly visual_track?: VisualTrack | null;
  /** 本集自动识别的人物表；没分析过/坏列为空数组。 */
  readonly characters?: EpisodeCastMember[];
}

/** ---- 角色名归一（0.2.8 F 线）---- */

/** 全剧出现过的角色标签（术语表从这份清单里挑，不靠手打）。 */
export interface SpeakerAliasEntry {
  readonly label: string;
  readonly episodes: number[];
  readonly sentences: number;
  /** 这些集里现在叫的名字；空=还没人给过名字。 */
  readonly current_names: string[];
}

/** 一条术语的影响：哪几集、多少句、会不会覆盖现有名字。 */
export interface SpeakerRenameRow {
  readonly alias: string;
  readonly name: string;
  readonly episodes: number[];
  readonly sentences: number;
  /** 会被这次改名覆盖掉的既有集数（0=全新命名）。 */
  readonly overrides: number;
}

/** analysis.speaker_rename_preview：应用前必须先看的东西，看完再点应用。 */
export interface SpeakerRenamePreview {
  readonly rows: SpeakerRenameRow[];
  readonly total_sentences: number;
  /** 标签没出现、会改掉旧名字、同一集把两个人并成一个——都要让人看见。 */
  readonly warnings: string[];
  readonly inventory: SpeakerAliasEntry[];
}

/** analysis.speaker_rename_apply：一次原子落键（术语表 + 「集号|标签」称呼键）。 */
export interface SpeakerRenameApplied {
  readonly ok: boolean;
  /** 写入的「集号|标签」键数（一个标签跨 3 集就是 3 个）。 */
  readonly keys: number;
  readonly episodes: number[];
  readonly names: Record<string, string>;
}

/** analysis.speaker_alias_table：读表 + 全剧标签清单。 */
export interface SpeakerAliasTableResult {
  readonly aliases: Record<string, string>;
  readonly inventory: SpeakerAliasEntry[];
}

/** ---- character 命名建议（全篇解析 → 人工采纳；采纳才写说话人映射）---- */

/** 建议背后的一条原句证据，供用户核对，不把整集台词塞进列表。 */
export interface CharacterNameEvidence {
  readonly kind: 'self_report' | 'vocative_reply' | string;
  readonly text: string;
  readonly at: number;
}

/** 一条「集号|标签 → 候选名」建议。键自带集号，不假设跨集同标签是同一人。 */
export interface CharacterSuggestion {
  readonly episode_id: string;
  readonly episode_number: number;
  readonly speaker_key: string;
  readonly label: string;
  readonly name: string;
  readonly confidence: 'high' | 'medium' | string;
  readonly score: number;
  readonly self_reports: number;
  readonly vocative_replies: number;
  readonly evidence: CharacterNameEvidence[];
  readonly source: string;
  readonly status: 'pending' | 'adopted' | 'dismissed' | string;
  readonly updated_at: number;
}

/** analysis.character_resolve / character_resolve_ai：本轮结果（pending 行）。 */
export interface CharacterResolveResult {
  readonly suggestions: CharacterSuggestion[];
  readonly generated: number;
  readonly episodes_scanned: number;
  /** 仅 AI 全篇解析返回：模型有效候选、规则候选与最终来源计数。 */
  readonly llm_candidates?: number;
  readonly rule_candidates?: number;
  readonly sources?: { readonly llm: number; readonly rule: number };
}

export interface CharacterAdoptedItem {
  readonly speaker_key: string;
  readonly episode_number: number;
  readonly label: string;
  readonly name: string;
  readonly confidence: string;
}

/** analysis.character_adopt：精确写集内映射并重建故事档案；warnings 不阻断。 */
export interface CharacterAdoptResult {
  readonly ok: boolean;
  readonly adopted: CharacterAdoptedItem[];
  readonly count: number;
  readonly overridden: number;
  readonly warnings: string[];
  readonly bible: { rebuilt: boolean; error?: string };
  readonly pending: CharacterSuggestion[];
}

export interface CharacterDismissResult {
  readonly ok: boolean;
  readonly dismissed: number;
  readonly pending: CharacterSuggestion[];
}

/** ---- voice 命名空间（0.2.8 A 线：音色库）---- */

export type VoiceKind = 'reference' | 'preset.local' | 'preset.cloud' | 'designed' | 'cloud_live';
/** 建卡时可以「指向现成音色名」的两种形态（其余形态必须给参考音频）。 */
export type VoicePresetKind = 'preset.local' | 'preset.cloud';
export type VoiceSource = 'builtin' | 'auto' | 'upload' | 'cloud_seed' | 'designed';

/** 一张音色卡。kind=reference 时 payload 是 seed.wav 的相对路径（真源，内容摘要不变）；
 * preset.* 时 payload 是音色名。usable=false 的卡可以改名、可以试听，但「用这个」不可点。 */
export interface VoiceProfileView {
  readonly id: string;
  readonly name: string;
  readonly engine: string;
  readonly kind: VoiceKind;
  readonly payload: string;
  /** sha256(seed.wav)；preset 为空串。不可变，进缓存键。 */
  readonly fingerprint: string;
  /** 表演指令：0.2.8 只建列不启用（合成不读、UI 不出现）。schema 不在 required、
   *  库列默认空串，TS 同步为可选——旧库回读的行没有它也合法。 */
  readonly instruct?: string;
  readonly lang: string;
  readonly derived_from: string | null;
  readonly source: VoiceSource;
  readonly qc: Record<string, unknown>;
  readonly sample_path: string;
  /** true=依赖平台可用性（云端预设），换机器或供应商下线会变声。 */
  readonly volatile: boolean;
  readonly created_at: number;
  readonly archived_at: number | null;
  readonly usable: boolean;
  /** 被几个项目绑定；归档时不硬删，靠这个数说清后果。 */
  readonly referenced_by: number;
  readonly is_builtin: boolean;
  /** 来路与许可一行话（内置卡取清单，如「Kokoro-82M-v1.1-zh · Apache-2.0 · 直用」）。 */
  readonly origin_note: string;
}

/** voice.import：reused=true 表示库里已有同一段声音（内容摘要相同），profile 是那条老卡。 */
export interface VoiceImportResult {
  readonly profile: VoiceProfileView;
  readonly reused: boolean;
  readonly message: string;
}

/** project.set_voice：空串=已解绑，回到旧的三级回退。 */
export interface VoiceBindResult {
  readonly project_id: string;
  readonly voice_profile_id: string;
  readonly name: string;
}

/** 项目旁白现状：没绑卡时 effective_voice 是「跟随全局」实际生效的那把嗓子。 */
export interface ProjectVoiceState {
  readonly project_id: string;
  readonly voice_profile_id: string;
  readonly name: string;
  readonly engine: string;
  readonly inherited: boolean;
  readonly usable: boolean;
  readonly effective_voice: string;
  /** 解析链当场拒绝的原因（卡已归档 / 语种不符 / 引擎缺模型），界面原样显示。 */
  readonly problem: string;
}

/** ---- narration / export 命名空间（W4）---- */

/** 内置八模式（引擎身份）。 */
export type BuiltinNarrationMode =
  | 'raw_clip'
  | 'intro_narration'
  | 'cross_narration'
  | 'full_narration'
  | 'dialogue_narration'
  | 'dual_host_chat'
  | 'inner_monologue'
  | 'long_story';

/**
 * 规划请求与方案行里的模式 id：内置八张，或用户造的变体卡/内置出片模板卡（`v_` + 8 位十六进制，
 * 服务端发号）。变体在引擎里归到它的基础模式（`ModeCardMeta.template_of`）。
 * 与 `string` 的交叉保留字面量自动补全，同时放行变体 id。
 */
export type NarrationMode = BuiltinNarrationMode | (string & Record<never, never>);

export interface TimelineSegment {
  readonly episode_id: string;
  readonly start: number;
  readonly end: number;
  readonly audio: 'original' | 'narration' | 'ducked';
  readonly transition?: 'cut' | 'fade' | 'black' | 'flash';
  readonly subtitle_text?: string | null;
}

/** 一剧三版的交付物形态：投流切片 / 结尾钩子片 / 二创回顾；不携带秒数目标。
 *  id 是存量数据键（pull_new/follow_next/retain），语义以 promo_task.LABELS 为准。 */
export type PromoTask = 'pull_new' | 'follow_next' | 'retain';

/** 人物关系边：谁和谁、什么关系、谁欠谁（选题期定，文案层只读）。 */
export interface PlanRelationship {
  readonly source: string;
  readonly target: string;
  readonly relation: string;
  readonly debt?: string;
  readonly status?: string;
}

/** 证据道具：可拍出来的物证/文件/金额/信物，带首次出现与兑现位置。 */
export interface PlanEvidenceProp {
  readonly prop_id: string;
  readonly name: string;
  readonly owner?: string;
  readonly target?: string;
  readonly first_seen?: string;
  readonly payoff?: string;
  readonly status?: string;
}

/** 叙事脊柱：选题期定型的事实合同；旧库行可能只有前六项。 */
export interface PlanStorySpine {
  readonly protagonist: string;
  readonly goal: string;
  readonly counterpart: string;
  readonly transaction?: string;
  readonly turn?: string;
  readonly cliffhanger: string;
  readonly cast?: string[];
  readonly evidence?: string[];
  readonly relationships?: PlanRelationship[];
  readonly evidence_props?: PlanEvidenceProp[];
}

export interface PlanRawClipOptions {
  /** 软目标时长（秒）；null=不按预算筛窗。句界完整优先，实际可略超。 */
  readonly target_duration_s?: number | null;
  readonly source_mode?: 'auto' | 'cross' | 'single';
  readonly avoid_history?: boolean;
}

/** 零文案（纯原片）故事线的一个拍点：哪一集的哪一句台词（选题期已逐句接地）。 */
export interface PlanStoryBeat {
  readonly episode: number;
  readonly quote: string;
}

/** 剪辑期回填：拍点定位到的源片窗口（方案卡「线内取场」摘要用）。 */
export interface PlanStoryWindow {
  readonly episode: number;
  readonly quote: string;
  readonly start: number;
  readonly end: number;
  /** beat / climax / ending；空串=未标注。 */
  readonly role?: string;
}

/** 零文案（纯原片）故事线：选题期定线（拍点/爆点/结尾），剪辑期按线选窗。旧库行缺省。 */
export interface PlanStoryline {
  readonly beats?: readonly PlanStoryBeat[];
  readonly climax?: PlanStoryBeat | null;
  readonly ending?: PlanStoryBeat | null;
  readonly windows?: readonly PlanStoryWindow[];
}

export interface PlanStrategy {
  readonly platform?: string;
  readonly raw?: PlanRawClipOptions;
}

/** 单个旁白槽位最后一次成功合成的实际 TTS 引擎/音色审计。 */
export interface PlanVoiceAuditEntry {
  readonly slot: string;
  /** 文案槽的叙事角色；voice_slot 才是双人 A/B 声部分组。 */
  readonly role?: string;
  readonly voice_slot?: 'a' | 'b' | '';
  readonly mode?: string;
  readonly engine: string;
  readonly requested_engine?: string;
  readonly voice: string;
  readonly model?: string;
  readonly source?: 'new' | 'cache' | 'workdir' | string;
  readonly fallback?: boolean;
  readonly resynth?: boolean;
}

export interface PlanData {
  readonly mode: NarrationMode;
  readonly timeline: TimelineSegment[];
  readonly narration_texts: ReadonlyArray<{ id: string; text: string; voice?: string; audio_path?: string; duration?: number; pace_note?: string }>;
  /** 生成策略与纯原片取材偏好；旧库行可能缺省。 */
  readonly strategy?: PlanStrategy;
  /** 剧本清洗层丢掉的段数（未知集号/越界/重叠/空文案）；仅编剧链会写，其余模式为 0。 */
  readonly dropped_segments?: number;
  /** 叙事母题 id（story_arc 九卡之一）；空串/缺省 = 角度没带母题（旧库行），卡面跳过。 */
  readonly arc?: string;
  /** 声口种子中文名（风格种子批）；空串/缺省 = 种子关（旧库行），卡面跳过。 */
  readonly style_seed?: string;
  /** 选题期定型的叙事脊柱；旧库行/零文案模式可能缺省。 */
  readonly spine?: PlanStorySpine | null;
  /** 零文案（纯原片）故事线：拍点/爆点/结尾 + 线内取场窗口；旧库行缺省。 */
  readonly storyline?: PlanStoryline | null;
  /** 一剧三版的交付物形态；空串/缺省 = 旧库行/未指定。 */
  readonly promo_task?: PromoTask | '';
  /** 本次方案配音各引擎的算力回执（只记真实推理过的引擎）。 */
  readonly compute?: readonly ComputeReport[];
  /** 每段最终成功合成实际使用的音色；旧方案/未配音方案缺省。 */
  readonly voice_audit?: readonly PlanVoiceAuditEntry[];
}

/** 规划期可播性预检的单槽结论（service feasibility.precheck_plan）。 */
export interface PlanFeasibilitySlot {
  readonly slot: string;
  /** 该槽旁白按字数估算的时长（秒，3.4 字/秒）。 */
  readonly estimated_s: number;
  /** 候选画面能提供的最多时长（秒；超短按窗前/集尾几何）。 */
  readonly available_s: number;
  /** 估算超出的秒数；0=装得下。 */
  readonly gap_s: number;
  readonly verdict: 'ok' | 'tight' | 'infeasible';
  readonly reason: string;
}

/** 方案读时附带的规划期可播性预检（不配音、不阻断出片；unknown=该模式不评估）。 */
export interface PlanFeasibility {
  readonly status: 'ok' | 'tight' | 'infeasible' | 'unknown';
  readonly slots: readonly PlanFeasibilitySlot[];
  readonly note: string;
}

/** 有效增量自检问题单（location/evidence/impact/fix/rule/protect）。 */
export interface IncrementIssue {
  readonly location: string;
  readonly evidence: string;
  readonly impact: string;
  readonly fix: string;
  readonly rule: string;
  readonly protect?: string;
}

/** 有效增量自检报告（代码校验计分，LLM 判官只出逐句标注）。 */
export interface IncrementReport {
  readonly level: 'off' | 'advisory' | 'strict';
  readonly status: 'ok' | 'warn' | 'fail' | 'untested';
  readonly thesis?: string;
  readonly metrics?: {
    readonly duration_s?: number;
    readonly increment_units?: number;
    readonly increment_ratio?: number;
    readonly pure_retell_ratio?: number;
    readonly viewpoint_clarity?: number;
    readonly thesis_count?: number;
    readonly type_coverage?: number;
    readonly ungrounded_external_claims?: number;
    readonly off_screen_retell?: { readonly passed: boolean | null; readonly reasons: readonly string[] };
  };
  readonly units?: readonly Record<string, unknown>[];
  readonly issues?: readonly IncrementIssue[];
  readonly blind_spots?: readonly string[];
  readonly rewrite_hints?: readonly string[];
  readonly prompt_version?: string;
}

/** 生成时规则审查未通过项（narration_plans.defects_json 原样；空数组=通过或未跑审查）。 */
export interface PlanDefect {
  /** 哪套审查给的结论：copy=逐槽填词，script=剧本文档，mode=模式结构，quality=质量门（五维 Q1~Q5）。 */
  readonly target: 'copy' | 'script' | 'mode' | 'quality';
  /** 规则 id（如 COPY_SENTENCE_LENGTH / COPY_CTA_NOT_STANDALONE）。 */
  readonly rule_id: string;
  /** 规则所属层：structure / fund_base / fund_full / fund_slot / copy。 */
  readonly layer: string;
  readonly severity: 'hard' | 'soft';
  /** 出问题的字段路径或槽位 id（多个用分号连）。 */
  readonly location?: string;
  /** 规则自己写的一句话结论（含具体槽位）。 */
  readonly message: string;
  /** 可执行修法；空串=只有定位没有修法。 */
  readonly fix_hint?: string;
  readonly needs_human?: boolean;
  /** 质量门原因码（target=quality 行；= rule_id）。 */
  readonly reason_code?: string;
  /** 质量维度：Q1 开场钩子 / Q2 可懂与完整 / Q3 有效增量 / Q4 声画叙事 / Q5 结尾与节奏。 */
  readonly dimension?: 'Q1' | 'Q2' | 'Q3' | 'Q4' | 'Q5';
  /** 质量层级：L1=质量门（重写或不自动交付），L2=建议。 */
  readonly quality_level?: 'L1' | 'L2';
  /** 判定证据（命中片段/原因/混淆点），仅质量行。 */
  readonly evidence?: readonly string[];
}

/** narration.pending_review 返回体：各剧最新一批方案中未提交过渲染的条数（工作台 KPI）。 */
export interface PendingReviewResult {
  readonly count: number;
}

export interface NarrationPlan {
  readonly id: string;
  readonly project_id: string;
  readonly narration_mode: NarrationMode;
  readonly episode_ids: string[];
  readonly plan_data: PlanData;
  readonly status: string;
  readonly created_at: number;
  /** 卖点角度名（界面金色标签）；无解说的模式为空串。 */
  readonly angle?: string;
  /** 模型自选这条角度的理由（规格 4.3 卡片四要素之一）。 */
  readonly angle_reason?: string;
  /** 1..K 的槽位号。 */
  readonly variant_index?: number;
  /** 与同 batch 同模式已接受兄弟方案的最大取材重叠；null=首条无兄弟。 */
  readonly overlap_max?: number | null;
  /** 一次 plan_variants 调用产出全组的标识（= 该作业 job_id）。 */
  readonly batch_id?: string | null;
  /** 渲不出来的硬门禁第一条原因（坏时间轴/方案数据损坏等）；非空时卡片不可勾选。 */
  readonly block_reason?: string;
  /** 不阻断出片的软提醒（开场偏短/收尾违禁 CTA/长剧情缺导语）；仅卡面打标，可勾选可导出。 */
  readonly advisories?: readonly string[];
  /** 文案实际来源（PlanData.planner 原样陈述）；与 expected 拼读出「是否降级」。 */
  readonly copy_source?: string;
  /** 该模式应有的文案来源（llm_script / rule，expected_copy_source 判据）。 */
  readonly copy_source_expected?: string;
  /** 发布文案+话题标签（随候选标题生成）；旧方案无此字段。 */
  readonly publish_meta?: PublishMeta | null;
  /** 生成时规则审查未通过项；空数组=审查通过或该行未跑审查（旧库）。 */
  readonly defects?: PlanDefect[];
  /** 质量门三态（由 defects 中 target=quality 行派生）：fail 优先于 untested 优先于 pass。 */
  readonly quality_state?: 'pass' | 'fail' | 'untested';
  /** 质量门 L1 原因码（未达标：quality_*；未测：quality_hook_untested / quality_retell_untested）。 */
  readonly quality_reasons?: readonly string[];
  /** 全部质量行（含 L2 建议），形状同 defects 中的 target=quality 行。 */
  readonly quality_issues?: PlanDefect[];
  /** 有效增量自检报告；null/缺省=未检测或旧方案。 */
  readonly increment?: IncrementReport | null;
  /** 规划期可播性预检（服务端读时纯计算；旧库/无候选池模式为 unknown）。 */
  readonly feasibility?: PlanFeasibility | null;
}

/** 一条方案的成本账（规格 4.4 成本预估卡数据源）。 */
export interface PlanCost {
  readonly copy_llm_calls: number;
  readonly tts_calls: number;
}

/** narration.get_plan 返回体。 */
export interface PlanDetail {
  readonly plan: NarrationPlan;
  readonly cost: PlanCost;
}

/** narration.plan_variants 返回体。 */
export interface PlanVariantsResult {
  readonly job_id: string;
  readonly k: number;
  readonly batch_id: string;
}

/** narration.draft_audio 的单段草稿音：本机绝对路径，经 dramaclip:// 直接播。 */
export interface NarrationDraftItem {
  readonly narration_id: string;
  readonly path: string;
  readonly duration_s: number;
  readonly engine: string;
  readonly voice: string;
  readonly text: string;
}

/** narration.draft_audio 返回体：engine 为空串 = 该方案没有旁白。 */
export interface NarrationDraftResult {
  readonly engine: string;
  readonly items: readonly NarrationDraftItem[];
  readonly total_s: number;
}

/** export.submit 接受的一条：方案 → 导出记录 → 任务。 */
export interface ExportSubmission {
  readonly plan_id: string;
  readonly export_id: string;
  readonly job_id: string;
}

/** export.submit 拒绝的一条，带人读理由（规格 4.4 队列页逐条显示）。 */
export interface ExportRejection {
  readonly plan_id: string;
  readonly reason: string;
  /** 稳定机器分类（plan_not_ready/missing_copy/...）；旧服务端可能不返回。 */
  readonly reason_code?: string | null;
}

/** export.submit 返回体。 */
export interface ExportSubmitResult {
  readonly exports: readonly ExportSubmission[];
  readonly rejected: readonly ExportRejection[];
}

/** export.quick_cut 受理的一条；deduped=true 表示复用了已在途导出。 */
export interface QuickCutExportEntry {
  readonly plan_id: string;
  readonly export_id: string;
  readonly job_id?: string | null;
  readonly deduped?: boolean;
}

/** export.quick_cut 未受理的一条；advisories 是不拦截的软提醒。 */
export interface QuickCutRejection {
  readonly plan_id: string;
  readonly reason: string;
  readonly reason_code?: string | null;
  readonly advisories?: readonly string[];
}

/** export.quick_cut 一键选优导出汇总。 */
export interface QuickCutResult {
  readonly selected: string | null;
  readonly exports: readonly QuickCutExportEntry[];
  /** 本身可导出但单次只提交一条而未轮到的方案。 */
  readonly skipped: readonly string[];
  readonly rejected: readonly QuickCutRejection[];
  /** 选中方案的软提醒（不影响提交）。 */
  readonly advisories?: readonly string[];
  /** 本次是否命中在途导出幂等复用。 */
  readonly deduped?: boolean;
}

/** export.auto_batch 计数；accepted = submitted + deduped。 */
export interface AutoBatchSummary {
  readonly candidates: number;
  readonly submitted: number;
  readonly deduped: number;
  readonly skipped: number;
  readonly rejected: number;
  readonly failed_transient: number;
  readonly failed_fatal: number;
}

/** export.auto_batch 受理的一条；status=deduped 表示复用在途导出。 */
export interface AutoBatchExportEntry {
  readonly plan_id: string;
  readonly export_id: string;
  readonly job_id?: string | null;
  readonly deduped?: boolean;
  readonly status?: 'submitted' | 'deduped' | string;
  readonly warnings?: readonly string[];
}

/** 自动批次的跳过（成本软闸）或拒绝（内容守卫）条目。 */
export interface AutoBatchItem {
  readonly plan_id: string;
  readonly reason?: string | null;
  readonly reason_code?: string | null;
  readonly advisories?: readonly string[];
  readonly overlap_max?: number | null;
  readonly matched?: string | null;
}

/** 自动批次提交期异常；fatal=true 时已第一条即停。 */
export interface AutoBatchFailure {
  readonly plan_id: string;
  readonly error: string;
  readonly fatal: boolean;
  readonly reason_code?: string | null;
}

/** export.auto_batch 分组汇总，供自动出片批次结果面板与转人工分组使用。 */
export interface AutoBatchResult {
  readonly exports: readonly AutoBatchExportEntry[];
  readonly skipped: readonly AutoBatchItem[];
  readonly rejected: readonly AutoBatchItem[];
  readonly failures: readonly AutoBatchFailure[];
  readonly summary: AutoBatchSummary;
  readonly stop_reason?: 'fatal_error' | string | null;
}

/** 自检单项（09-10 §4.5）：pass 三态——true 实测过线 / false 实测不过 / null 量不到。
 * 量不到的项徽章显示灰「—」，绝不发未验证绿勾（宁灰勿假绿）；其余字段是实测原文，
 * 供「看度量原文」展示，判据与 scripts/verify_modes.py 同源。
 *  度量键按检查项选用，各键归属见行内注释；与 protocol/schemas/export.json 的
 *  x-models/SelfCheckItem 逐键对应（service/tests/transport/test_contract_sync.py 守着不漂）。 */
export interface SelfCheckItem {
  readonly pass: boolean | null;
  /** 时长（duration）。 */
  readonly measured_s?: number;
  readonly budget_s?: number;
  readonly tolerance_s?: number;
  /** 解说（narration）。 */
  readonly has_audio?: boolean;
  readonly expected?: string;
  readonly planned_segments?: number;
  /** 静音（silence）与开场（opening）。 */
  readonly mean_volume_db?: number;
  /** 冻结帧（freeze）。 */
  readonly max_freeze_s?: number;
  /** 开场（opening）专用：判定窗口长度（秒）。 */
  readonly window_s?: number;
  /** 音画同步（avsync）专用：各采样点偏移的中位数与离散度（毫秒）。 */
  readonly median_ms?: number;
  readonly dispersion_ms?: number;
  /** 收尾（ending）专用：成片最后一刀的时间点（秒），与被拦腰那句台词的开头（≤20 字）。 */
  readonly end_s?: number;
  readonly line?: string;
  /** 阈值随回执下发（V 线）：静音 dB、冻结秒、旁白音量下限——CLI 与界面都不重写数。 */
  readonly threshold_db?: number;
  readonly threshold_s?: number;
  readonly floor?: number;
  /** 画面侧落位（caption_placement）专用：四个边界与两个长度都是**画面高占比**，不是秒。 */
  readonly measured_top?: number;
  readonly measured_bottom?: number;
  readonly expected_top?: number;
  readonly expected_bottom?: number;
  readonly center_offset?: number;
  readonly cover_tolerance?: number;
  readonly reason?: string;
}

/** 音画同步项：通用检查项之外带采样统计；有效采样点不足两点时只有 pass=null（不猜）。 */
export interface SelfCheckAvsync extends SelfCheckItem {
  /** 参与统计的有效采样点数。 */
  readonly samples?: number;
  /** 常数延迟（毫秒）：偏移对成片时间线性拟合的截距；正值=整片统一偏晚。观察读数，不改 pass 判据。 */
  readonly intercept_ms?: number;
  /** 漂移率（毫秒/分钟）：偏移对成片时间线性拟合的斜率；显著非零=越往后越偏。观察读数，不改 pass 判据。 */
  readonly slope_ms_per_min?: number;
  /** 真机假红校准前，音画同步只作观察项，不进入自动交付/重规划硬门。 */
  readonly advisory?: boolean;
  /** 是否阻断自动交付；当前与 advisory 对应为 false。 */
  readonly blocking?: boolean;
  /** 原声段与源片互相关的分项读数。 */
  readonly original?: SelfCheckAvsync;
  /** 旁白/压底段与 TTS 互相关的分项读数。 */
  readonly narration?: SelfCheckAvsync;
}

/** 残字影子项的候选帧样本。 */
export interface SelfCheckCaptionResidueSample {
  /** 候选帧在成片里的时间点（秒）。 */
  readonly film_t: number;
  /** 该帧带内各簇文字（各 ≤20 字）。 */
  readonly rows: readonly string[];
}

/** 残字影子项：成片字幕带内出现「我们烧的字幕之外」的第二簇文字的候选帧统计。
 *  pass 恒为 null——只攒数据不改徽章。这里的 samples 是数组，与音画同步项的同名计数
 *  不是一个东西，所以两者各用自己的类型。 */
export interface SelfCheckCaptionResidue extends SelfCheckItem {
  /** 字幕带内有文字的探针帧数。 */
  readonly band_frames?: number;
  /** 其中带内文字簇数 ≥2（候选）的帧数。 */
  readonly residue_frames?: number;
  /** 候选帧样本（最多 5 条）。 */
  readonly samples?: readonly SelfCheckCaptionResidueSample[];
}

/** 响度实测读数：导出链的复核门禁已经硬失败守门，这里不设徽章，只记归一后的复核实测做历史账。 */
export interface SelfCheckLoudnessReading {
  readonly status: 'measured';
  /** v5：|deviation_lu| ≤ limit_lu 为真；不进四项汇总态，交付判定读它。 */
  readonly pass?: boolean | null;
  /** 响度偏差的判定线（LU）：阈值只在服务端定义一处。 */
  readonly limit_lu?: number;
  /** 成片综合响度实测（LUFS）。 */
  readonly measured_i: number;
  /** 真峰值实测（dBTP）。 */
  readonly measured_tp: number;
  /** 响度范围（LU）。 */
  readonly lra: number;
  /** 目标综合响度（LUFS）。 */
  readonly target_i: number;
  /** 真峰值上限（dBTP）。 */
  readonly target_tp: number;
  /** 综合响度偏离目标的绝对值（LU）。 */
  readonly deviation_lu: number;
}

/** 成片自检成绩单（export_jobs.selfcheck，导出期产出字段 = 接口改动点 #29）。
 *  四项是交付徽章口径；其余各项（画面侧落位、劝告、影子项、读数）都不进 overall_state 汇总，
 *  也都是可选键——早期成绩单没有。 */
export interface SelfCheck {
  readonly version?: number;
  readonly checked_at: number;
  readonly duration: SelfCheckItem;
  readonly narration: SelfCheckItem;
  readonly silence: SelfCheckItem;
  readonly freeze: SelfCheckItem;
  readonly caption_placement?: SelfCheckItem;
  /** 劝告项：字幕带底是否进入平台底部互动区。 */
  readonly safe_zone?: SelfCheckItem;
  /** 收尾词级出点：最后一刀是否把原声对白拦腰切断。 */
  readonly ending?: SelfCheckItem;
  /** 开场 3 秒质检：解说模式前窗应有可闻声；原声模式或量不到为 null。 */
  readonly opening?: SelfCheckItem | null;
  readonly avsync?: SelfCheckAvsync;
  readonly caption_residue?: SelfCheckCaptionResidue;
  /** 响度实测读数：量不到或未配目标为 null。 */
  readonly loudness?: SelfCheckLoudnessReading | null;
  /** v4：逐片段微扰动开关状态（export.dedup_jitter）——处理链如实记录，成片可自证。 */
  readonly dedup_jitter?: boolean;
  /** v5：成片 16 格拼图绝对路径；空串=没生成出来，不显示「一眼看」。 */
  readonly contact_sheet?: string;
}

/** 自检汇总态：passed 四项全绿 / failed 任一红 / partial 有灰无红；null = 从未自检。 */
export type SelfCheckState = 'passed' | 'failed' | 'partial';

/** 发布数据回流（W8）：观众投票是系统唯一的外部真相源；NULL = 未录入。 */
export interface PublishData {
  /** 平台枚举：抖音/快手/视频号/小红书/B站/其他（服务端白名单校验）。 */
  readonly platform: string;
  readonly plays: number;
  /** 完播率百分数 0-100（创作者后台展示口径，免换算）。 */
  readonly retention_pct: number;
  readonly likes?: number | null;
  /** 分享数（可选；视频号社交裂变主指标，报告批二#8）。 */
  readonly shares?: number | null;
  /** 前 3 秒留存百分数 0-100（可选；健康线判据，报告批二#7）。 */
  readonly retention_3s?: number | null;
  /** 平台作品 ID/链接（可选；同平台唯一，对账拒配，报告批二#6）。 */
  readonly video_id?: string | null;
  /** 发布日期（YYYY-MM-DD，可选）。 */
  readonly published_at?: string | null;
  /** 五个对账维度（W14·条件③）：片→任务→号→结算的锚，只记录不做对账逻辑。 */
  readonly task_ref?: string | null;
  readonly drama_name?: string | null;
  readonly pack_version?: string | null;
  readonly publish_account?: string | null;
  readonly settlement_amount?: number | null;
  readonly recorded_at: number;
}

export interface ExportJob {
  readonly id: string;
  readonly project_id: string;
  readonly plan_id?: string;
  readonly narration_mode?: string;
  readonly output_path?: string;
  /** 逐片钩帧封面（渲染完成时生成；历史片可能为空，由 export.ensure_covers 补拍）。 */
  readonly cover_path?: string | null;
  readonly status: string;
  readonly progress: number;
  readonly duration_s?: number;
  readonly size_bytes?: number;
  readonly error?: string;
  readonly created_at: number;
  readonly completed_at?: number;
  /** 关联的编排方案（成片详情页据此取文案与标题）。 */
  readonly narration_plan_id?: string;
  /** 四项自检成绩单；从未自检为 null（徽章整排「—」）。 */
  readonly selfcheck?: SelfCheck | null;
  readonly selfcheck_state?: SelfCheckState | null;
  /** 本次导出的算力回执（视频编码等）；NULL/缺省 = 未记录。 */
  readonly compute?: readonly ComputeReport[] | null;
  /** 允许型降级留痕（账在库层）；NULL/缺省 = 本次无降级。 */
  readonly degraded_notes?: readonly { subject: string; outcome: string; at: number }[] | null;
  /** 发布数据回流（W8）；NULL = 未录入。 */
  readonly publish_data?: PublishData | null;
}

/** 作品库条目（跨项目已完成成片，export.list_works）。 */
export interface WorkItem {
  readonly id: string;
  readonly project_id: string;
  readonly project_name: string;
  readonly narration_mode?: string;
  readonly output_path: string;
  readonly duration_s?: number;
  readonly size_bytes?: number;
  readonly completed_at?: number;
  /** 逐片钩帧封面（渲染完成时生成；历史成片由 export.ensure_covers 补拍）。 */
  readonly cover_path?: string | null;
  /** 追溯链（09-10 §4.5）：跳回方案卡与源集区间的关联键。 */
  readonly narration_plan_id?: string | null;
  /** 卖点角度名（界面金色标签）；方案已删或无解说模式为 null。 */
  readonly angle?: string | null;
  /** 取材集 id（源集区间由此派生）；方案已删为 null。 */
  readonly episode_ids?: string[] | null;
  readonly selfcheck?: SelfCheck | null;
  readonly selfcheck_state?: SelfCheckState | null;
  /** 发布数据回流（W8）；NULL = 未录入。 */
  readonly publish_data?: PublishData | null;
}

/** harness 聚合行（export.publish_report）：灰 <10 / 黄 10-30 / ok ≥30；离群点名不进中位。 */
export interface PublishReportRow {
  readonly value: string;
  readonly n: number;
  readonly median_retention_pct: number | null;
  readonly like_rate: number | null;
  readonly share_rate: number | null;
  readonly signal: 'gray' | 'yellow' | 'ok';
  readonly outliers: string[];
}

export interface PublishHealthItem {
  readonly export_id: string;
  readonly project_name: string;
  readonly metric: 'retention_3s' | 'retention_pct';
  readonly value: number;
  readonly suggestion: string;
}

export interface PublishHealth {
  readonly line_3s: number;
  readonly line_retention: number;
  readonly note: string;
  readonly below: PublishHealthItem[];
}

export interface PublishReport {
  readonly dimension: string;
  readonly rows: PublishReportRow[];
  readonly recorded: number;
  readonly zero_plays_excluded: number;
  readonly health: PublishHealth;
}

/** A/B 对照对（export.ab_report）：四态保守读数，方向性≠统计显著。 */
export interface AbPair {
  readonly project_id: string;
  readonly project_name: string;
  readonly platform: string;
  readonly a: string;
  readonly b: string;
  readonly retention_a: number;
  readonly retention_b: number;
  readonly delta_pp: number;
  readonly state: '等待' | '证据不足' | '差异不明显' | '方向性领先';
  readonly leader: string | null;
  readonly note: string;
}

export interface AbReport {
  readonly pairs: AbPair[];
  readonly unpaired: number;
  readonly window_days: number;
  readonly min_plays: number;
  readonly diff_pp: number;
}

/** 回流建议里的一组（模式或母题）：中位完播与样本数。 */
export interface PerformanceHintBest {
  readonly value: string;
  readonly label: string;
  readonly n: number;
  readonly median_retention_pct: number | null;
}

/** 本剧历史回流建议（export.performance_hint）：只读、只建议不调权；样本不足时 sufficient=false。 */
export interface PerformanceHint {
  readonly sufficient: boolean;
  readonly samples: number;
  readonly min_samples: number;
  readonly best_mode: PerformanceHintBest | null;
  readonly best_arc: PerformanceHintBest | null;
  readonly lines: string[];
  readonly note: string;
}

/** 模型下载源（kind ∈ modelscope | hf_mirror | huggingface）。 */
export interface ModelSource {
  readonly kind: string;
  readonly web_url: string;
}

export interface StoryBible {
  readonly title: string;
  /** 概括层（logline / throughline）留空：骨架层不许编，等会引用原文的那层去填。 */
  readonly logline: string | null;
  readonly throughline: string | null;
  readonly model: string;
  readonly analyzed_episodes: number;
  readonly total_episodes: number;
  readonly characters: readonly StoryCharacter[];
  /** OCR 字幕中的称谓/行首标签线索；未绑定声纹说话人，不能当作命名映射。 */
  readonly character_clues?: readonly StoryCharacterClue[];
  readonly episodes: readonly StoryEpisode[];
}

export interface StoryCharacterClue {
  readonly name: string;
  readonly basis: 'subtitle_prefix' | 'appellation_frequency';
  readonly confidence: 'weak' | 'medium';
  readonly speaker_binding: false;
  readonly count: number;
  readonly episodes: readonly number[];
  readonly first_seen: string;
  readonly evidence: readonly StoryCharacterClueEvidence[];
}

export interface StoryCharacterClueEvidence {
  readonly episode: number;
  readonly start: number;
  readonly end: number;
  readonly kind: 'subtitle_prefix' | 'appellation_frequency';
  readonly text: string;
}

export interface StoryCharacter {
  /** 人工映射的名字，或「角色A（第3集）」这种集级代称——没确认的人不许有名字。 */
  readonly canonical: string;
  readonly named: boolean;
  readonly labels: readonly string[];
  readonly episodes: readonly number[];
  readonly seconds: number;
  readonly first_seen: string | null;
  /** ASR 原句，不是概括。 */
  readonly evidence: readonly string[];
}

export interface StoryEpisode {
  readonly no: number;
  readonly summary: string;
  /** 目前只有 quotes：summary 是台词摘录，不是概括。 */
  readonly summary_kind: string;
  readonly cast: readonly string[];
  /** 该集爆点的真实秒数（高光最高分 > 冲突分最高场景中点 > null）。 */
  readonly climax_at: number | null;
  readonly climax_alts: readonly number[];
  readonly line_count: number;
}

export interface StoryBibleResult {
  readonly present: boolean;
  /** null=还没建过；true=分析变过，档案里的人与爆点可能对不上现在的片子。 */
  readonly stale: boolean | null;
  readonly model?: string | null;
  readonly created_at?: number | null;
  readonly payload?: StoryBible | null;
}

/** 故事理解证据块：所有结论回链集号 + 真秒数 + 原句/帧。 */
export interface StoryFrameBrief {
  readonly t: number;
  readonly scene?: string;
  readonly shot?: string;
  readonly people?: unknown;
  readonly action?: unknown;
  readonly mood?: unknown;
}

export interface StoryEvidence {
  readonly episode: number;
  readonly t: number;
  readonly text: string;
  readonly source: string;
  readonly keyword?: string;
  readonly kind?: string;
  readonly end?: number;
  readonly score?: number | null;
  readonly reason?: string;
  readonly from_layer?: string;
  readonly frame?: StoryFrameBrief;
}

export interface StoryEvidenceFrameOnly {
  readonly episode: number;
  readonly t: number;
  readonly text: string;
  readonly source: string;
  readonly frame?: StoryFrameBrief;
}

export interface StoryGenre {
  readonly value: string | null;
  readonly kind: 'source' | 'unknown' | string;
  readonly confidence: number;
  readonly episodes: readonly number[];
  readonly evidence: readonly {
    readonly episode: number;
    readonly genre: string;
    readonly source: string;
  }[];
  readonly all: readonly {
    readonly value: string;
    readonly episodes: readonly number[];
    readonly count: number;
  }[];
}

export interface StoryMotif {
  readonly id: string;
  readonly label: string;
  readonly kind: 'candidate' | string;
  readonly confidence: number;
  readonly episodes: readonly number[];
  readonly evidence: readonly StoryEvidence[];
}

export interface StoryFunctionCharacter {
  readonly canonical: string;
  readonly named: boolean;
  readonly role: string;
  readonly kind: 'candidate' | string;
  readonly rank: number;
  readonly role_note: string;
  readonly labels: readonly string[];
  readonly episodes: readonly number[];
  readonly seconds: number;
  readonly first_seen: string | null;
  readonly evidence: readonly StoryEvidence[];
}

export interface StoryEpisodeMetrics {
  readonly duration_s: number | null;
  readonly dialogue_lines: number | null;
  readonly speech_seconds: number | null;
  readonly speech_ratio: number | null;
  readonly chars_per_second: number | null;
  readonly first_voice_at: number | null;
  readonly scene_count: number | null;
  readonly avg_shot_s: number | null;
  readonly long_shot_ratio: number | null;
  readonly frame_count: number | null;
  readonly closing_gap_s: number | null;
}

export interface StoryEpisodeBeats {
  readonly opening: StoryEvidence | null;
  readonly conflict: StoryEvidence | null;
  readonly climax: StoryEvidence | null;
  readonly ending: StoryEvidence | null;
}

export interface StoryEndingHook {
  readonly kind: string;
  readonly label: string;
  readonly confidence: number;
  readonly rule: string;
  readonly candidate: boolean;
  readonly gap_s: number | null;
  readonly evidence: StoryEvidence | StoryEvidenceFrameOnly | null;
}

export interface StoryEpisodeEntry {
  readonly no: number;
  readonly name: string;
  readonly genre: string | null;
  readonly dialogue_source: 'ocr' | 'asr' | string | null;
  readonly timeline_source: 'ocr' | 'asr' | string | null;
  readonly sources: Readonly<Record<string, boolean>>;
  readonly metrics: StoryEpisodeMetrics;
  readonly beats: StoryEpisodeBeats;
  readonly ending_hook: StoryEndingHook;
  readonly unknown: readonly string[];
}

export interface StoryEndingHookGroup {
  readonly kind: string;
  readonly label: string;
  readonly count: number;
  readonly share: number;
  readonly episodes: readonly number[];
}

export interface StoryPatterns {
  readonly ending_hooks: {
    readonly candidate: boolean;
    readonly total: number;
    readonly distribution: readonly StoryEndingHookGroup[];
    readonly dominant: StoryEndingHookGroup | null;
  };
  readonly climax_points: {
    readonly candidate: boolean;
    readonly count: number;
    readonly points: readonly StoryEvidence[];
  };
  readonly closing_gaps: {
    readonly candidate: boolean;
    readonly threshold_s: number;
    readonly count: number;
    readonly episodes: readonly number[];
  };
  readonly long_shots: {
    readonly candidate: boolean;
    readonly threshold_s: number;
    readonly count: number;
    readonly episodes: readonly number[];
  };
  readonly unknowns_by_metric: readonly {
    readonly metric: string;
    readonly episodes: readonly number[];
    readonly count: number;
  }[];
}

export interface StoryUnderstandingUnknown {
  readonly scope: string;
  readonly reason: string;
}

export interface StoryUnderstanding {
  readonly schema: string;
  readonly model: string;
  readonly llm_used: boolean;
  readonly title: string;
  readonly analyzed_episodes: number;
  readonly total_episodes: number;
  readonly genre: StoryGenre;
  readonly motifs: readonly StoryMotif[];
  readonly characters: readonly StoryFunctionCharacter[];
  readonly characters_total: number;
  readonly characters_truncated: number;
  readonly episodes: readonly StoryEpisodeEntry[];
  readonly patterns: StoryPatterns;
  readonly unknowns: readonly StoryUnderstandingUnknown[];
  readonly sources: Readonly<Record<string, number>>;
  readonly thresholds: Readonly<Record<string, number>>;
}

export interface StoryUnderstandingResult {
  readonly present: boolean;
  /** null=还没建过；true=分析变过，理解可能对不上现在的片子。 */
  readonly stale: boolean | null;
  readonly model?: string | null;
  readonly created_at?: number | null;
  readonly payload?: StoryUnderstanding | null;
}

export interface StoryUnderstandingExportResult {
  readonly ok: boolean;
  readonly dir: string;
  readonly md_path: string;
  readonly json_path: string;
}

/** 剧空间首屏聚合（project.overview）：一次读完四本账，不调 LLM。 */
export interface ProjectOverview {
  readonly project: Project;
  /** 真分析过的集号（分析行在但台词为空不算）。 */
  readonly analyzed_numbers: readonly number[];
  /** 还没分析完的集号；空数组 = 齐了。 */
  readonly pending_episodes: readonly number[];
  /** 第 1 集的判定题材；第 1 集没分析即 null，不拿别的集顶替。 */
  readonly genre: string | null;
  readonly bible: StoryBibleResult | null;
  readonly narrative: OverviewNarrative;
  /** 项目级故事线候选（分析批次收尾自动沉淀；概览「故事线」行展示）。 */
  readonly storylines?: OverviewStorylines;
  readonly next_step: OverviewNextStep;
}

/** 故事线候选的一个引文拍点（与方案 plan_data.storyline 同形）。 */
export interface OverviewStorylineBeat {
  readonly episode: number;
  readonly quote: string;
}

/** 项目故事线候选一条：概览展示用；规划纯原片时作为优先候选池。 */
export interface OverviewStoryline {
  readonly name: string;
  readonly reason: string;
  readonly episodes: readonly number[];
  readonly beats: readonly OverviewStorylineBeat[];
  readonly climax: OverviewStorylineBeat | null;
  readonly ending: OverviewStorylineBeat | null;
}

/** 故事线候选档案：state 四态 + 缓存是否过期；旧后端不返回此字段。 */
export interface OverviewStorylines {
  readonly state: NarrativeState;
  readonly items: readonly OverviewStoryline[];
  readonly basis_episodes: readonly number[];
  /** asr=完整转写；ocr_draft=仅硬字幕草稿；mixed=部分集已转写。旧后端缺省为 null。 */
  readonly dialogue_basis?: 'asr' | 'ocr_draft' | 'mixed' | null;
  readonly stale: boolean | null;
  readonly failure: string | null;
  readonly at: number | null;
}

export type NarrativeState = 'unavailable' | 'empty' | 'ready' | 'failed';

/** 梗概（含「还没生成 / 生成失败」两态）：只有 ready 才有正文。 */
export interface OverviewNarrative {
  readonly state: NarrativeState;
  readonly logline: string | null;
  readonly throughline: string | null;
  /** 依据集号：模型给的必须是已分析集的子集，否则整份丢弃。 */
  readonly basis_episodes: readonly number[];
  /** true=分析变过，梗概可能对不上现在的片子（照常显示 + 重生成）。 */
  readonly stale: boolean | null;
  readonly failure: string | null;
  readonly at: number | null;
}

export type OverviewStepKind = 'intake' | 'analysis' | 'planning' | 'export';

/** 下一步：一个动作 + 一句原因（与阶段条同一套词，不给选择）。 */
export interface OverviewNextStep {
  readonly kind: OverviewStepKind;
  readonly label: string;
  readonly reason: string;
}

export interface ModelInfo {
  /** 内置清单里的身份；清单外的目录只在 import_records 里出现，不占这一列。 */
  readonly model_id: string;
  readonly kind: string;
  readonly engine: string;
  readonly repo_id: string;
  readonly name: string;
  readonly required: boolean;
  readonly notes?: string;
  readonly status: string;
  readonly path?: string;
  readonly size_label?: string;
  /** 磁盘实占字节；未安装为 0；null = 已安装但后台还在统计（models.sizes_ready 通知后重拉）。 */
  readonly size_bytes?: number | null;
  readonly tier?: string;
  readonly speed?: number;
  readonly quality?: number;
  readonly desc?: string;
  readonly sources?: ReadonlyArray<ModelSource>;
  /** 引擎是否真接进了工厂：false = 储备资产，UI 不得当作可用能力展示。 */
  readonly engine_ready: boolean;
  /** 是否有能力层真推理自检；false = 只做文件体检，不显示自检失败。 */
  readonly selftest_supported?: boolean;
  /** 云端引擎（无本地资产，Key 直出）：本地模型资产库不得展示，走云端配置域接入。 */
  readonly cloud?: boolean;
  /** 本地导入的登记项；null = 这份资产不是导入进来的（应用下载或手动放置）。 */
  readonly imported?: ImportRecord | null;
  /**
   * 最近一次**真实运行**（真合成出声 / 真失败）的账本行；缺省 = 还没真跑过。
   * 加载过 ≠ 推得出：`ready` 只说明文件与自检，这一行才说明它跑没跑通。
   */
  readonly last_run?: { readonly ts: number; readonly ok: boolean; readonly note: string };
}

/** 资产体检单项判据（models.verify）。 */
export interface VerifyCheck {
  readonly name: string;
  /** fail = 不可用；warn = 可用但有隐患（如重复缓存、无下载清单）；skip = 前置项已 fail。 */
  readonly status: 'pass' | 'warn' | 'fail' | 'skip';
  readonly detail?: string;
  /** 修复动作的结构化白名单（如「唯一路径」warn 附带的多余副本全路径）；动作只删这里列出的路径。 */
  readonly paths?: ReadonlyArray<string>;
}

export interface VerifyReport {
  readonly model_id: string;
  readonly name: string;
  readonly kind: string;
  readonly engine: string;
  readonly engine_ready: boolean;
  readonly path?: string;
  /** 任一 check 为 fail 即 false。 */
  readonly ok: boolean;
  readonly checks: ReadonlyArray<VerifyCheck>;
}


/** 登记路径之外的同名多余副本（models.orphan_list 条目；models.clean_orphan 的删除白名单）。 */
export interface OrphanCopy {
  readonly path: string;
  readonly size_bytes: number;
}

/** TTS 自检顺带落盘的引擎能力快照（EngineCaps.to_dict；reason 已脱敏）。ASR/云端域不带。 */
export interface SelftestCaps {
  readonly sample_rate: number;
  readonly supports_cloning: boolean;
  readonly supports_emotion: boolean;
  readonly speed_control: 'native' | 'ssml' | 'none';
  readonly available: boolean;
  readonly reason: string;
}

/** 能力层自检结果（engines.selftest；账本值同形，多一个 at）。 */
export interface SelftestResult {
  readonly ok: boolean;
  /** true = 该资产没有能力层自检，不是失败；请用实际任务验证。 */
  readonly unsupported?: boolean;
  /** 账本键：本地资产 = model_id，云端 = cloud:<domain>。 */
  readonly key?: string;
  /** 实际跑起来的引擎名（如 audiocpp）。 */
  readonly engine?: string;
  /** ASR：样例识别字数。 */
  readonly chars?: number;
  readonly elapsed_s?: number;
  /** TTS：合成音频实测时长（秒）。 */
  readonly duration_s?: number;
  /** VL：真描述的帧数（单帧测试卡自检恒为 1，非空描述才算过）。 */
  readonly frames?: number;
  /** 云端域：连通延迟（engine_configs.test 透传）。 */
  readonly latency_s?: number | null;
  /** ASR：识别文本前 60 字。 */
  readonly text?: string;
  /** ok=false 时的失败原文。 */
  readonly error?: string | null;
  /** epoch 毫秒：这次自检发生在何时（落账后才有）。 */
  readonly at?: number;
  /** TTS：引擎能力快照。 */
  readonly caps?: SelftestCaps;
  /** 本次自检实际使用的算力；缺省 = 该引擎没有可报告设备。 */
  readonly compute?: ComputeReport | null;
}

/** 自检账本（engines.selftest_results）：key → 结果。 */
export type SelftestResults = Readonly<Record<string, SelftestResult>>;

/** 本地导入登记项（models/imported.json 的一行）。 */
export interface ImportRecord {
  readonly model_id: string | null;
  /** asr | tts；外部资产由业主在第 ② 步声明。 */
  readonly kind: string;
  /** 外部资产为空：认不出身份就没有承接引擎。 */
  readonly engine?: string;
  /** 资产此刻所在的位置：copy/move 在库内 placement，register（冲突时选「并存」也算）在业主自己的目录。 */
  readonly path: string;
  /** 导入时业主挑的那个目录。 */
  readonly source_path: string;
  readonly mode: 'copy' | 'move' | 'register';
  readonly label?: string;
  /** true = 落位登记当时体检不通过（业主显式按现状导入，或仅登记了一份坏资产）。 */
  readonly incomplete: boolean;
  /** epoch 毫秒：移除时的「何时导入」提示要有据可查。 */
  readonly imported_at: number;
}

/** 导入向导第 ② 步的实测结果（models.import_inspect，只读）。 */
export interface ImportInspection {
  readonly source_path: string;
  readonly file_count: number;
  /** 实测字节数，不是清单标称值。 */
  readonly total_bytes: number;
  readonly recognized: boolean;
  readonly model_id?: string | null;
  readonly name?: string | null;
  readonly kind?: string | null;
  readonly engine?: string | null;
  readonly engine_ready: boolean;
  /** 模型真正所在的那一层（zip 解出来常带一层同名目录）。 */
  readonly model_root?: string | null;
  /** HF 缓存根；平铺目录为 null。 */
  readonly cache_path?: string | null;
  /** 凭什么认成这个模型；认不出来时说明为什么。 */
  readonly basis: string;
  readonly missing_files?: ReadonlyArray<string>;
  readonly target?: { placement: string; path: string; free_bytes: number } | null;
  /** 库里已有同一件资产；非 null 时 import_commit 必须先给 on_conflict 裁决。 */
  readonly conflict?: {
    model_id: string;
    path: string;
    size_bytes: number;
    ok: boolean;
    failed_checks?: ReadonlyArray<string>;
  } | null;
  readonly checks: ReadonlyArray<VerifyCheck>;
  /** 第 ② 步闸门：false 就不许落位（除非业主显式选不完整导入）。 */
  readonly ok: boolean;
}

/** tts.preview 返回体：产物是本机绝对路径，经 dramaclip:// 协议直接给 <audio> 播。 */
export interface TtsPreviewResult {
  readonly path: string;
  /** ffprobe 实测秒数；服务端已保证 >0，否则报错而非返回空样本。 */
  readonly duration_s: number;
  readonly engine: string;
  readonly voice: string;
  readonly text: string;
  /** 本次合成实际使用的算力（缓存命中带「缓存命中」原因）；缺省 = 未记录。 */
  readonly compute?: ComputeReport | null;
}

/** tools.extract_start 返回体。 */
export interface ToolsExtractStartResult {
  readonly job_id: string;
}

/** tools.get_result 的产物载荷（completed 后才有）。 */
export interface ToolsExtractPayload {
  readonly video_path: string;
  readonly txt_path: string;
  readonly srt_path: string;
  readonly text: string;
  readonly chars: number;
  readonly duration_s: number;
  readonly lines: number;
}

/** tools.get_result 返回体。 */
export interface ToolsGetResultResult {
  readonly status: string;
  readonly error?: string | null;
  readonly result?: ToolsExtractPayload | null;
}

/** tools.tts 返回体：长文合成的音频落 data/tools/tts/。 */
export interface ToolsTtsResult {
  readonly path: string;
  readonly engine: string;
  readonly voice: string;
  readonly chars: number;
}

/** tools.rewrite 返回体：改写风格 + 通用审查标注。 */
export interface ToolsRewriteResult {
  readonly text: string;
  readonly style: string;
  readonly notes: readonly string[];
}

/** tools.usage：工具产物用量与容量提示。 */
export interface ToolsUsageResult {
  readonly bytes: number;
  readonly job_dirs: number;
  readonly capacity_bytes: number;
  readonly over_capacity: boolean;
}

/** tools.cleanup：清理结果与剩余容量。 */
export interface ToolsCleanupResult {
  readonly removed: number;
  readonly freed_bytes: number;
  readonly remaining_bytes: number;
  readonly capacity_bytes: number;
  readonly over_capacity: boolean;
}

export interface LlmTraceInfo {
  readonly name: string;
  readonly size: number;
  readonly mtime: number;
}

/** narration.llm_traces / narration.plan_trace 返回体。 */
export interface LlmTraceListResult {
  readonly traces: ReadonlyArray<LlmTraceInfo>;
}

export interface PlanTraceResult {
  readonly name: string;
  readonly content: string;
}

export interface TtsAutoVoiceResult {
  /** 本次提取的 `voice_clean` 任务行 id：算力回执的真相源在库，不在通知流。 */
  readonly job_id: string;
  readonly path: string;
  readonly speaker: string;
  readonly start: number;
  readonly end: number;
  readonly seconds: number;
  /** 提取产物质检（B6 口径）。 */
  readonly quality: 'good' | 'fair' | 'poor';
  readonly voice_set: 'tts.voice.indextts2';
  /** separation=MDX-Net 分离；filter=分离不可用后的可见回退。 */
  readonly cleaned_with?: 'separation' | 'filter';
  readonly compute?: ComputeReport | null;
  /** filter 回退的原因原文。 */
  readonly clean_reason?: string;
}

/** narration.recommend_modes 返回体：推荐的模式与理由（随项目缓存）。 */
export interface ModeRecommendation {
  readonly modes: ReadonlyArray<{ readonly mode: string; readonly reason: string }>;
}

/** tts.clean_reference 返回体：清洗产物 + 产物质检（B6 报告，不是门禁）。 */
export interface TtsCleanReferenceResult {
  /** 本次清洗的 `voice_clean` 任务行 id：失败也留行，回执在库里查。 */
  readonly job_id: string;
  readonly path: string;
  readonly quality: {
    readonly grade: 'good' | 'fair' | 'poor';
    readonly metrics: Readonly<Record<string, number>>;
    readonly reasons: ReadonlyArray<string>;
    readonly suggestions: ReadonlyArray<string>;
  };
  /** 人声分离本次实际设备；缺省 = 未记录。 */
  readonly compute?: ComputeReport | null;
}

/** 引擎配置（云端/服务端点多实例，单启用；出参不含明文 api_key，只出 masked）。 */
export interface EngineConfig {
  readonly id: string;
  readonly domain: string;
  readonly name: string;
  readonly base_url: string;
  readonly model: string;
  readonly enabled: number;
  readonly api_key_masked: string;
  readonly created_at?: number;
}

/** 解说风格库条目（narration.list_styles）。 */
export interface StyleInfo {
  readonly style_id: string;
  readonly name: string;
  readonly desc?: string;
  readonly directives: string;
}

export interface SubtitlePresetInfo {
  readonly preset_id: string;
  readonly preset_name: string;
  readonly description: string;
}

export interface DashboardSummary {
  readonly project_count: number;
  readonly episode_count: number;
  readonly analyzed_episodes: number;
  readonly export_count: number;
}

/** 主进程 → 渲染层事件（service:event 通道） */
export type ServiceEvent =
  | { readonly type: 'service-state'; readonly state: ServiceState }
  | {
      readonly type: 'notification';
      readonly method: NotificationName;
      readonly params: Record<string, unknown>;
    };

export type ServiceState = 'starting' | 'ready' | 'restarting' | 'unavailable';

/**
 * preload 暴露给渲染层的桥接 API 形状（window.dramaclip）。
 * 单一定义：preload 用 satisfies 校验实现，渲染层据此消费。
 */
export interface DramaClipBridge {
  rpc(method: string, params?: Record<string, unknown>): Promise<unknown>;
  appVersion(): Promise<string>;
  /** 本地数据目录锚点（关于页「本地数据」入口）。 */
  appPaths(): Promise<DataPaths>;
  /** 数据目录存储画像（设置-存储卡数据面）。 */
  storageInfo(): Promise<StorageInfo>;
  /** 数据目录迁移（复制→校验→写配置；服务重启由调用方随后触发）。 */
  migrateDataDir(target: string): Promise<MigrationResult>;
  /** 关闭 C 盘低空间首启引导（「不再提醒」）。 */
  dismissStorageHint(): Promise<void>;
  /** 整应用重启（数据目录迁移后的归零动作：锚点分散在 Electron 三处闭包）。 */
  relaunchApp(): Promise<void>;
  restartService(): Promise<void>;
  /** 原生目录选择；用户取消返回 null。 */
  pickFolder(): Promise<string | null>;
  /** 原生视频文件选择；用户取消返回 null。 */
  pickVideoFile(): Promise<string | null>;
  pickAudioFile(): Promise<string | null>;
  /** 原生多选音频文件（BGM 批量导入）；用户取消返回空数组。 */
  pickAudioFiles(): Promise<string[]>;
  /** 保存文本内容到用户选定路径（原生保存框，默认文件名）；取消返回 null。 */
  saveTextFile(defaultName: string, content: string): Promise<string | null>;
  /** 保存 JSON 备份到用户选定路径（.json 过滤器）；取消返回 null。 */
  saveJsonFile(defaultName: string, content: string): Promise<string | null>;
  /** 选择并读取一个 JSON 文件（设置备份导入）；取消返回 null，读取失败 reject。 */
  pickJsonFile(): Promise<{ readonly path: string; readonly content: string } | null>;
  /** 在系统文件管理器中定位文件；路径不存在时 ok=false 带原因（按钮不装死）。 */
  revealInFolder(path: string): Promise<RevealResult>;
  /** 复制文件到指定目录（成品库批量「复制到…」）；同名不覆盖，逐个报成败。 */
  copyFiles(files: readonly string[], destDir: string): Promise<CopyFilesResult>;
  /** 自定义标题栏窗口控制（frame:false）。 */
  windowControl(action: 'minimize' | 'maximize-toggle' | 'close'): Promise<void>;
  onServiceEvent(callback: (event: ServiceEvent) => void): () => void;
}

/** shell:reveal 的结果：定位失败要有原因原文，不做无声按钮。 */
export interface RevealResult {
  readonly ok: boolean;
  readonly reason?: string;
}

/** shell:copyFiles 的结果：逐文件成败，失败带原因原文。 */
export interface CopyFilesResult {
  readonly copied: readonly string[];
  readonly failed: readonly { readonly path: string; readonly reason: string }[];
}

/** 本地数据目录（主进程 dataDir 锚点 + 服务端 _SUBDIRS 同名约定）。 */
export interface DataPaths {
  readonly root: string;
  readonly outputs: string;
  readonly models: string;
  readonly logs: string;
  /** 已删除成片的暂存目录（<root>/.trash/<日期>/，§3.4 危险操作规矩）。 */
  readonly trash: string;
}

/** 数据目录存储画像：当前目录、子目录占用、目标候选盘剩余（存储迁移卡数据面）。 */
export interface StorageInfo {
  /** 当前生效数据目录（自定义配置或默认 userData/data）。 */
  readonly dataDir: string;
  /** 未配置自定义时的默认目录（迁移的典型源）。 */
  readonly defaultDataDir: string;
  /** 是否用户自定义（app-config.json 配置生效中）。 */
  readonly customized: boolean;
  /** 是否打包发行版（false=开发态；影响迁移成功后能否自动重启）。 */
  readonly packaged: boolean;
  /** 当前是否允许在界面迁移数据目录（被环境变量锁定等场景为 false）。 */
  readonly migrationAvailable: boolean;
  /** 不可迁移时面向用户的原因；可迁移时缺省。 */
  readonly unavailableReason?: string;
  /** 各子目录字节数（models/runtimes/outputs/bgm/covers/cache/logs…在则计）。 */
  readonly usage: readonly { readonly name: string; readonly bytes: number }[];
  /** 当前目录所在盘剩余字节（预检与引导共用）。 */
  readonly freeBytes: number;
  /** C 盘空间告警（首启引导）：目录在 C 盘且剩余 < 20GB 且未配置自定义目录。 */
  readonly lowDiskHint: boolean;
}

/** 数据目录迁移结果：失败 ok=false + 人话原因；成功带旧目录备份名。 */
export interface MigrationResult {
  readonly ok: boolean;
  readonly reason?: string;
  /** 成功后旧目录改名（.bak-日期，不自动删，用户确认后自行清理）。 */
  readonly backupDir?: string;
}

export const METHOD_NAMES = [
  'system.ping',
  'system.health',
  'system.recheck',
  'system.shutdown',
  'project.create',
  'project.list',
  'project.get',
  'project.delete',
  'project.rename',
  'project.update_settings',
  'project.duplicate',
  'project.scan_episodes',
  'project.dashboard_summary',
  'project.ensure_covers',
  'project.reorder_episodes',
  'project.overview',
  'project.overview_narrative',
  'project.overview_storylines',
  'project.set_voice',
  'analysis.update_asr',
  'analysis.speaker_mapping',
  'analysis.rebuild_speakers',
  'analysis.story_bible',
  'analysis.rebuild_story_bible',
  'analysis.story_understanding',
  'analysis.rebuild_story_understanding',
  'analysis.export_story_understanding',
  'analysis.resync_semantic',
  'analysis.speaker_alias_table',
  'analysis.speaker_rename_preview',
  'analysis.speaker_rename_apply',
  'analysis.character_suggestions',
  'analysis.character_resolve',
  'analysis.character_resolve_ai',
  'analysis.character_adopt',
  'analysis.character_dismiss',
  'analysis.start',
  'analysis.status',
  'analysis.cancel',
  'analysis.results',
  'analysis.episodes',
  'analysis.episode_detail',
  'analysis.export_transcripts',
  'narration.plan_variants',
  'narration.draft_audio',
  'narration.recommend_modes',
  'narration.llm_traces',
  'narration.plan_trace',
  'narration.get_plan',
  'narration.list_plans',
  'narration.pending_review',
  'narration.list_styles',
  'export.submit',
  'export.quick_cut',
  'export.auto_batch',
  'production_chain.start',
  'production_chain.get',
  'production_chain.list',
  'production_chain.pause',
  'production_chain.resume',
  'production_chain.cancel',
  'export.retry',
  'export.list',
  'export.list_works',
  'export.ensure_covers',
  'export.platform_covers',
  'export.delete',
  'export.selfcheck',
  'export.set_publish_data',
  'export.import_settlement_csv',
  'export.publish_report',
  'export.ab_report',
  'export.performance_hint',
  'models.llama_status',
  'models.llama_install',
  'models.audiocpp_status',
  'models.audiocpp_install',
  'models.runtime_import_local',
  'bgm.generate',
  'bgm.import',
  'bgm.rescan',
  'bgm.library',
  'bgm.runtime_status',
  'narration.generate_titles',
  'narration.update_titles',
  'narration.publish_pack',
  'narration.set_cta',
  'export.get',
  'jobs.list',
  'jobs.get',
  'jobs.cancel',
  'jobs.clear_finished',
  'subtitle.list_presets',
  'subtitle.safe_zone',
  'models.list',
  'models.download',
  'models.clean_residue',
  'models.clean_orphan',
  'models.orphan_list',
  'models.verify',
  'models.import_inspect',
  'models.import_commit',
  'models.import_records',
  'models.import_forget',
  'models.delete',
  'engines.selftest',
  'engines.selftest_results',
  'engine_configs.list',
  'engine_configs.create',
  'engine_configs.update',
  'engine_configs.delete',
  'engine_configs.enable',
  'engine_configs.test',
  'engine_configs.models',
  'settings.get',
  'settings.update',
  'tts.preview',
  'tts.clean_reference',
  'tts.auto_voice',
  'voice.list',
  'voice.create',
  'voice.import',
  'voice.update',
  'voice.archive',
  'voice.extract_from_project',
  'voice.project_state',
  'prompts.list',
  'prompts.save',
  'prompts.reset',
  'modes.meta.list',
  'modes.meta.update',
  'modes.meta.reset',
  'modes.template.create',
  'modes.template.update',
  'modes.template.archive',
  'modes.template.apply',
  'modes.template.reset_global',
  'modes.template.duplicate',
  'modes.template.export',
  'modes.template.import',
  'modes.template.from_plan',
  'modes.template.validate',
  'tools.extract_start',
  'tools.get_result',
  'tools.asr_start',
  'tools.rewrite',
  'tools.tts',
  'tools.usage',
  'tools.cleanup',
] as const;

export const NOTIFICATION_NAMES = [
  'progress.update',
  'log.append',
  'jobs.changed',
  'jobs.cleared',
  'models.download_progress',
  'models.sizes_ready',
  'production_chain.changed',
] as const;

export const PROTOCOL_VERSION = 1;

/** ---- prompts 命名空间（可编辑 LLM 提示词） ---- */

export interface PromptInfo {
  readonly key: string;
  readonly title: string;
  readonly description: string;
  /** 代码内置默认（重置后的值） */
  readonly default: string;
  /** 当前生效值（覆盖或默认） */
  readonly current: string;
  readonly overridden: boolean;
  /** 链路阶段（左栏分组依据）；老服务不返回时缺省，前端落「其他」 */
  readonly stage?: PromptStage;
}

/** 提示词链路阶段：与 `llm_prompts.STAGES` 同序，组序由服务端顺序给出。 */
export type PromptStage = 'analysis' | 'angles' | 'writing' | 'publish' | 'review';

export interface PromptsListResult {
  readonly prompts: PromptInfo[];
}

/** ---- modes 命名空间（模式卡元数据，0.2.9 A/C 批） ---- */

/** 模式卡合并视图：默认值在服务端代码，settings 只存改过的卡。 */
export interface ModeCardMeta {
  readonly mode: string;
  readonly label: string;
  /** 卡片副标题（它替用户解决什么）；空串=该卡不放副标题。 */
  readonly desc: string;
  /** 该模式自动生成的内容：文案/配音（纯剪辑类两者皆无）。 */
  readonly needs: readonly ('copy' | 'voice')[];
  /** 交付物形态轴是否生效（长剧情为 false；纯原片 2026-12-23 起已接回；与服务端同源派生）。 */
  readonly task_scoped: boolean;
  /** 软下架：不进选择网格与推荐，历史方案照常渲染出片。 */
  readonly hidden: boolean;
  /** 网格排序（默认=内置顺序）；变体卡与基础卡同序、紧跟其后。 */
  readonly order: number;
  /** 该卡是否有用户覆盖（「已改」徽章依据）；自定义预设恒为 true。 */
  readonly overridden: boolean;
  /** 该预设绑定的出片参数（内置与自定义对称）；空表=跟随全局默认。 */
  readonly params: Readonly<Record<string, string>>;
  /** 该预设的交付形态默认（内置与自定义对称）；空=不预设。 */
  readonly promo_tasks: readonly PromoTask[];
  /** 自定义预设的基础模式；内置卡为 null。 */
  readonly template_of: string | null;
  /** 模板来源：builtin=出厂内置（含内置模板卡），user=用户模板/导入模板。 */
  readonly source?: 'builtin' | 'user';
}

export interface ModesMetaListResult {
  readonly modes: readonly ModeCardMeta[];
  /** 全部用户模板（含已归档）：向导的编辑数据源。 */
  readonly templates: readonly ModeTemplateView[];
  /** 能带变体的基础模式及其可覆盖的 brief 卡键。 */
  readonly template_bases: readonly TemplateBaseInfo[];
  /** 模板导出/导入 schema 版本。 */
  readonly schema_version?: number;
  /** 全部出厂内置模板（8 张身份模板 + 内置模板卡）。 */
  readonly builtin_templates?: readonly ModeTemplateView[];
}

/** 一条变体的编辑视图：现值 + 该基础模式每张可覆盖卡的出厂文本。 */
export interface ModeTemplateView {
  /** 模板 id（服务端发号：`v_` + 8 位十六进制）。 */
  readonly mode: string;
  /** 基础模式（引擎身份）：模板复用它的编排器。 */
  readonly base: string;
  readonly label: string;
  readonly desc: string;
  /** 槽位文案覆盖：键=提示词登记表的 `brief.*` 卡，值=用户改后的全文。 */
  readonly briefs: Readonly<Record<string, string>>;
  /** 出片参数覆盖：键=可打包的真实设置键（白名单），值=字符串形式的配置值。 */
  readonly params: Readonly<Record<string, string>>;
  /** 交付形态默认（套用/选中本预设时推荐的形态）；空=不预设。 */
  readonly promo_tasks: readonly PromoTask[];
  /** 该基础模式每张可覆盖卡与各自的出厂文本（「没改过」显示的就是它）。 */
  readonly brief_defaults: Readonly<Record<string, string>>;
  /** 已归档：不可选，历史方案照常按名渲染。 */
  readonly archived: boolean;
  /** 模板来源：builtin=出厂内置，user=用户模板/导入模板。 */
  readonly source?: 'builtin' | 'user';
  /** 模板版本：每次保存递增，供方案快照锚定。 */
  readonly version?: number;
  /** 结构化策略覆盖（当前为 narration.cost.* 成本参数白名单）。 */
  readonly policy?: Readonly<Record<string, string>>;
  /** 结构化质量覆盖：钩子阈值与 L2 劝告开关；L0/L1 不可关闭。 */
  readonly quality?: {
    readonly hook_min_power?: number;
    readonly advisory_off?: readonly string[];
  };
}

/** 能带变体的基础模式，及其变体可覆盖的 brief 卡（= 这个模式真的会读的那几张）。 */
export interface TemplateBaseInfo {
  readonly mode: string;
  readonly brief_keys: readonly string[];
  /** 每张可覆盖卡的出厂文本。 */
  readonly brief_defaults: Readonly<Record<string, string>>;
  /** 每张可覆盖卡的卡名（与提示词两栏里同一张卡同名）。 */
  readonly brief_titles: Readonly<Record<string, string>>;
  /** 该基础模式可覆盖的策略成本键。 */
  readonly cost_keys?: readonly string[];
  /** 成本键默认值。 */
  readonly cost_defaults?: Readonly<Record<string, string>>;
  /** 该基础模式 L2 劝告规则 id（模板可关闭；L0/L1 不可关闭）。 */
  readonly l2_rules?: readonly string[];
}

/** 造一张出片模板：基础模式 + 至少一项（提示词覆盖或出片参数）区别于基础模式。 */
export interface ModesTemplateCreateParams {
  readonly base: string;
  readonly label: string;
  readonly desc?: string;
  readonly briefs?: Readonly<Record<string, string>>;
  readonly params?: Readonly<Record<string, string>>;
  readonly promo_tasks?: readonly PromoTask[];
  readonly policy?: Readonly<Record<string, string>>;
  readonly quality?: {
    readonly hook_min_power?: number;
    readonly advisory_off?: readonly string[];
  };
}

export interface ModesTemplateCreatedResult {
  readonly ok: boolean;
  /** 服务端发的新卡 id。 */
  readonly mode: string;
}

/** 改变体：缺省字段不动；提示词与出片参数合计至少留一项。 */
export interface ModesTemplateUpdateParams {
  readonly mode: string;
  readonly label?: string;
  readonly desc?: string;
  readonly briefs?: Readonly<Record<string, string>>;
  readonly params?: Readonly<Record<string, string>>;
  readonly promo_tasks?: readonly PromoTask[];
  readonly policy?: Readonly<Record<string, string>>;
  readonly quality?: {
    readonly hook_min_power?: number;
    readonly advisory_off?: readonly string[];
  };
}

/** 归档/恢复一条变体（软下架）。 */
export interface ModesTemplateArchiveParams {
  readonly mode: string;
  /** 缺省 true=归档；false=恢复。 */
  readonly archived?: boolean;
}

/** 套用一张出片模板：把它带的出片参数写进全局配置（Path①，可经 reset_global 回退）。 */
export interface ModesTemplateApplyParams {
  readonly mode: string;
}

/** 套用回执：列出实际写进全局的配置键，供改动预览。 */
export interface TemplateAppliedResult {
  readonly ok: boolean;
  readonly applied: readonly string[];
}

/** 恢复出厂回执：列出被回填或删除的全局配置键。 */
export interface TemplateResetResult {
  readonly ok: boolean;
  readonly restored: readonly string[];
}

/** 复制一张模板为新用户模板：label 必须全表唯一。 */
export interface ModesTemplateDuplicateParams {
  readonly mode: string;
  readonly label: string;
  readonly desc?: string;
}

/** 导出一张模板：版本化 schema + 模板字段（与导入共用形状）。 */
export interface ModesTemplateExportResult {
  readonly schema_version: number;
  readonly template: {
    readonly id: string;
    readonly base: string;
    readonly label: string;
    readonly desc: string;
    readonly briefs: Readonly<Record<string, string>>;
    readonly params: Readonly<Record<string, string>>;
    readonly promo_tasks: readonly PromoTask[];
    readonly version: number;
    readonly source: 'builtin' | 'user';
  };
}

/** 导入一张模板 JSON：字段走同一 schema 清洗与校验。 */
export interface ModesTemplateImportParams {
  readonly template: Readonly<Record<string, unknown>>;
}

/** 把一条已有方案的模板快照另存为新的用户模板。 */
export interface ModesTemplateFromPlanParams {
  readonly plan_id: string;
  readonly label: string;
  readonly desc?: string;
}

/** 保存前干跑校验模板字段：不写库，返回清洗后模板与问题列表。 */
export interface ModesTemplateValidateParams {
  readonly template: Readonly<Record<string, unknown>>;
  readonly mode?: string;
}

export interface ModesTemplateValidateResult {
  readonly ok: boolean;
  readonly problems: readonly string[];
  readonly template: Readonly<Record<string, unknown>> | null;
  readonly diff: Readonly<Record<string, unknown>>;
}

/** 单卡覆盖写入：缺省字段不动现覆盖，与默认同值的字段由服务端削平。 */
export interface ModesMetaUpdateParams {
  readonly mode: string;
  readonly label?: string;
  readonly desc?: string;
  readonly hidden?: boolean;
  readonly order?: number;
  readonly params?: Readonly<Record<string, string>>;
  readonly promo_tasks?: readonly PromoTask[];
}

/** 配乐域（bgm）：ACE-Step 本地 BGM 生成 + 曲库。 */

/** 五情绪键（与曲库子目录/选曲情绪同一分类法）。 */
export type BgmEmotion = 'default' | 'anger' | 'triumph' | 'suspense' | 'sadness';

export interface BgmGenerateRequest {
  readonly emotions: readonly BgmEmotion[];
  readonly per_emotion?: number;
  readonly duration_s?: 120 | 180;
  readonly caption?: string;
  readonly precision?: 'q8' | 'bf16';
}

export interface BgmGroup {
  readonly emotion: string;
  readonly count: number;
  readonly total_s: number;
}

export interface BgmTrackRow {
  readonly id: string;
  readonly file_path: string;
  readonly emotion: string;
  readonly duration_s: number;
  readonly bpm?: number | null;
  readonly license: string;
  readonly attribution: string;
  readonly source_url: string;
  readonly added_at: number;
}

export interface BgmLibrary {
  readonly groups: readonly BgmGroup[];
  readonly tracks: readonly BgmTrackRow[];
}

export interface BgmRescanResult {
  readonly tracks: number;
  readonly skipped?: ReadonlyArray<{ readonly file: string; readonly reason: string }>;
}

export interface BgmImportRequest {
  /** 音频文件或文件夹的绝对路径（文件夹递归收集）。 */
  readonly paths: readonly string[];
  readonly emotion: BgmEmotion;
}

export interface BgmImportedTrack {
  readonly file: string;
  readonly name: string;
  readonly duration_s: number;
  readonly bpm?: number | null;
}

export interface BgmImportSkipped {
  readonly source: string;
  readonly reason: string;
}

export interface BgmImportResult {
  readonly emotion: BgmEmotion;
  readonly total: number;
  readonly imported: readonly BgmImportedTrack[];
  readonly skipped: readonly BgmImportSkipped[];
}

export interface BgmRuntimeStatus {
  readonly installed: boolean;
  readonly dir: string;
  readonly torch_variant: string;
}
