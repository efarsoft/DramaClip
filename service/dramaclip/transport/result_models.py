"""RPC 核心出参模型：只在校验边界用，不参与业务序列化。

字段对齐 ``protocol/schemas``；``extra="allow"`` 保留协议里的开放字段，
``strict=True`` 防止把 ``"1"`` 悄悄转成 ``1``。只列稳定核心域，迁移期
先覆盖项目/任务/模型/导出/健康五个读接口，再逐步纳入高风险写接口和任务状态接口。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, RootModel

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
    "models.list": ModelsListResult,
    "export.list": ExportListResult,
    "export.list_works": ExportWorksResult,
    "system.health": HealthResult,
}
