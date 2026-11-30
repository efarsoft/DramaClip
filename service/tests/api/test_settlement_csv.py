"""结算 CSV 批量导入（W14·条件③对账）：按 作品ID 匹配成片回填结算维度。

宁拒录不错配：匹配不到成片 / 成片尚无发布记录 / 金额不是数字 → skipped 带原因。
只回填记录不做对账逻辑（「不做变现化工程」裁决边界内）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import export as export_api
from dramaclip.infra.storage.repos import exports as exports_repo

CSV_TEXT = "作品ID,结算金额,发布账号\nvid-1,128.5,主号\nvid-2,56,小号\n"


def _publish(
    memory_db: sqlite3.Connection, export_id: str, video_id: str, platform: str = "抖音"
) -> None:
    exports_repo.set_publish_data(
        memory_db,
        export_id,
        {"platform": platform, "plays": 100, "retention_pct": 50, "video_id": video_id},
    )


def _seed_with_plan(memory_db: sqlite3.Connection, tmp_path: Path, video_id: str) -> str:
    """真计划行 + 发布记录（export_jobs 外键坑⑫ + 匹配源）。"""
    from dramaclip.engines.narration.models import PlanData, TimelineSegment
    from dramaclip.infra.storage.repos import episodes as episodes_repo
    from dramaclip.infra.storage.repos import plans as plans_repo
    from dramaclip.infra.storage.repos import projects as projects_repo

    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    project_id = str(projects_repo.create(memory_db, "回流剧", str(tmp_path))["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [{"episode_number": 1, "source_path": str(source), "duration": 120.0}],
    )
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    plan_data = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(episode_id=episode_id, start=0.0, end=10.0, audio="narration")
        ],
    )
    plans_repo.create(
        memory_db, project_id, "full_narration", [episode_id],
        plan_data.model_dump(), status="ready",
    )
    plan_id = str(plans_repo.list_by_project(memory_db, project_id)[0]["id"])
    export_id = str(exports_repo.create(memory_db, project_id, plan_id, "full_narration"))
    _publish(memory_db, export_id, video_id)
    return export_id


def test_csv_backfills_settlement_and_account(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    export_id = _seed_with_plan(memory_db, tmp_path, "vid-1")

    result = export_api.import_settlement_csv(
        SimpleNamespace(conn=memory_db), {"csv_text": CSV_TEXT}
    )
    assert result["ok"] is True
    assert result["matched"] == 1
    row = exports_repo.get(memory_db, export_id)
    publish = row["publish_data"]  # repo 层已解析为 dict
    assert publish["settlement_amount"] == 128.5
    assert publish["publish_account"] == "主号"
    assert publish["video_id"] == "vid-1"
    assert publish["platform"] == "抖音"


def test_csv_skips_rows_without_match(memory_db: sqlite3.Connection) -> None:
    """匹配不到成片的行宁拒录不错配：skipped 带原因，不写任何脏数据。"""
    result = export_api.import_settlement_csv(
        SimpleNamespace(conn=memory_db), {"csv_text": CSV_TEXT}
    )
    assert result["matched"] == 0
    assert any("没有匹配到成片" in item["reason"] for item in result["skipped"])


def test_csv_rejects_missing_video_id_column(memory_db: sqlite3.Connection) -> None:
    from dramaclip.transport.rpc import RpcDomainError

    with pytest.raises(RpcDomainError, match="作品ID"):
        export_api.import_settlement_csv(
            SimpleNamespace(conn=memory_db), {"csv_text": "金额,账号\n56,小号"}
        )


def test_csv_skips_non_numeric_amount(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    _seed_with_plan(memory_db, tmp_path, "vid-1")
    csv_text = "作品ID,结算金额,发布账号\nvid-1,abc,主号\n"
    result = export_api.import_settlement_csv(
        SimpleNamespace(conn=memory_db), {"csv_text": csv_text}
    )
    assert result["matched"] == 0
    assert any("结算金额不是数字" in item["reason"] for item in result["skipped"])


@pytest.mark.parametrize("bad", ["nan", "inf", "1e999", "-5", "-0.01"])
def test_csv_skips_non_finite_and_negative_amount(
    memory_db: sqlite3.Connection, tmp_path: Path, bad: str
) -> None:
    """结算金额须为 ≥ 0 的有限数字（与手工录入同一口径）。

    NaN/∞ 上了线就是非法 JSON（主进程一解析就断连）；负数不是结算。金额非法
    时整行宁拒录——不能只回填账号、把坏金额一起写进去。
    """
    export_id = _seed_with_plan(memory_db, tmp_path, "vid-1")
    csv_text = f"作品ID,结算金额,发布账号\nvid-1,{bad},主号\n"
    result = export_api.import_settlement_csv(
        SimpleNamespace(conn=memory_db), {"csv_text": csv_text}
    )
    assert result["matched"] == 0
    assert any("不小于 0" in item["reason"] for item in result["skipped"]), result["skipped"]
    publish = exports_repo.get(memory_db, export_id)["publish_data"]
    assert publish.get("settlement_amount") is None and publish.get("publish_account") is None




def test_csv_rejects_oversize_and_caps(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """P2-3：体量/行数超限整份拒收（宁拒收不部分落账）；超长字段按跳过记账。"""
    from dramaclip.transport.rpc import RpcDomainError

    _seed_with_plan(memory_db, tmp_path, "vid-1")
    with pytest.raises(RpcDomainError, match="超过.*上限"):
        export_api.import_settlement_csv(
            SimpleNamespace(conn=memory_db), {"csv_text": "x" * (3 * 1024 * 1024)}
        )
    many = "作品ID,结算金额" + chr(10) + chr(10).join(f"vid-{i},1" for i in range(10001))
    with pytest.raises(RpcDomainError, match="超过.*上限"):
        export_api.import_settlement_csv(SimpleNamespace(conn=memory_db), {"csv_text": many})
    # 超长账号：该行按 skipped 记账，不拒整份
    long_account = "超" * 201
    csv_text = chr(10).join(["作品ID,结算金额,发布账号", f"vid-1,10,{long_account}"])
    result = export_api.import_settlement_csv(
        SimpleNamespace(conn=memory_db), {"csv_text": csv_text}
    )
    assert result["matched"] == 0
    assert any("超长" in str(s["reason"]) for s in result["skipped"])


def test_csv_atomic_no_partial_write_on_midway_error(memory_db, tmp_path):
    """P2-3：单事务——updates 落账函数炸掉时，先前行的写入不残留（全量校验+一把提交）。"""
    _seed_with_plan(memory_db, tmp_path, "vid-1")

    def _exploding_many(conn, updates):
        raise RuntimeError("提交时断电（注入）")

    memory_db_api = SimpleNamespace(conn=memory_db)
    import dramaclip.infra.storage.repos.exports as exports_mod

    original_many = exports_mod.set_publish_data_many
    exports_mod.set_publish_data_many = _exploding_many  # type: ignore[assignment]
    try:
        with pytest.raises(RuntimeError, match="断电"):
            export_api.import_settlement_csv(
                memory_db_api,
                {"csv_text": "作品ID,结算金额" + chr(10) + "vid-1,128.5"},
            )
    finally:
        exports_mod.set_publish_data_many = original_many  # type: ignore[assignment]
    row = exports_repo.list_by_video_id(memory_db, "vid-1")[0]
    publish = row["publish_data"]
    assert publish is not None and "settlement_amount" not in publish, (
        "半途失败不许留下部分回填"
    )
