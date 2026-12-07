from app.core.dispatch_rank import prepare_shortlist, record_outcome, resolve_choice


def _agent(agent_id, name, *, kind="sub", does="", node="mac", priority=5):
    return {
        "node_id": node,
        "runtime": "openclaw",
        "agent_id": agent_id,
        "name": name,
        "kind": kind,
        "does": does,
        "priority": priority,
        "local": True,
    }


SQUADS = [
    {
        "id": "command",
        "name": "指挥部",
        "leader": "main",
        "members": ["main", "hr-agent"],
        "description": "千岛湖直属：指挥、人事",
    },
    {
        "id": "hardware_squad",
        "name": "智能硬件团队",
        "leader": "hardware-engineer-agent",
        "members": ["hardware-engineer-agent", "structural-engineer-agent"],
        "description": "电路、结构",
    },
    {
        "id": "content_squad",
        "name": "知识内容团队",
        "leader": "writer",
        "members": ["writer"],
        "description": "写作、编辑",
    },
]


def _roster():
    return [
        _agent("main", "千岛湖", kind="main", does="指挥官，统筹团队"),
        _agent("hr-agent", "HR", does="招聘、人事、团队编制"),
        _agent("hardware-engineer-agent", "硬件工程师", does="电路、原理图"),
        _agent("structural-engineer-agent", "结构工程师", does="结构设计、图纸"),
        _agent("writer", "writer", does="写稿、改文案。不负责：电路"),
    ]


def test_reported_duty_matches_without_local_file():
    roster = [
        _agent("structural-engineer-agent", "结构工程师", does=""),
        _agent("writer", "writer", does=""),
    ]
    roster[0]["duty"] = "职责：结构设计、图纸。团队：智能硬件团队"
    short = prepare_shortlist("看一下这块板子的结构", roster, squads=SQUADS, duty_loader=lambda _entry: "")
    assert [item["agent_id"] for item in short] == ["structural-engineer-agent"]


def test_ant_avoid_still_drops_reported_duty():
    roster = [_agent("writer", "writer", does="")]
    roster[0]["duty"] = "职责：写稿"
    roster[0]["when"] = "不负责：电路"
    short = prepare_shortlist("帮我看电路", roster, squads=SQUADS, duty_loader=lambda _entry: "")
    assert short == []


def test_structure_request_stays_in_hardware_squad():
    short = prepare_shortlist("看一下这块板子的结构", _roster(), squads=SQUADS, duty_loader=lambda _entry: "")
    ids = [item["agent_id"] for item in short]
    assert "structural-engineer-agent" in ids
    assert "writer" not in ids
    assert "main" not in ids


def test_no_duty_match_does_not_fall_back_to_main():
    short = prepare_shortlist("今天午饭吃什么", _roster(), squads=SQUADS, duty_loader=lambda _entry: "")
    assert short == []


def test_named_commander_is_kept():
    short = prepare_shortlist("交给千岛湖看一下", _roster(), squads=SQUADS, duty_loader=lambda _entry: "")
    assert short[0]["agent_id"] == "main"


def test_model_main_pick_rewrites_to_matching_sub():
    roster = _roster()
    short = prepare_shortlist("结构图纸怎么出", roster, squads=SQUADS, duty_loader=lambda _entry: "")
    chosen, status = resolve_choice(
        node_id="mac",
        runtime="openclaw",
        agent_id="main",
        roster=roster,
        shortlist=short,
        text="结构图纸怎么出",
    )
    assert status == "rewritten"
    assert chosen["agent_id"] == "structural-engineer-agent"


def test_avoid_blocks_writer_for_circuit():
    short = prepare_shortlist("帮我看电路", _roster(), squads=SQUADS, duty_loader=lambda _entry: "")
    ids = [item["agent_id"] for item in short]
    assert "hardware-engineer-agent" in ids
    assert "writer" not in ids


def test_repeated_outcome_boosts_the_same_agent(tmp_path):
    path = tmp_path / "outcomes.jsonl"
    record_outcome(text="结构图纸", agent_id="structural-engineer-agent", path=path)
    record_outcome(text="结构图纸再看一版", agent_id="structural-engineer-agent", path=path)
    roster = [
        _agent("structural-engineer-agent", "结构", does="图纸", priority=8),
        _agent("hardware-engineer-agent", "硬件", does="图纸", priority=1),
    ]
    squads = [
        {
            "id": "hardware_squad",
            "name": "智能硬件团队",
            "leader": "hardware-engineer-agent",
            "members": ["hardware-engineer-agent", "structural-engineer-agent"],
            "description": "图纸",
        }
    ]
    short = prepare_shortlist("结构图纸", roster, squads=squads, outcomes_path=path, duty_loader=lambda _entry: "")
    assert short[0]["agent_id"] == "structural-engineer-agent"


def test_missing_agent_stays_missing():
    chosen, status = resolve_choice(
        node_id="mac-9",
        runtime="hermes",
        agent_id="missing",
        roster=_roster(),
        shortlist=[],
        text="排查线上故障原因",
    )
    assert chosen is None
    assert status == "missing"
