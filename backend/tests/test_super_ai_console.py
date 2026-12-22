"""超级AI 控制台写入：先说明，确认后才落库。"""

import asyncio
from datetime import datetime, timezone

import pytest

from app.config import get_settings
from app.core.super_ai import handle_turn
from app.core.super_ai_console import parse_console
from app.models.db import FleetNodeRecord, create_tables, get_session_factory, init_db
from app.models.schemas import AgentInfo

_NOW = datetime.now(timezone.utc)
_AGENTS = '[{"id":"main","name":"嘉宝","runtime":"openclaw"},{"id":"info-agent","name":"信息","runtime":"openclaw"}]'


@pytest.fixture(autouse=True)
def _console_db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    get_settings.cache_clear()
    init_db(f"sqlite+aiosqlite:///{tmp_path}/super_ai_console.db")
    asyncio.run(create_tables())
    from app.core import fleet

    monkeypatch.setattr(fleet, "_read_link_file", lambda: {})
    yield
    get_settings.cache_clear()


class _Registry:
    async def list_agents(self, force_refresh=False):
        return [AgentInfo(id="a1", name="助手", runtime="openclaw", is_default=True)]


class _Tasks:
    async def list_tasks(self, **_kwargs):
        return [], 0

    async def create_task(self, req):
        raise AssertionError("控制台写入不应建任务")

    async def get_task(self, task_id):
        return None


class _Monitor:
    def __init__(self):
        self.settings = get_settings()


def _turn(text, pending=None, session_id="sess-console"):
    return handle_turn(
        text,
        workspace_slug="cyber",
        pending=pending,
        last_href="",
        registry=_Registry(),
        task_manager=_Tasks(),
        monitor=_Monitor(),
        session_id=session_id,
    )


async def _seed_bound_mac():
    factory = get_session_factory()
    async with factory() as session:
        session.add(
            FleetNodeRecord(
                id="mac",
                name="Mac",
                bound=1,
                mode="plugin",
                platform="darwin",
                token_hash="tok",
                agents_json=_AGENTS,
                seen_json=_AGENTS,
                last_seen=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        await session.commit()


async def _seed_unbound_mac():
    factory = get_session_factory()
    async with factory() as session:
        session.add(
            FleetNodeRecord(
                id="mac",
                name="Mac",
                bound=0,
                mode="plugin",
                platform="darwin",
                token_hash="tok",
                agents_json="[]",
                seen_json=_AGENTS,
                last_seen=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        await session.commit()


def test_parse_console_write_and_read_intents():
    assert parse_console("智能体配置")["intent"] == "ant_status"
    assert parse_console("停用嘉宝")["intent"] == "ant_rule"
    assert parse_console("停用嘉宝")["enabled"] is False
    assert parse_console("把 Mac 改成只派 main")["intent"] == "ant_policy"
    assert parse_console("绑定 Mac")["intent"] == "fleet_bind"
    assert parse_console("解绑 Mac")["intent"] == "fleet_unbind"
    assert parse_console("写入知识库：家庭地址是宁波")["intent"] == "knowledge_write"
    assert parse_console("当前设置")["intent"] == "settings_status"
    closed = parse_console("关闭定时告警")
    assert closed["intent"] == "settings_alert"
    assert closed["cron_alert_enabled"] is False
    enabled_alert = parse_console("启用定时告警")
    assert enabled_alert["intent"] == "settings_alert"
    model = parse_console("把超级AI模型改成 MiniMax-M4")
    assert model["intent"] == "settings_provider"
    assert model["model"] == "MiniMax-M4"
    assert parse_console("把超级AI Key 改成 sk-live")["intent"] == "refuse_secret"
    assert parse_console("hello") is None
    assert parse_console("帮我建一个任务：整理周报") is None


def test_ant_rule_waits_for_confirm_then_writes():
    from app.core import ant

    asyncio.run(_seed_bound_mac())

    async def _run():
        proposed = await _turn("停用嘉宝")
        before = await ant.read_rule(node_id="mac", runtime="openclaw", agent_id="main")
        cancelled = await _turn("取消", pending=proposed.pending)
        still = await ant.read_rule(node_id="mac", runtime="openclaw", agent_id="main")
        proposed2 = await _turn("停用嘉宝")
        confirmed = await _turn("确认", pending=proposed2.pending)
        after = await ant.read_rule(node_id="mac", runtime="openclaw", agent_id="main")
        return proposed, before, cancelled, still, confirmed, after

    proposed, before, cancelled, still, confirmed, after = asyncio.run(_run())
    assert proposed.intent == "confirm_write"
    assert proposed.pending is not None
    assert proposed.pending.action == "ant_rule"
    assert "确认" in proposed.reply
    assert before["enabled"] is True
    assert cancelled.intent == "cancel"
    assert still["enabled"] is True
    assert confirmed.intent == "ant_rule"
    assert after["enabled"] is False
    assert "已更新" in confirmed.reply


def test_session_confirm_without_client_pending():
    from app.core import ant

    asyncio.run(_seed_bound_mac())

    async def _run():
        proposed = await _turn("停用嘉宝", session_id="sess-device")
        confirmed = await _turn("确认", pending=None, session_id="sess-device")
        after = await ant.read_rule(node_id="mac", runtime="openclaw", agent_id="main")
        return proposed, confirmed, after

    proposed, confirmed, after = asyncio.run(_run())
    assert proposed.pending is not None
    assert confirmed.intent == "ant_rule"
    assert after["enabled"] is False


def test_fleet_bind_unbind_after_confirm():
    from app.core import fleet

    asyncio.run(_seed_unbound_mac())

    async def _run():
        proposed = await _turn("绑定 Mac")
        before = await fleet.get_node("mac")
        bound = await _turn("确认", pending=proposed.pending)
        mid = await fleet.get_node("mac")
        ask = await _turn("解绑 Mac")
        unbound = await _turn("确认", pending=ask.pending)
        after = await fleet.get_node("mac")
        return proposed, before, bound, mid, unbound, after

    proposed, before, bound, mid, unbound, after = asyncio.run(_run())
    assert proposed.pending.action == "fleet_bind"
    assert before.bound == 0
    assert bound.intent == "fleet_bind"
    assert mid.bound == 1
    assert unbound.intent == "fleet_unbind"
    assert after.bound == 0


def test_knowledge_write_after_confirm():
    from sqlalchemy import select

    from app.models.db import KnowledgeRecord

    marker = "超级AI写入验收句-7f3a"

    async def _rows():
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(KnowledgeRecord))).scalars().all()
        return [row for row in rows if marker in (row.content or "") or marker in (row.title or "")]

    async def _run():
        proposed = await _turn(f"写入知识库：{marker}")
        before = await _rows()
        confirmed = await _turn("确认", pending=proposed.pending)
        after = await _rows()
        return proposed, before, confirmed, after

    proposed, before, confirmed, after = asyncio.run(_run())
    assert proposed.pending.action == "knowledge_write"
    assert before == []
    assert confirmed.intent == "knowledge_write"
    assert "已写入知识库" in confirmed.reply
    assert after


def test_settings_alert_and_provider_after_confirm():
    from app.core import super_ai_llm as llm

    async def _run():
        alert = await _turn("关闭定时告警")
        monitor = _Monitor()
        assert monitor.settings.cron_alert_enabled is True
        closed = await _turn("确认", pending=alert.pending)
        after = _Monitor()
        model = await _turn("把超级AI模型改成 MiniMax-M4")
        saved = await _turn("确认", pending=model.pending)
        refused = await _turn("把超级AI Key 改成 sk-live")
        return alert, closed, after, model, saved, refused

    alert, closed, after, model, saved, refused = asyncio.run(_run())
    assert alert.pending.action == "settings_alert"
    assert closed.intent == "settings_alert"
    assert after.settings.cron_alert_enabled is False
    assert model.pending.action == "settings_provider"
    assert saved.intent == "settings_provider"
    assert llm.public_provider()["model"] == "MiniMax-M4"
    assert "sk-live" not in saved.reply
    assert refused.intent == "clarify"
    assert "不进对话" in refused.reply
    assert "sk-live" not in refused.reply


def test_content_roots_wait_for_confirm(tmp_path):
    from app.core import content_roots

    target = tmp_path / "wiki-next"
    target.mkdir()

    async def _run():
        proposed = await _turn(f"把知识库目录改成 {target}")
        before = content_roots.snapshot()["knowledge_wiki_dir"]
        confirmed = await _turn("确认", pending=proposed.pending)
        after = content_roots.snapshot()["knowledge_wiki_dir"]
        return proposed, before, confirmed, after

    proposed, before, confirmed, after = asyncio.run(_run())
    assert proposed.pending.action == "settings_roots"
    assert str(target) not in str(before)
    assert confirmed.intent == "settings_roots"
    assert after == str(target.resolve())


def test_ant_status_lists_bound_agents():
    asyncio.run(_seed_bound_mac())
    result = asyncio.run(_turn("智能体配置"))
    assert result.intent == "ant_status"
    assert "嘉宝" in result.reply
    assert result.pending is None
