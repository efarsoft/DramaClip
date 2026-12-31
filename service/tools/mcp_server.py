"""DramaClip MCP stdio server：把本机 Agent 网关的工具面暴露给 MCP 客户端。

协议：MCP stdio（JSON-RPC 2.0，逐行 JSON）。本进程不运行业务逻辑，只转发到
已启动的 DramaClip Agent 网关（桌面客户端：偏好设置 → Agent 网关；源码部署：
service/tools/agent_server.py）。

配置（优先级从高到低）：
- 网关地址：--url / DRAMACLIP_AGENT_URL / localhost:<agent_gateway.port 或 8340>
- 鉴权 token：--token / DRAMACLIP_AGENT_TOKEN / 本机 data/data.db 的
  agent_gateway.token（仅项目内源码运行时可用）

用法：
    uv run python tools/mcp_server.py [--url ...] [--token ...]
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SERVER_NAME = "dramaclip"
SERVER_VERSION = "0.3.1"
DEFAULT_PORT = 8340
DEFAULT_PROTOCOL = "2024-11-05"

#: 工具名 → (网关路径, 单次 HTTP 等待超时秒数)。
TOOL_ROUTES: dict[str, tuple[str, float]] = {
    "dramaclip_audit_script": ("/tools/audit_script", 60.0),
    "dramaclip_audit_copy": ("/tools/audit_copy", 60.0),
    "dramaclip_retell_check": ("/tools/retell_check", 180.0),
    "dramaclip_draft_titles": ("/tools/draft_titles", 180.0),
    "dramaclip_list_projects": ("/tools/list_projects", 30.0),
    "dramaclip_get_project": ("/tools/get_project", 60.0),
    "dramaclip_list_modes": ("/tools/list_modes", 30.0),
    "dramaclip_list_analysis_episodes": ("/tools/list_analysis_episodes", 60.0),
    "dramaclip_get_analysis_episode": ("/tools/get_analysis_episode", 60.0),
    "dramaclip_get_story_understanding": ("/tools/get_story_understanding", 60.0),
    "dramaclip_list_jobs": ("/tools/list_jobs", 30.0),
    "dramaclip_produce_chain": ("/tools/produce_chain", 7200.0),
    "dramaclip_list_plans": ("/tools/list_plans", 60.0),
    "dramaclip_get_plan": ("/tools/get_plan", 60.0),
    "dramaclip_publish_pack": ("/tools/publish_pack", 60.0),
    "dramaclip_list_exports": ("/tools/list_exports", 60.0),
    "dramaclip_export_submit": ("/tools/export_submit", 120.0),
    "dramaclip_job_status": ("/tools/job_status", 60.0),
    "dramaclip_export_status": ("/tools/export_status", 60.0),
}


class GatewayError(RuntimeError):
    """Agent 网关不可达、鉴权失败或返回业务错误。"""


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_gateway_settings() -> dict[str, str]:
    """读本机 data/data.db 的 agent_gateway.*；库不存在/缺表时返回空，不阻塞启动。"""
    data_dir = os.environ.get("DRAMACLIP_DATA")
    db_path = Path(data_dir) / "data.db" if data_dir else _project_root() / "data" / "data.db"
    try:
        conn = sqlite3.connect(db_path)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'agent_gateway.%'"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {str(key): str(value or "") for key, value in rows}


def resolve_config(
    *, url: str | None = None, token: str | None = None
) -> tuple[str, str]:
    settings = load_gateway_settings()
    if url:
        base_url = url
    elif os.environ.get("DRAMACLIP_AGENT_URL"):
        base_url = os.environ["DRAMACLIP_AGENT_URL"]
    else:
        port = os.environ.get("DRAMACLIP_AGENT_PORT") or settings.get("agent_gateway.port") or ""
        base_url = f"http://127.0.0.1:{port or DEFAULT_PORT}"
    auth_token = token or os.environ.get("DRAMACLIP_AGENT_TOKEN") or settings.get(
        "agent_gateway.token", ""
    )
    return base_url.rstrip("/"), auth_token


def call_gateway(
    base_url: str,
    token: str,
    path: str,
    arguments: dict[str, Any],
    timeout_s: float = 60.0,
) -> Any:
    if not token:
        raise GatewayError(
            "未找到 DramaClip Agent 网关 token：请先在客户端「偏好设置 → Agent 网关」启用，"
            "或设置环境变量 DRAMACLIP_AGENT_TOKEN。"
        )
    data = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(base_url + path, data=data, method="POST")
    request.add_header("Content-Type", "application/json; charset=utf-8")
    request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = {}
        detail = str(payload.get("error") or raw.decode("utf-8", errors="replace") or exc.reason)
        raise GatewayError(f"Agent 网关返回 HTTP {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise GatewayError(
            f"无法连接 DramaClip Agent 网关 {base_url}：{exc.reason}。"
            "请确认客户端已启用 Agent 网关，或先启动 tools/agent_server.py。"
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise GatewayError(f"调用 DramaClip Agent 网关超时或网络异常：{exc}") from exc
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GatewayError(f"Agent 网关返回了非法 JSON：{exc}") from exc


def _object_schema(
    properties: dict[str, Any], required: list[str]
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_LIST_PLANS_SCHEMA = _object_schema(
    {
        "project_id": {"type": "string", "description": "项目 ID"},
        "batch_id": {"type": "string", "description": "只取某一规划批的方案，可省略"},
    },
    ["project_id"],
)

_PROJECT_ID_SCHEMA = _object_schema(
    {"project_id": {"type": "string", "description": "项目 ID"}},
    ["project_id"],
)

_PLAN_ID_SCHEMA = _object_schema(
    {"plan_id": {"type": "string", "description": "编排方案 ID"}},
    ["plan_id"],
)

_EPISODE_ID_SCHEMA = _object_schema(
    {"episode_id": {"type": "string", "description": "剧集 ID"}},
    ["episode_id"],
)

_JOB_LIST_SCHEMA = _object_schema(
    {
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 200,
            "description": "最多返回任务数，服务端默认 50、硬上限 200",
        },
        "active_only": {
            "type": "boolean",
            "description": "仅返回未进入 completed/failed/cancelled 终态的任务",
        },
    },
    [],
)

_EMPTY_OBJECT_SCHEMA = _object_schema({}, [])

_TOOLS: list[dict[str, Any]] = [
    {
        "name": "dramaclip_audit_script",
        "description": (
            "审查短剧解说剧本：空钩、编造锚点、跨集因果、集号缺失、剧透、元叙述等硬软检查。"
            "零配置可用（不需要 LLM）。"
        ),
        "inputSchema": _object_schema(
            {
                "script": {
                    "type": "object",
                    "description": "解说剧本：hook、segments[{episode,start,end,text}]、cta",
                    "additionalProperties": True,
                },
                "transcript": {
                    "type": ["array", "null"],
                    "items": {"type": "object", "additionalProperties": True},
                    "description": "原台词数组，用于编造锚点检查；可省略或 null",
                },
            },
            ["script"],
        ),
    },
    {
        "name": "dramaclip_audit_copy",
        "description": (
            "审查逐槽文案：槽位覆盖、行长上限、元叙述等硬软检查。零配置可用（不需要 LLM）。"
        ),
        "inputSchema": _object_schema(
            {
                "lines": {
                    "type": "array",
                    "items": {"type": "object", "additionalProperties": True},
                    "description": "逐槽文案 [{id,text}]",
                },
                "slots": {
                    "type": "array",
                    "items": {"type": "object", "additionalProperties": True},
                    "description": "槽位定义 [{id,task,start,end,lines}]",
                },
                "mode": {
                    "type": "string",
                    "description": (
                        "基础模式 id：raw_clip、intro_narration、cross_narration、"
                        "dialogue_narration、full_narration、long_story、dual_host_chat、"
                        "inner_monologue。轻量审查不解析模板卡覆盖；不确定时可留空。"
                    ),
                },
            },
            ["lines", "slots"],
        ),
    },
    {
        "name": "dramaclip_retell_check",
        "description": (
            "对解说稿做闭卷复述测试（普通观众只听一遍能否复述主线），产出结构化卡点与通过结论。"
            "需要客户端已配置文案 LLM。"
        ),
        "inputSchema": _object_schema(
            {
                "text": {"type": "string", "description": "要质检的解说稿纯文本，不能为空"},
            },
            ["text"],
        ),
    },
    {
        "name": "dramaclip_draft_titles",
        "description": (
            "生成六类句式候选标题（×8）+ 发布文案 + 话题标签。需要客户端已配置文案 LLM。"
        ),
        "inputSchema": _object_schema(
            {
                "narration_texts": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "整条解说文案的分段文本",
                },
                "timeout_s": {
                    "type": "number",
                    "description": "LLM 超时秒数（可选，默认由服务端配置决定）",
                },
            },
            ["narration_texts"],
        ),
    },
    {
        "name": "dramaclip_list_projects",
        "description": "列出本机 DramaClip 项目及项目 ID，作为后续项目级工具的入口。仅桌面内建网关可用。",
        "inputSchema": _EMPTY_OBJECT_SCHEMA,
    },
    {
        "name": "dramaclip_get_project",
        "description": "读取项目设置与已登记剧集；只读，不重新扫描目录。仅桌面内建网关可用。",
        "inputSchema": _PROJECT_ID_SCHEMA,
    },
    {
        "name": "dramaclip_list_modes",
        "description": "列出八个内置模式、内置/用户模板卡及其 id、能力位和当前覆盖；只读。",
        "inputSchema": _EMPTY_OBJECT_SCHEMA,
    },
    {
        "name": "dramaclip_list_analysis_episodes",
        "description": (
            "列出项目各集的分析状态、转写段数、场景数、高光数和音量异常摘要；"
            "只读，不返回完整台词或画面轨。仅桌面内建网关可用。"
        ),
        "inputSchema": _PROJECT_ID_SCHEMA,
    },
    {
        "name": "dramaclip_get_analysis_episode",
        "description": (
            "读取单集分析详情：ASR 台词段、高光、冲突分、画面轨和本集人物表；"
            "需要逐句证据时再按 episode_id 调用。仅桌面内建网关可用。"
        ),
        "inputSchema": _EPISODE_ID_SCHEMA,
    },
    {
        "name": "dramaclip_get_story_understanding",
        "description": (
            "读取项目已生成的故事理解证据层、生成时间和 stale 状态；"
            "未生成时 present=false，不会触发生成或写库。仅桌面内建网关可用。"
        ),
        "inputSchema": _PROJECT_ID_SCHEMA,
    },
    {
        "name": "dramaclip_list_jobs",
        "description": (
            "列出最近的分析、规划、出片等后台任务及状态；可按 active_only 只看进行中任务。"
            "只读，不支持取消、清理或重试任务。仅桌面内建网关可用。"
        ),
        "inputSchema": _JOB_LIST_SCHEMA,
    },
    {
        "name": "dramaclip_produce_chain",
        "description": (
            "生产链一条龙：分析到终态 → 规划到终态；可选 auto_export=true 并在 max_exports（1..3）"
            "内自动批量出片。仅桌面内建网关可用；默认不自动导出，只返回方案批。"
        ),
        "inputSchema": _object_schema(
            {
                "project_id": {"type": "string", "description": "项目 ID"},
                "modes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "出片模板，如 full_narration；未配文案 LLM 时用 raw_clip",
                },
                "k": {"type": "integer", "minimum": 1, "description": "每个模板生成候选数"},
                "auto_export": {
                    "type": "boolean",
                    "description": "是否在规划后自动批量导出，默认 false",
                },
                "max_exports": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3,
                    "description": "auto_export=true 时必填，网关保守上限 3",
                },
                "analysis_timeout_s": {"type": "integer", "minimum": 5},
                "plan_timeout_s": {"type": "integer", "minimum": 5},
            },
            ["project_id", "modes"],
        ),
    },
    {
        "name": "dramaclip_list_plans",
        "description": "列出项目已落库方案，供选择 plan_id；可按 batch_id 过滤。仅桌面内建网关可用。",
        "inputSchema": _LIST_PLANS_SCHEMA,
    },
    {
        "name": "dramaclip_get_plan",
        "description": "读取单条方案详情、文案槽位、门禁状态与 TTS/LLM 成本估算。仅桌面内建网关可用。",
        "inputSchema": _PLAN_ID_SCHEMA,
    },
    {
        "name": "dramaclip_publish_pack",
        "description": "读取方案的标题、发布文案、标签、CTA 与发布前自查清单。仅桌面内建网关可用。",
        "inputSchema": _PLAN_ID_SCHEMA,
    },
    {
        "name": "dramaclip_list_exports",
        "description": "列出项目的导出记录、成片状态与自检结果。仅桌面内建网关可用。",
        "inputSchema": _PROJECT_ID_SCHEMA,
    },
    {
        "name": "dramaclip_export_submit",
        "description": "按 plan_ids 提交出片，返回 exports（export_id/job_id）与 rejected 原因。",
        "inputSchema": _object_schema(
            {
                "plan_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
            },
            ["plan_ids"],
        ),
    },
    {
        "name": "dramaclip_job_status",
        "description": "查询某条 job（分析/规划/出片）的状态、进度与错误。",
        "inputSchema": _object_schema(
            {"job_id": {"type": "string"}},
            ["job_id"],
        ),
    },
    {
        "name": "dramaclip_export_status",
        "description": "查询某条出片记录的终态、结果与自检成绩单。",
        "inputSchema": _object_schema(
            {"export_id": {"type": "string"}},
            ["export_id"],
        ),
    },
]


def _tool_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _error_response(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


class McpServer:
    """无状态 JSON-RPC 处理器；测试可直接喂 message，不碰 stdin/stdout。"""

    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url
        self._token = token

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        route = TOOL_ROUTES.get(name)
        if route is None:
            return _tool_result(f"未知工具：{name}", is_error=True)
        if not isinstance(arguments, dict):
            return _tool_result("tools/call 的 arguments 必须是 JSON 对象", is_error=True)
        path, timeout_s = route
        try:
            payload = call_gateway(
                self._base_url, self._token, path, arguments, timeout_s=timeout_s
            )
        except GatewayError as exc:
            return _tool_result(str(exc), is_error=True)
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        return _tool_result(text)

    def handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error_response(None, -32600, "Invalid Request")
        method = str(message.get("method") or "")
        request_id = message.get("id")
        if request_id is None and (method.startswith("notifications/") or method == ""):
            return None
        if method == "initialize":
            params = message.get("params") or {}
            protocol = str(params.get("protocolVersion") or DEFAULT_PROTOCOL)
            result: Any = {
                "protocolVersion": protocol,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": _TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            if not isinstance(params, dict):
                result = _tool_result("tools/call 的 params 必须是 JSON 对象", is_error=True)
            else:
                result = self._call_tool(params)
        else:
            return _error_response(request_id, -32601, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(server: McpServer) -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            response: Any = _error_response(None, -32700, f"Parse error: {exc}")
        else:
            if isinstance(message, list):
                response = [
                    item for entry in message if (item := server.handle(entry)) is not None
                ]
            else:
                response = server.handle(message)
        if response is None:
            continue
        sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=None, help="Agent 网关地址，如 http://127.0.0.1:8340")
    parser.add_argument("--token", default=None, help="Bearer token；缺省从环境变量或本机库读取")
    args = parser.parse_args(argv)
    base_url, token = resolve_config(url=args.url, token=args.token)
    return serve(McpServer(base_url, token))


if __name__ == "__main__":
    sys.exit(main())
