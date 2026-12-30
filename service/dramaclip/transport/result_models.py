"""RPC 核心出参模型：只在校验边界用，不参与业务序列化。

字段对齐 ``protocol/schemas``；``extra="allow"`` 保留协议里的开放字段，
``strict=True`` 防止把 ``"1"`` 悄悄转成 ``1``。只列稳定核心域，迁移期
先覆盖项目/任务/模型/导出/健康五个读接口，再逐步纳入高风险写接口和任务状态接口。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

_STRICT_OPEN = ConfigDict(extra="allow", strict=True)


class _WireModel(BaseModel):
    model_config = _STRICT_OPEN


class Project(_WireModel):
    id: str
    name: str
    source_path: str
    status: str
    created_at: int
    episode_count: int
    analyzed_count: int | None = None
    plan_count: int | None = None
    analyzed_at: int | None = None
    last_episode_at: int | None = None
    latest_plan_at: int | None = None
    cover_path: str | None = None
    settings: dict[str, Any] | None = None


class Episode(_WireModel):
    id: str
    episode_number: int
    name: str
    source_path: str
    status: str
    duration: float | int | None = None
    cover_path: str | None = None
    has_audio: bool | None = None


class ProjectListResult(RootModel[list[Project]]):
    """project.list 的顶层数组。"""


class ProjectGetResult(_WireModel):
    project: Project
    episodes: list[Episode]


class JobInfo(_WireModel):
    id: str
    type: str
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    progress: float | int
    created_at: int
    updated_at: int
    ref_id: str | None = None
    label: str | None = None
    error: str | None = None
    compute: list[dict[str, Any]] | None = None


class JobsListResult(_WireModel):
    jobs: list[JobInfo]
    server_time_ms: int


class JobsGetResult(_WireModel):
    job: JobInfo


class JobsCancelResult(_WireModel):
    job_id: str
    cancelling: bool
    reason: str | None = None


class JobsClearFinishedResult(_WireModel):
    deleted: int


class ToolsUsageResult(_WireModel):
    bytes: int
    job_dirs: int
    capacity_bytes: int
    over_capacity: bool


class ToolsCleanupResult(_WireModel):
    removed: int
    freed_bytes: int
    remaining_bytes: int
    capacity_bytes: int
    over_capacity: bool


class EngineConfigModelOption(_WireModel):
    id: str
    name: str | None = None
    capabilities: list[str] | None = None


class EngineConfigModelsResult(_WireModel):
    ok: bool
    models: list[EngineConfigModelOption]
    error: str | None = None


class AnalysisEpisodeStatus(_WireModel):
    episode_id: str
    status: str


class AnalysisStatusResult(_WireModel):
    job_id: str
    status: str
    progress: float | int
    message: str | None = None
    error: str | None = None
    episodes: list[AnalysisEpisodeStatus] | None = None


class AsrSegmentWire(_WireModel):
    start: float | int
    end: float | int
    text: str
    speaker: str | None = None
    emotion: str | None = None


class EpisodeCastMemberWire(_WireModel):
    """本集人物表的 wire 形状（`speaker_identity_flow` 落库 → `episode_detail` 下发）。

    `name` 允许 None：证据不够只给集内标签（宁可少猜不可乱猜）。字段名与
    `protocol/schemas/analysis.json` 的 `EpisodeCastMember` 逐字对应；此前这个
    字段完全没进模型，靠 `extra="allow"` 静默放行（2026-12-09 审查 §4-P1-1）。
    """

    label: str
    name: str | None = None
    segments: int
    sample: str


class HighlightWire(_WireModel):
    start: float | int
    end: float | int
    score: float | int
    reason: str | None = None


class ConflictScoreWire(_WireModel):
    scene_index: int
    start: float | int
    end: float | int
    score: int
    reason: str | None = None


class EpisodeAnalysisSummary(_WireModel):
    episode_id: str
    episode_number: int
    status: str
    asr_segment_count: int
    scene_count: int
    highlight_count: int
    genre: str | None = None
    error: str | None = None
    clipping: bool | None = None
    peak_dbfs: float | int | None = None


class AnalysisResultsResult(_WireModel):
    episodes: list[EpisodeAnalysisSummary]
    asr_segments: dict[str, list[AsrSegmentWire]] | None = None
    highlights: dict[str, list[HighlightWire]] | None = None
    conflict_scores: dict[str, list[ConflictScoreWire]] | None = None
    visual_tracks: dict[str, dict[str, Any]] | None = None


class AnalysisEpisodesResult(_WireModel):
    episodes: list[EpisodeAnalysisSummary]


class AnalysisEpisodeDetailResult(_WireModel):
    episode_id: str
    asr_segments: list[AsrSegmentWire]
    highlights: list[HighlightWire]
    conflict_scores: list[ConflictScoreWire]
    visual_track: dict[str, Any] | None = None
    characters: list[EpisodeCastMemberWire] = []


class AnalysisExportTranscriptsResult(_WireModel):
    ok: bool
    dir: str
    txt_path: str
    files: list[str]
    exported: int
    skipped: int


class SpeakerMappingResult(_WireModel):
    mapping: dict[str, str]


class StoryBibleResult(_WireModel):
    """剧集档案读出：没有档案也是合法结果（present=False），过期由 stale 说明。"""

    present: bool
    stale: bool | None = None
    model: str | None = None
    created_at: int | None = None
    payload: dict[str, Any] | None = None


class StoryUnderstandingResult(_WireModel):
    """故事理解读出：没有时也是合法结果（present=False），过期由 stale 说明。"""

    present: bool
    stale: bool | None = None
    model: str | None = None
    created_at: int | None = None
    payload: dict[str, Any] | None = None


class StoryUnderstandingExportResult(_WireModel):
    """故事理解导出回执：报告目录 + MD/JSON 两个落盘路径。"""

    ok: bool
    dir: str
    md_path: str
    json_path: str


class ModelInfo(_WireModel):
    model_id: str
    kind: str
    engine: str
    repo_id: str
    name: str
    required: bool
    status: str
    notes: str | None = None
    path: str | None = None
    size_label: str | None = None
    size_bytes: int | None = None
    tier: str | None = None
    speed: int | None = None
    quality: int | None = None
    desc: str | None = None
    sources: list[dict[str, Any]] | None = None
    engine_ready: bool | None = None
    selftest_supported: bool | None = None
    imported: dict[str, Any] | None = None
    cloud: bool | None = None


class ModelsListResult(RootModel[list[ModelInfo]]):
    """models.list 的顶层数组。"""


class ExportJob(_WireModel):
    id: str
    project_id: str
    status: str
    progress: float | int
    created_at: int
    plan_id: str | None = None
    narration_mode: str | None = None
    output_path: str | None = None
    duration_s: float | int | None = None
    size_bytes: int | None = None
    error: str | None = None
    completed_at: int | None = None
    narration_plan_id: str | None = None
    selfcheck: dict[str, Any] | None = None
    selfcheck_state: str | None = None
    compute: list[dict[str, Any]] | None = None
    degraded_notes: list[dict[str, Any]] | None = None
    publish_data: dict[str, Any] | None = None


class ExportListResult(RootModel[list[ExportJob]]):
    """export.list 的顶层数组。"""


class WorkItem(_WireModel):
    """作品库行：跨项目已完成成片，附项目名与方案追溯字段。"""

    id: str
    project_id: str
    project_name: str
    output_path: str
    narration_mode: str | None = None
    duration_s: float | int | None = None
    size_bytes: int | None = None
    completed_at: int | None = None
    cover_path: str | None = None
    narration_plan_id: str | None = None
    selfcheck: dict[str, Any] | None = None
    selfcheck_state: str | None = None
    publish_data: dict[str, Any] | None = None
    angle: str | None = None
    episode_ids: list[str] | None = None


class ExportWorksResult(RootModel[list[WorkItem]]):
    """export.list_works 的顶层数组。"""


class NarrationPlanWire(_WireModel):
    id: str
    project_id: str
    narration_mode: str
    status: str
    created_at: int
    episode_ids: list[str] | None = None
    plan_data: dict[str, Any] | None = None
    angle: str | None = None
    angle_reason: str | None = None
    variant_index: int | None = None
    overlap_max: float | int | None = None
    batch_id: str | None = None
    publish_meta: dict[str, Any] | None = None


class NarrationPlanListResult(RootModel[list[NarrationPlanWire]]):
    """narration.list_plans 的顶层数组。"""


class PlanCostWire(_WireModel):
    copy_llm_calls: int
    tts_calls: int


class PlanDetailResult(_WireModel):
    plan: NarrationPlanWire
    cost: PlanCostWire


class PlanVariantsResult(_WireModel):
    job_id: str
    k: int
    batch_id: str


class ModeRecommendationWire(_WireModel):
    mode: str
    reason: str


class RecommendModesResult(_WireModel):
    modes: list[ModeRecommendationWire]


class TitleCandidateWire(_WireModel):
    text: str
    selected: bool | None = None


class TitlesResult(_WireModel):
    titles: list[TitleCandidateWire]
    caption: str | None = None
    tags: list[str] | None = None


class UpdateTitlesResult(_WireModel):
    titles: list[TitleCandidateWire]


class CtaOptionWire(_WireModel):
    id: str
    label: str


class PublishPackResult(_WireModel):
    title: str
    caption: str | None = None
    tags: list[str]
    cta_id: str | None
    cta_line: str | None
    cta_options: list[CtaOptionWire]
    platforms: dict[str, dict[str, Any]]
    checklist: list[dict[str, Any]] | None = None


class SetCtaResult(_WireModel):
    ok: bool
    cta_id: str | None


class PendingReviewResult(_WireModel):
    """narration.pending_review：各剧最新批次里未进成片记录的方案条数。"""

    count: int


class LlmTraceItemWire(_WireModel):
    name: str
    size: int
    mtime: int


class LlmTracesResult(_WireModel):
    traces: list[LlmTraceItemWire]


class PlanTraceResult(_WireModel):
    name: str
    content: str


class StyleInfoWire(_WireModel):
    style_id: str
    name: str
    directives: str
    desc: str | None = None


class StyleListResult(RootModel[list[StyleInfoWire]]):
    """narration.list_styles 的顶层数组。"""


class JobAcceptedResult(_WireModel):
    """异步入口的稳定回执：只要 job_id，后续状态走 jobs.* 与通知流。"""

    job_id: str


class RuntimeImportResult(_WireModel):
    """本地离线包导入运行时的回执：落位目录 + 变体 + 版本 + 选择原因。"""

    dir: str
    variant: str
    tag: str
    variant_reason: str


class ExportSubmitEntry(_WireModel):
    """成功受理的一条方案。"""

    plan_id: str
    export_id: str
    job_id: str


class ExportSubmitRejected(_WireModel):
    """被受理守卫拒绝的一条方案及原因。"""

    plan_id: str
    reason: str
    # 稳定机器分类（见 api.export 的 REASON_*）；旧客户端/未知分支可能为空。
    reason_code: str | None = None


class ExportSubmitResult(_WireModel):
    """批量提交导出：成功与拒绝分列，不能假设一定全部成功。"""

    exports: list[ExportSubmitEntry]
    rejected: list[ExportSubmitRejected]


class QuickCutExportEntry(_WireModel):
    """一键出片受理的一条；deduped=True 表示复用了已在途的导出（未新建任务）。"""

    plan_id: str
    export_id: str
    job_id: str | None = None
    deduped: bool | None = None


class QuickCutRejected(_WireModel):
    """一键选片未受理的一条；advisories 是不拦截的软提醒（随原因一并带出）。"""

    plan_id: str
    reason: str
    reason_code: str | None = None
    advisories: list[str] | None = None


class QuickCutResult(_WireModel):
    """一键选优导出汇总：选中/已提交、因只出一条而跳过、逐条拒绝原因。"""

    selected: str | None = None
    exports: list[QuickCutExportEntry]
    skipped: list[str]
    rejected: list[QuickCutRejected]
    advisories: list[str] = []
    deduped: bool = False


class AutoBatchSummary(_WireModel):
    """自动批量导出计数；accepted 由 submitted + deduped 派生，网关层也会补。"""

    candidates: int = 0
    submitted: int = 0
    deduped: int = 0
    skipped: int = 0
    rejected: int = 0
    failed_transient: int = 0
    failed_fatal: int = 0


class AutoBatchExportEntry(_WireModel):
    """自动批次受理的一条；status=deduped 表示复用在途导出而非新建。"""

    plan_id: str
    export_id: str = ""
    job_id: str | None = None
    deduped: bool | None = None
    status: str | None = None
    warnings: list[str] = []


class AutoBatchItem(_WireModel):
    """跳过 / 拒绝条目。

    跳过是成本策略（duplicate_overlap、batch_limit、already_exported、
    chain_stopped），拒绝是内容守卫；advisories 仅标记，overlap 字段用于展示撞片率。
    """

    plan_id: str
    reason: str | None = None
    reason_code: str | None = None
    advisories: list[str] = []
    overlap_max: float | None = None
    matched: str | None = None


class AutoBatchFailure(_WireModel):
    """提交期异常；fatal=true 时编排已第一条即停并给出顶层 stop_reason。"""

    plan_id: str
    error: str = ""
    fatal: bool = False
    reason_code: str | None = None


class AutoBatchResult(_WireModel):
    """自动批量导出分组汇总，供无人值守链与桌面批次结果面板共用。"""

    exports: list[AutoBatchExportEntry]
    skipped: list[AutoBatchItem]
    rejected: list[AutoBatchItem]
    failures: list[AutoBatchFailure]
    summary: AutoBatchSummary
    stop_reason: str | None = None


class ProductionChain(_WireModel):
    """项目级无人值守自动链状态；settings/scope/totals/waiting 为服务端解析后的 JSON。"""

    id: str
    project_id: str
    trigger_source: str
    status: str
    stage: str = ""
    settings: dict[str, Any] = {}
    scope: dict[str, Any] = {}
    plan_batch_id: str | None = None
    export_batch_id: str | None = None
    totals: dict[str, Any] = {}
    waiting: list[dict[str, Any]] = []
    stop_reason: str = ""
    version: int = 0
    created_at: int
    updated_at: int
    finished_at: int | None = None


class ProductionChainListResult(_WireModel):
    chains: list[ProductionChain]


class ExportRetryResult(_WireModel):
    """重试导出：任务号 + 成片行号，两者都必须在。"""

    job_id: str
    export_id: str


class AnalysisCancelResult(_WireModel):
    """取消分析：不可中断/已终态也要如实回 cancelling=False 与原因。"""

    job_id: str
    cancelling: bool
    reason: str | None = None


class OkResult(_WireModel):
    """无负载写操作的成功回执。"""

    ok: bool


class ModeCardMeta(_WireModel):
    """模式卡合并视图（默认值 + settings 覆盖已套用）。"""

    mode: str
    label: str
    desc: str
    needs: list[str]
    task_scoped: bool
    hidden: bool
    order: int
    overridden: bool
    params: dict[str, str]
    promo_tasks: list[str]
    template_of: str | None
    source: str = "builtin"


class ModeTemplateView(_WireModel):
    """一条出片模板的编辑视图：现值 + 该基础模式每张白名单卡的出厂文本。"""

    mode: str
    base: str
    label: str
    desc: str
    briefs: dict[str, str]
    params: dict[str, str]
    promo_tasks: list[str]
    brief_defaults: dict[str, str]
    archived: bool
    version: int = 1
    source: str = "user"
    policy: dict[str, str] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)


class TemplateBaseInfo(_WireModel):
    """能带模板的基础模式：可覆盖 brief 卡、成本策略键与 L2 劝告规则清单。"""

    mode: str
    brief_keys: list[str]
    brief_defaults: dict[str, str]
    brief_titles: dict[str, str]
    cost_keys: list[str] = Field(default_factory=list)
    cost_defaults: dict[str, str] = Field(default_factory=dict)
    l2_rules: list[str] = Field(default_factory=list)


class ModesMetaListResult(_WireModel):
    modes: list[ModeCardMeta]
    templates: list[ModeTemplateView]
    template_bases: list[TemplateBaseInfo]
    schema_version: int = 1
    builtin_templates: list[ModeTemplateView] = Field(default_factory=list)


class TemplateCreatedResult(_WireModel):
    """建变体的回执：带服务端发的新卡 id，向导据此打开编辑态。"""

    ok: bool
    mode: str


class TemplateExportResult(_WireModel):
    """模板导出载荷：版本化 schema + 模板字段（与导入共用形状）。"""

    schema_version: int
    template: dict[str, Any]


class TemplateValidateResult(_WireModel):
    """保存前干跑回执：是否可保存、清洗后模板字段与差异摘要。"""

    ok: bool
    problems: list[str]
    template: dict[str, Any] | None
    diff: dict[str, Any] = Field(default_factory=dict)


class TemplateAppliedResult(_WireModel):
    """套用出片模板的回执：列出写进全局的键（Path①，据此弹改动预览/审计）。"""

    ok: bool
    applied: list[str]


class TemplateResetResult(_WireModel):
    """恢复出厂全局的回执：列出被回填或删除的键。"""

    ok: bool
    restored: list[str]


class SettingsUpdateResult(_WireModel):
    ok: bool
    updated: int


class HealthResult(_WireModel):
    status: str
    uptime_s: float | int
    ffmpeg_version: str
    gpu: Any | None = None
    gpu_info: Any | None = None
    vram_free_mb: float | int | None = None
    disk_free_gb: float | int | None = None
    ram_total_gb: float | int | None = None
    ram_free_gb: float | int | None = None
    models_ok: bool | None = None


class PerformanceHintBest(_WireModel):
    """回流建议里的一组（模式或母题）：中位完播与样本数。"""

    value: str
    label: str
    n: int
    median_retention_pct: float | int | None = None


class PerformanceHintResult(_WireModel):
    """本剧历史回流建议（export.performance_hint）：只读、只建议不调权。"""

    sufficient: bool
    samples: int
    min_samples: int
    best_mode: PerformanceHintBest | None = None
    best_arc: PerformanceHintBest | None = None
    lines: list[str]
    note: str


#: 核心读接口 → 校验模型。Router 启动时整表装载：不按命名空间散落在各 API 文件，
#: 避免每个注册点各写一行、也让「哪些方法有出参门禁」一眼可查。
RESULT_MODELS: dict[str, type[BaseModel]] = {
    "project.list": ProjectListResult,
    "project.get": ProjectGetResult,
    "jobs.list": JobsListResult,
    "jobs.get": JobsGetResult,
    "jobs.cancel": JobsCancelResult,
    "jobs.clear_finished": JobsClearFinishedResult,
    "analysis.status": AnalysisStatusResult,
    "analysis.start": JobAcceptedResult,
    "analysis.resync_semantic": JobAcceptedResult,
    "analysis.cancel": AnalysisCancelResult,
    "analysis.results": AnalysisResultsResult,
    "analysis.episodes": AnalysisEpisodesResult,
    "analysis.episode_detail": AnalysisEpisodeDetailResult,
    "analysis.export_transcripts": AnalysisExportTranscriptsResult,
    "analysis.speaker_mapping": SpeakerMappingResult,
    "analysis.story_bible": StoryBibleResult,
    "analysis.rebuild_story_bible": StoryBibleResult,
    "analysis.story_understanding": StoryUnderstandingResult,
    "analysis.rebuild_story_understanding": StoryUnderstandingResult,
    "analysis.export_story_understanding": StoryUnderstandingExportResult,
    "analysis.rebuild_speakers": JobAcceptedResult,
    "models.list": ModelsListResult,
    "models.download": JobAcceptedResult,
    "models.llama_install": JobAcceptedResult,
    "models.audiocpp_install": JobAcceptedResult,
    "models.runtime_import_local": RuntimeImportResult,
    "export.submit": ExportSubmitResult,
    "export.quick_cut": QuickCutResult,
    "export.auto_batch": AutoBatchResult,
    "production_chain.start": ProductionChain,
    "production_chain.get": ProductionChain,
    "production_chain.list": ProductionChainListResult,
    "production_chain.pause": ProductionChain,
    "production_chain.resume": ProductionChain,
    "production_chain.cancel": ProductionChain,
    "export.retry": ExportRetryResult,
    "export.list": ExportListResult,
    "export.get": ExportJob,
    "export.list_works": ExportWorksResult,
    "export.performance_hint": PerformanceHintResult,
    "narration.list_plans": NarrationPlanListResult,
    "narration.pending_review": PendingReviewResult,
    "narration.get_plan": PlanDetailResult,
    "narration.plan_variants": PlanVariantsResult,
    "narration.recommend_modes": RecommendModesResult,
    "narration.list_styles": StyleListResult,
    "narration.generate_titles": TitlesResult,
    "narration.update_titles": UpdateTitlesResult,
    "narration.publish_pack": PublishPackResult,
    "narration.set_cta": SetCtaResult,
    "narration.llm_traces": LlmTracesResult,
    "narration.plan_trace": PlanTraceResult,
    "project.delete": OkResult,
    "settings.update": SettingsUpdateResult,
    "engine_configs.models": EngineConfigModelsResult,
    "tools.extract_start": JobAcceptedResult,
    "tools.asr_start": JobAcceptedResult,
    "tools.usage": ToolsUsageResult,
    "tools.cleanup": ToolsCleanupResult,
    "system.health": HealthResult,
    "modes.meta.list": ModesMetaListResult,
    "modes.meta.update": OkResult,
    "modes.meta.reset": OkResult,
    "modes.template.create": TemplateCreatedResult,
    "modes.template.update": OkResult,
    "modes.template.archive": OkResult,
    "modes.template.apply": TemplateAppliedResult,
    "modes.template.reset_global": TemplateResetResult,
    "modes.template.duplicate": TemplateCreatedResult,
    "modes.template.export": TemplateExportResult,
    "modes.template.import": TemplateCreatedResult,
    "modes.template.from_plan": TemplateCreatedResult,
    "modes.template.validate": TemplateValidateResult,
}
