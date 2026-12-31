"""成片旁的发布物料边车：把逐平台发布包写成同名 `.publish.json`。

只读方案库快照（标题 / 文案 / 标签 / CTA / 发布前自查清单）再写一个同名 JSON，
供发布时直接取用。物料归档属于增强项：任何读写失败只记日志，不挡导出与链结算。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger("dramaclip.publish_archive")

SCHEMA = "dramaclip.publish_pack.v1"


def archive_pack(
    context: Any,
    *,
    export_id: str,
    plan_id: str,
    project_id: str,
    output_path: str,
) -> Path | None:
    """为一条成片写 `.publish.json`；任一环节失败返回 None。"""
    if not export_id or not plan_id or not output_path:
        return None
    try:
        from dramaclip.api import narration as narration_api

        pack = narration_api.publish_pack(context, {"plan_id": plan_id})
        payload = {
            "schema": SCHEMA,
            "export_id": export_id,
            "plan_id": plan_id,
            "project_id": project_id,
            **pack,
        }
        target = Path(output_path).with_suffix(".publish.json")
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001 - 增强项失败不挡成片交付
        _LOGGER.debug("归档发布物料失败 export_id=%s", export_id, exc_info=True)
        return None
    return target


def archive_rows(context: Any, rows: list[dict[str, Any]]) -> list[str]:
    """逐条归档导出行的发布物料，返回写成功的导出 id（保序）。"""
    archived: list[str] = []
    for row in rows:
        export_id = str(row.get("id") or "").strip()
        path = archive_pack(
            context,
            export_id=export_id,
            plan_id=str(row.get("narration_plan_id") or "").strip(),
            project_id=str(row.get("project_id") or "").strip(),
            output_path=str(row.get("output_path") or "").strip(),
        )
        if path is not None:
            archived.append(export_id)
    return archived
