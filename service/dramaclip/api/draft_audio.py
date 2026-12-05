"""`narration.draft_audio`：方案草稿配音（快引擎即时出音）。

协议书（`protocol/schemas/narration.json`）：入参 `plan_id` 必填，`narration_ids`
可选（只做这几段，单句试听用），`engine` 可选（临时指定草稿引擎，不落设置）。
返回值只给「能播的绝对路径 + 实测秒数 + 实际引擎/音色」——草稿音的用途是判断
文案与节奏，不是成片资产；音色不是克隆音色这件事必须在回执里写明，不能让人
以为听到的就是出片音。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines.narration import draft as draft_engine
from dramaclip.engines.narration.models import PlanData
from dramaclip.flows.plan_runner import _effective_settings
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.transport.rpc import RpcDomainError

_ERR_PLAN_NOT_FOUND = -32304
_ERR_TTS_SYNTH = -32321

DRAFT_DIR = "draft-tts"


def _plan_payload(raw: Any) -> Any:
    """plan_data 有的仓层已解码成 dict、有的还是 JSON 串：两种都收。"""
    return json.loads(raw) if isinstance(raw, str) else raw


def draft_audio(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """按方案出草稿音；失败原因是逐因带出的字符串，不做「换个引擎再说」。"""
    plan_id = str(params.get("plan_id", "")).strip()
    if plan_id == "":
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, "缺少方案 id（plan_id）")
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    plan = PlanData.model_validate(_plan_payload(row["plan_data"]))
    if not plan.narration_texts:
        return {"engine": "", "items": [], "total_s": 0.0}
    settings = _effective_settings(context, str(row.get("project_id") or ""))
    override = str(params.get("engine") or "").strip()
    if override:
        settings = {**settings, draft_engine.DRAFT_ENGINE_SETTING: override}
    raw_ids = params.get("narration_ids")
    only_ids = (
        [str(item) for item in raw_ids] if isinstance(raw_ids, list) and raw_ids else None
    )
    try:
        return draft_engine.synthesize_draft_audio(
            plan,
            settings,
            context.work_dir / DRAFT_DIR,
            context.data_dir / "models",
            data_dir=context.data_dir,
            log=context.notifier.log,
            only_ids=only_ids,
        )
    except RuntimeError as exc:
        raise RpcDomainError(_ERR_TTS_SYNTH, str(exc)) from exc
