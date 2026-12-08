"""智能硬件连接不上报智能体，只保存已连接的播放信号。"""

import asyncio

import pytest

from app.core import fleet
from app.models.db import create_tables, init_db


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_GUIDE_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/fleet.db")
    return tmp_path


SPEAKER = {
    "id": "bt:C4:D7:DC:0E:24:C9",
    "name": "IN糖6(57:09)",
    "kind": "audio",
    "direction": "play",  # 旧连接器仍报 play，名册必须收成 control
    "state": "connected",
}


def test_linux_plugin_keeps_playback_signal_and_drops_agents(db):
    async def scenario():
        await create_tables()
        offered = await fleet.begin_handshake(
            enroll_token="secret",
            expected_token="secret",
            node_id="qiubin2021",
            nonce="nonce-hardware",
            name="pi-qiubin2021",
            agents=[{"id": "main", "name": "嘉宝", "runtime": "openclaw"}],
            hostname="qiubin2021",
            platform="linux",
            mode="plugin",
            signals=[SPEAKER],
        )
        bound = await fleet.complete_handshake(
            enroll_token="secret",
            expected_token="secret",
            node_id="qiubin2021",
            proof=fleet.handshake_proof("secret", "client", offered["challenge"]),
        )
        assert bound["agents"] == []
        assert bound["signals"] == [{**SPEAKER, "direction": "control"}]
        again = await fleet.heartbeat(
            bound["node_token"],
            agents=[{"id": "main", "name": "嘉宝", "runtime": "openclaw"}],
            hostname="qiubin2021",
            platform="linux",
            signals=[SPEAKER],
        )
        assert again["agents"] == []
        assert again["signals"] == [{**SPEAKER, "direction": "control"}]

    asyncio.run(scenario())


def test_computer_handshake_still_requires_agents(db):
    async def scenario():
        await create_tables()
        with pytest.raises(fleet.FleetError, match="没有可绑定的智能体"):
            await fleet.begin_handshake(
                enroll_token="secret",
                expected_token="secret",
                node_id="studio",
                nonce="nonce-computer",
                name="studio",
                platform="darwin",
                mode="plugin",
                signals=[SPEAKER],
            )

    asyncio.run(scenario())
