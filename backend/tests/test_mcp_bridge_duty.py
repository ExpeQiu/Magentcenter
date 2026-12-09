"""MCP 桥登记子智能体时带上职责摘录，云端才能按职责派发。"""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "openclaw-mcp-bridge.py"


def _bridge():
    spec = importlib.util.spec_from_file_location("openclaw_mcp_bridge", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_local_agents_attach_identity_duty(tmp_path, monkeypatch):
    workspace = tmp_path / "ws-info"
    workspace.mkdir()
    (workspace / "IDENTITY.md").write_text(
        "Name: info\n职责：天气查询、宁波预报\n随便一句不进摘录\n",
        encoding="utf-8",
    )
    openclaw = tmp_path / ".openclaw"
    openclaw.mkdir()
    (openclaw / "openclaw.json").write_text(
        json.dumps({"agents": {"entries": {"info-agent": {"workspace": str(workspace)}}}}),
        encoding="utf-8",
    )
    bridge = _bridge()
    monkeypatch.setenv("HOME", str(tmp_path))

    class Proc:
        stdout = json.dumps(
            [{"id": "info-agent", "name": "info", "model": "m"}]
        )
        returncode = 0

    monkeypatch.setattr(bridge.subprocess, "run", lambda *args, **kwargs: Proc())
    agents = bridge.local_agents()
    assert agents is not None
    assert agents[0]["id"] == "info-agent"
    assert "天气" in agents[0].get("duty", "")
    assert "宁波" in agents[0]["duty"]
    assert "随便一句" not in agents[0]["duty"]
