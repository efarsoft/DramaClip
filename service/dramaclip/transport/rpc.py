"""JSON-RPC 2.0 信封与路由。权威定义：protocol/schemas/common.json。"""

from __future__ import annotations

import json
import logging
import traceback
import uuid
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from dramaclip.infra.redaction import redact_secrets, redact_sensitive
from dramaclip.transport.request_models import REQUEST_MODELS
from dramaclip.transport.result_models import RESULT_MODELS

logger = logging.getLogger("dramaclip.transport.rpc")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
APP_ERROR_BASE = -32000  # 业务错误段起点（分段见 docs/03-IPC协议规范.md 第 5 节）
# 服务繁忙：执行池已达到配额，请求**未被执行**即可重试（2026-12-05 A0-5 背压）。
# 单列在系统级段内靠后位置，避开已用的 -32001/-32002/-32010~-32021。
SERVICE_BUSY = -32090

Handler = Callable[[dict[str, Any]], Any]


class ResultValidationError(Exception):
    """handler 出参与协议模型不一致：内部错误，不把原始值回传。"""


class ParamsValidationError(Exception):
    """入参不符合协议模型：返回 -32602，只带字段定位与错误类型。"""


def _summarize_validation_errors(exc: ValidationError) -> str:
    """只留定位与错误类型，不带 input/value——出参里可能有路径与密钥。"""
    parts = []
    for error in exc.errors()[:5]:
        loc = ".".join(str(part) for part in error.get("loc", ())) or "<root>"
        parts.append(f"{loc}:{error.get('type', 'invalid')}")
    return "; ".join(parts) or "invalid result"



class RpcDomainError(Exception):
    """业务域错误：携带分段错误码（docs/03-IPC协议规范.md §5）。
    """

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class RpcRequest(BaseModel):
    """入站请求信封。"""

    jsonrpc: str = "2.0"
    id: int | str
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class RpcError(BaseModel):
    code: int
    message: str
    data: Any | None = None


class RpcResponse(BaseModel):
    jsonrpc: str = "2.0"
    id: int | str | None = None
    result: Any | None = None
    error: RpcError | None = None


class RpcNotification(BaseModel):
    """出站通知信封（无 id）。"""

    jsonrpc: str = "2.0"
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class Router:
    """方法注册表。方法名必须与 protocol/schemas 的 x-methods 一致（CI 契约测试校验）。"""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        # 核心入/出参模型统一装载；未登记的方法或字段保持迁移期透传。
        self._request_models: dict[str, type[BaseModel]] = dict(REQUEST_MODELS)
        self._result_models: dict[str, type[BaseModel]] = dict(RESULT_MODELS)

    @property
    def method_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def register(
        self,
        method: str,
        handler: Handler,
        *,
        request_model: type[BaseModel] | None = None,
        result_model: type[BaseModel] | None = None,
    ) -> None:
        if method in self._handlers:
            raise ValueError(f"RPC 方法重复注册: {method}")
        self._handlers[method] = handler
        if request_model is not None:
            self._request_models[method] = request_model
        if result_model is not None:
            self._result_models[method] = result_model

    def _check_params(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        model = self._request_models.get(method)
        if model is None:
            return params
        try:
            return model.model_validate(params).model_dump()
        except ValidationError as exc:
            raise ParamsValidationError(_summarize_validation_errors(exc)) from exc

    def _check_result(self, method: str, result: Any) -> None:
        model = self._result_models.get(method)
        if model is None:
            return
        try:
            model.model_validate(result)
        except ValidationError as exc:
            raise ResultValidationError(_summarize_validation_errors(exc)) from exc

    def dispatch(self, request: RpcRequest) -> RpcResponse:
        handler = self._handlers.get(request.method)
        if handler is None:
            return error_response(request.id, METHOD_NOT_FOUND, f"方法不存在: {request.method}")
        try:
            params = self._check_params(request.method, request.params)
            result = handler(params)
            self._check_result(request.method, result)
        except ParamsValidationError as exc:
            return error_response(request.id, INVALID_PARAMS, f"参数校验失败：{exc}")
        except ResultValidationError as exc:
            ref = uuid.uuid4().hex[:8]
            logger.error(
                "RPC 出参校验失败 %s: method=%s detail=%s",
                ref,
                request.method,
                exc,
            )
            return error_response(
                request.id,
                INTERNAL_ERROR,
                f"内部错误（详见服务端日志 {ref}）",
            )
        except RpcDomainError as exc:
            return error_response(request.id, exc.code, exc.message)
        except ValueError as exc:
            # 参数校验错误（各 API 直接 raise ValueError 做入参守卫，如「emotions
            # 必须是非空子集」「缺少 path」）：保留可操作文案，但擦除可能混入的
            # 端点与密钥；路径是用户自己的文件，留着才知道该去修哪个——未知内部
            # 异常仍走下面的稳定关联号分支。
            return error_response(request.id, INVALID_PARAMS, redact_sensitive(str(exc)))
        except Exception:  # 边界兜底：任何异常都转为错误响应而非断连
            # 内部异常（路径/SQL 片段/上游报错）不得原文回传——只给稳定文案 +
            # 关联号；日志保留完整堆栈，但密钥/令牌必须擦除。
            ref = uuid.uuid4().hex[:8]
            logger.error(
                "RPC 内部错误 %s: method=%s\n%s",
                ref,
                request.method,
                redact_secrets(traceback.format_exc()),
            )
            return error_response(
                request.id,
                INTERNAL_ERROR,
                f"内部错误（详见服务端日志 {ref}）",
            )
        return RpcResponse(id=request.id, result=result)


def error_response(request_id: int | str | None, code: int, message: str) -> RpcResponse:
    return RpcResponse(id=request_id, error=RpcError(code=code, message=message))


def parse_request(line: str) -> RpcRequest:
    """解析一行请求；失败抛 ValueError（调用方转 -32700 响应）。"""
    try:
        payload = json.loads(line)
        return RpcRequest.model_validate(payload)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(str(exc)) from exc
