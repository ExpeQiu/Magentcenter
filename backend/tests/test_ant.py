"""Ant 登记册与分派过滤。"""

import asyncio
from datetime import datetime, timedelta

from app.core import ant
from app.models.db import FleetNodeRecord, create_tables, get_session_factory, init_db


def test_apply_dispatch_skips_disabled_and_main_only_subs():
    entries = [
        {"node_id": "mac", "runtime": "openclaw", "agent_id": "main", "name": "主"},
        {"node_id": "mac", "runtime": "openclaw", "agent_id": "writer", "name": "写作"},
        {"node_id": "pi", "runtime": "hermes", "agent_id": "default", "name": "Hermes"},
    ]
    mains = {"mac": ("openclaw", "main")}
    rules = {
        ant.rule_key("pi", "hermes", "default"): {"enabled": False, "when_text": "", "priority": 5},
        ant.rule_key("mac", "openclaw", "writer"): {
            "enabled": True,
            "when_text": "写稿",
            "priority": 2,
        },
    }
    role_first = ant.apply_dispatch(
        entries, mains=mains, rules=rules, policies={"mac": "role_first"}
    )
    assert [item["agent_id"] for item in role_first] == ["writer", "main"]
    assert role_first[0]["when"] == "写稿"
    assert role_first[0]["kind"] == "sub"

    main_only = ant.apply_dispatch(
        entries, mains=mains, rules=rules, policies={"mac": "main_only"}
    )
    assert [item["agent_id"] for item in main_only] == ["main"]


def test_catalog_keeps_seen_and_rule_roundtrip(tmp_path, monkeypatch):
    from app.core import fleet

    monkeypatch.setattr(fleet, "_read_link_file", lambda: {})
    init_db(f"sqlite+aiosqlite:///{tmp_path}/ant.db")

    async def scenario():
        await create_tables()
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                FleetNodeRecord(
                    id="mac",
                    name="Mac",
                    bound=1,
                    mode="plugin",
                    platform="darwin",
                    agents_json='[{"id":"main","name":"主","runtime":"openclaw"},{"id":"writer","name":"写作","runtime":"openclaw"}]',
                    seen_json='[{"id":"main","name":"主","runtime":"openclaw"},{"id":"writer","name":"写作","runtime":"openclaw"},{"id":"qa","name":"测试","runtime":"openclaw"}]',
                    last_seen=datetime.utcnow(),
                )
            )
            await session.commit()

        saved = await ant.save_rule(
            node_id="mac",
            runtime="openclaw",
            agent_id="writer",
            enabled=False,
            when_text="写稿、改文案",
            priority=1,
        )
        assert saved["enabled"] is False
        policy = await ant.save_policy(node_id="mac", strategy="role_first")
        assert policy["strategy"] == "role_first"

        data = await ant.catalog("")
        assert data["agent_count"] == 3
        agents = {item["agent_id"]: item for item in data["devices"][0]["agents"]}
        assert agents["qa"]["presence"] == "seen"
        assert agents["qa"]["callable"] is False
        assert agents["writer"]["enabled"] is False
        assert agents["writer"]["callable"] is False
        assert agents["main"]["kind"] == "main"
        assert agents["main"]["callable"] is True

    asyncio.run(scenario())


def test_catalog_leaves_hardware_and_voice_out(tmp_path, monkeypatch):
    from app.core import fleet

    monkeypatch.setattr(fleet, "_read_link_file", lambda: {})
    init_db(f"sqlite+aiosqlite:///{tmp_path}/ant-iot.db")

    async def scenario():
        await create_tables()
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                FleetNodeRecord(
                    id="pi",
                    name="pi",
                    bound=1,
                    mode="plugin",
                    platform="linux",
                    agents_json='[{"id":"main","name":"main","runtime":"openclaw"}]',
                    seen_json="[]",
                )
            )
            session.add(
                FleetNodeRecord(
                    id="speaker",
                    name="语音",
                    bound=1,
                    mode="voice",
                    platform="esp32",
                    agents_json="[]",
                    seen_json="[]",
                )
            )
            session.add(
                FleetNodeRecord(
                    id="desk",
                    name="平台",
                    bound=1,
                    mode="mcp",
                    platform="mcp",
                    agents_json='[{"id":"main","name":"嘉宝","runtime":"openclaw"}]',
                    seen_json="[]",
                    last_seen=datetime.utcnow(),
                )
            )
            await session.commit()
        data = await ant.catalog("")
        names = [item["name"] for item in data["devices"]]
        assert names == ["平台"]
        kept = await ant.filter_roster(
            [
                {"node_id": "pi", "runtime": "openclaw", "agent_id": "main", "name": "main"},
                {"node_id": "desk", "runtime": "openclaw", "agent_id": "main", "name": "嘉宝"},
            ],
            [
                {"id": "pi", "mode": "plugin", "platform": "linux", "bound": True, "agents": []},
                {"id": "desk", "mode": "mcp", "platform": "mcp", "bound": True, "agents": [{"id": "main", "runtime": "openclaw"}]},
            ],
        )
        assert [item["node_id"] for item in kept] == ["desk"]

    asyncio.run(scenario())


def test_catalog_omits_offline_device_and_its_agents(tmp_path, monkeypatch):
    from app.core import fleet

    monkeypatch.setattr(fleet, "_read_link_file", lambda: {})
    init_db(f"sqlite+aiosqlite:///{tmp_path}/ant-offline.db")

    async def scenario():
        await create_tables()
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                FleetNodeRecord(
                    id="gone",
                    name="旧机器",
                    bound=1,
                    mode="mcp",
                    platform="mcp",
                    agents_json='[{"id":"info-agent","name":"info","runtime":"openclaw","duty":"职责：天气"}]',
                    seen_json="[]",
                    last_seen=datetime.utcnow() - timedelta(hours=2),
                )
            )
            session.add(
                FleetNodeRecord(
                    id="live",
                    name="在线桥",
                    bound=1,
                    mode="mcp",
                    platform="mcp",
                    agents_json='[{"id":"main","name":"嘉宝","runtime":"openclaw"}]',
                    seen_json="[]",
                    last_seen=datetime.utcnow(),
                )
            )
            await session.commit()
        data = await ant.catalog("")
        assert [item["node_id"] for item in data["devices"]] == ["live"]
        assert data["agent_count"] == 1

    asyncio.run(scenario())


def test_api_is_mounted():
    from app.api.ant import router

    paths = {route.path for route in router.routes}
    assert "/api/ant/catalog" in paths
    assert "/api/ant/charter" in paths


def test_read_charter_uses_agent_workspace_only(tmp_path):
    workspace = tmp_path / "agents" / "main"
    workspace.mkdir(parents=True)
    (workspace / "AGENTS.md").write_text("# 指挥官\n负责调度\n", encoding="utf-8")
    outside = tmp_path / "secret.md"
    outside.write_text("nope", encoding="utf-8")

    found = ant.read_charter("openclaw", "main", openclaw_root=tmp_path / "agents", config_path=tmp_path / "missing.json")
    assert found["found"] is True
    assert found["filename"] == "AGENTS.md"
    assert "负责调度" in found["content"]

    missing = ant.read_charter("openclaw", "qa", openclaw_root=tmp_path / "agents", config_path=tmp_path / "missing.json")
    assert missing["found"] is False
    assert missing["content"] == ""

    try:
        ant.read_charter("openclaw", "../secret", openclaw_root=tmp_path / "agents")
    except ValueError:
        pass
    else:
        raise AssertionError("agent id with a path separator must be rejected")
