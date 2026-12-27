"""本机模拟：真实 HTTP 派发，模拟节点领取、完成、失联。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.config import get_settings
from app.core.super_ai_delivery import deliver_pending
from app.core.supervisor import run_once
from app.core.task_manager import TaskManager
from app.models.db import ExecutionRecord, FleetNodeRecord, create_tables, get_session_factory, init_db

logger = logging.getLogger(__name__)

ENTRY = "SoakTest1"
ENROLL = "soak-token"
AGENT = {
    "id": "researcher",
    "runtime": "openclaw",
    "name": "调研员",
    "duty": "整理纪要",
}


class _Registry:
    async def list_agents(self, force_refresh: bool = False):
        return []

    async def check_all_health(self):
        return []

    async def get_agent(self, agent_id, runtime=None):
        return None


class _Monitor:
    def __init__(self, settings):
        self.settings = settings


@dataclass
class Node:
    node_id: str
    name: str
    fleet_token: str
    v2_token: str


@dataclass
class World:
    client: TestClient
    session: dict[str, str]
    nodes: dict[str, Node]

    def turn(self, text: str, session_id: str, node_id: str) -> dict:
        from app.core import super_ai_llm as llm

        llm.inject_mock(
            {
                "action": "dispatch",
                "node_id": node_id,
                "runtime": "openclaw",
                "agent_id": "researcher",
                "prompt": text,
                "text": "已交给调研员",
            }
        )
        try:
            response = self.client.post(
                "/api/super-ai/turn",
                headers=self.session,
                json={"text": text, "workspace_slug": "cyber", "session_id": session_id},
            )
        finally:
            llm.inject_mock(None)
        assert response.status_code == 200, response.text
        body = response.json()
        logger.info(
            "soak turn run_id=%s task_id=%s dispatch=%s intent=%s",
            body.get("run_id"),
            body.get("task_id") or "-",
            body.get("dispatch"),
            body.get("intent"),
        )
        return body

    def task(self, task_id: str) -> dict:
        response = self.client.get(f"/api/tasks/{task_id}", headers=self.session)
        assert response.status_code == 200, response.text
        return response.json()

    def messages(self, session_id: str) -> list[dict]:
        response = self.client.get(f"/api/super-ai/session/{session_id}", headers=self.session)
        assert response.status_code == 200, response.text
        return response.json()["messages"]

    def chain(self, run_id: str) -> list[dict]:
        response = self.client.get("/api/chain", params={"run_id": run_id}, headers=self.session)
        assert response.status_code == 200, response.text
        return response.json()

    def attention(self) -> list[dict]:
        response = self.client.get("/api/v2/attention", headers=self.session)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def claim(self, node: Node, *, fenced: bool = True) -> dict:
        response = self.client.post(
            "/api/v2/commands/claim-next",
            headers={"X-Node-Token": node.v2_token},
            json={"protocol_version": 2, "fenced_start": fenced},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        logger.info(
            "soak claim node=%s accepted=%s task_id=%s execution_id=%s generation=%s",
            node.node_id,
            body.get("accepted"),
            body.get("task_id") or "-",
            body.get("execution_id") or "-",
            body.get("assignment_generation"),
        )
        return body

    def ack(self, node: Node, execution_id: str, ack: str, generation: int) -> None:
        response = self.client.post(
            f"/api/v2/executions/{execution_id}/delivery-ack",
            headers={"X-Node-Token": node.v2_token},
            json={"ack": ack, "assignment_generation": generation, "protocol_version": 2},
        )
        assert response.status_code == 200, response.text

    def finish(
        self,
        node: Node,
        *,
        task_id: str,
        execution_id: str,
        generation: int,
        status: str = "completed",
        output: str = "",
        error: str = "",
    ):
        return self.client.post(
            "/api/v2/commands/finish",
            headers={"X-Node-Token": node.v2_token},
            json={
                "protocol_version": 2,
                "task_id": task_id,
                "execution_id": execution_id,
                "status": status,
                "output": output,
                "error": error,
                "assignment_generation": generation,
            },
        )

    def heartbeat(self, node: Node) -> None:
        response = self.client.post(
            "/api/fleet/heartbeat",
            headers={"X-Node-Token": node.fleet_token},
            json={"runtimes": ["openclaw"], "agents": [AGENT]},
        )
        assert response.status_code == 200, response.text


def _run(coro):
    return asyncio.run(coro)


def _pump() -> tuple[int, dict]:
    async def once():
        delivered = await deliver_pending()
        tick = await run_once()
        logger.info("soak pump delivered=%s tick=%s", delivered, tick)
        return delivered, tick

    return _run(once())


def _age_lease(execution_id: str) -> None:
    async def once():
        async with get_session_factory()() as session:
            await session.execute(
                update(ExecutionRecord)
                .where(ExecutionRecord.id == execution_id)
                .values(lease_expires_at=datetime.utcnow() - timedelta(minutes=3))
            )
            await session.commit()

    _run(once())


def _silence(node_id: str) -> None:
    async def once():
        async with get_session_factory()() as session:
            row = await session.get(FleetNodeRecord, node_id)
            assert row is not None
            row.last_seen = datetime.utcnow() - timedelta(minutes=5)
            await session.commit()

    _run(once())


def _start(world: World, node: Node, task_id: str) -> tuple[str, int]:
    claimed = world.claim(node)
    assert claimed["accepted"] is True
    assert claimed["task_id"] == task_id
    execution_id = claimed["execution_id"]
    generation = int(claimed["assignment_generation"])
    world.ack(node, execution_id, "received", generation)
    world.ack(node, execution_id, "applied", generation)
    return execution_id, generation


def _dispatch(world: World, text: str, session_id: str, node_id: str = "desk-a") -> tuple[dict, dict]:
    body = world.turn(text, session_id, node_id)
    assert body["dispatch"] is True, body
    assert body["task_id"]
    task = world.task(body["task_id"])
    assert task["status"] == "queued"
    assert task["origin"] == "super_ai"
    logger.info("soak dispatch run_id=%s task_id=%s node=%s", body["run_id"], task["id"], task["node_id"])
    return body, task


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTCENTER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/soak.db")
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    monkeypatch.setenv("ENTRY_CODE", ENTRY)
    monkeypatch.setenv("FLEET_ENROLL_TOKEN", ENROLL)
    monkeypatch.setenv("LOCAL_AUTH_ENABLED", "true")
    monkeypatch.setenv("LOCAL_EXECUTOR_SCAN", "off")
    monkeypatch.setenv("CLOUD_CONNECTOR", "off")
    monkeypatch.setenv("DEPLOY_PROFILE", "cloud")
    monkeypatch.setenv("FLEET_CLOUD_URL", "")
    monkeypatch.setenv("KNOWLEDGE_INJECT_ENABLED", "false")
    monkeypatch.setenv("SKILL_MINE_ENABLED", "false")
    get_settings.cache_clear()
    init_db(f"sqlite+aiosqlite:///{tmp_path}/soak.db")
    _run(create_tables())

    async def scan(_registry):
        return {
            "node_id": "desk-local",
            "hostname": "soak-local",
            "platform": "darwin",
            "name": "本机",
            "agents": [{"id": "coord", "runtime": "openclaw", "name": "协调"}],
        }

    monkeypatch.setattr("app.core.fleet.scan_host", scan)
    from app.main import create_app

    application = create_app()
    settings = get_settings()

    @asynccontextmanager
    async def quiet(app):
        app.state.settings = settings
        app.state.registry = _Registry()
        app.state.task_manager = TaskManager(settings, app.state.registry)
        app.state.monitor = _Monitor(settings)
        app.state.center_id = "soak-center"
        yield

    application.router.lifespan_context = quiet
    with TestClient(application) as client:
        unlocked = client.post("/api/session/unlock", json={"code": ENTRY})
        assert unlocked.status_code == 200, unlocked.text
        session = {"X-AgentCenter-Session": unlocked.json()["token"]}
        bound = client.post(
            "/api/fleet/bind",
            headers=session,
            json={
                "node_id": "desk-local",
                "name": "本机",
                "agents": [{"id": "coord", "runtime": "openclaw", "name": "协调"}],
            },
        )
        assert bound.status_code == 200, bound.text
        nodes: dict[str, Node] = {}
        for node_id, name in (("desk-a", "桌面甲"), ("desk-b", "桌面乙")):
            enrolled = client.post(
                "/api/fleet/enroll",
                json={
                    "enroll_token": ENROLL,
                    "node_id": node_id,
                    "name": name,
                    "agents": [AGENT],
                    "mode": "plugin",
                    "platform": "darwin",
                },
            )
            assert enrolled.status_code == 200, enrolled.text
            linked = client.post(
                "/api/fleet/bind",
                headers=session,
                json={"node_id": node_id, "name": name, "agents": [AGENT]},
            )
            assert linked.status_code == 200, linked.text
            voucher = client.post("/api/v2/enrollments", json={"role": "edge", "uses": 1})
            assert voucher.status_code == 201, voucher.text
            credential = client.post(
                "/api/v2/nodes/enroll",
                json={"voucher": voucher.json()["voucher"], "node_id": node_id, "protocol_version": 2},
            )
            assert credential.status_code == 201, credential.text
            nodes[node_id] = Node(
                node_id=node_id,
                name=name,
                fleet_token=enrolled.json()["node_token"],
                v2_token=credential.json()["node_token"],
            )
        yield World(client, session, nodes)
    get_settings.cache_clear()


def test_completed_result_is_delivered_once(world: World):
    session_id = "soak-once"
    body, task = _dispatch(world, "让调研员整理本周纪要", session_id)
    node = world.nodes[task["node_id"]]
    execution_id, generation = _start(world, node, task["id"])
    done = world.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        output="纪要已整理好",
    )
    assert done.status_code == 200, done.text
    again = world.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        output="纪要已整理好",
    )
    assert again.status_code == 200, again.text
    assert again.json()["duplicate"] is True
    assert _pump()[0] == 1
    assert _pump()[0] == 0
    texts = [item["text"] for item in world.messages(session_id)]
    assert texts.count("纪要已整理好") == 1
    followups = [row for row in world.chain(body["run_id"]) if row["detail"].get("followup")]
    assert [row["detail"]["reply"] for row in followups] == ["纪要已整理好"]


@pytest.mark.parametrize(
    ("status", "error", "expect", "attention_kind"),
    [
        ("failed", "磁盘满了", "磁盘满了", "execution_failed"),
        ("cancelled", "", "任务已取消。", ""),
        ("timeout", "", "任务执行超时。", "execution_failed"),
    ],
)
def test_terminal_status_is_returned(world: World, status: str, error: str, expect: str, attention_kind: str):
    session_id = f"soak-{status}"
    _body, task = _dispatch(world, "让调研员整理本周纪要", session_id)
    node = world.nodes[task["node_id"]]
    execution_id, generation = _start(world, node, task["id"])
    done = world.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        status=status,
        error=error,
    )
    assert done.status_code == 200, done.text
    assert _pump()[0] == 1
    assert expect in [item["text"] for item in world.messages(session_id)]
    kinds = {item["kind"] for item in world.attention()}
    if attention_kind:
        assert attention_kind in kinds
    else:
        assert "execution_failed" not in kinds


def test_stale_generation_and_other_node_are_rejected(world: World):
    _body, task = _dispatch(world, "让调研员整理本周纪要", "soak-stale")
    node = world.nodes[task["node_id"]]
    other = world.nodes["desk-b" if node.node_id == "desk-a" else "desk-a"]
    execution_id, generation = _start(world, node, task["id"])
    stale = world.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation + 1,
        output="过期结果",
    )
    assert stale.status_code == 409
    foreign = world.finish(
        other,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        output="别人的结果",
    )
    assert foreign.status_code == 403
    assert world.task(task["id"])["status"] == "running"


def test_unstarted_loss_is_reclaimed_once_and_old_finish_rejected(world: World):
    _body, task = _dispatch(world, "用桌面甲让调研员整理本周纪要", "soak-reclaim")
    assert task["node_id"] == "desk-a"
    node = world.nodes["desk-a"]
    first = world.claim(node)
    assert first["accepted"] is True
    execution_id = first["execution_id"]
    world.ack(node, execution_id, "received", int(first["assignment_generation"]))
    _age_lease(execution_id)
    assert _pump()[1]["reclaimed"] == 1
    assert world.claim(node, fenced=False)["accepted"] is False
    second = world.claim(node)
    assert second["accepted"] is True
    assert second["execution_id"] != execution_id
    assert second["assignment_generation"] == 2
    rejected = world.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=1,
        output="旧结果",
    )
    assert rejected.status_code == 409
    world.ack(node, second["execution_id"], "received", 2)
    world.ack(node, second["execution_id"], "applied", 2)
    done = world.finish(
        node,
        task_id=task["id"],
        execution_id=second["execution_id"],
        generation=2,
        output="重领后的结果",
    )
    assert done.status_code == 200, done.text


def test_started_loss_is_not_reclaimed(world: World):
    _body, task = _dispatch(world, "让调研员整理本周纪要", "soak-started")
    node = world.nodes[task["node_id"]]
    execution_id, generation = _start(world, node, task["id"])
    _age_lease(execution_id)
    assert _pump()[1]["reclaimed"] == 0
    assert world.claim(node)["accepted"] is False
    assert any(item["kind"] == "lease_expired" for item in world.attention())
    assert world.task(task["id"])["status"] == "running"
    assert generation == 1


def test_second_unstarted_loss_is_not_reclaimed(world: World):
    _body, task = _dispatch(world, "用桌面甲让调研员整理本周纪要", "soak-budget")
    node = world.nodes["desk-a"]
    first = world.claim(node)
    world.ack(node, first["execution_id"], "received", 1)
    _age_lease(first["execution_id"])
    assert _pump()[1]["reclaimed"] == 1
    assert world.claim(node, fenced=False)["accepted"] is False
    second = world.claim(node)
    assert second["assignment_generation"] == 2
    world.ack(node, second["execution_id"], "received", 2)
    _age_lease(second["execution_id"])
    tick = _pump()[1]
    assert tick["reclaimed"] == 0
    assert any(item["kind"] == "lease_expired" for item in world.attention())
    assert world.claim(node)["accepted"] is False


def test_balances_equivalent_nodes_unless_named(world: World):
    seeded = world.client.post(
        "/api/tasks",
        headers=world.session,
        json={
            "agent_id": "researcher",
            "prompt": "占住桌面甲的队列",
            "runtime": "openclaw",
            "node_id": "desk-a",
            "inject_knowledge": False,
        },
    )
    assert seeded.status_code == 201, seeded.text
    _body, balanced = _dispatch(world, "让调研员整理本周纪要", "soak-balance", "desk-a")
    assert balanced["node_id"] == "desk-b"
    _named, pinned = _dispatch(world, "用桌面甲让调研员再整理一份纪要", "soak-named", "desk-b")
    assert pinned["node_id"] == "desk-a"


def test_named_offline_node_is_not_dispatched(world: World):
    _silence("desk-a")
    body = world.turn("用桌面甲让调研员整理本周纪要", "soak-offline", "desk-a")
    assert body["dispatch"] is False
    assert not body["task_id"]


def test_cancel_after_receive_is_not_reclaimed_or_escalated(world: World):
    session_id = "soak-cancel"
    _body, task = _dispatch(world, "用桌面甲让调研员整理本周纪要", session_id)
    node = world.nodes["desk-a"]
    claimed = world.claim(node)
    execution_id = claimed["execution_id"]
    generation = int(claimed["assignment_generation"])
    world.ack(node, execution_id, "received", generation)
    cancelled = world.client.post(f"/api/tasks/{task['id']}/cancel", headers=world.session)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    applied = world.client.post(
        f"/api/v2/executions/{execution_id}/delivery-ack",
        headers={"X-Node-Token": node.v2_token},
        json={"ack": "applied", "assignment_generation": generation, "protocol_version": 2},
    )
    assert applied.status_code == 409, applied.text
    assert _pump()[0] == 1
    texts = [item["text"] for item in world.messages(session_id)]
    assert texts.count("任务已取消。") == 1
    _age_lease(execution_id)
    tick = _pump()[1]
    assert tick["reclaimed"] == 0
    assert "lease_expired" not in {item["kind"] for item in world.attention()}
    assert world.claim(node)["accepted"] is False
    assert world.task(task["id"])["status"] == "cancelled"
    assert _pump()[0] == 0


def test_reply_text_cannot_authorize_dispatch(world: World):
    from app.core import super_ai_llm as llm

    text = "用桌面甲让调研员再整理一份纪要"
    llm.inject_mock({"action": "reply", "text": "好嘞，已经交给调研员（桌面甲）了。"})
    try:
        response = world.client.post(
            "/api/super-ai/turn",
            headers=world.session,
            json={"text": text, "workspace_slug": "cyber", "session_id": "soak-claimed"},
        )
    finally:
        llm.inject_mock(None)
    assert response.status_code == 200, response.text
    body = response.json()
    assert not body.get("dispatch")
    assert not body.get("task_id")


def test_task_stays_queued_until_node_returns(world: World):
    _body, task = _dispatch(world, "用桌面甲让调研员整理本周纪要", "soak-return")
    assert task["node_id"] == "desk-a"
    node = world.nodes["desk-a"]
    _silence("desk-a")
    assert world.task(task["id"])["status"] == "queued"
    world.heartbeat(node)
    claimed = world.claim(node)
    assert claimed["accepted"] is True
    assert claimed["task_id"] == task["id"]


def test_turn_replay_survives_missing_chain(world: World, monkeypatch):
    from app.core import super_ai_llm as llm

    async def missing_chain(**kwargs):
        return None

    monkeypatch.setattr("app.core.chain.append_chain", missing_chain)
    text = "用桌面甲让调研员整理本周纪要"
    payload = dict(text=text, workspace_slug="cyber", session_id="retry-turn", request_id="one")
    llm.inject_mock(dict(action="dispatch", node_id="desk-a", runtime="openclaw",
                         agent_id="researcher", prompt=text))
    try:
        def post(**changes):
            return world.client.post("/api/super-ai/turn", headers=world.session, json={**payload, **changes})

        first = post().json()
        assert first["task_id"]
        assert post().json() == first
        assert post(text="不同内容").status_code == 409
        assert post(request_id="two").json()["task_id"] != first["task_id"]
        from app.models.db import SuperAiFollowupRecord

        async def check():
            async with get_session_factory()() as session:
                receipt = await session.get(SuperAiFollowupRecord, first["run_id"])
                assert receipt.task_id == first["task_id"]
        _run(check())
    finally:
        llm.inject_mock(None)
