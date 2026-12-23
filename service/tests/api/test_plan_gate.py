"""narration.list_plans：转化门禁给方案卡补 block_reason。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dramaclip.api import narration as narration_api
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcRequest


def _harness(memory_db: sqlite3.Connection) -> SimpleNamespace:
    context = SimpleNamespace(conn=memory_db, settings={})
    router = Router()
    narration_api.register(router, context)  # type: ignore[arg-type]
    return SimpleNamespace(context=context, router=router)


def _rpc(harness: SimpleNamespace, method: str, params: dict[str, Any]) -> Any:
    response = harness.router.dispatch(RpcRequest(id=method, method=method, params=params))
    if response.error is not None:
        raise AssertionError(f"{method} RPC 错误: [{response.error.code}] {response.error.message}")
    return response.result


def _plan_without_cta() -> PlanData:
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="a"
            ),
            TimelineSegment(
                episode_id="ep1", start=3.0, end=5.0, audio="ducked", narration_id="b"
            ),
        ],
        narration_texts=[
            NarrationText(id="a", text="开场钩子"),
            NarrationText(id="b", text="今天就讲到这里"),
        ],
    )


def test_list_plans_does_not_block_when_cta_missing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """CTA 是可选项（业主裁决 2026-12-08）：收尾不喊「看全集」不再算缺陷。

    这条曾经要求 block_reason 里出现「收尾没有指向看全集」。裁决之后，靠剧情本身
    留人，收尾不写 CTA 是合法写法——门禁不能把没写 CTA 的方案挡在可提交之外。
    """
    project_id = str(projects_repo.create(memory_db, "门禁剧", str(tmp_path))["id"])
    plan = _plan_without_cta()
    plans_repo.create(
        memory_db,
        project_id,
        "full_narration",
        ["ep1"],
        plan.model_dump(),
        status="draft",
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    assert len(rows) == 1
    assert rows[0]["status"] == "draft"
    assert rows[0].get("block_reason", "") == "", "没写 CTA 不是门禁理由"


def test_list_plans_carries_copy_defects_to_the_wire(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """文案审查结论必须随 list_plans 出到前端——方案卡「文案体检」的判据只能在服务端。

    这条钉的是载荷形状：`defects` 是计划落库快照的独立一列（defects_json），
    `_annotate_gate` 只把**门禁**第一条塞进 block_reason，与审查结论是两回事。
    历史上前端读不到这一列，只好在前端重算一套，两套尺子迟早分叉。
    """
    project_id = str(projects_repo.create(memory_db, "体检剧", str(tmp_path))["id"])
    defects = [
        {
            "target": "copy",
            "rule_id": "COPY_CTA_NOT_STANDALONE",
            "layer": "copy",
            "severity": "hard",
            "location": "b",
            "message": "整条收尾只有一句，导看动作压在这截剧情后面：怎算看全集",
            "fix_hint": "先在句号处断一次",
            "needs_human": False,
        }
    ]
    plans_repo.create(
        memory_db,
        project_id,
        "full_narration",
        ["ep1"],
        _plan_without_cta().model_dump(),
        status="ready",
        defects_json=json.dumps(defects, ensure_ascii=False),
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    assert rows[0]["defects"] == defects


def test_list_plans_computes_defects_for_old_rows_without_snapshot(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """旧库行（defects_json 为 NULL）也要有体检结论：服务端读时按同一份审查器补算。

    用户截图里 32 条方案全显示「文案体检 32 条通过」，就是旧行没有快照、前端又不敢
    自己判的结果。补算放在读侧，界面只需要渲染——判据始终只有 copy_audit 一份。
    """
    project_id = str(projects_repo.create(memory_db, "旧库剧", str(tmp_path))["id"])
    # 收尾只有一句、导看动作粘在剧情后面，且这一句一口气念不完：
    # copy_audit 必然报「导看不成句（硬）+ 单句太长（收尾零容忍）」；
    # 收尾上限 2026-12-10 校准到 45 字（63 条已接受稿实测 12–43 字），句子要超 45 才触发长度规则
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="a"
            )
        ],
        narration_texts=[
            NarrationText(
                id="a",
                text=(
                    "他把门摔上就走了你都不知道她这些年是怎么熬过来的"
                    "孩子发烧到三十九度他连头都没回现在点左下角免费观看全集"
                ),
            )
        ],
    )
    plans_repo.create(
        memory_db, project_id, "full_narration", ["ep1"], plan.model_dump(), status="ready"
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    rule_ids = {row["rule_id"] for row in rows[0]["defects"]}
    assert "COPY_CTA_NOT_STANDALONE" in rule_ids
    assert "COPY_SENTENCE_LENGTH" in rule_ids
    assert all(row["target"] == "copy" for row in rows[0]["defects"])


def _plan_of_mode(mode: str) -> PlanData:
    timeline = [] if mode == "raw_clip" else [
        TimelineSegment(
            episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="a"
        )
    ]
    texts = [] if not timeline else [NarrationText(id="a", text="开场钩子")]
    return PlanData(mode=mode, timeline=timeline, narration_texts=texts)


def test_list_plans_annotates_copy_source_keys(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """文案来源判据随行注两键（来源 + 期望），不塞布尔结论——是否降级由界面拼读。"""
    project_id = str(projects_repo.create(memory_db, "判据剧", str(tmp_path))["id"])
    plan = _plan_of_mode("full_narration").model_copy(
        update={"planner": "llm_script"}
    )
    plans_repo.create(
        memory_db, project_id, "full_narration", ["ep1"], plan.model_dump(), status="draft"
    )
    plans_repo.create(
        memory_db,
        project_id,
        "full_narration",
        ["ep1"],
        _plan_of_mode("full_narration").model_dump(),
        status="draft",
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    by_planner = {row["copy_source"]: row for row in rows}
    assert by_planner["llm_script"]["copy_source_expected"] == "llm_script"
    assert by_planner["rule"]["copy_source_expected"] == "llm_script"
    assert "copy_source" in rows[0] and "copy_source_expected" in rows[0]


def test_list_plans_zero_copy_mode_rule_is_by_design(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """零文案模式的 rule 来源是设计本意：两键一致，不得被徽章指控为降级。"""
    project_id = str(projects_repo.create(memory_db, "纯剪辑剧", str(tmp_path))["id"])
    plans_repo.create(
        memory_db,
        project_id,
        "raw_clip",
        ["ep1"],
        _plan_of_mode("raw_clip").model_dump(),
        status="draft",
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    assert rows[0]["copy_source"] == "rule"
    assert rows[0]["copy_source_expected"] == "rule"


def test_bad_plan_json_degrades_in_list_and_detail(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    project_id = str(projects_repo.create(memory_db, "坏方案剧", str(tmp_path))["id"])
    row = plans_repo.create(
        memory_db,
        project_id,
        "full_narration",
        ["ep1"],
        _plan_of_mode("full_narration").model_dump(),
        status="ready",
    )
    memory_db.execute(
        "UPDATE narration_plans SET plan_data = ? WHERE id = ?",
        ("{broken-json", row["id"]),
    )
    memory_db.commit()
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})
    detail = _rpc(harness, "narration.get_plan", {"plan_id": row["id"]})

    assert rows[0]["plan_data"] == {}
    assert rows[0]["block_reason"] == "方案数据损坏"
    assert detail["plan"]["plan_data"] == {}
    assert detail["plan"]["block_reason"] == "方案数据损坏"
    assert detail["cost"] == {"copy_llm_calls": 0, "tts_calls": 0}


def test_expected_copy_source_covers_every_supported_mode() -> None:
    """判据接口必须覆盖全部支持模式——手抄表漏条目的漂移实证（那次漏的是
    高光混剪，该模式已于 2026-11-12 完全移除，教训照旧成立）。"""
    for mode in narration_api.SUPPORTED_MODES:
        expected = "rule" if mode in narration_api._NO_TTS_MODES else "llm_script"
        assert narration_api.expected_copy_source(mode) == expected, mode


# ------------------------------------------------------------- 门禁分级（软提醒不设 block_reason）


def test_soft_advisory_does_not_set_block_reason(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """违禁 CTA 是 advisory：block_reason 留空（前端可勾选），提醒随 advisories 出参。"""
    project_id = str(projects_repo.create(memory_db, "软提醒剧", str(tmp_path))["id"])
    plan = _plan_without_cta()
    texts = [
        item.model_copy(update={"text": "关注我看全集"}) if item.id == "b" else item
        for item in plan.narration_texts
    ]
    plan = plan.model_copy(update={"narration_texts": texts})
    plans_repo.create(
        memory_db, project_id, "full_narration", ["ep1"], plan.model_dump(), status="ready"
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    assert rows[0].get("block_reason", "") == ""
    assert any("收尾禁止" in warning for warning in rows[0].get("advisories", []))


def test_hard_blocker_sets_block_reason_without_advisories_key(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """负起点仍是硬 blocker：进 block_reason；无软提醒时不挂 advisories 键（保快照）。"""
    project_id = str(projects_repo.create(memory_db, "硬伤剧", str(tmp_path))["id"])
    plan = _plan_without_cta()
    timeline = [plan.timeline[0].model_copy(update={"start": -1.0}), plan.timeline[1]]
    plan = plan.model_copy(update={"timeline": timeline})
    plans_repo.create(
        memory_db, project_id, "full_narration", ["ep1"], plan.model_dump(), status="ready"
    )
    harness = _harness(memory_db)

    rows = _rpc(harness, "narration.list_plans", {"project_id": project_id})

    assert "起点为负" in rows[0]["block_reason"]
    assert "advisories" not in rows[0]
