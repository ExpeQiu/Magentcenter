"""Bounded specialist reviews. Only the parent task owns the dialogue reply."""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from app.CMharness.cmharness import kernel
from app.domain.superagent import planning, policy
from app.core.chain import append_chain
from app.core.dispatch_rank import prepare_shortlist
from app.core.fleet import dispatch_capacity_key
from app.core.identity import load_or_create_identity
from app.core.knowledge import redact_secrets
from app.models.db import (
    ConsultationRecord,
    ExpertOutcomeRecord,
    SuperAiFollowupRecord,
    TaskEventRecord,
    TaskRecord,
    get_session_factory,
)
from app.models.schemas import CreateTaskRequest, SuperAiTurnResponse

logger = logging.getLogger(__name__)
LEASE = timedelta(seconds=90)
REVIEW_WINDOW = timedelta(minutes=15)
PARENT = "consultation"
_TERMINAL = {"completed", "failed", "cancelled", "timeout"}
_REVIEW = re.compile(
    r"^(?:请|帮我|请帮我)?(?:组织一次|发起一次|发起|组织)?"
    r"(?:(?:专家会诊|联合评审|多专家评审|多智能体会诊)(?=$|[\s：:，,])|"
    r"(?:让|找|邀请)?(?P<names>[^，。！？：:\n]{1,70}?(?:和|与|、)[^，。！？：:\n]{1,40}?)"
    r"(?:分别评估|分别分析|分别评审|联合评审|共同评审))"
    r"[ ：:，,]*(?P<topic>.*)$",
    re.S,
)


def parse_review(text: str) -> tuple[list[str], str] | None:
    match = _REVIEW.fullmatch(text.strip())
    if not match:
        return None
    names = [
        name.strip()
        for name in re.split("[和与、]", match["names"] or "")
        if name.strip()
    ]
    return names, match["topic"].strip()


def choose_experts(
    names: list[str], topic: str, roster: list[dict]
) -> tuple[list[dict], str]:
    if not topic or topic in {"？", "?", "。"}:
        return [], "请说明评审主题，例如「联合评审：分析离线同步和断电恢复方案」。"
    if len(names) > kernel.MAX_EXPERTS:
        return [], "每轮最多三位专家，请选择两到三位。"
    candidates = prepare_shortlist(
        topic,
        roster,
        limit=len(roster),
        review=True,
        explicit_names=frozenset(name.casefold() for name in names),
    )
    eligible = [item for item in candidates if not item["avoid_match"]]
    selected = []
    if names:
        for name in names:
            hits = [
                item
                for item in eligible
                if name.casefold()
                in {
                    item["name"].casefold(),
                    item["agent_id"].casefold(),
                }
            ]
            if not hits:
                return (
                    [],
                    f"当前没有可参与的「{name}」，请核对角色名称、在线状态和职责。",
                )
            if len({(item["runtime"], item["agent_id"]) for item in hits}) > 1:
                return [], f"「{name}」对应多个角色，请用智能体 ID 指定。"
            selected.append(
                min(
                    hits,
                    key=lambda item: (
                        item.get("priority", 5),
                        dispatch_capacity_key(item.get("dispatch_node") or {}),
                    ),
                )
            )
    else:
        selected = sorted(
            (item for item in eligible if item["duty_match"]),
            key=planning.rank,
        )
    # Replicas of the same agent do not count as independent opinions.
    unique = {}
    for item in selected:
        unique.setdefault(item["agent_id"].casefold(), item)
    if len(unique) < 2 or (names and len(unique) != len(names)):
        return (
            [],
            "需要至少两位不同的可用专家。可以说「请角色甲和角色乙分别评估」并附上问题。",
        )
    return list(unique.values())[: len(names) or 2], ""


def _event(task_id: str, status: str, content: str) -> TaskEventRecord:
    kind = "result" if status in _TERMINAL else "status"
    return TaskEventRecord(
        task_id=task_id,
        event_type=kind,
        content=content,
        event_json=json.dumps(
            {"type": kind, "status": status, "content": content}, ensure_ascii=False
        ),
    )


def _member(expert, *, named=False, automatic=False, previous=None):
    return {
        "id": str(uuid.uuid4()),
        "name": " ".join(expert["name"].split())[:48],
        "agent_id": expert["agent_id"],
        "runtime": expert["runtime"],
        "node": expert.get("node_id") or "",
        "named": named,
        "automatic": automatic,
        "round": 2 if previous else 1,
        "previous": previous or "",
        "focus": redact_secrets(
            expert.get("focus") or expert.get("does") or "你的专业领域"
        )[:200],
        "samples": expert.get("samples", 0),
        "reliability": expert.get("reliability", 0.5),
    }


async def start_review(
    *,
    run_id: str,
    names: list[str],
    topic: str,
    experts: list[dict],
    automatic: bool,
    workspace: str,
    workspace_id: str,
    task_manager,
) -> SuperAiTurnResponse:
    from app.core.turn_receipts import subscribe

    topic = redact_secrets(topic)
    parent_id = str(uuid.uuid4())
    lease = datetime.utcnow() + LEASE
    members = [_member(e, named=bool(names), automatic=automatic) for e in experts]
    href = f"/{workspace}/tasks/detail?id={parent_id}"
    factory = get_session_factory()
    async with factory() as session:
        parent = TaskRecord(
            id=parent_id,
            created_at=datetime.utcnow(),
            agent_id="super-ai",
            status="running",
            prompt=topic,
            workspace_id=workspace_id,
            origin="super_ai",
            visibility="shared",
            lifecycle_status=PARENT,
            owner_center_id=load_or_create_identity().center_id,
        )
        session.add(parent)
        session.add(
            ConsultationRecord(
                task_id=parent_id,
                run_id=run_id,
                members_json=json.dumps(members, ensure_ascii=False),
                deadline=datetime.utcnow() + REVIEW_WINDOW,
                summarize_until=lease,
            )
        )
        await subscribe(session, parent, href=href)
        await session.commit()

    accepted = await _dispatch(
        parent_id, run_id, topic, workspace_id, members, lease, task_manager
    )
    if automatic:
        assignments = "，".join(
            f"{m['name']}负责「{m['focus'][:48]}」"
            for m in members
            if m["id"] in accepted
        )
        reply = f"已分工评审，{assignments}。意见收齐后会在这里汇总。"
    else:
        invited = "、".join(m["name"] for m in members if m["id"] in accepted)
        reply = f"已邀请{invited}独立评审，意见收齐后会在这里汇总。"
    if not accepted:
        reply = "本轮专家任务均未派出，请检查设备和智能体状态。"
    elif len(accepted) < len(members):
        reply += f"另有 {len(members) - len(accepted)} 位未能派出。"
    async with factory() as session:
        closed = await _close_dispatch(session, parent_id, lease)
        parent = await session.get(TaskRecord, parent_id)
        if parent.status == "cancelled":
            reply = "本轮联合评审已取消。"
        elif not closed:
            reply = "联合评审已登记，请查询评审进度。"
        elif not accepted and parent.status == "running":
            parent.status = "failed"
            parent.error = reply
            receipt = await session.get(SuperAiFollowupRecord, run_id)
            if receipt:
                receipt.delivered_at = datetime.utcnow()
        if closed:
            session.add(_event(parent_id, parent.status, reply))
        await session.commit()
        status = parent.status
    return SuperAiTurnResponse(
        run_id=run_id,
        intent="consultation",
        service="tasks",
        href=href,
        reply=reply,
        task_id=parent_id,
        task_status=status,
        dispatch=bool(accepted) and status == "running",
    )


async def _close_dispatch(session, task_id, lease):
    changed = await session.execute(
        update(ConsultationRecord)
        .where(
            ConsultationRecord.task_id == task_id,
            ConsultationRecord.summarize_until == lease,
        )
        .values(ready=True, summarize_until=None)
    )
    return bool(changed.rowcount)


async def _dispatch(
    parent_id, run_id, topic, workspace_id, members, lease, task_manager
):
    accepted = []
    for member in members:
        if await task_manager.get_task(member["id"]):
            continue
        extra = ""
        if member.get("previous"):
            extra = "这是一次补充评审，请补足可核对的依据。如果无法验证，明确说明限制。"

        brief = (
            f"请以「{member['name']}」身份独立评审，聚焦{member.get('focus') or '你的专业领域'}。{extra}"
            "仅提供分析，给出结论、依据、主要风险和待核实项。不要执行外部操作或转派。"
            f"\n评审问题：{topic}"
        )
        try:
            await task_manager.create_task(
                CreateTaskRequest(
                    agent_id=member["agent_id"],
                    runtime=member["runtime"],
                    prompt=brief,
                    node_id=member["node"],
                    workspace_id=workspace_id,
                    origin="super_ai",
                    inject_knowledge=False,
                ),
                review_member=(parent_id, member["id"], lease),
            )
        except Exception:
            logger.exception(
                "review dispatch error parent=%s member=%s", parent_id, member["id"]
            )
            # A notification failure after commit must not cause a second dispatch.
            if not await task_manager.get_task(member["id"]):
                continue
        accepted.append(member["id"])
        await append_chain(
            kind="dispatch",
            run_id=run_id,
            task_id=parent_id,
            actor_id="super-ai",
            target_id=member["node"],
            status="queued",
            summary=member["name"],
            detail={
                "child_task_id": member["id"],
                "agent_id": member["agent_id"],
                "round": member.get("round", 1),
                "focus": member.get("focus", ""),
                "previous": member.get("previous", ""),
                "samples": member.get("samples", 0),
                "reliability": member.get("reliability", 0.5),
            },
        )
    return accepted


async def _children(session, review: ConsultationRecord):
    members = json.loads(review.members_json)
    rows = (
        await session.scalars(
            select(TaskRecord).where(
                TaskRecord.id.in_([member["id"] for member in members])
            )
        )
    ).all()
    by_id = {row.id: row for row in rows}
    return [(member, by_id.get(member["id"])) for member in members]


async def latest_review(workspace_id: str) -> str:
    """Review-only commands never fall back to an unrelated last task."""
    from app.core.turn_receipts import current

    turn = current.get()
    if not turn or not turn.session_id.strip():
        return ""
    payload = SuperAiFollowupRecord.payload_json
    async with get_session_factory()() as session:
        return (
            await session.scalar(
                select(ConsultationRecord.task_id)
                .join(TaskRecord, TaskRecord.id == ConsultationRecord.task_id)
                .join(
                    SuperAiFollowupRecord,
                    SuperAiFollowupRecord.run_id == ConsultationRecord.run_id,
                )
                .where(
                    TaskRecord.workspace_id == workspace_id,
                    func.json_extract(payload, "$.actor_id") == turn.actor,
                    func.json_extract(payload, "$.channel") == turn.channel,
                    func.json_extract(payload, "$.session_id") == turn.session_id,
                )
                .order_by(TaskRecord.created_at.desc())
                .limit(1)
            )
            or ""
        )


async def progress(task_id: str) -> str:
    async with get_session_factory()() as session:
        review = await session.get(ConsultationRecord, task_id)
        rows = await _children(session, review)
        labels = {
            "completed": "已返回",
            "failed": "失败",
            "timeout": "超时",
            "cancelled": "已取消",
            "running": "评审中",
            "queued": "排队中",
        }
        updates = []
        for member, row in rows:
            state = (
                labels.get(row.status, row.status)
                if row
                else ("未派出" if review.ready else "准备中")
            )
            name = member["name"] + ("补充评审" if member.get("previous") else "")
            updates.append(f"{name}（{state}）")
        return "，".join(updates)


async def cancel_review(task_id: str, task_manager) -> None:
    async with get_session_factory()() as session:
        changed = await session.execute(
            update(TaskRecord)
            .where(TaskRecord.id == task_id, TaskRecord.status == "running")
            .values(
                status="cancelled",
                cancel_requested_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        )
        if not changed.rowcount:
            return
        review = await session.get(ConsultationRecord, task_id)
        review.cleanup_pending = True
        session.add(_event(task_id, "cancelled", "已取消联合评审"))
        await session.commit()
    await _cleanup(task_id, task_manager)


async def _cleanup(task_id: str, task_manager) -> None:
    """Retry interrupted cancellation after a restart, without replaying work."""
    factory = get_session_factory()
    async with factory() as session:
        review = await session.get(ConsultationRecord, task_id)
        rows = await _children(session, review)
    pending = False
    for member, row in rows:
        if row and row.status in {"queued", "running"} and not row.cancel_requested_at:
            try:
                await task_manager.cancel_task(row.id)
            except Exception:
                pending = True
                logger.exception("review cancellation failed member=%s", member["id"])
    if not pending:
        async with factory() as session:
            await session.execute(
                update(ConsultationRecord)
                .where(ConsultationRecord.task_id == task_id)
                .values(cleanup_pending=False)
            )
            await session.commit()


async def collect_reviews(task_manager) -> None:
    async with get_session_factory()() as session:
        reviews = (
            await session.execute(
                select(
                    ConsultationRecord.task_id,
                    ConsultationRecord.cleanup_pending,
                    TaskRecord.status,
                )
                .join(TaskRecord, TaskRecord.id == ConsultationRecord.task_id)
                .where(
                    (TaskRecord.status == "running")
                    | ConsultationRecord.cleanup_pending.is_(True)
                )
                .order_by(ConsultationRecord.deadline)
            )
        ).all()
    for task_id, cleanup_pending, status in reviews:
        try:
            if cleanup_pending:
                await _cleanup(task_id, task_manager)
            if status == "running":
                await _collect(task_id, task_manager)
        except Exception:
            logger.exception("review collection failed task=%s", task_id)


async def _collect(task_id: str, task_manager) -> None:
    from app.domain.superagent.review_report import build_report

    now = datetime.utcnow()
    factory = get_session_factory()
    async with factory() as session:
        review = await session.get(ConsultationRecord, task_id)
        rows = await _children(session, review)
        expired = now >= review.deadline
        if review.summarize_until and review.summarize_until >= now:
            return
        if (
            not expired
            and review.ready
            and any(row and row.status not in _TERMINAL for _, row in rows)
        ):
            return
        # A crashed summarizer can be replaced after this lease. Child tasks are never replayed.
        lease = now + LEASE
        claimed = await session.execute(
            update(ConsultationRecord)
            .where(
                ConsultationRecord.task_id == task_id,
                ConsultationRecord.ready == review.ready,
                ConsultationRecord.members_json == review.members_json,
                (ConsultationRecord.summarize_until.is_(None))
                | (ConsultationRecord.summarize_until < now),
            )
            .values(summarize_until=lease, cleanup_pending=expired)
        )
        if not claimed.rowcount:
            return
        parent = await session.get(TaskRecord, task_id)
        if parent.status != "running":
            return
        topic = parent.prompt
        await session.commit()

    if expired:
        await _cleanup(task_id, task_manager)
    elif not review.ready:
        await _resume_dispatch(review, parent, rows, lease, task_manager)
        return
    assessments = [_assess(member, row) for member, row in rows]
    action = kernel.reflect(
        assessments,
        expired=expired,
        remaining=kernel.MAX_EXTRA_CALLS - sum(m.get("round", 1) > 1 for m, _ in rows),
    )
    if action and await _replan(action, review, parent, rows, lease, task_manager):
        return

    opinions, missing = [], []
    replaced = {
        a["previous"]
        for a in assessments
        if a.get("previous") and a["state"] == "usable"
    }
    for assessment in assessments:
        if assessment["id"] in replaced:
            continue
        name = assessment["name"]
        state = assessment["state"]
        if state == "usable":
            opinions.append(
                {"name": name, "text": assessment["text"], "source": assessment["id"]}
            )
        else:
            missing.append(name + _MISSING[state])
    result = await build_report(
        redact_secrets(topic[:1200]), opinions, list(dict.fromkeys(missing))
    )
    status = "completed" if opinions else "failed"
    async with factory() as session:
        changed = await session.execute(
            update(TaskRecord)
            .where(
                TaskRecord.id == task_id,
                TaskRecord.status == "running",
                select(ConsultationRecord.task_id)
                .where(
                    ConsultationRecord.task_id == task_id,
                    ConsultationRecord.summarize_until == lease,
                )
                .exists(),
            )
            .values(
                status=status,
                output=result if opinions else "",
                error="" if opinions else result,
                updated_at=datetime.utcnow(),
            )
        )
        if changed.rowcount:
            for item in assessments:
                if item["state"] in {"unsent", "cancelled"}:
                    continue
                session.add(
                    ExpertOutcomeRecord(
                        task_id=item["id"],
                        workspace_id=parent.workspace_id,
                        runtime=item["runtime"],
                        agent_id=item["agent_id"],
                        state=item["state"],
                    )
                )
            session.add(_event(task_id, status, result))
            await session.commit()


_MISSING = {
    "unsent": "未派出",
    "cancelled": "已取消",
    "failed": "失败",
    "timeout": "超时",
    "late": "未按时返回",
    "empty": "未提供有效意见",
    "incomplete": "未能提供依据",
}


def _empty_result(text):
    try:
        result = json.loads(text)
    except ValueError:
        return False
    if isinstance(result, dict):
        result = result.get("result", result)
        if isinstance(result, dict) and "payloads" in result:
            # Valid payload text has already been extracted by extract_result_text.
            return True
    return result in (None, [], {}, "")


def _assess(member, row):
    from app.core.super_ai import extract_result_text

    text = ""
    if not row:
        state = "unsent"
    elif row.status != "completed":
        state = row.status if row.status in _TERMINAL else "late"
    else:
        text = redact_secrets(extract_result_text(row.output or "").strip())[:1600]
        if not text or text.startswith(("{", "[")) and _empty_result(text):
            state = "empty"
        elif text.startswith(
            ("缺少依据", "依据不足", "无法判断", "需要补充资料", "缺少证据")
        ):
            state = "incomplete"
        else:
            state = "usable"
    return dict(member, state=state, text=text, focus=member.get("focus", ""))


async def _current_roster(review, parent, task_manager):
    """A saved plan cannot grant authority after policy or fleet changes."""
    from app.core.super_ai import list_roster
    from app.core.workspaces import get_workspace

    async with get_session_factory()() as session:
        receipt = await session.get(SuperAiFollowupRecord, review.run_id)
        if not receipt or receipt.task_id != parent.id:
            return []
        data = json.loads(receipt.payload_json)
    try:
        pol = policy.load_policy(strict=True)
    except (OSError, ValueError):
        return []
    if pol.mode == "off" and any(
        m.get("automatic") for m in json.loads(review.members_json)
    ):
        return []
    gate = policy.gate(
        source=data["channel"], actor_id=data["actor_id"], addressed=True, policy=pol
    )
    if not policy.allows_dispatch(gate):
        return []
    ws = await get_workspace(parent.workspace_id) if parent.workspace_id else None
    if parent.workspace_id and not ws:
        return []
    roster = await list_roster(task_manager.registry, ws.slug if ws else "cyber")
    return await planning.with_experience(roster, parent.workspace_id)


def _eligible(member, topic, roster):
    entries = [
        r
        for r in roster
        if (r["runtime"], r["agent_id"], r.get("node_id") or "")
        == (member["runtime"], member["agent_id"], member["node"])
    ]
    ranked = prepare_shortlist(
        topic,
        entries,
        review=True,
        explicit_names=frozenset([member["agent_id"].casefold()]),
    )
    return bool(ranked and not ranked[0]["avoid_match"])


async def _resume_dispatch(review, parent, rows, lease, task_manager):
    roster = await _current_roster(review, parent, task_manager)
    # An interrupted follow-up must never re-open a failed first-round reservation.
    current_round = max(m.get("round", 1) for m, _ in rows)
    absent = [
        m
        for m, row in rows
        if m.get("round", 1) == current_round
        and not row
        and _eligible(m, parent.prompt, roster)
    ]
    await _dispatch(
        parent.id,
        review.run_id,
        parent.prompt,
        parent.workspace_id,
        absent,
        lease,
        task_manager,
    )
    async with get_session_factory()() as session:
        await _close_dispatch(session, parent.id, lease)
        await session.commit()


async def _replan(action, review, parent, rows, lease, task_manager):
    members = [m for m, _ in rows]
    source = next(m for m in members if m["id"] == action["source"])
    if not action["focus"]:
        return False
    roster = await _current_roster(review, parent, task_manager)
    if action["mode"] == "clarify":
        if not _eligible(source, parent.prompt, roster):
            return False
        extra = dict(source, id=str(uuid.uuid4()), previous=source["id"], round=2)
    else:
        if len(members) >= kernel.MAX_EXPERTS:
            return False
        options = planning.specialists(
            parent.prompt,
            [action["focus"]],
            roster,
            excluded={m["agent_id"].casefold() for m in members},
        )
        if not options:
            return False
        extra = _member(
            options[0], previous=source["id"], automatic=source.get("automatic", False)
        )
    members.append(extra)
    async with get_session_factory()() as session:
        claimed = await session.execute(
            update(ConsultationRecord)
            .where(
                ConsultationRecord.task_id == parent.id,
                ConsultationRecord.summarize_until == lease,
                ConsultationRecord.deadline > datetime.utcnow(),
                select(TaskRecord.id)
                .where(TaskRecord.id == parent.id, TaskRecord.status == "running")
                .exists(),
            )
            .values(members_json=json.dumps(members, ensure_ascii=False), ready=False)
        )
        if not claimed.rowcount:
            return False
        session.add(
            _event(parent.id, "running", f"补充评审：{extra['name']}，{extra['focus']}")
        )
        await session.commit()
    await _dispatch(
        parent.id,
        review.run_id,
        parent.prompt,
        parent.workspace_id,
        [extra],
        lease,
        task_manager,
    )
    async with get_session_factory()() as session:
        await _close_dispatch(session, parent.id, lease)
        await session.commit()
    return True
