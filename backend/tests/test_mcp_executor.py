"""云端没有本机调用方时，任务排到 MCP 端，并由该端的 fleet 令牌领走。"""

import asyncio
import json
from datetime import datetime

import pytest

from app.config import Settings
from app.core import fleet
from app.core.task_manager import TaskManager
from app.models.db import FleetNodeRecord, create_tables, get_session_factory, init_db


class _Registry:
    async def list_agents(self, force_refresh: bool = False):
        return []


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_GUIDE_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/exec.db")
    return tmp_path


def test_cloud_enqueues_on_mcp_node_without_local_caller(db):
    async def scenario():
        await create_tables()
        token = "mcp-executor-token"
        agents = [{"id": "main", "name": "嘉宝", "runtime": "openclaw", "model": "m"}]
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                FleetNodeRecord(
                    id="mcp-desk",
                    name="jiabao-mcp-bridge",
                    token_hash=fleet.hash_token(token),
                    bound=1,
                    mode="mcp",
                    platform="mcp",
                    agents_json=json.dumps(agents),
                    seen_json=json.dumps(agents),
                    runtimes_json=json.dumps(["openclaw"]),
                    last_seen=datetime.utcnow(),
                )
            )
            await session.commit()
        manager = TaskManager(
            Settings(knowledge_inject_enabled=False, skill_mine_enabled=False),
            _Registry(),
        )
        result = await fleet.call_peer_as_cloud(
            target="mcp-desk",
            runtime="openclaw",
            agent_id="main",
            prompt="只回复 pong",
            task_manager=manager,
        )
        assert result["caller"] == "cloud"
        assert result["node_id"] == "mcp-desk"
        assert result["status"] == "queued"
        claimed = await fleet.claim(token)
        assert claimed is not None
        assert claimed["agent_id"] == "main"
        assert claimed["prompt"] == "只回复 pong"

    asyncio.run(scenario())
