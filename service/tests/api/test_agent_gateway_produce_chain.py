"""B3-14 生产链端点：白名单/方法透传/501 行为/handler 路由。

独立 CLI 没有生产运行时（无 AppContext/Router）→ 生产链端点如实 501，
不静默假绿；服务内网关注入统一 dispatcher 后复用与桌面端同一份库函数/执行池（契约零漂移）。
"""

from __future__ import annotations

from typing import Any

import pytest

from dramaclip.api import agent_gateway
from dramaclip.transport.rpc import RpcDomainError, RpcError, RpcRequest, RpcResponse


class _FakeRouter:
    """记录被透传的方法与入参，回给可断言的 result。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[float | None] = []
        # jobs.get 状态脚本：job_id → 依次弹出的状态（最后一个为驻留态）
        self.job_statuses: dict[str, list[dict[str, Any] | str]] = {}

    def call(self, request: RpcRequest, *, timeout_s: float | None = None) -> RpcResponse:
        self.timeouts.append(timeout_s)
        return self.dispatch(request)

    def dispatch(self, request: RpcRequest) -> RpcResponse:
        self.calls.append((request.method, dict(request.params)))
        # 模拟各 RPC 的 result 形状
        result: dict[str, Any] = {}
        if request.method == "analysis.start":
            result = {"job_id": "j_analysis"}
        elif request.method == "narration.plan_variants":
            result = {"job_id": "j_plan", "k": int(request.params.get("k") or 1)}
        elif request.method == "narration.list_plans":
            result = [
                {
                    "id": "plan1",
                    "project_id": str(request.params.get("project_id")),
                    "narration_mode": "full_narration",
                    "status": "done",
                    "created_at": 1,
                },
                {
                    "id": "plan2",
                    "project_id": str(request.params.get("project_id")),
                    "narration_mode": "cross_narration",
                    "status": "done",
                    "created_at": 2,
                },
            ]
        elif request.method == "export.submit":
            result = {
                "exports": [
                    {
                        "plan_id": str(request.params.get("plan_ids", [""])[0]),
                        "export_id": "e1",
                        "job_id": "j_export",
                    }
                ],
                "rejected": [],
            }
        elif request.method == "export.get":
            result = {"export": {"id": str(request.params.get("export_id"))}}
        elif request.method == "jobs.get":
            job_id = str(request.params.get("job_id"))
            statuses = self.job_statuses.get(job_id) or ["completed"]
            status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            job: dict[str, Any] = {"id": job_id, "status": status}
            if status != "completed":
                job["error"] = f"{job_id} 出错（测试注入）"
            result = {"job": job}
        return RpcResponse(id=request.id, result=result)


def test_produce_chain_dispatches_analysis_then_planning() -> None:
    router = _FakeRouter()
    out = agent_gateway.handle_produce_chain(
        lambda: router,
        {"project_id": "p1", "modes": ["full_narration"], "k": 2},
    )
    assert out["ok"] is True
    assert out["analysis_job_id"] == "j_analysis"
    assert out["plan_job_id"] == "j_plan"
    assert out["modes"] == ["full_narration"]
    assert out["k"] == 2
    methods = [m for m, _ in router.calls]
    # P1-4：分析/规划各等到终态（jobs.get 轮询插在阶段之间是正行为）
    assert methods[0] == "analysis.start"
    assert "narration.plan_variants" in methods and "jobs.get" in methods
    assert methods.index("narration.plan_variants") > methods.index("jobs.get"), (
        "规划必须发生在分析终态之后"
    )
    assert out["analysis_stage"] == "started"
    # 规划透传的入参与白名单调用一致（k 真传下去）
    plan_call = next(c for c in router.calls if c[0] == "narration.plan_variants")
    assert plan_call[1] == {"project_id": "p1", "modes": ["full_narration"], "k": 2}


def test_produce_chain_requires_project_and_modes() -> None:
    router = _FakeRouter()
    import pytest

    with pytest.raises(ValueError):
        agent_gateway.handle_produce_chain(lambda: router, {"modes": ["full_narration"]})
    with pytest.raises(ValueError):
        agent_gateway.handle_produce_chain(lambda: router, {"project_id": "p1"})


def test_produce_chain_501_without_dispatcher_provider() -> None:
    """dispatcher_provider=None（独立 CLI）→ NotImplementedError（handler 转 501）。"""
    import pytest

    with pytest.raises(NotImplementedError):
        agent_gateway.handle_produce_chain(None, {"project_id": "p1", "modes": ["full_narration"]})
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_export_status(None, {"export_id": "e1"})
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_job_status(None, {"job_id": "j1"})


def test_list_plans_preserves_rpc_array_shape() -> None:
    router = _FakeRouter()
    out = agent_gateway.handle_list_plans(
        lambda: router, {"project_id": "p1", "batch_id": "b1"}
    )
    assert out == [
        {
            "id": "plan1",
            "project_id": "p1",
            "narration_mode": "full_narration",
            "status": "done",
            "created_at": 1,
        },
        {
            "id": "plan2",
            "project_id": "p1",
            "narration_mode": "cross_narration",
            "status": "done",
            "created_at": 2,
        },
    ]
    assert router.calls == [
        ("narration.list_plans", {"project_id": "p1", "batch_id": "b1"})
    ]


def test_export_submit_passes_plan_ids_and_returns_domain_result() -> None:
    router = _FakeRouter()
    out = agent_gateway.handle_export_submit(
        lambda: router, {"plan_ids": ["plan1", "plan1", "plan2"]}
    )
    assert out["exports"][0]["job_id"] == "j_export"
    assert out["rejected"] == []
    assert router.calls == [
        ("export.submit", {"plan_ids": ["plan1", "plan1", "plan2"]})
    ]


def test_list_plans_and_export_submit_require_params() -> None:
    router = _FakeRouter()
    with pytest.raises(ValueError):
        agent_gateway.handle_list_plans(lambda: router, {})
    with pytest.raises(ValueError):
        agent_gateway.handle_export_submit(lambda: router, {})
    with pytest.raises(ValueError):
        agent_gateway.handle_export_submit(lambda: router, {"plan_ids": "plan1"})


def test_list_plans_and_export_submit_501_without_runtime() -> None:
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_list_plans(None, {"project_id": "p1"})
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_export_submit(None, {"plan_ids": ["plan1"]})


def test_export_and_job_status_pass_through() -> None:
    router = _FakeRouter()
    agent_gateway.handle_export_status(lambda: router, {"export_id": "e9"})
    agent_gateway.handle_job_status(lambda: router, {"job_id": "j7"})
    methods = [m for m, _ in router.calls]
    assert methods == ["export.get", "jobs.get"]
    assert router.calls[0][1] == {"export_id": "e9"}
    assert router.calls[1][1] == {"job_id": "j7"}


def test_status_endpoints_require_ids() -> None:
    router = _FakeRouter()
    import pytest

    with pytest.raises(ValueError):
        agent_gateway.handle_export_status(lambda: router, {})
    with pytest.raises(ValueError):
        agent_gateway.handle_job_status(lambda: router, {})


def test_whitelist_blocks_state_muting_methods() -> None:
    """白名单外方法（settings.update/system.shutdown）不转发。"""
    router = _FakeRouter()

    import pytest

    with pytest.raises(ValueError):
        agent_gateway._dispatch(router, "settings.update", {"k": "v"})  # noqa: SLF001
    with pytest.raises(ValueError):
        agent_gateway._dispatch(router, "system.shutdown", {})  # noqa: SLF001
    # 白名单内方法放行
    agent_gateway._dispatch(router, "system.ping", {})  # noqa: SLF001
    assert ("system.ping", {}) in router.calls


def test_make_handler_wires_production_routes() -> None:
    """make_handler 把生产链端点挂进路由表；dispatcher_provider=None 时如实 501。"""
    import io
    from unittest.mock import MagicMock

    handler_cls = agent_gateway.make_handler(
        "tok",
        lambda: {"agent_gateway.enabled": "true"},
        trace_dir=None,
        dispatcher_provider=None,  # 独立 CLI 形态
    )
    # BaseHTTPRequestHandler 不能裸 __init__：绕过构造直接造实例，只驱动 _dispatch
    handler = object.__new__(handler_cls)
    handler._send = MagicMock()  # noqa: SLF001
    handler.connection = MagicMock()  # noqa: SLF001
    handler.headers = {"Authorization": "Bearer tok", "Content-Length": "0"}
    handler.path = "/tools/produce_chain"
    handler.rfile = io.BytesIO(b"{}")
    handler._dispatch("POST")  # noqa: SLF001
    # 无 dispatcher_provider → 生产链端点 501 如实不可用
    sent = handler._send.call_args.args
    assert sent[0] == 501
    assert sent[1]["reason"] == "not_implemented_in_this_gateway"

    for path, body in (
        ("/tools/list_plans", b'{"project_id":"p1"}'),
        ("/tools/export_submit", b'{"plan_ids":["plan1"]}'),
    ):
        handler.path = path
        handler.rfile = io.BytesIO(body)
        handler.headers = {
            "Authorization": "Bearer tok",
            "Content-Length": str(len(body)),
        }
        handler._dispatch("POST")  # noqa: SLF001
        sent = handler._send.call_args.args
        assert sent[0] == 501
        assert sent[1]["reason"] == "not_implemented_in_this_gateway"


def test_status_endpoint_uses_unified_dispatcher_timeout() -> None:
    """生产链状态查询必须走统一 dispatcher，并带每请求执行预算。"""
    router = _FakeRouter()
    result = agent_gateway.handle_job_status(lambda: router, {"job_id": "j1"})
    assert result == {"job": {"id": "j1", "status": "completed"}}
    assert router.calls == [("jobs.get", {"job_id": "j1"})]
    assert router.timeouts == [agent_gateway._AGENT_RPC_TIMEOUT_S]  # noqa: SLF001


def test_agent_only_requires_dispatcher_call_contract() -> None:
    """网关不得依赖 Router.dispatch；测试替身只实现统一 dispatcher 的 call。"""

    class CallOnly:
        def call(self, request: RpcRequest, *, timeout_s: float | None = None) -> RpcResponse:
            return RpcResponse(id=request.id, result={"job": {"id": "j1", "status": "completed"}})

    result = agent_gateway.handle_job_status(lambda: CallOnly(), {"job_id": "j1"})  # type: ignore[arg-type]
    assert result == {"job": {"id": "j1", "status": "completed"}}


def test_dispatch_preserves_rpc_domain_error_code() -> None:
    class ErrorDispatcher:
        def call(self, request: RpcRequest, *, timeout_s: float | None = None) -> RpcResponse:
            return RpcResponse(
                id=request.id,
                error=RpcError(code=-32101, message="项目不存在"),
            )

    with pytest.raises(RpcDomainError) as exc:
        agent_gateway._dispatch(ErrorDispatcher(), "analysis.start", {"project_id": "p1"})  # type: ignore[arg-type]  # noqa: SLF001
    assert exc.value.code == -32101


def test_produce_chain_already_analyzed_project_proceeds_to_planning() -> None:
    """P1-4 验收③（已完成项目）：analysis.start 抛 NO_EPISODES → 视为已就绪直接规划。"""
    from dramaclip.api.analysis import _ERR_NO_EPISODES
    from dramaclip.transport.rpc import RpcDomainError

    router = _FakeRouter()

    base_dispatch = _FakeRouter.dispatch

    def dispatch(self, request: RpcRequest) -> RpcResponse:
        if request.method == "analysis.start":
            raise RpcDomainError(_ERR_NO_EPISODES, "没有待分析的集")
        return base_dispatch(self, request)

    router.dispatch = dispatch.__get__(router)  # type: ignore[method-assign]
    out = agent_gateway.handle_produce_chain(
        lambda: router, {"project_id": "p1", "modes": ["full_narration"]}
    )
    assert out["ok"] is True
    assert out["analysis_stage"] == "already_analyzed"
    assert out["analysis_job_id"] == ""
    methods = [m for m, _ in router.calls]
    assert "narration.plan_variants" in methods


def test_produce_chain_analysis_failure_is_honest() -> None:
    """P1-4 验收②a（半完成项目分析炸了）：链如实失败，不静默踩着失败规划。"""
    router = _FakeRouter()
    router.job_statuses["j_analysis"] = ["running", "failed"]
    import pytest

    with pytest.raises(ValueError, match="分析阶段未完成（failed）"):
        agent_gateway.handle_produce_chain(
            lambda: router,
            {"project_id": "p1", "modes": ["full_narration"], "analysis_timeout_s": 30},
        )
    methods = [m for m, _ in router.calls]
    assert "narration.plan_variants" not in methods, "分析失败不许继续规划"


def test_produce_chain_wait_timeout_is_honest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-4 验收②b（分析长跑）：超时如实报，不挂死不假装。"""
    monkeypatch.setattr(agent_gateway, "_CHAIN_POLL_S", 0.05)
    router = _FakeRouter()
    router.job_statuses["j_analysis"] = ["running"]  # 永远 running（驻留态）
    import pytest

    with pytest.raises(ValueError, match="分析阶段等待超时"):
        agent_gateway.handle_produce_chain(
            lambda: router,
            {"project_id": "p1", "modes": ["full_narration"], "analysis_timeout_s": 5},
        )


def test_produce_chain_plan_failure_is_honest() -> None:
    router = _FakeRouter()
    router.job_statuses["j_plan"] = ["running", "failed"]

    with pytest.raises(ValueError, match="规划阶段未完成（failed）"):
        agent_gateway.handle_produce_chain(
            lambda: router,
            {"project_id": "p1", "modes": ["full_narration"], "plan_timeout_s": 30},
        )


def test_produce_chain_plan_timeout_is_honest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_gateway, "_CHAIN_POLL_S", 0.05)
    router = _FakeRouter()
    router.job_statuses["j_plan"] = ["running"]

    with pytest.raises(ValueError, match="规划阶段等待超时"):
        agent_gateway.handle_produce_chain(
            lambda: router,
            {"project_id": "p1", "modes": ["full_narration"], "plan_timeout_s": 5},
        )


def test_produce_chain_does_not_claim_export_ran() -> None:
    router = _FakeRouter()
    out = agent_gateway.handle_produce_chain(
        lambda: router,
        {"project_id": "p1", "modes": ["full_narration"]},
    )

    assert out["export_submitted"] is False
    assert "未执行" in out["hint"]
    assert "export.submit" not in [method for method, _params in router.calls]


def test_produce_chain_other_domain_errors_propagate() -> None:
    """P1-4：非 NO_EPISODES 的域错误（项目不存在等）原样上抛——只豁免已完成态。"""
    from dramaclip.transport.rpc import RpcDomainError

    router = _FakeRouter()

    base_dispatch = _FakeRouter.dispatch

    def dispatch(self, request: RpcRequest) -> RpcResponse:
        if request.method == "analysis.start":
            raise RpcDomainError(-32101, "项目不存在: p1")
        return base_dispatch(self, request)

    router.dispatch = dispatch.__get__(router)  # type: ignore[method-assign]
    import pytest

    with pytest.raises(RpcDomainError, match="项目不存在"):
        agent_gateway.handle_produce_chain(
            lambda: router, {"project_id": "p1", "modes": ["full_narration"]}
        )
