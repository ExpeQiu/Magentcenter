"""超级AI 意图路由：认服务，分配任务直接执行。"""

import asyncio
from datetime import datetime, timezone

import pytest

from app.core.super_ai import handle_turn, parse_turn
from app.models.db import create_tables, init_db
from app.models.schemas import AgentInfo, SuperAiPending, TaskInfo

_NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _super_ai_db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/super_ai.db")
    asyncio.run(create_tables())


def _task(**kwargs) -> TaskInfo:
    base = dict(
        id="t1",
        agent_id="a1",
        prompt="整理周报",
        status="running",
        created_at=_NOW,
        updated_at=_NOW,
    )
    base.update(kwargs)
    return TaskInfo(**base)


def test_extract_result_text_reads_payload():
    from app.core.super_ai import extract_result_text

    raw = (
        '{"result":{"payloads":[{"text":"正在热映三部。"}]}}'
    )
    assert extract_result_text(raw) == "正在热映三部。"
    assert extract_result_text("普通一句。") == "普通一句。"


def test_list_tasks_intent():
    parsed = parse_turn("有哪些进行中的任务", None, "", "cyber")
    assert parsed.intent == "list_tasks"
    assert parsed.active_only is True
    assert parsed.service == "tasks"


def test_task_control_intents():
    from app.core.super_ai import parse_task_control

    assert parse_task_control("这个任务怎么样了").intent == "task_status"
    assert parse_task_control("取消这个任务").intent == "cancel_task"
    assert parse_task_control("重试刚才的任务").intent == "retry_task"
    assert parse_task_control("改派给远方").intent == "reassign_task"
    assert parse_task_control("停止全部任务").intent == "stop_all"
    assert parse_task_control("hello") is None


def test_create_task_waits_for_confirm():
    parsed = parse_turn("帮我建一个任务：整理本周输出", None, "", "cyber")
    assert parsed.intent == "create_task"
    assert parsed.query == "整理本周输出"


def test_confirm_only_when_pending():
    assert parse_turn("确认", None, "", "cyber").intent == "unknown"
    pending = SuperAiPending(
        action="create_task",
        prompt="整理",
        agent_id="a1",
        agent_name="助手",
    )
    assert parse_turn("确认", pending, "", "cyber").intent == "confirm_create"
    assert parse_turn("取消", pending, "", "cyber").intent == "cancel"


def test_navigate_and_last_href():
    opened = parse_turn("打开知识库", None, "", "cyber")
    assert opened.href == "/cyber/knowledge"
    again = parse_turn("打开刚才那个", None, "/cyber/tasks", "cyber")
    assert again.href == "/cyber/tasks"
    blocked = parse_turn("打开刚才那个", None, "https://evil", "cyber")
    assert blocked.intent == "clarify"


def test_knowledge_facts_keep_unmerged_sentences():
    from app.core.super_ai import knowledge_facts

    class Hit:
        payload = {
            "summary": "对齐后的说明",
            "ontology": {
                "members": [
                    {"title": "家庭地址", "fact": "宁波。"},
                    {"title": "铁律", "fact": "先写结论。"},
                ]
            },
        }
        snippet = "对齐后的说明"

    assert knowledge_facts(Hit()) == "家庭地址：宁波。；铁律：先写结论。"


def test_unknown_does_not_guess_service():
    parsed = parse_turn("今天天气怎么样", None, "", "cyber")
    assert parsed.intent == "unknown"
    assert parsed.service == ""


def test_connection_question_is_direct_system():
    parsed = parse_turn("尝试连接一下超级AI那边，看看连接状态", None, "", "cyber")
    assert parsed.intent == "system"
    assert parsed.service == "system"


class _Registry:
    async def list_agents(self, force_refresh=False):
        return [AgentInfo(id="a1", name="助手", runtime="openclaw", is_default=True)]


class _Tasks:
    def __init__(self):
        self.created = []
        self.rows = {"t1": _task()}
        self.cancelled = []
        self.retried = []

    async def list_tasks(
        self,
        page=1,
        page_size=20,
        status=None,
        agent_id=None,
        project_id=None,
        workspace_id=None,
        scheduled=False,
        node_id=None,
        remote_only=False,
    ):
        items = list(self.rows.values())
        if status:
            items = [item for item in items if item.status == status]
        return items, len(items)

    async def create_task(self, req):
        self.created.append(req)
        task = _task(id="t9", agent_id=req.agent_id, prompt=req.prompt, status="queued")
        self.rows[task.id] = task
        return task

    async def get_task(self, task_id):
        return self.rows.get(task_id)

    async def cancel_task(self, task_id):
        task = self.rows.get(task_id)
        if task is None:
            return None
        task.status = "cancelled"
        self.cancelled.append(task_id)
        return task

    async def retry_task(self, task_id):
        task = self.rows[task_id]
        retried = _task(
            id="t-retry",
            agent_id=task.agent_id,
            prompt=task.prompt,
            status="queued",
        )
        self.rows[retried.id] = retried
        self.retried.append(task_id)
        return retried


class _Monitor:
    async def get_system_status(self, force_refresh=False):
        raise AssertionError("不应在建任务时查系统")


def _turn(text, tasks, pending=None):
    return handle_turn(
        text,
        workspace_slug="cyber",
        pending=pending,
        last_href="",
        registry=_Registry(),
        task_manager=tasks,
        monitor=_Monitor(),
    )


def test_create_runs_immediately(monkeypatch):
    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()

    async def _run():
        return await _turn("帮我建一个任务：整理本周输出", tasks)

    done = asyncio.run(_run())
    assert done.pending is None
    assert done.intent == "dispatch"
    assert done.task_id == "t9"
    assert "已交给" in done.reply
    assert done.href.startswith("/cyber/tasks/detail")
    assert tasks.created[0].prompt == "整理本周输出"


def test_cancel_does_not_create():
    tasks = _Tasks()
    pending = SuperAiPending(
        action="create_task", prompt="整理", agent_id="a1", agent_name="助手"
    )

    async def _run():
        return await _turn("取消", tasks, pending)

    result = asyncio.run(_run())
    assert "没有创建" in result.reply
    assert tasks.created == []


def test_list_running_tasks(monkeypatch):
    async def _wid(slug):
        return None

    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)

    async def _run():
        return await _turn("有哪些进行中的任务", _Tasks())

    result = asyncio.run(_run())
    assert result.service == "tasks"
    assert "整理周报" in result.reply
    assert result.href == "/cyber/tasks"


class _MockSettings:
    def __init__(self, on: bool):
        self.ai_mock_mode = on


def _mock(monkeypatch, on: bool = True):
    from app.core import super_ai_llm as llm

    monkeypatch.setattr(
        "app.core.super_ai_llm.get_settings", lambda: _MockSettings(on)
    )
    llm.inject_mock(None)


def test_hello_uses_model_reply(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)

    async def _roster(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)

    async def _run():
        return await _turn("你好", _Tasks())

    try:
        result = asyncio.run(_run())
    finally:
        llm.inject_mock(None)
    assert result.intent == "chat"
    assert "超级AI" in result.reply


def test_dispatch_local_creates_immediately(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    llm.inject_mock(
        {
            "action": "dispatch",
            "node_id": "",
            "runtime": "openclaw",
            "agent_id": "a1",
            "prompt": "总结今天",
        }
    )

    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "",
                "runtime": "openclaw",
                "agent_id": "a1",
                "name": "助手",
                "local": True,
            }
        ]

    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()

    async def _run():
        done = await _turn("让助手总结今天", tasks)
        assert done.intent == "dispatch"
        assert done.dispatch is True
        assert done.pending is None
        assert done.task_id == "t9"
        assert tasks.created[0].agent_id == "a1"
        assert tasks.created[0].prompt == "总结今天"

    try:
        asyncio.run(_run())
    finally:
        llm.inject_mock(None)


def test_dispatch_remote_calls_peer(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    llm.inject_mock(
        {
            "action": "dispatch",
            "node_id": "mac-2",
            "runtime": "hermes",
            "agent_id": "h1",
            "prompt": "整理纪要",
        }
    )
    calls = []

    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "mac-2",
                "runtime": "hermes",
                "agent_id": "h1",
                "name": "远方",
                "local": False,
            }
        ]

    async def _peer(**kwargs):
        calls.append(kwargs)
        return {"id": "t-remote", "status": "queued"}

    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    monkeypatch.setattr("app.core.super_ai.fleet_service.call_peer_as_cloud", _peer)
    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()

    async def _run():
        done = await _turn("让远方整理纪要", tasks)
        assert done.pending is None
        assert done.task_id == "t-remote"
        assert done.dispatch is True
        assert calls[0]["target"] == "mac-2"
        assert calls[0]["agent_id"] == "h1"
        assert calls[0]["runtime"] == "hermes"
        assert tasks.created == []

    try:
        asyncio.run(_run())
    finally:
        llm.inject_mock(None)


def test_dispatch_outside_roster_does_not_create(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    llm.inject_mock(
        {
            "action": "dispatch",
            "node_id": "mac-9",
            "runtime": "hermes",
            "agent_id": "missing",
            "prompt": "做一件事",
        }
    )

    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "mac-2",
                "runtime": "hermes",
                "agent_id": "h1",
                "name": "远方",
                "local": False,
            }
        ]

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    tasks = _Tasks()

    async def _run():
        return await _turn("排查线上故障原因", tasks)

    try:
        result = asyncio.run(_run())
    finally:
        llm.inject_mock(None)
    assert result.intent == "chat"
    assert result.pending is None
    assert "名册" in result.reply
    assert tasks.created == []


def test_unconfigured_model_keeps_unknown(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, False)
    monkeypatch.setattr(
        llm,
        "load_provider",
        lambda: {"base_url": "", "model": "", "api_key": ""},
    )

    async def _run():
        return await _turn("今天天气怎么样", _Tasks())

    result = asyncio.run(_run())
    assert result.intent == "unknown"
    assert "没对上" in result.reply


class _CloudMonitor:
    class settings:
        @staticmethod
        def executors_enabled():
            return False


def test_connection_question_answers_without_dispatch():
    async def _run():
        return await handle_turn(
            "尝试连接一下超级AI那边，看看连接状态",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=_Tasks(),
            monitor=_CloudMonitor(),
        )

    result = asyncio.run(_run())
    assert result.intent == "system"
    assert result.reply
    assert result.task_id == ""
    assert result.dispatch is False
    assert "协调器" in result.reply


def test_simple_question_blocks_model_dispatch(monkeypatch):
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    llm.inject_mock(
        {
            "action": "dispatch",
            "node_id": "mac-2",
            "runtime": "hermes",
            "agent_id": "h1",
            "prompt": "系统状态自检并报告连接状态",
        }
    )

    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "mac-2",
                "runtime": "hermes",
                "agent_id": "h1",
                "name": "远方",
                "local": False,
            }
        ]

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    tasks = _Tasks()

    async def _run():
        return await _turn("今天天气怎么样", tasks)

    try:
        result = asyncio.run(_run())
    finally:
        llm.inject_mock(None)
    assert result.intent == "chat"
    assert result.reply
    assert result.task_id == ""
    assert tasks.created == []


def test_named_role_still_dispatches(monkeypatch):
    from app.core.super_ai import blocked_dispatch_reply, followup_reply, needs_agent, promises_followup

    roster = [{"name": "远方", "agent_id": "h1", "runtime": "hermes"}]
    assert needs_agent("让远方整理纪要", roster) is True
    assert needs_agent("请远方做一份持仓分析", roster) is True
    assert needs_agent("看看连接状态", roster) is False
    assert needs_agent("今天天气怎么样", roster) is False
    assert needs_agent("你可以找其他智能体帮忙", roster) is True
    assert needs_agent("让别的助手去查", roster) is True
    assert promises_followup("明天天气我去问一下，稍等。") is True
    assert "稍等" not in blocked_dispatch_reply("明天天气我去问一下，稍等。")
    assert "已交给" not in blocked_dispatch_reply("好的，已交给 Hermes 查询天气。")
    assert followup_reply("已交给 Hermes。", "running", "宁波明天多云") == ""
    assert followup_reply("已交给 Hermes。", "completed", "宁波明天多云") == "宁波明天多云"


def test_session_keeps_recent_turns(monkeypatch, tmp_path):
    from app.core import super_ai_llm as llm
    from app.core import super_ai_session as sessions

    _mock(monkeypatch, True)
    monkeypatch.setattr(sessions, "session_path", lambda: tmp_path / "sessions.json")

    async def _roster(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)

    async def _run():
        await handle_turn(
            "你好",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=_Tasks(),
            monitor=_Monitor(),
            session_id="sess-1",
        )
        return await sessions.recent("sess-1")

    try:
        rows = asyncio.run(_run())
    finally:
        llm.inject_mock(None)
    assert rows[0]["role"] == "user"
    assert rows[0]["text"] == "你好"
    assert rows[1]["role"] == "assistant"
    assert "超级AI" in rows[1]["text"]


def test_chat_answers_when_duty_shortlist_empty(monkeypatch):
    """闲聊对不上职责时，仍由超级AI直接回答，不回分派套话。"""
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)

    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "mcp-7c0ddd74",
                "runtime": "openclaw",
                "agent_id": "main",
                "name": "嘉宝",
                "duty": "",
                "when": "负责：主人的个人事物",
                "kind": "main",
                "local": False,
                "priority": 1,
            },
            {
                "node_id": "mcp-7c0ddd74",
                "runtime": "openclaw",
                "agent_id": "info-agent",
                "name": "info-agent",
                "duty": "",
                "when": "负责：查询信息，包括联网检索",
                "kind": "sub",
                "local": False,
                "priority": 2,
            },
        ]

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    tasks = _Tasks()

    async def _run():
        return await _turn("hello", tasks)

    try:
        result = asyncio.run(_run())
    finally:
        llm.inject_mock(None)
    assert result.intent == "chat"
    assert result.dispatch is False
    assert result.task_id == ""
    assert tasks.created == []
    assert "超级AI" in result.reply
    assert "没有对上职责匹配的智能体" not in result.reply
    assert result.reply != "没有对上职责匹配的智能体，这件事我直接回答。"


def _live_roster():
    return [
        {
            "node_id": "mcp-7c0ddd74",
            "runtime": "openclaw",
            "agent_id": "main",
            "name": "嘉宝",
            "duty": "",
            "when": "负责：主人的个人事物",
            "kind": "main",
            "local": False,
            "priority": 1,
        },
        {
            "node_id": "mcp-7c0ddd74",
            "runtime": "openclaw",
            "agent_id": "info-agent",
            "name": "info-agent",
            "duty": "",
            "when": "负责：查询信息，包括联网检索",
            "kind": "sub",
            "local": False,
            "priority": 2,
        },
    ]


def test_chat_passes_real_roster_to_model(monkeypatch):
    """问能不能派、问 Ant 里有谁时，模型必须看到已注册名册。"""
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    captured: list[dict] = []

    async def _complete(**kwargs):
        captured.append(kwargs)
        return llm.Decision(action="reply", text="名册里有嘉宝和 info-agent。")

    async def _roster(*_args, **_kwargs):
        return _live_roster()

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    monkeypatch.setattr("app.core.super_ai_llm.complete", _complete)
    tasks = _Tasks()

    async def _run():
        first = await _turn("你可以分派任务吗", tasks)
        second = await _turn("/ant/ 中有两个智能体", tasks)
        return first, second

    first, second = asyncio.run(_run())
    assert first.dispatch is False
    assert second.dispatch is False
    assert tasks.created == []
    assert len(captured) == 2
    for call in captured:
        names = {item.get("name") for item in call.get("roster") or []}
        assert names == {"嘉宝", "info-agent"}
        assert call.get("allow_dispatch") is False


def test_unmatched_duty_still_shows_roster_to_model(monkeypatch):
    """职责对不上时可以不派，但不能把名册说成空的。"""
    from app.core import super_ai_llm as llm

    _mock(monkeypatch, True)
    captured: list[dict] = []

    async def _complete(**kwargs):
        captured.append(kwargs)
        return llm.Decision(action="reply", text="名册里暂时没有对口角色。")

    async def _roster(*_args, **_kwargs):
        return _live_roster()

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    monkeypatch.setattr("app.core.super_ai_llm.complete", _complete)

    async def _run():
        return await _turn("帮我分析持仓", _Tasks())

    result = asyncio.run(_run())
    assert result.dispatch is False
    assert captured
    names = {item.get("name") for item in captured[0].get("roster") or []}
    assert names == {"嘉宝", "info-agent"}
    assert captured[0].get("allow_dispatch") is False


def test_task_status_reads_current_task():
    tasks = _Tasks()

    async def _run():
        return await _turn("这个任务怎么样了", tasks)

    result = asyncio.run(_run())
    assert result.intent == "task_status"
    assert result.task_id == "t1"
    assert "执行中" in result.reply
    assert "整理周报" in result.reply


def test_cancel_targets_current_task_only(monkeypatch):
    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()
    tasks.rows.clear()

    async def _run():
        created = await handle_turn(
            "帮我建一个任务：整理本周输出",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=tasks,
            monitor=_Monitor(),
            session_id="sess-cancel",
        )
        tasks.rows["t2"] = _task(id="t2", prompt="另一件", status="queued")
        cancelled = await handle_turn(
            "取消这个任务",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=tasks,
            monitor=_Monitor(),
            session_id="sess-cancel",
        )
        return created, cancelled

    created, result = asyncio.run(_run())
    assert created.task_id == "t9"
    assert result.intent == "cancel_task"
    assert tasks.cancelled == ["t9"]
    assert tasks.rows["t2"].status == "queued"
    assert "已取消" in result.reply


def test_retry_failed_task(monkeypatch):
    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()
    tasks.rows.clear()

    async def _run():
        created = await handle_turn(
            "帮我建一个任务：整理本周输出",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=tasks,
            monitor=_Monitor(),
            session_id="sess-retry",
        )
        tasks.rows[created.task_id].status = "failed"
        tasks.rows[created.task_id].error = "boom"
        return await handle_turn(
            "重试刚才的任务",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=tasks,
            monitor=_Monitor(),
            session_id="sess-retry",
        )

    result = asyncio.run(_run())
    assert result.intent == "retry_task"
    assert tasks.retried == ["t9"]
    assert result.task_id == "t-retry"
    assert "已重试" in result.reply


def test_reassign_cancels_and_dispatches_named_agent(monkeypatch):
    async def _roster(*_args, **_kwargs):
        return [
            {
                "node_id": "",
                "runtime": "openclaw",
                "agent_id": "a1",
                "name": "助手",
                "local": True,
            },
            {
                "node_id": "mac-2",
                "runtime": "hermes",
                "agent_id": "h1",
                "name": "远方",
                "local": False,
            },
        ]

    calls = []

    async def _peer(**kwargs):
        calls.append(kwargs)
        return {"id": "t-remote", "status": "queued"}

    async def _wid(slug):
        return "ws-1"

    monkeypatch.setattr("app.core.super_ai.list_roster", _roster)
    monkeypatch.setattr("app.core.super_ai.fleet_service.call_peer_as_cloud", _peer)
    monkeypatch.setattr("app.core.super_ai.workspace_service.resolve_workspace_id", _wid)
    tasks = _Tasks()

    async def _run():
        return await handle_turn(
            "改派给远方",
            workspace_slug="cyber",
            pending=None,
            last_href="",
            registry=_Registry(),
            task_manager=tasks,
            monitor=_Monitor(),
            session_id="sess-reassign",
        )

    result = asyncio.run(_run())
    assert result.intent == "reassign_task"
    assert tasks.cancelled == ["t1"]
    assert calls[0]["agent_id"] == "h1"
    assert "远方" in result.reply
    assert result.task_id == "t-remote"
