"""AgentCenter adapter for the in-process CMharness kernel."""

import logging
import time

from app.CMharness.cmharness import kernel
from app.core import super_ai, workspaces
from app.core.turn_receipts import current
from app.domain.superagent import harness, planning, policy
from app.models.schemas import SuperAiTurnResponse

logger = logging.getLogger(__name__)


async def run_super_ai(trace, raw, **context):
    started = time.perf_counter()
    raw = (raw or "").strip()
    run_id = current.get().run_id
    slug = super_ai._slug(context["workspace_slug"])
    registry = context["registry"]
    manager = context["task_manager"]
    review = harness.parse_review(raw)
    names, topic = review or ([], raw)
    wid, experts, reason = "", [], ""

    async def service():
        return await super_ai._route_service(raw, **context)

    async def plan():
        nonlocal wid, experts, reason
        parts = kernel.decompose(raw)
        if kernel.direct_only(raw):
            return False
        if not review and (
            not parts or context.get("pending") or policy.load_policy().mode == "off"
        ):
            return False
        wid = await workspaces.resolve_workspace_id(slug) or ""
        if not wid and slug != "cyber":
            reason = "找不到当前工作区。"
            return True
        roster = await super_ai.list_roster(registry, slug)
        roster = await planning.with_experience(roster, wid)
        if review:
            experts, reason = harness.choose_experts(names, topic, roster)
            return True
        if super_ai.names_role(raw, roster) or any(
            k in raw for k in ("指定", "交给", "转派")
        ):
            return False
        experts = planning.specialists(topic, parts, roster)
        return len(experts) >= 2

    async def consult():
        if reason:
            return SuperAiTurnResponse(
                run_id=run_id, intent="clarify", service="tasks", reply=reason
            )
        return await harness.start_review(
            run_id=run_id,
            names=names,
            topic=topic,
            experts=experts,
            automatic=not review,
            workspace=slug,
            workspace_id=wid,
            task_manager=manager,
        )

    async def respond():
        try:
            return await super_ai._ask_model(
                run_id,
                raw,
                registry,
                manager,
                started=started,
                workspace=slug,
                session_id=context["session_id"],
                subject_id=context["subject_id"],
            )
        except Exception:
            logger.exception("super_ai model failed run_id=%s", run_id)
            return super_ai._finish(
                run_id,
                "unknown",
                "",
                super_ai._UNKNOWN,
                started=started,
                workspace=slug,
            )

    return await kernel.run_turn(
        raw, service=service, plan=plan, consult=consult, respond=respond, trace=trace
    )
