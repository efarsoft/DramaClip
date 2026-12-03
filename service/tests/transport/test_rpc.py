"""transport.rpc：信封解析、路由分发、错误码。"""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict

from dramaclip.transport.rpc import (
    INTERNAL_ERROR,
    METHOD_NOT_FOUND,
    Router,
    RpcDomainError,
    RpcRequest,
    parse_request,
)


class _TinyResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool


def _router_with_ping() -> Router:
    router = Router()
    router.register("system.ping", lambda _params: {"pong": True})
    return router


def test_dispatch_ok() -> None:
    request = RpcRequest(id=1, method="system.ping", params={})
    response = _router_with_ping().dispatch(request)
    assert response.id == 1
    assert response.result == {"pong": True}
    assert response.error is None


def test_dispatch_method_not_found() -> None:
    request = RpcRequest(id=2, method="system.nope", params={})
    response = _router_with_ping().dispatch(request)
    assert response.id == 2
    assert response.error is not None
    assert response.error.code == METHOD_NOT_FOUND


def test_dispatch_handler_exception_returns_internal_error() -> None:
    """P1-5：内部异常不再原文回传——稳定文案 + 关联号，traceback 只留服务端日志。

    域错误（RpcDomainError）的 message 是面向用户的，照常回传；通用异常可能带
    本机路径 / SQL 片段 / 上游报错，回传即泄露，故只给可检索的关联号。
    """

    def boom(_params: dict[str, object]) -> object:
        raise RuntimeError("C:\\secret\\path 炸了 sk-abcdef1234567890")

    router = Router()
    router.register("system.ping", boom)
    response = router.dispatch(RpcRequest(id=3, method="system.ping"))
    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR
    message = response.error.message
    # 原文（路径与密钥）不得出现在回传里
    assert "炸了" not in message
    assert "C:\\secret" not in message
    assert "sk-abcdef1234567890" not in message
    # 稳定文案带关联号，可在服务端日志里检索
    assert "内部错误" in message
    import re

    assert re.search(r"\b[0-9a-f]{8}\b", message), "关联号缺失"


def test_dispatch_domain_error_keeps_code() -> None:
    def not_found(_params: dict[str, object]) -> object:
        raise RpcDomainError(-32101, "项目不存在")

    router = Router()
    router.register("system.ping", not_found)
    response = router.dispatch(RpcRequest(id=4, method="system.ping"))
    assert response.error is not None
    assert response.error.code == -32101
    assert response.error.message == "项目不存在"


def test_register_duplicate_rejected() -> None:
    router = _router_with_ping()
    with pytest.raises(ValueError, match="重复注册"):
        router.register("system.ping", lambda _params: None)


def test_result_model_accepts_valid_result() -> None:
    router = Router()
    router.register("system.ping", lambda _params: {"ok": True}, result_model=_TinyResult)
    response = router.dispatch(RpcRequest(id=5, method="system.ping"))
    assert response.error is None
    assert response.result == {"ok": True}


def test_result_model_blocks_wrong_type_without_leaking_input(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """出参类型漂移按内部错误拦截：回传只有稳定文案 + 关联号，日志不带原值。"""
    secret = "sk-abcdef1234567890"

    router = Router()
    router.register(
        "system.ping",
        lambda _params: {"ok": "yes", "secret": secret},
        result_model=_TinyResult,
    )
    with caplog.at_level("ERROR", logger="dramaclip.transport.rpc"):
        response = router.dispatch(RpcRequest(id=6, method="system.ping"))

    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR
    assert "内部错误" in response.error.message
    assert secret not in response.error.message
    assert secret not in caplog.text
    assert "extra_forbidden" in caplog.text


def test_builtin_jobs_cancel_result_model_rejects_contract_drift() -> None:
    router = Router()
    router.register("jobs.cancel", lambda _params: {"job_id": "job-1", "cancelling": "yes"})

    response = router.dispatch(RpcRequest(id=7, method="jobs.cancel"))

    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR


def test_builtin_jobs_clear_finished_result_model_accepts_deleted_count() -> None:
    router = Router()
    router.register('jobs.clear_finished', lambda _params: {'deleted': 3})

    response = router.dispatch(RpcRequest(id=71, method='jobs.clear_finished'))

    assert response.error is None
    assert response.result == {'deleted': 3}


def test_builtin_jobs_clear_finished_result_model_rejects_missing_deleted() -> None:
    router = Router()
    router.register('jobs.clear_finished', lambda _params: {})

    response = router.dispatch(RpcRequest(id=72, method='jobs.clear_finished'))

    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR


def test_builtin_export_list_works_result_model_accepts_work_items() -> None:
    router = Router()
    router.register(
        'export.list_works',
        lambda _params: [
            {
                'id': 'export-1',
                'project_id': 'project-1',
                'project_name': '示例项目',
                'output_path': 'D:/data/export-1.mp4',
            }
        ],
    )

    response = router.dispatch(RpcRequest(id=73, method='export.list_works'))

    assert response.error is None
    assert response.result[0]['id'] == 'export-1'


def test_builtin_export_list_works_result_model_rejects_wrong_size_type() -> None:
    router = Router()
    router.register(
        'export.list_works',
        lambda _params: [
            {
                'id': 'export-1',
                'project_id': 'project-1',
                'project_name': '示例项目',
                'output_path': 'D:/data/export-1.mp4',
                'size_bytes': '1024',
            }
        ],
    )

    response = router.dispatch(RpcRequest(id=74, method='export.list_works'))

    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR


def test_builtin_analysis_status_result_model_accepts_nullable_error() -> None:
    router = Router()
    router.register(
        "analysis.status",
        lambda _params: {
            "job_id": "job-1",
            "status": "running",
            "progress": 25,
            "error": None,
            "episodes": [{"episode_id": "episode-1", "status": "analyzing"}],
        },
    )

    response = router.dispatch(RpcRequest(id=8, method="analysis.status"))

    assert response.error is None


def test_parse_request_valid_line() -> None:
    request = parse_request('{"jsonrpc":"2.0","id":"a1","method":"system.ping","params":{}}')
    assert request.method == "system.ping"
    assert request.id == "a1"


def test_parse_request_invalid_json_raises_value_error() -> None:
    with pytest.raises(ValueError):
        parse_request("{not-json")


def test_parse_request_missing_method_raises_value_error() -> None:
    with pytest.raises(ValueError):
        parse_request('{"jsonrpc":"2.0","id":1}')
