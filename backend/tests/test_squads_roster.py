from pathlib import Path

from app.core.squads import load_squads

# 身份卡里写明的归属。办公室按这份名单落座，短名（pm、coder、ops）已不在册。
EXPECTED = {
    "main": "command",
    "pmo-agent": "command",
    "coder-agent": "hardware_squad",
    "github-agent": "hardware_squad",
    "writer": "content_squad",
    "operations-agent": "content_squad",
    "ops-agent": "ops_squad",
    "health-agent": "ops_squad",
    "investment-strategist-agent": "finance_squad",
    "information-agent": "intel_squad",
    "research-agent": "research_squad",
    "superbrain-agent": "research_squad",
    "commercialization-agent": "venture_squad",
    "marketing-agent": "venture_squad",
    "product-agent": "venture_squad",
    "default": "hermes_core",
}

RETIRED = {"pm", "coder", "coder2", "qa", "ops", "pmo", "hr", "qiqi", "analyst"}


def test_squad_members_follow_identity_teams():
    squads = load_squads()
    seat = {}
    for squad in squads:
        for member in squad.members:
            seat[member] = squad.id
    for agent_id, squad_id in EXPECTED.items():
        assert seat.get(agent_id) == squad_id
    assert RETIRED.isdisjoint(seat)


def test_openclaw_squad_members_exist_on_disk():
    root = Path.home() / ".openclaw" / "agents"
    if not (root / "main").is_dir():
        return
    live = {path.name for path in root.iterdir() if path.is_dir()}
    missing = [
        f"{squad.id}:{member}"
        for squad in load_squads()
        if squad.runtime != "hermes"
        for member in squad.members
        if member not in live
    ]
    assert missing == []
