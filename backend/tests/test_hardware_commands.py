"""Exercise the operator and device routes with a simulated physical readback."""

import asyncio
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v2 import router
from app.config import Settings
from app.core.access import enforce
from app.domain.superagent.policy import bump_policy
from app.models.db import HardwareCommandRecord, create_tables, get_session_factory, init_db

COMMANDS = "/api/v2/hardware/commands"
ADMIN = {"X-Admin-Token": "test-hardware-operator"}


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/hardware.db")
    app = FastAPI()
    app.state.settings = Settings(admin_token=ADMIN["X-Admin-Token"], local_auth_enabled=False)

    @app.middleware("http")
    async def guard(request, call_next):
        denied = await enforce(request, app.state.settings)
        return denied if denied is not None else await call_next(request)

    app.include_router(router)
    return app


async def enroll(client, name):
    voucher = await client.post(
        "/api/v2/enrollments", headers=ADMIN, json={"role": "hardware", "uses": 3},
    )
    assert voucher.status_code == 201
    body = {"voucher": voucher.json()["voucher"], "node_id": name}
    result = await client.post("/api/v2/nodes/enroll", json=body)
    assert result.status_code == 201
    assert (await client.post("/api/v2/nodes/enroll", json={**body, "node_id": name + "-extra"})).status_code == 401
    return {"X-Node-Token": result.json()["node_token"]}


async def enqueue(client, command, **fields):
    response = await client.post(COMMANDS, headers=ADMIN, json={
        "device_id": "esp1", "command": command, **fields,
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"
    return f"{COMMANDS}/{response.json()['id']}"


async def expire(command_url):
    async with get_session_factory()() as session:
        row = await session.get(HardwareCommandRecord, command_url.rsplit("/", 1)[1])
        row.expires_at = datetime.utcnow() - timedelta(seconds=1)
        await session.commit()


def test_hardware_receipt_verification_and_late_report(app):
    async def scenario():
        await create_tables()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            device = await enroll(client, "esp1")
            other = await enroll(client, "esp2")
            payload = {"level": 20}
            ordinary = await enqueue(client, "blink", payload=payload, idempotency_key="blink-1")
            assert await enqueue(client, "blink", payload=payload, idempotency_key="blink-1") == ordinary
            conflict = await client.post(COMMANDS, headers=ADMIN, json={
                "device_id": "esp1", "command": "blink", "payload": {"level": 30},
                "idempotency_key": "blink-1",
            })
            assert conflict.status_code == 409
            stop = await enqueue(client, "emergency_stop")
            claim = await client.post(f"{COMMANDS}/claim", headers=device, json={})
            assert claim.json()["status"] == "claimed"
            assert stop.endswith(claim.json()["id"])
            assert set(claim.json()) == {"id", "status", "expires_at"}
            assert (await client.post(f"{stop}/start", headers=other, json={})).status_code == 404
            assert (await client.post(f"{stop}/report", headers=device, json={"outcome": "verified"})).status_code == 400
            starts = await asyncio.gather(
                client.post(f"{stop}/start", headers=device, json={}),
                client.post(f"{stop}/start", headers=device, json={}),
            )
            assert sorted(result.status_code for result in starts) == [200, 409]
            assert next(result for result in starts if result.status_code == 200).json()["status"] == "authorized"
            await expire(stop)
            assert (await client.get(stop, headers=ADMIN)).json()["status"] == "uncertain"
            wrong = {"outcome": "verified", "observation": {"stopped": False}}
            assert (await client.post(f"{stop}/report", headers=device, json=wrong)).status_code == 400
            result = {"outcome": "verified", "observation": {"stopped": True}}
            report = await client.post(f"{stop}/report", headers=device, json=result)
            assert report.json()["status"] == "verified"
            assert report.json()["observation"] == {"stopped": True}
            assert (await client.post(f"{stop}/report", headers=device, json=result)).json() == report.json()
            assert (await client.get(stop, headers=ADMIN)).json() == report.json()
            await expire(ordinary)
            assert (await client.post(f"{COMMANDS}/claim", headers=device, json={})).json() is None
            assert (await client.get(ordinary, headers=ADMIN)).json()["status"] == "rejected"

    asyncio.run(scenario())


def test_hardware_requires_scoped_current_authorization(app):
    async def scenario():
        await create_tables()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/v2/enrollments", json={"role": "hardware"})).status_code == 401
            device = await enroll(client, "esp1")
            normal = await client.post("/api/v2/enrollments", json={"role": "edge"})
            existing = await client.post("/api/v2/nodes/enroll", json={
                "node_id": "esp1", "voucher": normal.json()["voucher"],
            })
            assert existing.status_code == 409
            assert (await client.post(COMMANDS, headers=device, json={
                "device_id": "esp1", "command": "blink",
            })).status_code == 403
            command = await enqueue(client, "blink")
            assert (await client.post(f"{command}/start", headers=device, json={})).status_code == 409
            claim = await client.post(f"{COMMANDS}/claim", headers=device, json={})
            assert claim.json()["status"] == "claimed"
            bump_policy(mode="auto")
            assert (await client.post(f"{command}/start", headers=device, json={})).status_code == 403
            command = await enqueue(client, "blink")
            await client.post(f"{COMMANDS}/claim", headers=device, json={})
            cancelled = await client.post(f"{command}/cancel", headers=ADMIN, json={})
            assert cancelled.json()["status"] == "rejected"
            assert (await client.post(f"{command}/start", headers=device, json={})).status_code == 409
            bump_policy(allowed_sources=[])
            response = await client.post(COMMANDS, headers=ADMIN, json={
                "device_id": "esp1", "command": "blink",
            })
            assert response.status_code == 403
            bump_policy(allowed_sources=["web"])
            command = await enqueue(client, "blink")
            claimed = await client.post(f"{COMMANDS}/claim", headers=device, json={})
            assert command.endswith(claimed.json()["id"])
            revoke = await client.post("/api/v2/hardware/devices/esp1/revoke", headers=ADMIN, json={})
            assert revoke.json()["revoked"] is True
            assert (await client.post(f"{command}/start", headers=device, json={})).status_code == 401
            assert (await client.get(command, headers=ADMIN)).json()["status"] == "rejected"

    asyncio.run(scenario())


def test_legacy_applied_status_has_no_verified_observation(app):
    async def scenario():
        await create_tables()
        async with get_session_factory()() as session:
            session.add(HardwareCommandRecord(
                id="legacy", device_id="esp1", command="emergency_stop",
                idempotency_key="legacy", status="applied", applied_at=datetime.utcnow(),
            ))
            await session.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            actual = await client.get(f"{COMMANDS}/legacy", headers=ADMIN)
            assert actual.json()["status"] == "uncertain"
            assert "observation" not in actual.json()

    asyncio.run(scenario())
