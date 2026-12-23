"""export.auto_batch RPC 入口：参数边界、批次 / 显式候选两条装配路径与出参模型。

编排行为（去重、软闸、致命即停）在 tests/flows/test_auto_export.py 覆盖；这里只
钉住 RPC 层不绕过服务端编排、不接受越界批量，以及返回形状能通过出参模型。
"""

from __future__ import annotations

from typing import Any

import pytest

from dramaclip.api import export_auto_batch
from dramaclip.transport.result_models import RESULT_MODELS
from dramaclip.transport.rpc import INVALID_PARAMS, RpcDomainError


def _result() -> dict[str, Any]:
    return {
        "exports": [
            {
                "plan_id": "p1",
                "export_id": "e1",
                "job_id": "j1",
                "status": "submitted",
                "warnings": ["开场偏短"],
            }
        ],
        "skipped": [
            {
                "plan_id": "p2",
                "reason_code": "duplicate_overlap",
                "reason": "与「角度A」重叠 90%",
                "advisories": [],
                "overlap_max": 0.9,
                "matched": "角度A",
            }
        ],
        "rejected": [],
        "failures": [],
        "summary": {
            "candidates": 2,
            "submitted": 1,
            "deduped": 0,
            "skipped": 1,
            "rejected": 0,
            "failed_transient": 0,
            "failed_fatal": 0,
        },
        "stop_reason": None,
    }


def test_batch_path_delegates_with_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_for_batch(ctx, project_id, batch_id, *, max_exports, **_kw):
        captured.update(
            ctx=ctx, project_id=project_id, batch_id=batch_id, cap=max_exports
        )
        return _result()

    monkeypatch.setattr(
        export_auto_batch.auto_export_flow,
        "run_auto_export_for_batch",
        fake_for_batch,
    )

    ctx = object()
    out = export_auto_batch.auto_batch(
        ctx, {"project_id": "p1", "batch_id": "job-1", "max_exports": 2}
    )

    assert captured == {
        "ctx": ctx,
        "project_id": "p1",
        "batch_id": "job-1",
        "cap": 2,
    }
    assert out["summary"]["submitted"] == 1
    assert out["skipped"][0]["reason_code"] == "duplicate_overlap"


def test_plan_ids_path_dedupes_and_defaults_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_run(ctx, plan_ids=None, **kwargs):
        captured["plan_ids"] = plan_ids
        captured.update(kwargs)
        return _result()

    monkeypatch.setattr(
        export_auto_batch.auto_export_flow, "run_auto_export", fake_run
    )

    export_auto_batch.auto_batch(
        object(),
        {"project_id": "p1", "plan_ids": ["a", "a", "b"]},
    )

    assert captured["plan_ids"] == ["a", "b"]
    assert captured["expected_project_id"] == "p1"
    assert captured["max_exports"] == 3


def test_batch_id_takes_precedence_over_plan_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = {"batch": 0, "ids": 0}

    def fake_batch(*_a, **_k):
        called["batch"] += 1
        return _result()

    def fake_ids(*_a, **_k):
        called["ids"] += 1
        return _result()

    monkeypatch.setattr(
        export_auto_batch.auto_export_flow, "run_auto_export_for_batch", fake_batch
    )
    monkeypatch.setattr(
        export_auto_batch.auto_export_flow, "run_auto_export", fake_ids
    )

    export_auto_batch.auto_batch(
        object(),
        {"project_id": "p1", "batch_id": "b1", "plan_ids": ["a"]},
    )

    assert called == {"batch": 1, "ids": 0}


def test_requires_project_id() -> None:
    with pytest.raises(RpcDomainError) as exc:
        export_auto_batch.auto_batch(object(), {"batch_id": "b1"})
    assert exc.value.code == INVALID_PARAMS


def test_requires_batch_or_plan_ids() -> None:
    with pytest.raises(RpcDomainError) as exc:
        export_auto_batch.auto_batch(object(), {"project_id": "p1"})
    assert exc.value.code == INVALID_PARAMS


@pytest.mark.parametrize("cap", [0, -1, 21, 100, "3", True, 2.0])
def test_rejects_invalid_cap(cap: Any) -> None:
    with pytest.raises(RpcDomainError) as exc:
        export_auto_batch.auto_batch(
            object(),
            {"project_id": "p1", "batch_id": "b1", "max_exports": cap},
        )
    assert exc.value.code == INVALID_PARAMS


def test_result_matches_registered_wire_model() -> None:
    model = RESULT_MODELS["export.auto_batch"]
    parsed = model.model_validate(_result())
    dumped = parsed.model_dump()
    assert dumped["summary"]["submitted"] == 1
    assert dumped["summary"]["failed_fatal"] == 0
    assert dumped["stop_reason"] is None
    assert dumped["exports"][0]["warnings"] == ["开场偏短"]
    assert dumped["skipped"][0]["overlap_max"] == 0.9
    assert dumped["failures"] == []
