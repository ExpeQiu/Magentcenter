"""回收已落盘的任务终态，并将结果只交付一次。"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

from sqlalchemy import select, update

from app.core.chain import _clip, _detail
from app.core.super_ai_session import _clip as clip_message
from app.models.db import (
    ChainRecord,
    ConversationMessageRecord,
    SuperAiFollowupRecord,
    TaskRecord,
    get_session_factory,
)

logger = logging.getLogger(__name__)
_TERMINAL = {"completed", "failed", "cancelled", "timeout"}


async def register(session, turn: ChainRecord) -> None:
    if await session.get(SuperAiFollowupRecord, turn.run_id) is not None:
        return
    session.add(SuperAiFollowupRecord(
        run_id=turn.run_id,
        task_id=turn.task_id,
        payload_json=json.dumps({
            "actor_id": turn.actor_id,
            "channel": turn.channel,
            "summary": turn.summary,
            **json.loads(turn.detail_json),
        }, ensure_ascii=False),
    ))


async def deliver_pending(limit: int = 50) -> int:
    from app.core.super_ai import followup_reply

    factory = get_session_factory()
    async with factory() as session:
        ready = (
            await session.execute(
                select(SuperAiFollowupRecord.run_id)
                .join(TaskRecord, TaskRecord.id == SuperAiFollowupRecord.task_id)
                .where(SuperAiFollowupRecord.delivered_at.is_(None), TaskRecord.status.in_(_TERMINAL))
                .order_by(TaskRecord.updated_at, SuperAiFollowupRecord.run_id)
                .limit(limit)
            )
        ).scalars().all()
    delivered = 0
    for run_id in ready:
        async with factory() as session:
            # 更新是事务内第一条语句，避免两个消费者同时写同一结果。
            claimed = await session.execute(
                update(SuperAiFollowupRecord)
                .where(SuperAiFollowupRecord.run_id == run_id, SuperAiFollowupRecord.delivered_at.is_(None))
                .values(delivered_at=datetime.utcnow())
            )
            if not claimed.rowcount:
                continue
            receipt = await session.get(SuperAiFollowupRecord, run_id)
            task = await session.get(TaskRecord, receipt.task_id)
            if task is None or task.status not in _TERMINAL:
                await session.rollback()
                continue
            data = json.loads(receipt.payload_json)
            reply = followup_reply(data.get("reply", ""), task.status, task.output, task.error)
            if reply:
                session_id = data.get("session_id", "")
                session.add(ChainRecord(
                    kind="turn", run_id=run_id, task_id=task.id,
                    actor_id=data.get("actor_id", ""), channel=data.get("channel", ""),
                    intent="dispatch", status=task.status, summary=_clip(data.get("summary") or reply),
                    detail_json=_detail({
                        "session_id": session_id, "reply": reply, "origin": "super_ai",
                        "href": data.get("href", ""), "service": data.get("service", ""),
                        "followup": True,
                    }),
                ))
                if session_id:
                    session.add(ConversationMessageRecord(
                        id=str(uuid.uuid4()), conversation_id=session_id, role="assistant",
                        content=clip_message(reply), channel="super-ai", task_id=task.id,
                        idempotency_key=f"super-ai-result:{run_id}", created_at=datetime.utcnow(),
                    ))
            await session.commit()
            delivered += 1
            logger.info("super_ai result delivered run_id=%s task_id=%s status=%s", run_id, task.id, task.status)
    return delivered
