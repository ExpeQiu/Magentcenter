"""One-command authorizations and authenticated device observations."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import case, select, update
from sqlalchemy.exc import IntegrityError

from app.domain.superagent.policy import gate, load_policy
from app.models.db import HardwareCommandRecord, NodeCredentialRecord, get_session_factory

logger = logging.getLogger(__name__)
Command = HardwareCommandRecord


class HardwareCommandError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        self.status_code = status_code
        super().__init__(detail)


def _policy_version(actor: str, command: str) -> int:
    try:
        policy = load_policy(strict=True)
    except (OSError, ValueError, TypeError) as exc:
        raise HardwareCommandError("hardware policy unavailable", 503) from exc
    decision = gate(source="web", actor_id=actor, addressed=True, policy=policy)
    if not decision.would_accept or (policy.mode == "off" and command != "emergency_stop"):
        raise HardwareCommandError("hardware dispatch denied by policy", 403)
    return decision.policy_version


def _json(value: dict) -> str:
    try:
        encoded = json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise HardwareCommandError("invalid hardware JSON") from exc
    if len(encoded) > 4096:
        raise HardwareCommandError("hardware JSON exceeds 4096 characters")
    return encoded


def _row(row: Command, *, include_payload: bool = False) -> dict:
    now = datetime.utcnow()
    status = row.status
    expired = row.expires_at is None or row.expires_at <= now
    if not row.policy_version or expired:
        if status in {"authorized", "applied"}:
            status = "uncertain"
        elif status in {"queued", "claimed", "delivered"}:
            status = "rejected"
    result = {
        "id": row.id,
        "device_id": row.device_id,
        "command": row.command,
        "status": status,
        "expires_at": row.expires_at.isoformat() + "Z" if row.expires_at else "",
    }
    if row.result_json:
        result["observation"] = json.loads(row.result_json)
        result["reported_at"] = row.applied_at.isoformat() + "Z"
    if include_payload and status == "authorized":
        result["payload"] = json.loads(row.payload_json)
    return result


def _target(device: NodeCredentialRecord):
    return (
        (NodeCredentialRecord.node_id == device.node_id)
        & (NodeCredentialRecord.token_hash == device.token_hash)
        & (NodeCredentialRecord.role == "hardware")
        & (NodeCredentialRecord.revoked == 0)
    )


async def enqueue(
    device_id: str,
    command: str,
    *,
    actor: str,
    payload: dict | None = None,
    idempotency_key: str = "",
    ttl_seconds: int = 120,
) -> dict:
    device_id, command = device_id.strip(), command.strip()
    if not device_id or not command or len(device_id) > 64 or len(command) > 64:
        raise HardwareCommandError("invalid device_id or command")
    if not 1 <= ttl_seconds <= 120:
        raise HardwareCommandError("ttl_seconds must be between 1 and 120")
    key = idempotency_key.strip() or str(uuid.uuid4())
    if len(key) > 128:
        raise HardwareCommandError("idempotency_key exceeds 128 characters")
    encoded = _json(payload or {})
    version = _policy_version(actor, command)
    async with get_session_factory()() as session:
        target = await session.get(NodeCredentialRecord, device_id)
        if target is None or target.revoked or target.role != "hardware":
            raise HardwareCommandError("hardware device not enrolled", 404)
        row = Command(
            id=str(uuid.uuid4()), device_id=device_id, command=command,
            payload_json=encoded, idempotency_key=key, status="queued",
            expires_at=datetime.utcnow() + timedelta(seconds=ttl_seconds),
            policy_version=version, actor=actor, target_credential=target.token_hash,
        )
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            old = await session.scalar(select(Command).where(Command.idempotency_key == key))
            if old is None:
                raise
            if (old.device_id, old.command, old.payload_json, old.actor) != (
                device_id, command, encoded, actor,
            ):
                raise HardwareCommandError("idempotency key already used", 409)
            return _row(old)
        logger.info("hardware command queued id=%s device=%s", row.id, device_id)
        return _row(row)


async def get_status(command_id: str) -> dict:
    async with get_session_factory()() as session:
        row = await session.get(Command, command_id)
        if row is None:
            raise HardwareCommandError("hardware command not found", 404)
        return _row(row)


async def cancel(command_id: str) -> dict:
    async with get_session_factory()() as session:
        changed = await session.execute(
            update(Command).where(Command.id == command_id, Command.status.in_(("queued", "claimed")))
            .values(status="rejected")
        )
        row = await session.get(Command, command_id)
        if row is None:
            raise HardwareCommandError("hardware command not found", 404)
        if not changed.rowcount and row.status != "rejected":
            raise HardwareCommandError("hardware command already dispatched", 409)
        await session.commit()
        return _row(row)


async def claim_next(device: NodeCredentialRecord) -> dict | None:
    async with get_session_factory()() as session:
        credential_current = select(NodeCredentialRecord.node_id).where(_target(device)).exists()
        candidate = (
            select(Command.id)
            .where(
                Command.device_id == device.node_id, Command.target_credential == device.token_hash,
                Command.status == "queued", Command.expires_at > datetime.utcnow(),
            )
            .order_by(case((Command.command == "emergency_stop", 0), else_=1), Command.created_at, Command.id)
            .limit(1).scalar_subquery()
        )
        row = await session.scalar(
            update(Command).where(Command.id == candidate, Command.status == "queued", credential_current)
            .values(status="claimed").returning(Command)
        )
        await session.commit()
        if row is None:
            return None
        receipt = _row(row)
        return {key: receipt[key] for key in ("id", "status", "expires_at")}


async def _device_command(session, command_id: str, device: NodeCredentialRecord) -> Command:
    row = await session.get(Command, command_id)
    if row is None or row.device_id != device.node_id or row.target_credential != device.token_hash:
        raise HardwareCommandError("hardware command not found", 404)
    return row


async def authorize_start(command_id: str, device: NodeCredentialRecord) -> dict:
    async with get_session_factory()() as session:
        row = await _device_command(session, command_id, device)
        if _row(row)["status"] != "claimed":
            raise HardwareCommandError("hardware command cannot be started", 409)
        if _policy_version(row.actor, row.command) != row.policy_version:
            raise HardwareCommandError("hardware authorization changed", 403)
        credential_current = select(NodeCredentialRecord.node_id).where(_target(device)).exists()
        updated = await session.scalar(
            update(Command).where(
                Command.id == command_id, Command.status == "claimed",
                Command.expires_at > datetime.utcnow(), credential_current,
            ).values(status="authorized").returning(Command)
        )
        if updated is None:
            raise HardwareCommandError("hardware command cannot be started", 409)
        if _policy_version(row.actor, row.command) != row.policy_version:
            raise HardwareCommandError("hardware authorization changed", 403)
        await session.commit()
        logger.info("hardware dispatch authorized id=%s device=%s", command_id, device.node_id)
        return _row(updated, include_payload=True)


async def report(command_id: str, device: NodeCredentialRecord, outcome: str, observation: dict) -> dict:
    if outcome not in {"verified", "failed", "uncertain"}:
        raise HardwareCommandError("invalid hardware outcome")
    if outcome == "verified" and not observation:
        raise HardwareCommandError("a verified outcome requires an observation")
    encoded = _json(observation)
    async with get_session_factory()() as session:
        command = await _device_command(session, command_id, device)
        if command.command == "emergency_stop" and outcome == "verified" and observation.get("stopped") is not True:
            raise HardwareCommandError("a verified emergency stop requires stopped=true")
        credential_current = select(NodeCredentialRecord.node_id).where(_target(device)).exists()
        row = await session.scalar(
            update(Command).where(Command.id == command_id, Command.status == "authorized", credential_current)
            .values(status=outcome, result_json=encoded, applied_at=datetime.utcnow()).returning(Command)
        )
        if row is None:
            row = await session.get(Command, command_id, populate_existing=True)
            if row.status != outcome or row.result_json != encoded:
                raise HardwareCommandError("hardware outcome cannot be recorded", 409)
        await session.commit()
        return _row(row)


async def revoke_device(device_id: str) -> dict:
    async with get_session_factory()() as session:
        device = await session.get(NodeCredentialRecord, device_id)
        if device is None or device.role != "hardware":
            raise HardwareCommandError("hardware device not enrolled", 404)
        device.revoked = 1
        await session.execute(
            update(Command).where(
                Command.device_id == device_id, Command.status.in_(("queued", "claimed")),
            ).values(status="rejected")
        )
        await session.commit()
        logger.info("hardware credential revoked device=%s", device_id)
        return {"device_id": device_id, "revoked": True}
