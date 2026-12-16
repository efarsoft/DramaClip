"""transport.rpc：信封解析、路由分发、错误码。"""

from __future__ import annotations

import re

import pytest
from pydantic import BaseModel, ConfigDict

from dramaclip.transport.request_models import REQUEST_MODELS
from dramaclip.transport.result_models import RESULT_MODELS
from dramaclip.transport.rpc import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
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


def test_value_error_redacts_endpoints_and_secrets_keeps_paths() -> None:
    secret = "sk-abcdef1234567890"
    endpoint = "https://example.test/v1"
    path = r"C:\secret\path"

    def boom(_params: dict[str, object]) -> object:
        raise ValueError(f"bad input {secret} {endpoint} {path}")

    router = Router()
    router.register("system.ping", boom)
    response = router.dispatch(RpcRequest(id=30, method="system.ping"))
    assert response.error is not None
    assert response.error.code == INVALID_PARAMS
    message = response.error.message
    assert secret not in message
    assert endpoint not in message
    assert path in message, "参数类报错要回答「哪个文件/目录怎么了」，路径不能擦"
    assert "[REDACTED]" in message
    assert "[ENDPOINT]" in message


def test_internal_error_log_keeps_stack_and_same_ref_without_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "sk-abcdef1234567890"
    endpoint = "https://example.test/v1"
    path = r"C:\secret\path"

    def boom(_params: dict[str, object]) -> object:
        raise RuntimeError(f"boom {secret} {endpoint} {path}")

    router = Router()
    router.register("system.ping", boom)
    with caplog.at_level("ERROR", logger="dramaclip.transport.rpc"):
        response = router.dispatch(RpcRequest(id=31, method="system.ping"))

    assert response.error is not None
    assert response.error.code == INTERNAL_ERROR
    ref = re.search(r"\b[0-9a-f]{8}\b", response.error.message)
    assert ref is not None
    assert ref.group(0) in caplog.text
    assert "boom" in caplog.text
    assert endpoint in caplog.text
    assert path in caplog.text
    assert secret not in caplog.text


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


def test_critical_write_methods_have_result_models() -> None:
    """写接口的出参门禁不许悄悄掉队：异步入口至少都得回一个 job_id。"""
    required = {
        "analysis.start",
        "analysis.resync_semantic",
        "analysis.cancel",
        "export.submit",
        "export.retry",
        "models.download",
        "models.install_runtime",
        "models.install_local_runtime",
        "models.install_music_runtime",
        "models.llama_install",
        "models.audiocpp_install",
        "project.delete",
        "narration.set_cta",
        "settings.update",
        "tools.extract_start",
        "tools.asr_start",
    }
    assert required <= set(RESULT_MODELS)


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

    response = router.dispatch(RpcRequest(id=7, method="jobs.cancel", params={"job_id": "job-1"}))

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


def test_core_domain_read_methods_have_result_models() -> None:
    required = {
        "analysis.results",
        "analysis.episodes",
        "analysis.episode_detail",
        "analysis.export_transcripts",
        "analysis.speaker_mapping",
        "narration.list_plans",
        "narration.get_plan",
        "narration.plan_variants",
        "narration.recommend_modes",
        "narration.list_styles",
        "narration.generate_titles",
        "narration.update_titles",
        "narration.publish_pack",
        "narration.llm_traces",
        "narration.plan_trace",
        "export.get",
    }
    assert required <= set(RESULT_MODELS)


def test_builtin_analysis_results_accepts_summary_and_segment_maps() -> None:
    router = Router()
    router.register(
        "analysis.results",
        lambda _params: {
            "episodes": [
                {
                    "episode_id": "ep-1",
                    "episode_number": 1,
                    "status": "done",
                    "asr_segment_count": 1,
                    "scene_count": 2,
                    "highlight_count": 1,
                    "recommended": True,
                }
            ],
            "asr_segments": {
                "ep-1": [{"start": 0, "end": 1.5, "text": "你好", "speaker": None}]
            },
            "highlights": {"ep-1": [{"start": 0, "end": 2, "score": 90}]},
            "conflict_scores": {
                "ep-1": [{"scene_index": 0, "start": 0, "end": 2, "score": 8}]
            },
        },
    )
    response = router.dispatch(RpcRequest(id=81, method="analysis.results", params={}))
    assert response.error is None


def test_builtin_narration_plan_list_accepts_plan_rows() -> None:
    router = Router()
    router.register(
        "narration.list_plans",
        lambda _params: [
            {
                "id": "plan-1",
                "project_id": "project-1",
                "narration_mode": "full_narration",
                "status": "ready",
                "created_at": 1,
                "plan_data": {"mode": "full_narration"},
            }
        ],
    )
    response = router.dispatch(RpcRequest(id=82, method="narration.list_plans", params={}))
    assert response.error is None


def test_builtin_export_get_accepts_export_row() -> None:
    router = Router()
    router.register(
        "export.get",
        lambda _params: {
            "id": "export-1",
            "project_id": "project-1",
            "status": "completed",
            "progress": 100,
            "created_at": 1,
        },
    )
    response = router.dispatch(RpcRequest(id=83, method="export.get", params={}))
    assert response.error is None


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


def test_request_model_accepts_valid_params_and_applies_defaults() -> None:
    seen: list[dict[str, object]] = []
    router = Router()
    router.register(
        "jobs.list",
        lambda params: seen.append(params) or {"jobs": [], "server_time_ms": 0},
    )

    response = router.dispatch(RpcRequest(id=75, method="jobs.list", params={}))

    assert response.error is None
    assert seen == [{"limit": 50, "active_only": False}]


def test_request_model_blocks_wrong_type_without_calling_handler() -> None:
    called = False
    router = Router()

    def handler(_params: dict[str, object]) -> object:
        nonlocal called
        called = True
        return {}

    router.register("jobs.get", handler)
    response = router.dispatch(RpcRequest(id=76, method="jobs.get", params={"job_id": 123}))

    assert response.error is not None
    assert response.error.code == INVALID_PARAMS
    assert "job_id" in response.error.message
    assert called is False


def test_builtin_jobs_list_rejects_out_of_range_limit() -> None:
    router = Router()
    router.register("jobs.list", lambda _params: {"jobs": [], "server_time_ms": 0})
    for value in (0, -1, 201):
        response = router.dispatch(RpcRequest(id=77, method="jobs.list", params={"limit": value}))
        assert response.error is not None
        assert response.error.code == INVALID_PARAMS


def test_builtin_jobs_rejects_extra_params() -> None:
    router = Router()
    router.register("jobs.get", lambda _params: {"job": {}})
    response = router.dispatch(
        RpcRequest(id=78, method="jobs.get", params={"job_id": "job-1", "typo": True})
    )
    assert response.error is not None
    assert response.error.code == INVALID_PARAMS
    assert "extra_forbidden" in response.error.message


def test_project_and_jobs_methods_have_request_models() -> None:
    required = {
        "project.create",
        "project.list",
        "project.get",
        "project.delete",
        "project.rename",
        "project.update_settings",
        "project.duplicate",
        "project.dashboard_summary",
        "project.scan_episodes",
        "project.ensure_covers",
        "project.reorder_episodes",
        "jobs.list",
        "jobs.get",
        "jobs.cancel",
        "jobs.clear_finished",
    }
    assert required <= set(REQUEST_MODELS)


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


def test_episode_detail_characters_shape_is_validated() -> None:
    """characters 进模型校验：此前靠 extra="allow" 静默放行，字段形状零校验。

    这正是 characters 落库时漂移过一次的位置（2026-12-09 审查 §4-P1-1）。
    """
    from pydantic import ValidationError

    from dramaclip.transport.result_models import (
        AnalysisEpisodeDetailResult,
        EpisodeCastMemberWire,
    )

    valid = {
        "episode_id": "e1",
        "asr_segments": [],
        "highlights": [],
        "conflict_scores": [],
        "characters": [
            {"label": "角色A", "name": "石头", "segments": 63, "sample": "大哥：洗头不？"},
            {"label": "角色B", "name": None, "segments": 20, "sample": "我爹去年冬天……"},
        ],
    }
    model = AnalysisEpisodeDetailResult.model_validate(valid)
    assert [member.name for member in model.characters] == ["石头", None]

    # name 缺省即 None：证据不够只给集内标签是合法形状，不是坏数据
    bare = EpisodeCastMemberWire.model_validate({"label": "角色C", "segments": 3, "sample": "……"})
    assert bare.name is None

    drifted = {**valid, "characters": [{"label": "角色A", "segments": "63", "sample": "x"}]}
    with pytest.raises(ValidationError, match="segments"):
        AnalysisEpisodeDetailResult.model_validate(drifted)
