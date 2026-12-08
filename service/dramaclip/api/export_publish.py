"""发布数据录入与结算 CSV 导入：只记录外部事实，不做自动调权或变现逻辑。"""

from __future__ import annotations

import csv
import io
import json
import math
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.infra.clock import now_ms
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.transport.rpc import RpcDomainError

_ERR_EXPORT_NOT_FOUND = -32404
_ERR_PUBLISH_DATA = -32410
_CSV_MAX_BYTES = 2 * 1024 * 1024
_CSV_MAX_ROWS = 10000
_CSV_FIELD_MAX_CHARS = 200
_PUBLISH_PLATFORMS = ("抖音", "快手", "视频号", "小红书", "B站", "其他")


def set_publish_data(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """发布数据录入（W8·MVP）：观众投票是唯一的外部真相源，代理指标全是猜测。

    低摩擦口径：platform/plays/retention_pct 三项必填（十秒填完），likes/
    shares/retention_3s/video_id/published_at 可选；键白名单收口，多余键丢弃不存。
    retention_pct 用 0-100 的百分数（创作者后台的展示口径，免换算）。data=None 清除录入。
    """
    export_id = str(params.get("export_id", ""))
    if exports_repo.get(context.conn, export_id) is None:
        raise RpcDomainError(_ERR_EXPORT_NOT_FOUND, f"导出记录不存在: {export_id}")
    raw = params.get("data")
    if raw is None:
        exports_repo.set_publish_data(context.conn, export_id, None)
        return {"ok": True, "publish_data": None}
    if not isinstance(raw, dict):
        raise RpcDomainError(_ERR_PUBLISH_DATA, "data 必须是对象或 null")
    platform = str(raw.get("platform", "")).strip()
    if platform not in _PUBLISH_PLATFORMS:
        raise RpcDomainError(
            _ERR_PUBLISH_DATA, f"platform 必须是 {'/'.join(_PUBLISH_PLATFORMS)} 之一"
        )
    try:
        plays = int(str(raw.get("plays")))
        retention = float(str(raw.get("retention_pct")))
        shares = None if raw.get("shares") in (None, "") else int(str(raw.get("shares")))
        retention_3s = (
            None if raw.get("retention_3s") in (None, "") else float(str(raw.get("retention_3s")))
        )
    except (TypeError, ValueError) as exc:
        raise RpcDomainError(
            _ERR_PUBLISH_DATA,
            f"plays/retention_pct 必填且为数字（shares/retention_3s 选填数字）: {exc}",
        ) from exc
    if plays < 0 or not 0 <= retention <= 100:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "plays ≥ 0 且 retention_pct ∈ [0, 100]")
    likes_raw = raw.get("likes")
    likes = None if likes_raw in (None, "") else int(str(likes_raw))
    if likes is not None and likes < 0:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "likes ≥ 0")
    if shares is not None and shares < 0:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "shares ≥ 0")
    if retention_3s is not None and not 0 <= retention_3s <= 100:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "retention_3s ∈ [0, 100]")
    video_id = str(raw.get("video_id") or "").strip() or None
    if video_id is not None:
        if len(video_id) > 200:
            raise RpcDomainError(_ERR_PUBLISH_DATA, "video_id 过长（≤200 字符）")
        conflict = exports_repo.find_video_id_conflict(
            context.conn, platform, video_id, exclude_id=export_id
        )
        if conflict is not None:
            raise RpcDomainError(
                _ERR_PUBLISH_DATA, f"作品 ID 已绑定另一条成片 {conflict}：宁拒录，不错配"
            )
    published_at = str(raw.get("published_at") or "").strip() or None

    def _opt_text(key: str, cap: int) -> str | None:
        value = str(raw.get(key) or "").strip() or None
        if value is not None and len(value) > cap:
            raise RpcDomainError(_ERR_PUBLISH_DATA, f"{key} 过长（≤{cap} 字符）")
        return value

    raw_amount = raw.get("settlement_amount")
    settlement_amount: float | None = None
    if raw_amount is not None and str(raw_amount).strip():  # 留空（含 null）= 没填
        try:
            settlement_amount = round(float(str(raw_amount)), 2)
        except (TypeError, ValueError) as exc:
            raise RpcDomainError(_ERR_PUBLISH_DATA, f"settlement_amount 须为数字: {exc}") from exc
        if not math.isfinite(settlement_amount) or settlement_amount < 0:  # NaN/∞ 上不了线
            raise RpcDomainError(_ERR_PUBLISH_DATA, "settlement_amount 须为不小于 0 的数字")

    data = {
        "platform": platform,
        "plays": plays,
        "retention_pct": round(retention, 2),
        "likes": likes,
        "shares": shares,
        "retention_3s": None if retention_3s is None else round(retention_3s, 2),
        "video_id": video_id,
        "published_at": published_at,
        # 五个对账维度（W14·条件③）：片→任务→号→结算的锚，只记录不对账逻辑
        # 不做分发/收款/佣金（「不做变现化工程」裁决边界内）。
        "task_ref": _opt_text("task_ref", 100),
        "drama_name": _opt_text("drama_name", 100),
        "pack_version": _opt_text("pack_version", 100),
        "publish_account": _opt_text("publish_account", 100),
        "settlement_amount": settlement_amount,
        "recorded_at": now_ms(),
    }
    exports_repo.set_publish_data(context.conn, export_id, data)
    return {"ok": True, "publish_data": data}


_CSV_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "video_id": ("video_id", "作品id", "作品 id"),
    "settlement_amount": ("settlement_amount", "结算金额", "结算"),
    "publish_account": ("publish_account", "发布账号", "账号"),
}


def import_settlement_csv(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """任务后台结算 CSV 批量导入（W14·条件③对账）：按 作品ID 匹配成片，
    回填 结算金额/发布账号 到对应 publish_data——只记录，不做对账逻辑
    （「不做变现化工程」裁决边界内）。匹配不到的行宁拒录不错配。"""
    csv_text = str(params.get("csv_text", "")).strip()
    if not csv_text:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "csv_text 为空")
    if len(csv_text.encode("utf-8")) > _CSV_MAX_BYTES:
        raise RpcDomainError(
            _ERR_PUBLISH_DATA, f"CSV 超过 {_CSV_MAX_BYTES // 1024 // 1024}MB 上限，请分批导入"
        )
    rows = list(csv.DictReader(io.StringIO(csv_text.lstrip("﻿"))))
    if not rows:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "CSV 没有数据行")
    if len(rows) > _CSV_MAX_ROWS:
        raise RpcDomainError(
            _ERR_PUBLISH_DATA, f"CSV 超过 {_CSV_MAX_ROWS} 行上限，请分批导入"
        )
    header_map: dict[str, str] = {}
    for column in rows[0]:
        norm = column.strip().lower().replace(" ", "")
        for canonical, aliases in _CSV_HEADER_ALIASES.items():
            if norm in aliases:
                header_map[canonical] = column
    if "video_id" not in header_map:
        raise RpcDomainError(_ERR_PUBLISH_DATA, "CSV 缺少 作品ID 列")
    matched, skipped, touched = 0, [], set()
    updates: list[tuple[str, dict[str, Any]]] = []
    for row in rows:
        video_id = str(row.get(header_map["video_id"], "")).strip()
        if not video_id:
            skipped.append({"reason": "作品ID为空", "row": row})
            continue
        account = row.get(header_map.get("publish_account", ""), "")
        amount_raw = row.get(header_map.get("settlement_amount", ""), "")
        amount: float | None = None
        if str(amount_raw).strip():
            try:
                amount = round(float(str(amount_raw).strip()), 2)
            except ValueError:
                skipped.append({"reason": f"结算金额不是数字：{amount_raw}", "row": row})
                continue
            if not math.isfinite(amount) or amount < 0:  # 与手工录入同一口径
                skipped.append({"reason": f"结算金额须为不小于 0 的数字：{amount_raw}", "row": row})
                continue
        hits = exports_repo.list_by_video_id(context.conn, video_id)
        if not hits:
            skipped.append({"reason": f"作品ID {video_id} 没有匹配到成片", "row": row})
            continue
        if len(str(video_id)) > _CSV_FIELD_MAX_CHARS or len(str(account)) > _CSV_FIELD_MAX_CHARS:
            skipped.append({"reason": "作品ID/发布账号超长（>200 字）", "row": row})
            continue
        for export_row in hits:
            export_id = str(export_row["id"])
            existing = exports_repo.get(context.conn, export_id)
            raw_publish = existing["publish_data"] if existing else None
            # repo 层 _parse_publish 已把 publish_data 转成 dict——str 只出现在直查 SQL 场景
            publish = (
                json.loads(raw_publish)
                if isinstance(raw_publish, str)
                else (raw_publish if isinstance(raw_publish, dict) else None)
            )
            if not isinstance(publish, dict):
                skipped.append({
                "reason": f"成片 {export_id} 尚无发布记录，先录入平台与作品ID",
                "row": row,
            })
                continue
            if str(account).strip():
                publish["publish_account"] = str(account).strip()
            if amount is not None:
                publish["settlement_amount"] = amount
            # P2-3：先攒不落账——全量校验过后一把单事务提交，中途失败不留半份账
            updates.append((export_id, publish))
            touched.add(export_id)
            matched += 1
    exports_repo.set_publish_data_many(context.conn, updates)
    return {
        "ok": True,
        "matched": matched,
        "touched_export_ids": sorted(touched),
        "skipped": skipped,
    }


