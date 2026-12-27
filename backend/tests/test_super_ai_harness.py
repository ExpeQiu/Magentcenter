"""End-to-end review with two authenticated, simulated execution nodes."""

from datetime import datetime, timedelta

from sqlalchemy import update

from app.domain.superagent import harness, review_report
from app.models.db import ConsultationRecord, FleetNodeRecord, get_session_factory
from test_super_ai_dispatch_soak import _pump, _run, _start

pytest_plugins = ["test_super_ai_dispatch_soak"]


def _ask(world, text, request_id="", session_id="panel"):
    response = world.client.post(
        "/api/super-ai/turn",
        headers=world.session,
        json={
            "text": text,
            "workspace_slug": "cyber",
            "session_id": session_id,
            "request_id": request_id,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _review(world):
    async def set_expert():
        import json

        async with get_session_factory()() as session:
            row = await session.get(FleetNodeRecord, "desk-b")
            row.agents_json = json.dumps(
                [
                    {
                        "id": "auditor",
                        "runtime": "openclaw",
                        "name": "审计员",
                        "duty": "分析风险",
                    }
                ],
                ensure_ascii=False,
            )
            await session.commit()

    _run(set_expert())
    text = "请调研员和审计员分别评估：离线同步方案的风险"
    body = _ask(world, text, "first-review")
    assert body["intent"] == "consultation", body
    assert body["dispatch"] is True
    assert _ask(world, text, "first-review")["task_id"] == body["task_id"]
    children = [
        row["detail"]["child_task_id"]
        for row in world.chain(body["run_id"])
        if "child_task_id" in row["detail"]
    ]
    assert len(children) == 2
    return body, children


def _complete(world, task_id, output):
    node = world.nodes[world.task(task_id)["node_id"]]
    execution_id, generation = _start(world, node, task_id)
    response = world.finish(
        world.nodes[node.node_id],
        task_id=task_id,
        execution_id=execution_id,
        generation=generation,
        output=output,
    )
    assert response.status_code == 200, response.text


def test_two_experts_one_verified_reply(world, monkeypatch):
    async def proposal(topic, opinions):
        return {
            "summary": "优先验证断线重连。",
            "quotes": ["需要离线缓存", "注意重复写入"],
        }

    monkeypatch.setattr(review_report, "_propose", proposal)
    body, children = _review(world)
    manager = world.client.app.state.task_manager
    _complete(world, children[0], "需要离线缓存。")
    _run(harness.collect_reviews(manager))
    progress = _ask(world, "评审进度")
    assert "已返回" in progress["reply"] and "排队中" in progress["reply"]
    assert _pump()[0] == 0
    _complete(world, children[1], "注意重复写入。")
    _run(harness.collect_reviews(manager))
    assert _pump()[0] == 1
    assert _pump()[0] == 0
    result = world.task(body["task_id"])
    assert result["status"] == "completed"
    assert "优先验证" in result["output"]
    assert "【调研员】需要离线缓存" in result["output"]
    assert "【审计员】注意重复写入" in result["output"]
    assert sum("优先验证" in row["text"] for row in world.messages("panel")) == 1
    answer = _ask(world, "联合评审结果？")
    assert answer["task_id"] == body["task_id"]
    assert answer["reply"] == result["output"]
    assert _pump()[0] == 0


def test_incorrect_attribution_falls_back_to_originals(monkeypatch):
    async def proposal(topic, opinions):
        return {"summary": "错误归纳", "quotes": ["注意重复写入", "需要离线缓存"]}

    monkeypatch.setattr(review_report, "_propose", proposal)
    opinions = [
        {"source": "a", "name": "甲", "text": "需要离线缓存"},
        {"source": "b", "name": "乙", "text": "注意重复写入"},
    ]
    report = _run(review_report.build_report("评审", opinions, []))
    assert report == "【甲】需要离线缓存\n【乙】注意重复写入"


def test_review_expires_with_partial_results(world):
    body, children = _review(world)
    _complete(world, children[0], "缓存断点。")

    async def expire():
        async with get_session_factory()() as session:
            await session.execute(
                update(ConsultationRecord).values(
                    deadline=datetime.utcnow() - timedelta(minutes=1),
                )
            )
            await session.commit()

    _run(expire())
    _run(harness.collect_reviews(world.client.app.state.task_manager))
    output = world.task(body["task_id"])["output"]
    assert "缓存断点" in output and "审计员未按时返回" in output
    assert world.task(children[1])["status"] == "cancelled"


def test_cancel_review_stops_queued_children(world):
    body, children = _review(world)
    assert _ask(world, "取消联合评审")["task_status"] == "cancelled"
    assert all(world.task(task_id)["status"] == "cancelled" for task_id in children)
    _run(harness.collect_reviews(world.client.app.state.task_manager))
    assert world.task(body["task_id"])["status"] == "cancelled"


def test_missing_expert_or_duplicate_replicas_do_not_dispatch(world):
    for question in (
        "请调研员和审计员分别评估：同步",
        "联合评审：整理纪要",
        "专家会诊：",
    ):
        response = _ask(world, question)
        assert response["intent"] == "clarify" and not response["task_id"]
    assert all(not world.claim(node)["accepted"] for node in world.nodes.values())


def test_review_controls_are_scoped_to_original_conversation(world):
    body, children = _review(world)
    other = world.turn("请调研员整理纪要", "panel", "desk-a")
    assert other["task_id"] and other["task_id"] != body["task_id"]
    for command in ("取消评审", "联合评审进度"):
        assert not _ask(world, command, session_id="elsewhere")["task_id"]
    assert world.task(body["task_id"])["status"] == "running"
    assert _ask(world, "联合评审进度？")["task_id"] == body["task_id"]
    assert _ask(world, "取消评审。")["task_id"] == body["task_id"]
    assert all(world.task(task_id)["status"] == "cancelled" for task_id in children)
    assert world.task(other["task_id"])["status"] == "queued"


def test_review_intent_and_duty_filter():
    assert harness.parse_review("联合评审是什么？") is None
    assert harness.parse_review("联合评审进度") is None
    assert harness.parse_review("请甲和乙分别分析：日志") == (["甲", "乙"], "日志")
    roster = [
        dict(agent_id="a", runtime="openclaw", name="甲", duty="日志"),
        dict(agent_id="b", runtime="openclaw", name="乙", duty="评估日志"),
        dict(agent_id="c", runtime="openclaw", name="丙", duty="日志。不负责日志"),
    ]
    for names in ([], ["甲", "乙"]):
        selected, reason = harness.choose_experts(names, "日志", roster)
        assert not reason
        assert {item["name"] for item in selected} == {"甲", "乙"}
    assert not harness.choose_experts(["丙", "甲"], "日志", roster)[0]


def test_summary_timeout_preserves_evidence(monkeypatch):
    async def stall(*args):
        raise TimeoutError

    monkeypatch.setattr(review_report, "_propose", stall)
    opinions = [
        {"source": "a", "name": "甲", "text": "专家一原文"},
        {"source": "b", "name": "乙", "text": "专家二原文"},
    ]
    assert (
        _run(review_report.build_report("评审", opinions, []))
        == "【甲】专家一原文\n【乙】专家二原文"
    )


def test_interrupted_cancellation_is_retried(world, monkeypatch):
    body, children = _review(world)
    manager = world.client.app.state.task_manager
    cancel = manager.cancel_task

    async def interrupt_one(task_id):
        if task_id == children[0]:
            raise RuntimeError("temporary cancellation failure")
        return await cancel(task_id)

    monkeypatch.setattr(manager, "cancel_task", interrupt_one)
    assert _ask(world, "取消评审")["task_id"] == body["task_id"]
    assert world.task(children[0])["status"] == "queued"
    assert world.task(children[1])["status"] == "cancelled"
    monkeypatch.setattr(manager, "cancel_task", cancel)
    _run(harness.collect_reviews(manager))
    assert world.task(children[0])["status"] == "cancelled"
    assert world.task(body["task_id"])["status"] == "cancelled"


def test_cancel_during_summary_discards_late_report(world, monkeypatch):
    body, children = _review(world)
    manager = world.client.app.state.task_manager
    _complete(world, children[0], "需要离线缓存")
    _complete(world, children[1], "注意重复写入")

    async def cancel_while_summarizing(topic, opinions):
        await manager.cancel_task(body["task_id"])
        return {"summary": "不应交付的结果", "quotes": ["需要离线缓存", "注意重复写入"]}

    monkeypatch.setattr(review_report, "_propose", cancel_while_summarizing)
    _run(harness.collect_reviews(manager))
    assert world.task(body["task_id"])["status"] == "cancelled"
    assert _pump()[0] == 1
    assert not any("不应交付" in row["text"] for row in world.messages("panel"))


def test_no_expert_result_fails_review(world):
    body, children = _review(world)
    manager = world.client.app.state.task_manager
    for child in children:
        _run(manager.cancel_task(child))
    _run(harness.collect_reviews(manager))
    task = world.task(body["task_id"])
    assert task["status"] == "failed"
    assert "调研员已取消" in task["error"] and "审计员已取消" in task["error"]
    assert _pump()[0] == 1
    assert _pump()[0] == 0


def test_report_uses_configured_chat_provider(monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx

    llm = review_report.llm
    monkeypatch.setattr(
        llm, "get_settings", lambda: SimpleNamespace(ai_mock_mode=False)
    )
    monkeypatch.setattr(
        llm,
        "load_provider",
        lambda: {
            "base_url": "https://model.invalid/v1",
            "model": "review-test",
            "api_key": "",
        },
    )
    opinions = [
        {"source": "a", "name": "甲", "text": "建议优先恢复数据"},
        {"source": "b", "name": "乙", "text": "注意重复写入"},
    ]

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "review-test" and "tools" not in payload
        assert json.loads(payload["messages"][1]["content"])["opinions"] == opinions
        content = json.dumps(
            {"summary": "先恢复再去重", "quotes": ["优先恢复数据", "注意重复写入"]}
        )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}}]}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    report = _run(review_report.build_report("离线恢复", opinions, []))
    assert report == "综合判断：先恢复再去重\n【甲】优先恢复数据\n【乙】注意重复写入"


def _experts(*, spare=False):
    import json

    async def setup():
        async with get_session_factory()() as session:
            for node, agents in [
                ("desk-a", [("market", "调研员", "市场调研")]),
                (
                    "desk-b",
                    [("engineer", "架构师", "技术设计")]
                    + ([("backup", "评估师", "市场研究")] if spare else []),
                ),
            ]:
                row = await session.get(FleetNodeRecord, node)
                row.agents_json = json.dumps(
                    [
                        dict(id=i, name=n, duty=d, runtime="openclaw")
                        for i, n, d in agents
                    ],
                    ensure_ascii=False,
                )
            await session.commit()

    _run(setup())


def _children(world, body):
    return [
        world.task(row["detail"]["child_task_id"])
        for row in world.chain(body["run_id"])
        if "child_task_id" in row["detail"]
    ]


def test_kernel_routes_service_chat_and_multidisciplinary_work(world):
    _experts()
    for query, path in [
        ("帮助", ["service"]),
        ("你好呀", ["service", "plan", "respond"]),
        ("帮我分析市场机会，并制定技术方案", ["service", "plan", "consult"]),
    ]:
        body = _ask(world, query)
        trail = [e for e in world.chain(body["run_id"]) if e["kind"] == "turn"][-1][
            "detail"
        ]
        assert trail["kernel"] == "CMharness" and trail["steps"] == path, body
    jobs = {row["agent_id"]: row for row in _children(world, body)}
    assert len(jobs) == 2
    assert "聚焦帮我分析市场机会" in jobs["market"]["prompt"]
    assert "聚焦制定技术方案" in jobs["engineer"]["prompt"]


def test_no_implicit_review_for_negative_or_disabled(world, monkeypatch):
    from app.domain.superagent import policy

    _experts()
    query = "帮我分析市场机会，并制定技术方案"
    assert not _ask(world, "不要转派，" + query)["task_id"]
    monkeypatch.setattr(
        policy, "load_policy", lambda **kw: policy.PolicyState(mode="off")
    )
    assert _ask(world, query)["intent"] != "consultation"
    monkeypatch.setattr(
        policy, "load_policy", lambda **kw: policy.PolicyState(allowed_sources=[])
    )
    assert not _ask(world, "联合评审：" + query)["task_id"]


def test_incomplete_evidence_prompts_one_followup(world):
    body, children = _review(world)
    manager = world.client.app.state.task_manager
    _complete(world, children[0], "缺少依据，需要补充")
    _complete(world, children[1], "注意离线写入丢失")
    _run(harness.collect_reviews(manager))
    jobs = _children(world, body)
    assert len(jobs) == 3
    followup = next(j for j in jobs if j["id"] not in children)
    assert followup["agent_id"] == "researcher" and "补充评审" in followup["prompt"]
    assert _pump()[0] == 0
    _complete(world, followup["id"], "依据不足，仍无法确认")
    _run(harness.collect_reviews(manager))
    assert len(_children(world, body)) == 3
    assert "注意离线写入丢失" in world.task(body["task_id"])["output"]
    assert _pump()[0] == 1


def test_missing_specialty_replanned_and_learned(world):
    from app.domain.superagent import planning

    _experts()
    manager = world.client.app.state.task_manager
    query = "分析市场机会和技术方案"
    body = _ask(world, query)
    jobs = {row["agent_id"]: row for row in _children(world, body)}
    failed = jobs["market"]["id"]
    node = world.nodes["desk-a"]
    execution, generation = _start(world, node, failed)
    assert (
        world.finish(
            node,
            task_id=failed,
            execution_id=execution,
            generation=generation,
            status="failed",
            error="offline",
        ).status_code
        == 200
    )
    _complete(world, jobs["engineer"]["id"], "建议分阶段实现")
    _experts(spare=True)
    _run(harness.collect_reviews(manager))
    replacement = next(j for j in _children(world, body) if j["agent_id"] == "backup")
    _complete(world, replacement["id"], "建议访谈潜在客户")
    _run(harness.collect_reviews(manager))
    _run(harness.collect_reviews(manager))
    assert _pump()[0] == 1
    output = world.task(body["task_id"])["output"]
    assert "访谈潜在客户" in output and "分阶段实现" in output
    roster = [dict(agent_id=a, runtime="openclaw") for a in ("market", "backup")]
    stats = _run(planning.with_experience(roster, jobs["market"]["workspace_id"]))
    assert [x["samples"] for x in stats] == [1, 1]
    assert stats[0]["reliability"] < stats[1]["reliability"]
    assert _run(planning.with_experience(roster, "another"))[1]["samples"] == 0
    next_jobs = _children(world, _ask(world, query))
    assert {j["agent_id"] for j in next_jobs} == {"backup", "engineer"}


def test_recover_reserved_member_without_replaying_committed_task(world, monkeypatch):
    import json
    from app.core.task_manager import TaskManager

    manager = world.client.app.state.task_manager
    create = manager.create_task

    async def abort_one(req, **kwargs):
        if req.agent_id == "engineer":
            raise RuntimeError("not created")
        return await create(req, **kwargs)

    _experts()
    monkeypatch.setattr(manager, "create_task", abort_one)
    body = _ask(world, "分析市场机会和技术方案")
    assert len(_children(world, body)) == 1

    async def restore_interrupted_plan():
        async with get_session_factory()() as session:
            review = await session.get(ConsultationRecord, body["task_id"])
            review.ready = False
            review.summarize_until = datetime.utcnow() - timedelta(seconds=10)
            await session.commit()
            return {m["id"] for m in json.loads(review.members_json)}

    ids = _run(restore_interrupted_plan())
    restarted = TaskManager(manager.settings, manager.registry)
    _run(harness.collect_reviews(restarted))
    _run(harness.collect_reviews(restarted))
    jobs = _children(world, body)
    assert len(jobs) == 2 and {j["id"] for j in jobs} == ids


def test_policy_revocation_blocks_new_expert_calls(world, monkeypatch):
    from app.domain.superagent import policy

    body, jobs = _review(world)
    _complete(world, jobs[0], "缺少依据，等待核实")
    _complete(world, jobs[1], "已确认写入顺序")
    monkeypatch.setattr(
        policy, "load_policy", lambda **kw: policy.PolicyState(allowed_sources=[])
    )
    _run(harness.collect_reviews(world.client.app.state.task_manager))
    assert len(_children(world, body)) == 2
    assert "已确认写入顺序" in world.task(body["task_id"])["output"]


def test_kernel_bounds_multibyte_output_without_replaying_host():
    from app.CMharness.cmharness.kernel import Trace, run_turn
    from app.models.schemas import SuperAiTurnResponse

    trace = Trace()

    async def service():
        return SuperAiTurnResponse(
            run_id="unit", intent="task_status", reply="内容" * 40000, task_id="test"
        )

    async def unexpected():
        raise AssertionError("a completed host action must not be replayed")

    result = _run(
        run_turn(
            "测试",
            service=service,
            plan=unexpected,
            consult=unexpected,
            respond=unexpected,
            trace=trace,
        )
    )
    assert trace.tools == ["service"]
    assert result.task_id == "test" and result.reply.endswith("…")
    assert len(result.reply.encode()) <= 65536


def test_two_collectors_lease_one_supplement(world):
    import asyncio

    body, jobs = _review(world)
    manager = world.client.app.state.task_manager
    _complete(world, jobs[0], "缺少依据，等待核实")
    _complete(world, jobs[1], "同步有冲突风险")

    async def concurrent():
        await asyncio.gather(
            harness.collect_reviews(manager), harness.collect_reviews(manager)
        )

    _run(concurrent())
    extras = [j for j in _children(world, body) if j["id"] not in jobs]
    assert len(extras) == 1
    _complete(world, extras[0]["id"], "需记录最后同步位置")
    _run(concurrent())
    assert _pump()[0] == 1
    assert _pump()[0] == 0
    output = world.task(body["task_id"])["output"]
    assert "需记录最后同步位置" in output and "未收齐" not in output


def test_conflicting_verdicts_keep_both_sources(monkeypatch):
    async def never(*args):
        raise AssertionError("direct contradictions must remain visible")

    monkeypatch.setattr(review_report, "_propose", never)
    opinions = [
        {"name": "甲", "text": "建议上线。回放通过", "source": "a"},
        {"name": "乙", "text": "不建议上线。仍有丢包", "source": "b"},
    ]
    report = _run(review_report.build_report("评估", opinions, []))
    assert (
        "存在分歧" in report
        and "【甲】建议上线" in report
        and "【乙】不建议上线" in report
    )


def test_unusable_payload_cannot_raise_expert_score(world):
    body, children = _review(world)
    _complete(world, children[0], '{"result":{"payloads":[]}}')
    _complete(world, children[1], "检查冲突记录")
    _run(harness.collect_reviews(world.client.app.state.task_manager))
    output = world.task(body["task_id"])["output"]
    assert "未提供有效意见" in output and "payloads" not in output
