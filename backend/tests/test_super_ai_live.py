"""真实模型决定回复还是派发。执行仍由模拟节点领取和回写，不跑本机 OpenClaw。

没有 SUPER_AI_BASE_URL、SUPER_AI_MODEL、SUPER_AI_API_KEY 时整组跳过。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import pytest

import importlib.util
import sys
from pathlib import Path

from app.config import get_settings
from app.core.task_manager import TaskManager
from app.models.db import create_tables, init_db

_spec = importlib.util.spec_from_file_location(
    "test_super_ai_dispatch_soak",
    Path(__file__).with_name("test_super_ai_dispatch_soak.py"),
)
_soak = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules[_spec.name] = _soak
_spec.loader.exec_module(_soak)
ENTRY = _soak.ENTRY
ENROLL = _soak.ENROLL
Node = _soak.Node
World = _soak.World
_Registry = _soak._Registry
_Monitor = _soak._Monitor
_age_lease = _soak._age_lease
_pump = _soak._pump
_run = _soak._run
_start = _soak._start

pytestmark = pytest.mark.skipif(
    not (os.getenv("SUPER_AI_BASE_URL") and os.getenv("SUPER_AI_MODEL") and os.getenv("SUPER_AI_API_KEY")),
    reason="需要真实超级AI配置",
)

RESEARCHER = {
    "id": "researcher",
    "runtime": "openclaw",
    "name": "阿研",
    "duty": "竞品调研和整理纪要",
}
WRITER = {
    "id": "writer",
    "runtime": "openclaw",
    "name": "笔杆",
    "duty": "撰写报告",
}
ROLES = (
    ("desk-a", "桌面甲", RESEARCHER),
    ("desk-b", "桌面乙", RESEARCHER),
    ("desk-c", "桌面丙", WRITER),
)


def _ask(world: World, text: str, session_id: str) -> dict:
    response = world.client.post(
        "/api/super-ai/turn",
        headers=world.session,
        json={"text": text, "workspace_slug": "cyber", "session_id": session_id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body.get("reply") or "").strip()
    assert body.get("reply") != "没有对上职责匹配的智能体，这件事我直接回答。"
    return body


def _queued(world: World, body: dict) -> dict:
    assert body.get("dispatch") is True, body
    assert body.get("task_id"), body
    task = world.task(body["task_id"])
    assert task["status"] == "queued"
    assert task["origin"] == "super_ai"
    return task


@pytest.fixture()
def live(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTCENTER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/live.db")
    monkeypatch.setenv("AI_MOCK_MODE", "false")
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
    assert get_settings().ai_mock_mode is False
    init_db(f"sqlite+aiosqlite:///{tmp_path}/live.db")
    _run(create_tables())

    async def scan(_registry):
        return {
            "node_id": "desk-local",
            "hostname": "live-local",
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
        app.state.center_id = "live-center"
        yield

    application.router.lifespan_context = quiet
    from fastapi.testclient import TestClient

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
        for node_id, name, agent in ROLES:
            enrolled = client.post(
                "/api/fleet/enroll",
                json={
                    "enroll_token": ENROLL,
                    "node_id": node_id,
                    "name": name,
                    "agents": [agent],
                    "mode": "plugin",
                },
            )
            assert enrolled.status_code == 200, enrolled.text
            linked = client.post(
                "/api/fleet/bind",
                headers=session,
                json={"node_id": node_id, "name": name, "agents": [agent]},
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


def test_live_smalltalk_does_not_dispatch(live: World, caplog):
    caplog.set_level("INFO", logger="app.core.super_ai_llm")
    body = _ask(live, "阿研这个称呼顺口吗？只回答，不要派任务。", "live-chat")
    assert body.get("dispatch") is False
    assert not body.get("task_id")
    assert any(os.environ["SUPER_AI_MODEL"] in record.message for record in caplog.records)


def test_live_named_writer_is_not_given_to_researcher(live: World):
    body = _ask(live, "让笔杆撰写一份本周工作报告。", "live-writer")
    task = _queued(live, body)
    assert task["agent_id"] == "writer"
    assert task["node_id"] == "desk-c"


def test_live_researcher_goes_to_the_freer_node(live: World):
    seeded = live.client.post(
        "/api/tasks",
        headers=live.session,
        json={
            "agent_id": "researcher",
            "prompt": "占住桌面甲",
            "runtime": "openclaw",
            "node_id": "desk-a",
            "inject_knowledge": False,
        },
    )
    assert seeded.status_code == 201, seeded.text
    body = _ask(live, "让阿研做一份竞品调研，对比三家方案。", "live-balance")
    task = _queued(live, body)
    assert task["agent_id"] == "researcher"
    assert task["node_id"] == "desk-b"


def test_live_named_device_keeps_the_busy_node(live: World):
    seeded = live.client.post(
        "/api/tasks",
        headers=live.session,
        json={
            "agent_id": "researcher",
            "prompt": "占住桌面甲",
            "runtime": "openclaw",
            "node_id": "desk-a",
            "inject_knowledge": False,
        },
    )
    assert seeded.status_code == 201, seeded.text
    body = _ask(live, "用桌面甲让阿研再做一份竞品调研。", "live-named")
    task = _queued(live, body)
    assert task["agent_id"] == "researcher"
    assert task["node_id"] == "desk-a"


def test_live_unknown_role_does_not_create_a_task(live: World):
    response = live.client.post(
        "/api/super-ai/turn",
        headers=live.session,
        json={
            "text": "让翻译官把这份合同译成英文。",
            "workspace_slug": "cyber",
            "session_id": "live-unknown",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("reply")
    assert not body.get("task_id")
    assert body.get("dispatch") is False


def test_live_result_is_delivered_once(live: World):
    session_id = "live-once"
    body = _ask(live, "让笔杆撰写一段产品发布说明。", session_id)
    task = _queued(live, body)
    node = live.nodes[task["node_id"]]
    execution_id, generation = _start(live, node, task["id"])
    done = live.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        output="发布说明已写好",
    )
    assert done.status_code == 200, done.text
    again = live.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        output="发布说明已写好",
    )
    assert again.status_code == 200, again.text
    assert again.json()["duplicate"] is True
    assert _pump()[0] == 1
    assert _pump()[0] == 0
    texts = [item["text"] for item in live.messages(session_id)]
    assert texts.count("发布说明已写好") == 1


def test_live_failure_is_returned(live: World):
    session_id = "live-fail"
    body = _ask(live, "让笔杆撰写一份故障复盘报告。", session_id)
    task = _queued(live, body)
    node = live.nodes[task["node_id"]]
    execution_id, generation = _start(live, node, task["id"])
    done = live.finish(
        node,
        task_id=task["id"],
        execution_id=execution_id,
        generation=generation,
        status="failed",
        error="材料不够，写不出来",
    )
    assert done.status_code == 200, done.text
    assert _pump()[0] == 1
    assert "材料不够，写不出来" in [item["text"] for item in live.messages(session_id)]
    assert "execution_failed" in {item["kind"] for item in live.attention()}


def test_live_cancel_before_start_is_not_escalated(live: World):
    session_id = "live-cancel"
    body = _ask(live, "让笔杆撰写一封简短致谢。", session_id)
    task = _queued(live, body)
    node = live.nodes[task["node_id"]]
    claimed = live.claim(node)
    execution_id = claimed["execution_id"]
    generation = int(claimed["assignment_generation"])
    live.ack(node, execution_id, "received", generation)
    cancelled = live.client.post(f"/api/tasks/{task['id']}/cancel", headers=live.session)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert _pump()[0] == 1
    assert [item["text"] for item in live.messages(session_id)].count("任务已取消。") == 1
    _age_lease(execution_id)
    assert _pump()[1]["reclaimed"] == 0
    assert "lease_expired" not in {item["kind"] for item in live.attention()}
    assert live.claim(node)["accepted"] is False
