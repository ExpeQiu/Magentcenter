"""ac.voice.v1：设备令牌才能握手，一句文本进入超级AI并回完 TTS。"""

import asyncio
import json

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.voice import router as voice_router
from app.config import Settings
from app.core.device_channel import enroll_device
from app.models.db import create_tables, init_db
from app.models.schemas import AgentInfo


class _Registry:
    async def list_agents(self, force_refresh=False):
        return [AgentInfo(id="a1", name="助手", runtime="openclaw", is_default=True)]


class _Tasks:
    async def list_tasks(self, *args, **kwargs):
        return [], 0

    async def create_task(self, req):
        raise AssertionError("技能问答不应建任务")

    async def get_task(self, task_id):
        return None


class _Monitor:
    async def get_system_status(self, force_refresh=False):
        return {"status": "ok"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_GUIDE_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.core.super_ai_session.session_path", lambda: tmp_path / "sessions.json"
    )
    init_db(f"sqlite+aiosqlite:///{tmp_path}/voice.db")
    return tmp_path


def _app(mock: bool) -> FastAPI:
    app = FastAPI()
    app.include_router(voice_router)
    app.state.settings = Settings(
        ai_mock_mode=mock, local_auth_enabled=True, voice_runtime_url=""
    )
    app.state.registry = _Registry()
    app.state.task_manager = _Tasks()
    app.state.monitor = _Monitor()
    return app


def _until_done(ws):
    frames = []
    for _ in range(16):
        frames.append(ws.receive())
        text = frames[-1].get("text") or ""
        if "ac.turn_done" in text:
            break
    return frames


def test_device_utterance_reaches_super_ai(db):
    async def enroll():
        await create_tables()
        return await enroll_device(
            enroll_token="secret",
            expected_token="secret",
            device_id="esp32-voice",
            name="客厅",
        )

    token = asyncio.run(enroll())["device_token"]
    with TestClient(_app(False)) as client:
        with client.websocket_connect(
            "/api/voice/ws", headers={"X-Device-Token": token}
        ) as ws:
            ws.send_json(
                {
                    "type": "ac.hello",
                    "sample_rate": 16000,
                    "encoding": "pcm_s16le",
                    "workspace_slug": "cyber",
                    "session_id": "esp32-voice-session",
                }
            )
            hello = ws.receive_json()
            assert hello["type"] == "ac.hello"
            assert hello["ok"] is True
            assert hello["mock"] is False
            ws.send_bytes(b"\x00\x10" * 200)
            ws.send_json({"type": "ac.end_utterance", "text": "有哪些技能"})
            frames = _until_done(ws)
    types = []
    reply = {}
    tts_bytes = 0
    for frame in frames:
        if frame.get("text"):
            body = json.loads(frame["text"])
            types.append(body["type"])
            if body["type"] == "ac.reply":
                reply = body
            if body["type"] == "ac.tts_start":
                tts_bytes = body["bytes"]
        elif frame.get("bytes") is not None:
            types.append("pcm")
            assert len(frame["bytes"]) <= 8000
    assert types[:2] == ["ac.stt", "ac.reply"]
    assert "ac.tts_start" in types and "pcm" in types and "ac.tts_end" in types
    assert types[-1] == "ac.turn_done"
    assert reply["intent"] == "skills"
    assert reply["reply"]
    assert tts_bytes > 0


def test_missing_token_is_rejected(db):
    with TestClient(_app(False)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/api/voice/ws") as ws:
                ws.receive_text()


def test_pcm_without_asr_does_not_invent_a_turn(db):
    async def enroll():
        await create_tables()
        return await enroll_device(
            enroll_token="secret",
            expected_token="secret",
            device_id="esp32-empty",
            name="客厅",
        )

    token = asyncio.run(enroll())["device_token"]
    with TestClient(_app(False)) as client:
        with client.websocket_connect(
            "/api/voice/ws", headers={"X-Device-Token": token}
        ) as ws:
            ws.send_json({"type": "ac.hello", "workspace_slug": "cyber"})
            assert ws.receive_json()["ok"] is True
            ws.send_bytes(b"\x01\x00" * 400)
            ws.send_json({"type": "ac.end_utterance"})
            frames = _until_done(ws)
    texts = [json.loads(f["text"]) for f in frames if f.get("text")]
    reply = next(item for item in texts if item["type"] == "ac.reply")
    assert reply["intent"] == "empty"
    assert "没有听清" in reply["reply"]
    assert texts[-1]["type"] == "ac.turn_done"


def test_pcm_goes_through_voice_runtime(db, monkeypatch):
    seen = {}

    async def fake_recognize(url, pcm):
        seen["url"] = url
        seen["pcm"] = pcm
        return "有哪些技能"

    async def fake_speak(url, text):
        seen["spoken"] = text
        return b"\x01\x00" * 100

    monkeypatch.setattr("app.api.voice.recognize", fake_recognize)
    monkeypatch.setattr("app.api.voice.speak", fake_speak)

    async def enroll():
        await create_tables()
        return await enroll_device(
            enroll_token="secret",
            expected_token="secret",
            device_id="esp32-asr",
            name="客厅",
        )

    token = asyncio.run(enroll())["device_token"]
    app = _app(False)
    app.state.settings = Settings(
        ai_mock_mode=False,
        local_auth_enabled=True,
        voice_runtime_url="http://127.0.0.1:8095",
    )
    with TestClient(app) as client:
        with client.websocket_connect(
            "/api/voice/ws", headers={"X-Device-Token": token}
        ) as ws:
            ws.send_json({"type": "ac.hello", "workspace_slug": "cyber"})
            assert ws.receive_json()["ok"] is True
            ws.send_bytes(b"\x02\x00" * 400)
            ws.send_json({"type": "ac.end_utterance"})
            frames = _until_done(ws)
    texts = [json.loads(f["text"]) for f in frames if f.get("text")]
    stt = next(item for item in texts if item["type"] == "ac.stt")
    reply = next(item for item in texts if item["type"] == "ac.reply")
    assert seen["url"] == "http://127.0.0.1:8095"
    assert len(seen["pcm"]) == 800
    assert stt["text"] == "有哪些技能"
    assert reply["intent"] == "skills"
    assert "技能" in seen["spoken"]
