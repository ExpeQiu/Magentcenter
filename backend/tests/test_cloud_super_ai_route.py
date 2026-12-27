"""非云端的超级AI入口必须转发云端，失败时不得改走本机。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from app.config import get_settings
from app.models.db import create_tables, init_db


class _Registry:
    async def list_agents(self, force_refresh: bool = False):
        return []

    async def check_all_health(self):
        return []


class _Monitor:
    def __init__(self, settings):
        self.settings = settings


def _quiet(application):
    settings = get_settings()

    @asynccontextmanager
    async def quiet(app):
        from app.core.task_manager import TaskManager

        app.state.settings = settings
        app.state.registry = _Registry()
        app.state.task_manager = TaskManager(settings, app.state.registry)
        app.state.monitor = _Monitor(settings)
        yield

    application.router.lifespan_context = quiet
    return application


def _boot(tmp_path, monkeypatch, *, profile: str, cloud_url: str = ""):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTCENTER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/route.db")
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    monkeypatch.setenv("DEPLOY_PROFILE", profile)
    monkeypatch.setenv("LOCAL_AUTH_ENABLED", "true")
    monkeypatch.setenv("FLEET_CLOUD_URL", cloud_url)
    monkeypatch.setenv("FLEET_ENROLL_TOKEN", "enroll-secret")
    monkeypatch.setenv("LOCAL_EXECUTOR_SCAN", "off")
    get_settings.cache_clear()
    init_db(f"sqlite+aiosqlite:///{tmp_path}/route.db")
    import asyncio

    asyncio.run(create_tables())
    from app.main import create_app

    return _quiet(create_app())


def test_full_forwards_even_when_roster_refresh_fails(tmp_path, monkeypatch):
    (tmp_path / "fleet_link.json").write_text(
        json.dumps(
            {
                "cloud_url": "http://cloud.test:8080",
                "state": "ok",
                "node_id": "mac-mini",
                "bound": True,
            }
        ),
        encoding="utf-8",
    )
    application = _boot(tmp_path, monkeypatch, profile="full", cloud_url="http://cloud.test:8080")

    async def boom(*_a, **_k):
        raise RuntimeError("roster refresh failed")

    forwarded = {}

    async def fake_forward(settings, body, *, workspace_id=""):
        forwarded["text"] = body.get("text")
        forwarded["workspace_id"] = workspace_id
        return {
            "run_id": "cloud-run",
            "reply": "来自云端超级AI",
            "intent": "chat",
            "service": "",
            "href": "",
            "pending": None,
            "task_id": "",
            "task_status": "",
            "confirmation_id": "",
            "dispatch": False,
        }

    monkeypatch.setattr("app.core.fleet.link_status", boom)
    monkeypatch.setattr("app.core.cloud_super_ai.forward_turn", fake_forward)

    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/super-ai/turn",
            json={"text": "hello", "workspace_slug": "cyber", "session_id": "s1"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "来自云端超级AI"
    assert forwarded["text"] == "hello"
    get_settings.cache_clear()


def test_full_without_cloud_refuses_super_ai(tmp_path, monkeypatch):
    application = _boot(tmp_path, monkeypatch, profile="full", cloud_url="")
    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/super-ai/turn",
            json={"text": "hello", "workspace_slug": "cyber"},
        )
    assert response.status_code == 503, response.text
    assert "云端" in (response.json().get("detail") or "")
    get_settings.cache_clear()


def test_device_turn_forwards_on_full(tmp_path, monkeypatch):
    (tmp_path / "fleet_link.json").write_text(
        json.dumps({"cloud_url": "http://cloud.test:8080", "state": "ok", "node_id": "mac-mini"}),
        encoding="utf-8",
    )
    application = _boot(tmp_path, monkeypatch, profile="full", cloud_url="http://cloud.test:8080")
    forwarded = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {
                "run_id": "cloud-device",
                "reply": "云端语音回复",
                "intent": "chat",
                "service": "",
                "href": "",
                "pending": None,
                "task_id": "",
                "task_status": "",
                "confirmation_id": "",
                "dispatch": False,
            }

        @property
        def text(self):
            return "ok"

        @property
        def content(self):
            return b"{}"

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            forwarded["url"] = url
            forwarded["token"] = (headers or {}).get("X-Device-Token")
            forwarded["text"] = (json or {}).get("text")
            return _Resp()

        async def request(self, method, url, json=None, headers=None):
            return await self.post(url, json=json, headers=headers)

    monkeypatch.setattr("httpx.AsyncClient", _Client)

    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/super-ai/device/turn",
            headers={"X-Device-Token": "device-token"},
            json={"text": "现在几点", "workspace_slug": "cyber"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "云端语音回复"
    assert forwarded["token"] == "device-token"
    assert forwarded["url"].endswith("/api/super-ai/device/turn")
    get_settings.cache_clear()
