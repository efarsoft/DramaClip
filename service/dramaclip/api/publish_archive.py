"""成片旁的发布物料边车：把逐平台发布包写成同名 `.publish.json`。

只读方案库快照（标题 / 文案 / 标签 / CTA / 发布前自查清单）再写一个同名 JSON，
供发布时直接取用。物料归档属于增强项：任何读写失败只记日志，不挡导出与链结算。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from dramaclip.infra.storage.repos import exports as exports_repo

_LOGGER = logging.getLogger("dramaclip.publish_archive")

SCHEMA = "dramaclip.publish_pack.v1"

#: 基础封面即 9:16 的平台（抖音 / 快手）：直接用导出的基础封面，不进重裁。
_BASE_COVER_RATIO = (9, 16)


def _platform_covers(
    context: Any, export_id: str, row: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """逐平台封面清单：9:16 用基础封面，其余走逐平台重裁；失败如实记 skipped。"""
    from dramaclip.api import export_covers
    from dramaclip.engines.narration.publish_pack import PLATFORM_ORDER, PLATFORM_SPECS

    result: dict[str, dict[str, Any]] = {}
    base_cover = str(row.get("cover_path") or "").strip()
    base_ready = bool(base_cover) and Path(base_cover).is_file()
    crops: dict[str, Any] = {}
    skipped: dict[str, Any] = {}
    needs_crop = [
        name
        for name in PLATFORM_ORDER
        if tuple(PLATFORM_SPECS[name]["cover_ratio"]) != _BASE_COVER_RATIO
    ]
    if needs_crop:
        try:
            made = export_covers.generate_platform_covers(context, export_id, row)
            crops = made.get("covers") or {}
            skipped = made.get("skipped") or {}
        except Exception:  # noqa: BLE001 - 封面重裁是增强项，失败逐平台记 skipped
            _LOGGER.debug("平台封面重裁失败 export_id=%s", export_id, exc_info=True)
            skipped = {name: "封面重裁失败" for name in needs_crop}
    for name in PLATFORM_ORDER:
        ratio = list(PLATFORM_SPECS[name]["cover_ratio"])
        if tuple(ratio) == _BASE_COVER_RATIO:
            entry: dict[str, Any] = {"ratio": ratio}
            if base_ready:
                entry.update({"status": "ready", "path": base_cover})
            else:
                entry.update({"status": "skipped", "reason": "基础封面缺失"})
            result[name] = entry
            continue
        path = str(crops.get(name) or "").strip()
        if path and Path(path).is_file():
            result[name] = {"ratio": ratio, "status": "ready", "path": path}
        else:
            result[name] = {
                "ratio": ratio,
                "status": "skipped",
                "reason": str(skipped.get(name) or "平台封面缺失"),
            }
    return result


def archive_pack(
    context: Any,
    *,
    export_id: str,
    plan_id: str,
    project_id: str,
    output_path: str,
    include_failed: bool = False,
    generate_ai_covers: bool = True,
) -> Path | None:
    """为一条成片写 `.publish.json`；任一环节失败返回 None。

    自检明确判红时不自动生成可直接取用的发布包，避免渲染后归档早于自检终态；
    人工在链路上确认放行后才允许 ``include_failed=True`` 归档。
    """
    if not export_id or not plan_id or not output_path:
        return None
    try:
        row = exports_repo.get(context.conn, export_id) or {
            "id": export_id,
            "narration_plan_id": plan_id,
            "project_id": project_id,
            "output_path": output_path,
        }
        row.setdefault("output_path", output_path)
        if (
            not include_failed
            and str(row.get("selfcheck_state") or "") == "failed"
        ):
            _LOGGER.info(
                "自检未通过，跳过发布物料自动归档 export_id=%s；人工放行后可重新归档",
                export_id,
            )
            return None

        from dramaclip.api import export_ai_covers
        from dramaclip.api import narration as narration_api

        pack = narration_api.publish_pack(context, {"plan_id": plan_id})
        if generate_ai_covers:
            try:
                ai_covers = export_ai_covers.generate_ai_covers(context, export_id, row)
            except Exception:  # noqa: BLE001 - AI 封面是增强项，异常降级 skipped
                _LOGGER.debug("AI 备选封面生成异常 export_id=%s", export_id, exc_info=True)
                ai_covers = {
                    "status": "skipped",
                    "reason": "AI 封面生成异常",
                    "candidates": [],
                }
        else:
            ai_covers = {
                "status": "skipped",
                "reason": "自检补测不自动生成 AI 封面",
                "candidates": [],
            }
        payload = {
            "schema": SCHEMA,
            "export_id": export_id,
            "plan_id": plan_id,
            "project_id": project_id,
            "selfcheck_state": str(row.get("selfcheck_state") or ""),
            "covers": _platform_covers(context, export_id, row),
            "ai_covers": ai_covers,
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


def archive_rows(
    context: Any,
    rows: list[dict[str, Any]],
    *,
    include_failed: bool = False,
) -> list[str]:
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
            include_failed=include_failed,
        )
        if path is not None:
            archived.append(export_id)
    return archived
