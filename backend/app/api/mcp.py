"""云端远程 MCP。配对码在 URL 里，会话标识在响应头里。"""

import asyncio
import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.core.execution import ClaimError
from app.core.mcp_pair import (
    McpPairError,
    claim_task,
    finish_task,
    mint_pair,
    open_session,
    ping,
    register_agents,
    require_session,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp"])
DEFAULT_VERSION = "2025-03-26"


def _public_base(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    if host:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        return f"{scheme}://{host.split(',')[0].strip()}"
    return str(request.base_url).rstrip("/")


def _rpc_error(req_id, code: int, message: str, status: int) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=status,
    )


def _result(req_id, result: dict, session_id: str = "", version: str = DEFAULT_VERSION) -> JSONResponse:
    response = JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})
    if session_id:
        response.headers["Mcp-Session-Id"] = session_id
    response.headers["MCP-Protocol-Version"] = version
    return response


@router.post("/api/mcp/pair")
async def create_pair(request: Request):
    minted = await mint_pair(_public_base(request))
    return minted


async def _listen(session_id: str):
    yield ": connected\n\n"
    try:
        while True:
            await asyncio.sleep(15)
            yield ": keepalive\n\n"
    except asyncio.CancelledError:
        return


@router.get("/mcp")
async def mcp_listen(request: Request):
    session_id = request.headers.get("mcp-session-id") or ""
    if not session_id:
        return _rpc_error(None, -32001, "需要会话", 400)
    try:
        await require_session(session_id)
    except McpPairError as exc:
        return _rpc_error(None, -32001, exc.detail, exc.status_code)
    return StreamingResponse(
        _listen(session_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Mcp-Session-Id": session_id,
            "MCP-Protocol-Version": DEFAULT_VERSION,
        },
    )


@router.post("/mcp")
async def mcp_message(request: Request):
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return _rpc_error(None, -32700, "解析失败", 400)
    if not isinstance(body, dict):
        return _rpc_error(None, -32600, "需要单条 JSON-RPC", 400)
    method = str(body.get("method") or "")
    req_id = body.get("id")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    session_id = request.headers.get("mcp-session-id") or ""
    version = request.headers.get("mcp-protocol-version") or DEFAULT_VERSION
    try:
        if method == "initialize":
            code = request.query_params.get("pair") or ""
            sid, result = await open_session(code, params)
            return _result(req_id, result, sid, str(result.get("protocolVersion") or version))
        if not session_id:
            return _rpc_error(req_id, -32001, "需要会话", 400)
        if method == "ping":
            await require_session(session_id)
            return _result(req_id, {}, session_id, version)
        if method == "notifications/initialized" or method.startswith("notifications/"):
            await require_session(session_id)
            response = Response(status_code=202)
            response.headers["Mcp-Session-Id"] = session_id
            return response
        if method == "tools/list":
            await require_session(session_id)
            return _result(
                req_id,
                {
                    "tools": [
                        {
                            "name": "ping",
                            "description": "返回这台已配对端的 id 和名称",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                        {
                            "name": "claim_task",
                            "description": "领取本节点任务，或使用 start_id 确认启动",
                            "inputSchema": {"type": "object", "properties": {
                                "fenced_start": {"type": "boolean"},
                                "start_id": {"type": "string"},
                                "generation": {"type": "integer"},
                            }},
                        },
                        {
                            "name": "finish_task",
                            "description": "把这条 MCP 端领到的任务写成完成或失败",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "task_id": {"type": "string"},
                                    "execution_id": {"type": "string"},
                                    "generation": {"type": "integer"},
                                    "status": {"type": "string"},
                                    "output": {"type": "string"},
                                    "error": {"type": "string"},
                                },
                                "required": ["task_id", "status"],
                            },
                        },
                        {
                            "name": "register_agents",
                            "description": "登记这台本地PC智能体平台上的全部子智能体",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "agents": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "id": {"type": "string"},
                                                "name": {"type": "string"},
                                                "runtime": {"type": "string"},
                                                "model": {"type": "string"},
                                                "duty": {"type": "string"},
                                            },
                                            "required": ["id", "runtime"],
                                        },
                                    },
                                    "hostname": {"type": "string"},
                                },
                                "required": ["agents"],
                            },
                        },
                    ]
                },
                session_id,
                version,
            )
        if method == "resources/list":
            await require_session(session_id)
            return _result(req_id, {"resources": []}, session_id, version)
        if method == "prompts/list":
            await require_session(session_id)
            return _result(req_id, {"prompts": []}, session_id, version)
        if method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if name == "ping":
                found = await ping(session_id)
            elif name == "claim_task":
                found = await claim_task(
                    session_id, fenced_start=arguments.get("fenced_start") is True,
                    start_id=str(arguments.get("start_id") or ""),
                    generation=arguments.get("generation"),
                )
            elif name == "finish_task":
                found = await finish_task(
                    session_id,
                    str(arguments.get("task_id") or ""),
                    str(arguments.get("status") or ""),
                    str(arguments.get("output") or ""),
                    str(arguments.get("error") or ""),
                    str(arguments.get("execution_id") or ""),
                    arguments.get("generation"),
                )
            elif name == "register_agents":
                found = await register_agents(
                    session_id,
                    arguments.get("agents"),
                    str(arguments.get("hostname") or ""),
                )
            else:
                return _rpc_error(req_id, -32602, "未知工具", 200)
            return _result(
                req_id,
                {"content": [{"type": "text", "text": json.dumps(found, ensure_ascii=False)}]},
                session_id,
                version,
            )
        return _rpc_error(req_id, -32601, "未知方法", 200)
    except (McpPairError, ClaimError) as exc:
        logger.info("mcp rejected method=%s status=%s", method or "-", exc.status_code)
        return _rpc_error(req_id, -32001, getattr(exc, "detail", str(exc)), exc.status_code)
