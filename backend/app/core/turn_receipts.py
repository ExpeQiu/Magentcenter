"""Durable request reservation and conversation subscription for Super AI."""
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.models.db import TurnRequestRecord, SuperAiFollowupRecord, get_session_factory
from app.models.schemas import SuperAiTurnResponse


@dataclass
class Turn:
    run_id: str
    actor: str
    channel: str
    session_id: str
    key: str = ""
    task_id: str = ""


current: ContextVar[Turn | None] = ContextVar("current_turn", default=None)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def reserve(turn, payload):
    fingerprint = digest(payload)
    async with get_session_factory()() as session:
        session.add(TurnRequestRecord(key=turn.key, digest=fingerprint, run_id=turn.run_id))
        try:
            await session.commit()
            return None
        except IntegrityError:
            await session.rollback()
        saved = await session.get(TurnRequestRecord, turn.key)
        if saved is None or saved.digest != fingerprint:
            raise HTTPException(409, "同一请求编号对应了不同内容")
        if saved.response:
            return SuperAiTurnResponse.model_validate_json(saved.response)
        if saved.task_id:
            return SuperAiTurnResponse(run_id=saved.run_id, intent="dispatch", service="tasks",
                                       task_id=saved.task_id, dispatch=True, reply="任务已登记。")
        raise HTTPException(409, "请求已登记，正在处理或等待核对")


async def subscribe(session, task, *, href=""):
    turn = current.get()
    if not turn or turn.task_id or task.origin != "super_ai":
        return
    turn.task_id = task.id
    if turn.key:
        record = await session.get(TurnRequestRecord, turn.key)
        record.task_id = task.id
    session.add(SuperAiFollowupRecord(
        run_id=turn.run_id, task_id=task.id,
        payload_json=json.dumps(dict(session_id=turn.session_id, actor_id=turn.actor,
                                     channel=turn.channel, service="tasks", href=href, summary=task.prompt[:300]),
                                ensure_ascii=False),
    ))


async def run_turn(handler, text, request_id, kwargs):
    actor = kwargs.get("client_id") or kwargs.get("subject_id") or "local"
    channel = kwargs.get("channel", "web")
    turn = Turn(uuid.uuid4().hex, actor, channel, kwargs.get("session_id", ""))
    if request_id:
        turn.key = digest([kwargs["workspace_slug"], actor, channel, request_id])
        pending = kwargs.get("pending")
        replay = await reserve(turn, [text, turn.session_id, kwargs.get("confirmation_id", ""),
                                      kwargs.get("last_href", ""), pending.model_dump() if pending else None])
        if replay:
            return replay
    token = current.set(turn)
    try:
        response = await handler(text, **kwargs)
        if turn.key:
            async with get_session_factory()() as session:
                record = await session.get(TurnRequestRecord, turn.key)
                record.response = response.model_dump_json()
                await session.commit()
        return response
    finally:
        current.reset(token)
