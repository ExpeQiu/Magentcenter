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


async def _bound_node(node_id: str) -> FleetNodeRecord | None:
    factory = get_session_factory()
    async with factory() as session:
        row = await session.get(FleetNodeRecord, node_id)
        if row is None or not row.bound:
            return None
        return row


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
    node = await _bound_node(row.node_id)
    if node is None:
        raise McpPairError(404, "会话不存在")
    return {"id": node.id, "name": node.name}


async def ping(session_id: str) -> dict[str, str]:
    found = await require_session(session_id)
    logger.info("mcp ping node=%s", found["id"])
    return found
