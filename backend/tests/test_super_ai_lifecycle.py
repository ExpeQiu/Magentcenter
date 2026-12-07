import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import update

from app.core import execution, supervisor
from app.core.chain import append_chain, list_chain
from app.core.identity import load_or_create_identity
from app.core.super_ai import select_equivalent_node
from app.core.super_ai_delivery import deliver_pending
from app.core.super_ai_session import recent
from app.models.db import ExecutionRecord, TaskRecord, create_tables, get_session_factory, init_db


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/lifecycle.db")


async def add_task():
    await create_tables()
    ident = load_or_create_identity()
    async with get_session_factory()() as session:
        session.add(TaskRecord(
            id="task", node_id=ident.node_id, owner_center_id=ident.center_id,
            prompt="test", runtime="openclaw", agent_id="main", status="queued",
        ))
        await session.commit()
    return ident.node_id


def test_result_delivered_after_restart_and_only_once(database):
    async def submit():
        await add_task()
        await append_chain(
            kind="turn", task_id="task", run_id="run", actor_id="console", channel="web",
            detail={"session_id": "session", "reply": "已派发"}, follow_task=True,
        )
        assert await deliver_pending() == 0
        async with get_session_factory()() as session:
            await session.execute(update(TaskRecord).where(TaskRecord.id == "task").values(
                status="completed", output="这是结果", updated_at=datetime.utcnow() + timedelta(minutes=10),
            ))
            await session.commit()

    async def resume():
        await asyncio.gather(deliver_pending(), deliver_pending())
        turns = await list_chain(task_id="task")
        assert [row.detail["reply"] for row in turns if row.detail.get("followup")] == ["这是结果"]
        assert await recent("session") == [{"role": "assistant", "text": "这是结果"}]
        assert await deliver_pending() == 0

    asyncio.run(submit())
    asyncio.run(resume())


async def expire(execution_id):
    async with get_session_factory()() as session:
        await session.execute(update(ExecutionRecord).where(ExecutionRecord.id == execution_id).values(
            lease_expires_at=datetime.utcnow() - timedelta(minutes=2),
        ))
        await session.commit()


def test_expired_unstarted_assignment_is_reclaimed_and_old_finish_rejected(database):
    async def scenario():
        node = await add_task()
        first = await execution.claim_next(node, fenced_start=True)
        old_id = first["execution_id"]
        await execution.set_delivery_ack(old_id, "received", generation=1, node_id=node)
        await expire(old_id)
        assert (await supervisor.run_once())["reclaimed"] == 1
        assert await execution.claim_next(node) is None
        second = await execution.claim_next(node, fenced_start=True)
        new_id = second["execution_id"]
        assert new_id != old_id and second["assignment_generation"] == 2
        with pytest.raises(execution.ClaimError, match="stale"):
            await execution.finish_execution(node, task_id="task", execution_id=old_id, status="completed", generation=1)
        with pytest.raises(execution.ClaimError, match="another node"):
            await execution.set_delivery_ack(new_id, "received", generation=2, node_id="other")
        await execution.set_delivery_ack(new_id, "received", generation=2, node_id=node)
        await execution.set_delivery_ack(new_id, "applied", generation=2, node_id=node)
        result = {"task_id": "task", "execution_id": new_id, "status": "completed", "generation": 2}
        await execution.finish_execution(node, **result)
        assert (await execution.finish_execution(node, **result))["duplicate"]

    asyncio.run(scenario())


def test_expired_started_assignment_is_escalated_without_relaunch(database):
    async def scenario():
        node = await add_task()
        claim = await execution.claim_next(node, fenced_start=True)
        current_id = claim["execution_id"]
        await execution.set_delivery_ack(current_id, "received", generation=1, node_id=node)
        await execution.set_delivery_ack(current_id, "applied", generation=1, node_id=node)
        await expire(current_id)
        assert (await supervisor.run_once())["reclaimed"] == 0
        assert await execution.claim_next(node, fenced_start=True) is None
        assert any(row["kind"] == "lease_expired" for row in await supervisor.list_open())

    asyncio.run(scenario())


def test_balances_equivalent_agents_and_preserves_named_node():
    common = {"runtime": "openclaw", "agent_id": "research", "local": False, "score": 10}
    busy = dict(common, node_id="node-a", dispatch_node={"id": "node-a", "name": "桌面甲", "running_count": 1})
    free = dict(common, node_id="node-b", dispatch_node={
        "id": "node-b", "name": "桌面乙", "running_count": 2, "execution_slots": 3,
    })
    assert select_equivalent_node("调查", busy, [busy, free]) == free
    assert select_equivalent_node("用桌面甲调查", busy, [busy, free]) == busy
