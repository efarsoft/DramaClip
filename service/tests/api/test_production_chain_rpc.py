"""production_chain.* RPC：真实内存库上的建立/查询/人工动作、错误码与出参模型。

状态迁移与 CAS 的仓储级不变量在 tests/infra/test_production_chains_repo.py 覆盖；
这里钉住 RPC 边界：项目归属、参数错误码、活跃占用冲突、并发版本冲突的错误翻译，
以及每个返回都能通过登记的线模型。
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import production_chain as api
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.result_models import RESULT_MODELS
from dramaclip.transport.rpc import INVALID_PARAMS, RpcDomainError


@pytest.fixture
def ctx(memory_db: sqlite3.Connection) -> SimpleNamespace:
    return SimpleNamespace(conn=memory_db)


def _project(conn: sqlite3.Connection, name: str = "剧 A") -> str:
    return projects_repo.create(conn, name, f"/media/{name}")["id"]


def _assert_model(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    model = RESULT_MODELS[method]
    return model.model_validate(payload).model_dump()


def test_start_creates_enrolled_chain_with_snapshots(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)

    out = api.start(
        ctx,
        {
            "project_id": pid,
            "trigger": "import",
            "settings": {"batch_exports": 10},
            "scope": {"episode_limit": 15},
        },
    )

    assert out["status"] == chains.STATUS_ENROLLED
    assert out["trigger_source"] == "import"
    assert out["settings"] == {"batch_exports": 10}
    assert out["scope"] == {"episode_limit": 15}
    _assert_model("production_chain.start", out)


def test_second_active_start_conflicts(ctx: SimpleNamespace, memory_db: sqlite3.Connection) -> None:
    pid = _project(memory_db)
    first = api.start(ctx, {"project_id": pid})

    with pytest.raises(RpcDomainError) as exc:
        api.start(ctx, {"project_id": pid})
    assert exc.value.code == -32503
    assert first["id"] in exc.value.message


def test_start_validates_project_and_trigger(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)

    with pytest.raises(RpcDomainError) as exc:
        api.start(ctx, {})
    assert exc.value.code == INVALID_PARAMS

    with pytest.raises(RpcDomainError) as exc:
        api.start(ctx, {"project_id": "missing"})
    assert exc.value.code == -32101

    with pytest.raises(RpcDomainError) as exc:
        api.start(ctx, {"project_id": pid, "trigger": "cron"})
    assert exc.value.code == INVALID_PARAMS

    with pytest.raises(RpcDomainError) as exc:
        api.start(ctx, {"project_id": pid, "settings": [1, 2]})
    assert exc.value.code == INVALID_PARAMS


def test_get_and_list_with_project_ownership(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    other = _project(memory_db, "剧 B")
    created = api.start(ctx, {"project_id": pid})

    fetched = api.get_chain(ctx, {"chain_id": created["id"], "project_id": pid})
    assert fetched["id"] == created["id"]
    _assert_model("production_chain.get", fetched)

    # 跨项目按不存在处理，不暴露链 id 属于别的项目。
    with pytest.raises(RpcDomainError) as exc:
        api.get_chain(ctx, {"chain_id": created["id"], "project_id": other})
    assert exc.value.code == -32502

    with pytest.raises(RpcDomainError) as exc:
        api.get_chain(ctx, {"chain_id": "nope"})
    assert exc.value.code == -32502

    listing = api.list_chains(ctx, {"project_id": pid})
    assert [item["id"] for item in listing["chains"]] == [created["id"]]
    _assert_model("production_chain.list", listing)

    with pytest.raises(RpcDomainError) as exc:
        api.list_chains(ctx, {"project_id": "missing"})
    assert exc.value.code == -32101


def test_pause_resume_cancel_lifecycle_and_idempotency(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    chain = api.start(ctx, {"project_id": pid})

    paused = api.pause(ctx, {"chain_id": chain["id"]})
    assert paused["status"] == chains.STATUS_PAUSED
    assert paused["version"] == 1
    _assert_model("production_chain.pause", paused)

    # 重复暂停幂等：不递增版本。
    again = api.pause(ctx, {"chain_id": chain["id"]})
    assert again["version"] == paused["version"]

    resumed = api.resume(ctx, {"chain_id": chain["id"]})
    assert resumed["status"] == chains.STATUS_RUNNING
    assert resumed["version"] == 2
    _assert_model("production_chain.resume", resumed)

    cancelled = api.cancel(ctx, {"chain_id": chain["id"]})
    assert cancelled["status"] == chains.STATUS_CANCELLED
    assert cancelled["finished_at"] is not None
    _assert_model("production_chain.cancel", cancelled)

    # 已取消再取消幂等返回；对终态做其他动作是状态冲突。
    assert api.cancel(ctx, {"chain_id": chain["id"]})["version"] == cancelled["version"]
    with pytest.raises(RpcDomainError) as exc:
        api.resume(ctx, {"chain_id": chain["id"]})
    assert exc.value.code == -32503


def test_resume_clears_waiting_inbox_and_stop_reason(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    chain = api.start(ctx, {"project_id": pid})
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_WAITING_HUMAN,
        stop_reason="asr_unavailable",
        waiting=[{"reason_code": "asr_unavailable", "message": "缺模型"}],
    )

    resumed = api.resume(ctx, {"chain_id": chain["id"]})

    assert resumed["status"] == chains.STATUS_RUNNING
    assert resumed["waiting"] == []
    assert not resumed["stop_reason"]
    _assert_model("production_chain.resume", resumed)


def test_resume_after_selfcheck_failure_writes_ack_flag(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    chain = api.start(ctx, {"project_id": pid})
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_WAITING_HUMAN,
        stop_reason="selfcheck_failed",
        waiting=[{"reason_code": "selfcheck_failed", "message": "成片自检未达标"}],
        totals={"rendered_completed": 1, "selfcheck_failed": 1},
    )

    resumed = api.resume(ctx, {"chain_id": chain["id"]})

    assert resumed["status"] == chains.STATUS_RUNNING
    assert resumed["totals"]["selfcheck_ack"] is True
    assert resumed["totals"]["selfcheck_failed"] == 1
    assert resumed["waiting"] == []


def test_stale_expected_version_returns_conflict(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    chain = api.start(ctx, {"project_id": pid})
    paused = api.pause(ctx, {"chain_id": chain["id"]})
    assert paused["version"] == 1

    # 客户端仍持有 start 时的 version=0；resume 的状态迁移合法，但 CAS 失败。
    with pytest.raises(RpcDomainError) as exc:
        api.resume(ctx, {"chain_id": chain["id"], "expected_version": 0})
    assert exc.value.code == -32503

    current = chains.get(memory_db, chain["id"])
    assert current["status"] == chains.STATUS_PAUSED
    assert current["version"] == 1


def test_invalid_expected_version_type(ctx: SimpleNamespace, memory_db: sqlite3.Connection) -> None:
    pid = _project(memory_db)
    chain = api.start(ctx, {"project_id": pid})

    with pytest.raises(RpcDomainError) as exc:
        api.pause(ctx, {"chain_id": chain["id"], "expected_version": True})
    assert exc.value.code == INVALID_PARAMS
