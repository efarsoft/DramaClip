"""RPC 核心入参模型：只在边界校验，不参与业务逻辑。

project/jobs 先行试点；未登记的方法仍透传。模型严格拒绝类型漂移，project 域按
schema 当前口径保留开放字段，jobs 域按 additionalProperties=false 拒绝多余字段。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _WireModel(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)


class EmptyOpenParams(_WireModel):
    """project.list / dashboard_summary / ensure_covers：schema 未声明禁止额外字段。"""


class EmptyClosedParams(_WireModel):
    """jobs.clear_finished：schema 明确 additionalProperties=false。"""

    model_config = ConfigDict(extra="forbid", strict=True)


class JobsListParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    limit: int = Field(default=50, ge=1, le=200)
    active_only: bool = False


class JobIdParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    job_id: str


class ProjectIdParams(_WireModel):
    project_id: str


class ProjectCreateParams(_WireModel):
    name: str
    source_path: str


class ProjectRenameParams(ProjectIdParams):
    name: str


class ProjectUpdateSettingsParams(ProjectIdParams):
    settings: dict[str, Any]


class ProjectReorderEpisodesParams(ProjectIdParams):
    episode_ids: list[str]


class SetCtaParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    plan_id: str
    cta_id: str | None


class ModesMetaUpdateParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str
    label: str | None = Field(default=None, min_length=1, max_length=20)
    desc: str | None = Field(default=None, max_length=60)
    hidden: bool | None = None
    order: int | None = Field(default=None, ge=0)
    params: dict[str, str] | None = None
    promo_tasks: list[str] | None = None


class ModesMetaResetParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str


class ModesTemplateCreateParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    base: str
    label: str = Field(min_length=1, max_length=20)
    desc: str = Field(default="", max_length=60)
    # 合并后 briefs 与 params 都可选，但「至少改一项」是业务判据（不是形状判据），
    # 放在 engines 的 _require_differs——边界只保证类型，跨字段约束属业务。
    briefs: dict[str, str] = Field(default_factory=dict)
    params: dict[str, str] = Field(default_factory=dict)
    promo_tasks: list[str] = Field(default_factory=list)
    policy: dict[str, str] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)


class ModesTemplateUpdateParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str
    label: str | None = Field(default=None, min_length=1, max_length=20)
    desc: str | None = Field(default=None, max_length=60)
    briefs: dict[str, str] | None = None
    params: dict[str, str] | None = None
    promo_tasks: list[str] | None = None
    policy: dict[str, str] | None = None
    quality: dict[str, Any] | None = None


class ModesTemplateArchiveParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str
    archived: bool = True


class ModesTemplateApplyParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str


class ModesTemplateDuplicateParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str
    label: str = Field(min_length=1, max_length=20)
    desc: str | None = Field(default=None, max_length=60)


class ModesTemplateExportParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: str


class ModesTemplateImportParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    template: dict[str, Any]


class ModesTemplateFromPlanParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    plan_id: str
    label: str = Field(min_length=1, max_length=20)
    desc: str | None = Field(default=None, max_length=60)


class ModesTemplateValidateParams(_WireModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    template: dict[str, Any]
    mode: str | None = None


class EngineConfigModelsParams(_WireModel):
    """拉取云端模型候选；编辑态允许只传 id，由服务端回填已存密钥。"""

    domain: str
    id: str | None = None
    base_url: str = ""
    api_key: str = ""


REQUEST_MODELS: dict[str, type[BaseModel]] = {
    "jobs.list": JobsListParams,
    "jobs.get": JobIdParams,
    "jobs.cancel": JobIdParams,
    "jobs.clear_finished": EmptyClosedParams,
    "project.create": ProjectCreateParams,
    "project.list": EmptyOpenParams,
    "project.get": ProjectIdParams,
    "project.delete": ProjectIdParams,
    "project.rename": ProjectRenameParams,
    "project.update_settings": ProjectUpdateSettingsParams,
    "project.duplicate": ProjectIdParams,
    "project.dashboard_summary": EmptyOpenParams,
    "project.scan_episodes": ProjectIdParams,
    "project.ensure_covers": EmptyOpenParams,
    "project.reorder_episodes": ProjectReorderEpisodesParams,
    "engine_configs.models": EngineConfigModelsParams,
    "narration.set_cta": SetCtaParams,
    "modes.meta.list": EmptyOpenParams,
    "modes.meta.update": ModesMetaUpdateParams,
    "modes.meta.reset": ModesMetaResetParams,
    "modes.template.create": ModesTemplateCreateParams,
    "modes.template.update": ModesTemplateUpdateParams,
    "modes.template.archive": ModesTemplateArchiveParams,
    "modes.template.apply": ModesTemplateApplyParams,
    "modes.template.reset_global": EmptyClosedParams,
    "modes.template.duplicate": ModesTemplateDuplicateParams,
    "modes.template.export": ModesTemplateExportParams,
    "modes.template.import": ModesTemplateImportParams,
    "modes.template.from_plan": ModesTemplateFromPlanParams,
    "modes.template.validate": ModesTemplateValidateParams,
    "tools.usage": EmptyClosedParams,
    "tools.cleanup": EmptyClosedParams,
    # 故事理解：三个方法入参均为项目 id。
    "analysis.story_understanding": ProjectIdParams,
    "analysis.rebuild_story_understanding": ProjectIdParams,
    "analysis.export_story_understanding": ProjectIdParams,
    # 回流建议：入参同为项目 id。
    "export.performance_hint": ProjectIdParams,
}
