"""连接器包：节点标识与扫描解析，不连云端。"""

import json
from pathlib import Path

import hashlib
import hmac

from agentcenter_fleet.edge import (
    Cloud,
    _agents_from_openclaw_text,
    excerpt_identity,
    gateway_blocks_local,
    handshake_proof,
    resolved_node_token,
    hardware_profile,
    hermes_command,
    openclaw_command,
    signals_from_bluetooth,
    slug_node_id,
)


def test_repeat_handshake_keeps_saved_token():
    assert resolved_node_token("saved-token", "") == "saved-token"
    assert resolved_node_token("saved-token", "new-token") == "new-token"


def test_handshake_proof_matches_cloud():
    material = "nonce.challenge"
    msg = f"fleet.handshake.v1.cloud.{material}".encode()
    expected = hmac.new(b"secret", msg, hashlib.sha256).hexdigest()
    assert handshake_proof("secret", "cloud", material) == expected


def test_excerpt_identity_keeps_duty_lines_only():
    text = "\n".join(
        [
            "# Who Am I?",
            "- Name: 结构工程师",
            "pick something fun",
            "职责：结构评审",
            "今天天气不错",
        ]
    )
    excerpt = excerpt_identity(text)
    assert "结构工程师" in excerpt
    assert "结构评审" in excerpt
    assert "天气" not in excerpt
    assert "pick something" not in excerpt


def test_slug_node_id():
    assert slug_node_id("Mac-Studio.local") == "mac-studio"
    assert slug_node_id("") == "device"
    assert slug_node_id("树莓派") == "device"


def test_openclaw_command_skips_local_when_gateway_up():
    task = {"id": "abc12345-rest", "agent_id": "main", "session_id": ""}
    local = openclaw_command(task, "pong", local=True)
    remote = openclaw_command(task, "pong", local=False)
    assert "--local" in local
    assert "--local" not in remote
    assert local[local.index("--agent") + 1] == "main"
    assert gateway_blocks_local("A Gateway is running for this state directory. Run without --local")


def test_call_agent_posts_other_endpoint():
    seen = {}

    class Fake(Cloud):
        def _request(self, method, path, payload=None, auth=False):
            seen["method"] = method
            seen["path"] = path
            seen["payload"] = payload
            seen["auth"] = auth
            return {
                "id": "task-1",
                "node_id": "pi",
                "agent_id": "coder",
                "kind": "subagent",
                "status": "queued",
            }

    result = Fake("http://cloud:8013", "secret", "tok").call_agent(
        "pi", "hermes", "coder", "写一段检查"
    )
    assert seen == {
        "method": "POST",
        "path": "/api/fleet/call",
        "payload": {
            "node_id": "pi",
            "runtime": "hermes",
            "agent_id": "coder",
            "prompt": "写一段检查",
        },
        "auth": True,
    }
    assert result["kind"] == "subagent"


def test_flush_retries_network_failure_and_stops_on_reject(tmp_path):
    import urllib.error

    from agentcenter_fleet.edge import FinishRejected, flush_pending
    from agentcenter_fleet.store import EdgeStore

    store = EdgeStore(tmp_path / "edge.db")
    store.save_result("task-1", {"status": "completed", "output": "ok"})

    class Flaky:
        def __init__(self):
            self.calls = 0

        def finish(self, task_id, body):
            self.calls += 1
            assert body["output"] == "ok"
            if self.calls == 1:
                raise urllib.error.URLError("down")

    cloud = Flaky()
    sent, held = flush_pending(cloud, store)
    assert (sent, held) == (0, 1)
    assert store.pending()[0]["attempts"] == 1
    sent, held = flush_pending(cloud, store)
    assert (sent, held) == (1, 0)
    assert store.pending() == []

    store.save_result("task-2", {"status": "failed", "output": ""})

    class Reject:
        def finish(self, task_id, body):
            raise FinishRejected(409)

    sent, held = flush_pending(Reject(), store)
    assert (sent, held) == (0, 0)
    assert store.pending() == []


def test_hermes_command_finds_home_binary_and_skips_invalid_profile(tmp_path, monkeypatch):
    home = tmp_path / "home"
    binary = home / ".local" / "bin" / "hermes"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setattr("agentcenter_fleet.edge.Path.home", lambda: home)
    monkeypatch.delenv("HERMES_EXECUTABLE", raising=False)
    monkeypatch.setattr("agentcenter_fleet.edge.shutil.which", lambda _name: None)

    command = hermes_command("Iot bot", "明天天气怎么样")

    assert command is not None
    assert command[0] == str(binary)
    assert "--profile" not in command
    assert command[command.index("-q") + 1] == "明天天气怎么样"


def test_hermes_command_keeps_valid_profile(tmp_path, monkeypatch):
    binary = tmp_path / "hermes"
    binary.write_text("#!/bin/sh\n")
    monkeypatch.setenv("HERMES_EXECUTABLE", str(binary))

    command = hermes_command("coder", "检查")

    assert command is not None
    assert command[1:3] == ["--profile", "coder"]


def test_hermes_command_missing_binary(monkeypatch):
    monkeypatch.delenv("HERMES_EXECUTABLE", raising=False)
    monkeypatch.setattr("agentcenter_fleet.edge.shutil.which", lambda _name: None)
    monkeypatch.setattr("agentcenter_fleet.edge.Path.home", lambda: Path("/no/such/home"))

    assert hermes_command("default", "检查") is None


def test_openclaw_json_entries():
    raw = json.dumps({"agents": [{"id": "main", "name": "指挥", "model": "gpt"}]})
    found = _agents_from_openclaw_text(raw)
    assert found == [
        {"id": "main", "name": "指挥", "runtime": "openclaw", "model": "gpt"},
    ]


def test_connected_audio_sink_is_a_play_signal():
    devices = "Device C4:D7:DC:0E:24:C9 IN糖6(57:09)\n"
    info = "\n".join(
        [
            "Device C4:D7:DC:0E:24:C9 (public)",
            "\tName: IN糖6(57:09)",
            "\tConnected: yes",
            "\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)",
        ]
    )
    found = signals_from_bluetooth(devices, {"C4:D7:DC:0E:24:C9": info})
    assert found == [
        {
            "id": "bt:C4:D7:DC:0E:24:C9",
            "name": "IN糖6(57:09)",
            "kind": "audio",
            "direction": "control",
            "state": "connected",
        }
    ]
    assert hardware_profile("plugin", "linux") is True
    assert hardware_profile("plugin", "darwin") is False
