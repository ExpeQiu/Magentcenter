"""远程 MCP 配对。客户端只带 URL 里的配对码，不安装本机程序。"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

from sqlalchemy import select

from app.models.db import FleetNodeRecord, McpPairRecord, get_session_factory

logger = logging.getLogger(__name__)

PAIR_TTL_SECONDS = 600
SUPPORTED_VERSIONS = ("2025-03-26", "2025-06-18", "2024-11-05")
SERVER_NAME = "agentcenter"


class McpPairError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _now() -> datetime:
    return datetime.utcnow()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _node_id() -> str:
    return "mcp-" + secrets.token_hex(4)


async def mint_pair(base_url: str) -> dict[str, Any]:
    code = secrets.token_urlsafe(18)
    factory = get_session_factory()
    async with factory() as session:
        session.add(
            McpPairRecord(
                id=secrets.token_hex(16),
                code_hash=_hash(code),
                expires_at=_now() + timedelta(seconds=PAIR_TTL_SECONDS),
            )
        )
        await session.commit()
    base = base_url.rstrip("/")
    logger.info("mcp pair minted ttl_s=%s", PAIR_TTL_SECONDS)
    return {"pair_url": f"{base}/mcp?pair={quote(code, safe='')}", "expires_in": PAIR_TTL_SECONDS}


async def revoke_node(node_id: str) -> None:
    node_id = (node_id or "").strip().lower()
    if not node_id:
        return
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(select(McpPairRecord).where(McpPairRecord.node_id == node_id))
        ).scalars().all()
        for row in rows:
            await session.delete(row)
        if rows:
            await session.commit()
            logger.info("mcp session revoked node=%s count=%d", node_id, len(rows))


def _client_name(params: dict[str, Any]) -> str:
    info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
    name = str(info.get("name") or "MCP 客户端").strip() or "MCP 客户端"
    return name[:128]


def _protocol_version(params: dict[str, Any]) -> str:
    asked = str(params.get("protocolVersion") or "")
    if asked in SUPPORTED_VERSIONS:
        return asked
    return SUPPORTED_VERSIONS[0]


async def _session_row(session_id: str) -> McpPairRecord | None:
    if not session_id:
        return None
    factory = get_session_factory()
    async with factory() as session:
        return (
            await session.execute(
                select(McpPairRecord).where(McpPairRecord.session_hash == _hash(session_id))
            )
        ).scalar_one_or_none()


async def open_session(code: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    code = (code or "").strip()
    if not code:
        raise McpPairError(401, "需要配对码")
    now = _now()
    session_id = secrets.token_urlsafe(32)
    node_id = _node_id()
    name = _client_name(params)
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(select(McpPairRecord).where(McpPairRecord.code_hash == _hash(code)))
        ).scalar_one_or_none()
        if row is None:
            logger.info("mcp initialize rejected reason=unknown-code")
            raise McpPairError(401, "配对码无效")
        if row.consumed_at is not None or row.session_hash:
            logger.info("mcp initialize rejected reason=used")
            raise McpPairError(401, "配对码已使用")
        if row.expires_at is None or now > row.expires_at:
            logger.info("mcp initialize rejected reason=expired")
            raise McpPairError(401, "配对码已过期")
        existing = await session.get(FleetNodeRecord, node_id)
        if existing is not None:
            node_id = _node_id()
        session.add(
            FleetNodeRecord(
                id=node_id,
                name=name,
                bound=1,
                mode="mcp",
                platform="mcp",
                agents_json="[]",
                seen_json="[]",
                runtimes_json="[]",
                hostname="",
                last_seen=now,
                updated_at=now,
            )
        )
        row.consumed_at = now
        row.session_hash = _hash(session_id)
        row.node_id = node_id
        await session.commit()
    version = _protocol_version(params)
    logger.info("mcp paired node=%s name=%s", node_id, name)
    return session_id, {
        "protocolVersion": version,
        "capabilities": {"tools": {}},
        "serverInfo": {"name": SERVER_NAME, "version": "0.2.0"},
    }


async def require_session(session_id: str) -> dict[str, str]:
    row = await _session_row(session_id)
    if row is None or not row.node_id:
        raise McpPairError(404, "会话不存在")
    factory = get_session_factory()
    async with factory() as session:
        node = await session.get(FleetNodeRecord, row.node_id)
        if node is None or not node.bound:
            raise McpPairError(404, "会话不存在")
        now = _now()
        node.last_seen = now
        node.updated_at = now
        await session.commit()
        logger.info("mcp session touch node=%s", node.id)
        return {"id": node.id, "name": node.name}


async def ping(session_id: str) -> dict[str, str]:
    found = await require_session(session_id)
    logger.info("mcp ping node=%s", found["id"])
    return found


async def register_agents(session_id: str, agents: Any, hostname: str = "") -> dict[str, Any]:
    """把这台 MCP 端报上来的子智能体写入名册。空名单表示平台上目前没有可登记的智能体。"""
    from app.core.fleet import _clean_agents, _dump_agents, _dump_runtimes, _load_agents, _runtimes

    found = await require_session(session_id)
    cleaned = _clean_agents(agents)
    host = (hostname or "").strip()[:128]
    factory = get_session_factory()
    async with factory() as session:
        node = await session.get(FleetNodeRecord, found["id"])
        if node is None or not node.bound:
            raise McpPairError(404, "会话不存在")
        previous = _load_agents(node.agents_json)
        dumped = _dump_agents(cleaned)
        now = _now()
        node.agents_json = dumped
        node.seen_json = dumped
        node.runtimes_json = _dump_runtimes(_runtimes([item["runtime"] for item in cleaned]))
        if host:
            node.hostname = host
        node.last_seen = now
        node.updated_at = now
        await session.commit()
    fresh = {(item["runtime"], item["id"]) for item in cleaned}
    removed = [item for item in previous if (item["runtime"], item["id"]) not in fresh]
    if removed:
        from app.core import ant as ant_service

        await ant_service.forget_agents(found["id"], removed)
        logger.info(
            "mcp agents unregistered node=%s agents=%s",
            found["id"],
            ",".join(item["id"] for item in removed),
        )
    logger.info("mcp agents registered node=%s count=%d", found["id"], len(cleaned))
    return {"id": found["id"], "name": found["name"], "agents": cleaned}


async def claim_task(session_id: str, *, fenced_start: bool = False,
                     start_id: str = "", generation: int | None = None) -> dict[str, Any]:
    from app.core.execution import claim_next, set_delivery_ack

    node = await require_session(session_id)
    if start_id:
        if type(generation) is not int or generation < 1:
            raise McpPairError(400, "需要有效的执行代次")
        for ack in ("received", "applied"):
            await set_delivery_ack(start_id, ack, generation=generation, node_id=node["id"])
        return {"started": start_id}
    task = await claim_next(node["id"], transport="mcp", fenced_start=fenced_start)
    if task:
        task["id"] = task["task_id"]
    return {"task": task}


async def finish_task(session_id: str, task_id: str, status: str, output: str = "",
                      error: str = "", execution_id: str = "",
                      generation: int | None = None) -> dict[str, Any]:
    from app.core.execution import finish_execution
    from app.models.db import TaskRecord

    node = await require_session(session_id)
    async with get_session_factory()() as session:
        task = await session.get(TaskRecord, task_id)
        if task is None or task.node_id != node["id"]:
            raise McpPairError(404, "任务不存在")
        if task.status == "queued":
            raise McpPairError(409, "任务尚未启动")
        if task.status == status and (task.output != output or task.error != error):
            raise McpPairError(409, "结果与已保存的记录冲突")
    await finish_execution(node["id"], task_id=task_id, execution_id=execution_id,
                           generation=generation, status=status, output=output, error=error)
    return {"id": task_id, "status": status, "output": output}
