"""云端远程 MCP：只凭配对 URL 绑定，不扫描本机智能体。"""

import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.core import fleet
from app.main import create_app
from app.models.db import create_tables, init_db

ENTRY = "Qb123!456"


class _Registry:
    async def check_all_health(self):
        return []

    async def list_agents(self, force_refresh: bool = False):
        raise AssertionError("MCP 配对不应扫描本机智能体")


@pytest.fixture()
def mcp_app(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTCENTER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ENTRY_CODE", ENTRY)
    monkeypatch.setenv("LOCAL_AUTH_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/mcp.db")
    get_settings.cache_clear()
    init_db(f"sqlite+aiosqlite:///{tmp_path}/mcp.db")
    asyncio.run(create_tables())
    application = create_app()

    @asynccontextmanager
    async def quiet(app):
        app.state.registry = _Registry()
        app.state.settings = get_settings()
        app.state.center_id = "test-center"
        yield

    application.router.lifespan_context = quiet
    yield application
    get_settings.cache_clear()


def _initialize(req_id: int = 1) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "cursor-test", "version": "0"},
        },
    }


def test_pair_url_binds_mcp_client_and_ping(mcp_app):
    with TestClient(mcp_app) as client:
        bare = client.post(
            "/mcp",
            json=_initialize(),
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert bare.status_code == 401

        locked = client.post("/api/mcp/pair")
        assert locked.status_code == 401

        unlocked = client.post("/api/session/unlock", json={"code": ENTRY})
        assert unlocked.status_code == 200
        token = unlocked.json()["token"]
        session = {"X-AgentCenter-Session": token}

        minted = client.post("/api/mcp/pair", headers=session)
        assert minted.status_code == 200
        pair_url = minted.json()["pair_url"]
        code = parse_qs(urlparse(pair_url).query)["pair"][0]
        assert urlparse(pair_url).path == "/mcp"

        headers = {"Accept": "application/json, text/event-stream"}
        first = client.post("/mcp", params={"pair": code}, json=_initialize(), headers=headers)
        assert first.status_code == 200
        sid = first.headers.get("mcp-session-id")
        assert sid
        body = first.json()
        assert body["result"]["protocolVersion"] == "2025-03-26"
        assert body["result"]["serverInfo"]["name"] == "agentcenter"

        nodes = client.get("/api/fleet/nodes", headers=session).json()
        matched = [n for n in nodes if n["mode"] == "mcp" and n["bound"] is True]
        assert len(matched) == 1
        assert matched[0]["platform"] == "mcp"
        assert matched[0]["agents"] == []

        again = client.post("/mcp", params={"pair": code}, json=_initialize(2), headers=headers)
        assert again.status_code == 401

        listed = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert listed.status_code == 200
        names = [tool["name"] for tool in listed.json()["result"]["tools"]]
        assert names == ["ping", "claim_task", "finish_task", "register_agents"]

        life = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 9, "method": "ping"},
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert life.status_code == 200
        assert life.json()["result"] == {}

        empty = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 10, "method": "resources/list"},
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert empty.status_code == 200
        assert empty.json()["result"] == {"resources": []}

        with client.stream(
            "GET",
            "/mcp",
            headers={**headers, "Mcp-Session-Id": sid, "Accept": "text/event-stream"},
        ) as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"].startswith("text/event-stream")
            first = next(stream.iter_text())
            assert "connected" in first

        ping = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "ping", "arguments": {}},
            },
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert ping.status_code == 200
        text = ping.json()["result"]["content"][0]["text"]
        payload = json.loads(text)
        assert payload["id"] == matched[0]["id"]
        assert payload["name"]

        blocked = client.delete(f"/api/fleet/nodes/{matched[0]['id']}/record", headers=session)
        assert blocked.status_code == 400
        released = client.delete(f"/api/fleet/nodes/{matched[0]['id']}", headers=session)
        assert released.status_code == 200
        removed = client.delete(f"/api/fleet/nodes/{matched[0]['id']}/record", headers=session)
        assert removed.status_code == 200
        gone = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "ping", "arguments": {}},
            },
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert gone.status_code == 404

        assert fleet.NODE_ID_RE.match(matched[0]["id"])


def test_register_agents_lists_openclaw_children(mcp_app):
    with TestClient(mcp_app) as client:
        unlocked = client.post("/api/session/unlock", json={"code": ENTRY})
        token = unlocked.json()["token"]
        session = {"X-AgentCenter-Session": token}
        minted = client.post("/api/mcp/pair", headers=session)
        code = parse_qs(urlparse(minted.json()["pair_url"]).query)["pair"][0]
        headers = {"Accept": "application/json, text/event-stream"}
        first = client.post("/mcp", params={"pair": code}, json=_initialize(), headers=headers)
        sid = first.headers.get("mcp-session-id")
        assert sid

        denied = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "register_agents",
                    "arguments": {"agents": [{"id": "main", "runtime": "openclaw"}]},
                },
            },
            headers=headers,
        )
        assert denied.status_code == 400

        registered = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "register_agents",
                    "arguments": {
                        "hostname": "qiubin2021",
                        "agents": [
                            {
                                "id": "main",
                                "name": "嘉宝",
                                "runtime": "openclaw",
                                "model": "minimax/MiniMax-M3",
                            },
                            {"id": "skip", "runtime": "other"},
                            {"id": "info-agent", "runtime": "openclaw", "model": "minimax/MiniMax-M2.7"},
                        ],
                    },
                },
            },
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert registered.status_code == 200
        payload = json.loads(registered.json()["result"]["content"][0]["text"])
        assert [item["id"] for item in payload["agents"]] == ["main", "info-agent"]

        nodes = client.get("/api/fleet/nodes", headers=session).json()
        matched = [n for n in nodes if n["id"] == payload["id"]]
        assert len(matched) == 1
        assert matched[0]["mode"] == "mcp"
        assert matched[0]["hostname"] == "qiubin2021"
        assert [item["name"] for item in matched[0]["agents"]] == ["嘉宝", "info-agent"]
        assert matched[0]["runtimes"] == ["openclaw"]
        assert matched[0]["online"] is True


def test_reregister_drops_missing_subagent_and_its_rule(mcp_app):
    from app.core import ant

    with TestClient(mcp_app) as client:
        unlocked = client.post("/api/session/unlock", json={"code": ENTRY})
        token = unlocked.json()["token"]
        session = {"X-AgentCenter-Session": token}
        minted = client.post("/api/mcp/pair", headers=session)
        code = parse_qs(urlparse(minted.json()["pair_url"]).query)["pair"][0]
        headers = {"Accept": "application/json, text/event-stream"}
        first = client.post("/mcp", params={"pair": code}, json=_initialize(), headers=headers)
        sid = first.headers.get("mcp-session-id")
        registered = client.post(
            "/mcp",
            json=_tool(
                sid,
                "register_agents",
                {
                    "hostname": "qiubin2021",
                    "agents": [
                        {"id": "main", "name": "嘉宝", "runtime": "openclaw", "duty": "职责：指挥"},
                        {
                            "id": "info-agent",
                            "name": "info",
                            "runtime": "openclaw",
                            "duty": "职责：天气查询",
                        },
                    ],
                },
                7,
            ),
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert registered.status_code == 200
        payload = json.loads(registered.json()["result"]["content"][0]["text"])
        node_id = payload["id"]

        async def remember():
            await ant.save_rule(
                node_id=node_id,
                runtime="openclaw",
                agent_id="info-agent",
                enabled=True,
                when_text="天气",
                priority=2,
            )

        asyncio.run(remember())
        again = client.post(
            "/mcp",
            json=_tool(
                sid,
                "register_agents",
                {
                    "hostname": "qiubin2021",
                    "agents": [
                        {"id": "main", "name": "嘉宝", "runtime": "openclaw", "duty": "职责：指挥"},
                    ],
                },
                8,
            ),
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert again.status_code == 200
        body = json.loads(again.json()["result"]["content"][0]["text"])
        assert [item["id"] for item in body["agents"]] == ["main"]

        async def rules():
            return await ant._load_rules()

        saved = asyncio.run(rules())
        assert ant.rule_key(node_id, "openclaw", "info-agent") not in saved


def _tool(sid: str, name: str, arguments: dict, req_id: int) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


def test_mcp_claim_stays_on_its_node_and_finish_returns_output(mcp_app):
    with TestClient(mcp_app) as client:
        unlocked = client.post("/api/session/unlock", json={"code": ENTRY})
        token = unlocked.json()["token"]
        session = {"X-AgentCenter-Session": token}
        minted = client.post("/api/mcp/pair", headers=session)
        code = parse_qs(urlparse(minted.json()["pair_url"]).query)["pair"][0]
        headers = {"Accept": "application/json, text/event-stream"}
        first = client.post("/mcp", params={"pair": code}, json=_initialize(), headers=headers)
        sid = first.headers.get("mcp-session-id")
        assert sid
        listed = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            headers={**headers, "Mcp-Session-Id": sid},
        )
        names = [tool["name"] for tool in listed.json()["result"]["tools"]]
        assert "claim_task" in names
        assert "finish_task" in names

        nodes = client.get("/api/fleet/nodes", headers=session).json()
        node_id = next(node["id"] for node in nodes if node["mode"] == "mcp")

        async def seed():
            factory = get_session_factory()
            async with factory() as db:
                db.add(
                    TaskRecord(
                        id="mcp-task-1",
                        agent_id="main",
                        runtime="openclaw",
                        prompt="只回复 pong",
                        node_id=node_id,
                        status="queued",
                        origin="super_ai",
                    )
                )
                db.add(
                    TaskRecord(
                        id="iot-task-1",
                        agent_id="main",
                        runtime="openclaw",
                        prompt="硬件任务",
                        node_id="qiubin2021",
                        status="queued",
                        origin="super_ai",
                    )
                )
                await db.commit()

        from app.models.db import TaskRecord, get_session_factory

        asyncio.run(seed())
        claimed = client.post(
            "/mcp",
            json=_tool(sid, "claim_task", {}, 11),
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert claimed.status_code == 200
        task = json.loads(claimed.json()["result"]["content"][0]["text"])["task"]
        assert task["id"] == "mcp-task-1"
        assert task["prompt"] == "只回复 pong"

        done = client.post(
            "/mcp",
            json=_tool(
                sid,
                "finish_task",
                {"task_id": "mcp-task-1", "status": "completed", "output": "pong"},
                12,
            ),
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert done.status_code == 200
        finished = json.loads(done.json()["result"]["content"][0]["text"])
        assert finished["status"] == "completed"
        assert finished["output"] == "pong"

        empty = client.post(
            "/mcp",
            json=_tool(sid, "claim_task", {}, 13),
            headers={**headers, "Mcp-Session-Id": sid},
        )
        assert json.loads(empty.json()["result"]["content"][0]["text"])["task"] is None
