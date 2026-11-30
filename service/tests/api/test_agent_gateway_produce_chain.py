"""B3-14 生产链端点：白名单/方法透传/501 行为/handler 路由。

独立 CLI 没有生产运行时（无 AppContext/Router）→ 生产链端点如实 501，
不静默假绿；服务内网关注入 Router 后复用与桌面端同一份库函数（契约零漂移）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import agent_gateway
from dramaclip.transport.rpc import RpcRequest, RpcResponse


class _FakeRouter:
    """记录被透传的方法与入参，回给可断言的 result。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # jobs.get 状态脚本：job_id → 依次弹出的状态（最后一个为驻留态）
        self.job_statuses: dict[str, list[dict[str, Any] | str]] = {}

    def dispatch(self, request: RpcRequest) -> RpcResponse:
        self.calls.append((request.method, dict(request.params)))
        # 模拟各 RPC 的 result 形状
        result: dict[str, Any] = {}
        if request.method == "analysis.start":
            result = {"job_id": "j_analysis"}
        elif request.method == "narration.plan_variants":
            result = {"job_id": "j_plan", "k": int(request.params.get("k") or 1)}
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


def test_produce_chain_501_without_router_provider() -> None:
    """router_provider=None（独立 CLI）→ NotImplementedError（handler 转 501）。"""
    import pytest

    with pytest.raises(NotImplementedError):
        agent_gateway.handle_produce_chain(None, {"project_id": "p1", "modes": ["full_narration"]})
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_export_status(None, {"export_id": "e1"})
    with pytest.raises(NotImplementedError):
        agent_gateway.handle_job_status(None, {"job_id": "j1"})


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
    """make_handler 把生产链端点挂进路由表；router_provider=None 时如实 501。"""
    import io
    from unittest.mock import MagicMock

    handler_cls = agent_gateway.make_handler(
        "tok",
        lambda: {"agent_gateway.enabled": "true"},
        trace_dir=None,
        router_provider=None,  # 独立 CLI 形态
    )
    # BaseHTTPRequestHandler 不能裸 __init__：绕过构造直接造实例，只驱动 _dispatch
    handler = object.__new__(handler_cls)
    handler._send = MagicMock()  # noqa: SLF001
    handler.headers = {"Authorization": "Bearer tok", "Content-Length": "0"}
    handler.path = "/tools/produce_chain"
    handler.rfile = io.BytesIO(b"{}")
    handler._dispatch("POST")  # noqa: SLF001
    # 无 router_provider → 生产链端点 501 如实不可用
    sent = handler._send.call_args.args
    assert sent[0] == 501
    assert sent[1]["reason"] == "not_implemented_in_this_gateway"


def test_light_query_dispatch_goes_to_read_router() -> None:
    """P2-2：白名单里的纯读方法走只读 Router——不再全挤写连接的序列化锁。"""
    from dramaclip.api import agent_gateway

    writes: list[str] = []
    reads: list[str] = []

    class _Router:
        def dispatch(self, request: object) -> object:
            writes.append(str(request.method))
            return SimpleNamespace(error=None, result={"ok": True, "via": "write"})

    class _ReadRouter:
        def dispatch(self, request: object) -> object:
            reads.append(str(request.method))
            return SimpleNamespace(error=None, result={"ok": True, "via": "read"})

    result = agent_gateway.handle_job_status(
        lambda: _Router(),
        {"job_id": "j1"},
        read_router_provider=lambda: _ReadRouter(),
        light_query=lambda method: method == "jobs.get",
    )
    assert result == {"ok": True, "via": "read"}
    assert reads == ["jobs.get"] and writes == [], "纯读必须走只读 Router"

    # 判据说不是轻量读（未注入 read_router/light_query 的独立 CLI 形态）→ 原路写
    result2 = agent_gateway.handle_job_status(
        lambda: _Router(),
        {"job_id": "j1"},
        read_router_provider=None,
        light_query=None,
    )
    assert result2 == {"ok": True, "via": "write"}
    assert "jobs.get" in writes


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
