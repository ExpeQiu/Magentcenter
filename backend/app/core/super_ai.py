"""超级AI 首页：语音/文字共用的意图路由。只认白名单服务。"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass

from app.core import fleet as fleet_service
from app.core import knowledge as knowledge_service
from app.core import workspaces as workspace_service
from app.core.outputs_vault import list_recent
from app.core.skills import scan_all_skills
from app.models.schemas import (
    CreateTaskRequest,
    SuperAiPending,
    SuperAiTurnResponse,
)

logger = logging.getLogger(__name__)

_SLUG = re.compile(r"^[a-z0-9-]{1,32}$")
_CREATE = re.compile(
    r"(?:请)?(?:帮我)?(?:新建|创建|建一个|建)(?:一个)?任务\s*[:：]?\s*(.*)$"
)
_DO = re.compile(r"^(?:请)?帮我(?:做|处理|完成)\s*[:：]?\s*(.*)$")
_OPEN = re.compile(r"^打开\s*(.+)$")
_KNOW = re.compile(
    r"^(?:请)?(?:查一下|查资料|问一下|搜一下|知识库里|知识库|什么是)\s*[:：]?\s*(.*)$"
)

_CONFIRM = ("确认", "执行", "做吧", "把它做了")
_CANCEL = ("取消", "算了", "不用了", "不要")
_TASK_LIST = (
    "进行中",
    "有哪些任务",
    "任务列表",
    "任务进度",
    "在跑的",
    "执行中的任务",
    "我的任务",
)
_SKILLS = ("有哪些技能", "技能列表", "有什么技能", "技能目录", "能用的技能")
_OUTPUTS = ("最近产出", "输出物", "最近的文件", "最近输出")
_SYSTEM = (
    "系统是否正常",
    "系统状态",
    "健康检查",
    "服务是否正常",
    "系统正常",
    "连接状态",
    "连上了吗",
    "连上没有",
    "通不通",
    "通了吗",
)
_PROFESSIONAL = (
    "分析",
    "排查",
    "审计",
    "自检",
    "调研",
    "复盘",
    "部署",
    "修复",
    "重构",
    "实现",
    "编写",
    "写代码",
    "开发",
    "持仓",
    "回测",
    "策略",
    "诊断",
    "深入",
    "专业",
    "优化",
    "设计方案",
    "写报告",
    "出报告",
    "评估",
    "对比方案",
)
_ROLE_CUE = ("让", "交给", "叫", "请", "用", "找", "指定")
_HANDOFF = ("其他智能体", "别的智能体", "另一个智能体", "其他助手", "别的助手")
_PROMISE = ("稍等", "我去问", "去查", "问一下", "查一下", "我去看看")
_FLEET = ("哪台设备", "设备在线", "在线设备", "多端状态", "有哪些设备")
_OPEN_AGAIN = ("打开刚才那个", "打开刚才", "打开它")
_HELP = ("帮助", "你是谁", "你能做什么", "你会什么")
_TASK_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_STOP_ALL = ("全部停止", "停止全部", "停止所有", "取消全部任务", "全部取消")
_CANCEL_ONE = (
    "取消这个任务",
    "取消刚才的任务",
    "取消刚才那个",
    "取消任务",
    "停止这个任务",
    "停止任务",
    "别做了",
    "不要做了",
)
_RETRY = ("重试", "再试一次", "再做一遍", "重新执行", "再跑一次")
_REASSIGN = ("改派", "换给", "改交给", "转给")
_STATUS_ASK = ("怎么样", "进度", "好了吗", "完成了吗", "状态", "做到哪", "结果如何", "结果怎样")
_THIS_TASK = ("这个任务", "刚才的任务", "刚才那个任务", "那个任务", "当前任务", "这条任务")

_NAV = {
    "任务": "tasks",
    "任务台": "tasks",
    "控制台": "tasks",
    "项目": "projects",
    "知识库": "knowledge",
    "技能": "skills",
    "输出": "outputs",
    "输出物": "outputs",
    "多端": "fleet",
    "设备": "fleet",
    "系统": "system",
    "会话": "sessions",
    "看板": "kanban",
}

_STATUS = {
    "queued": "排队",
    "running": "执行中",
    "completed": "完成",
    "failed": "失败",
    "cancelled": "已取消",
}

_KNOWLEDGE_MIN_SCORE = 2.0
_KNOWLEDGE_TOP_K = 3


def knowledge_facts(hit) -> str:
    """优先用合并前的事实原句，关系说明不代替正文。"""
    onto = (getattr(hit, "payload", None) or {}).get("ontology") or {}
    parts: list[str] = []
    for member in onto.get("members") or []:
        fact = str(member.get("fact") or "").strip()
        title = str(member.get("title") or "").strip()
        if not fact:
            continue
        parts.append(f"{title}：{fact}" if title else fact)
    if parts:
        return "；".join(parts)
    payload = getattr(hit, "payload", None) or {}
    return str(payload.get("summary") or getattr(hit, "snippet", "") or "").strip()


_HELP_REPLY = (
    "我可以查进行中的任务、帮你建任务、查知识库、看技能和最近产出，"
    "也可以看系统与设备是否在线。分配任务会直接交给已绑定的智能体。"
    "跨专业分析可以自动分工。需要多个视角时，可以说「联合评审：问题」，或「请调研员和审计员分别评估：问题」。"
    "派出之后，可以问这条任务的进度，也可以取消、重试或改派给其他智能体。"
    "智能体配置、多端绑定、知识库写入和设置，我会先说明改动，等你确认后再写入。"
)


@dataclass
class Parsed:
    intent: str
    service: str = ""
    query: str = ""
    href: str = ""
    active_only: bool = False


async def _store_pending(session_id: str, pending: SuperAiPending | None) -> None:
    if not (session_id or "").strip():
        return
    from app.core import super_ai_session as sessions

    try:
        await sessions.save_pending(
            session_id, pending.model_dump() if pending is not None else None
        )
    except Exception:
        logger.exception("super_ai pending persist failed session=%s", session_id[:12])


def _slug(raw: str) -> str:
    slug = (raw or "").strip().lower()
    return slug if _SLUG.match(slug) else "cyber"


def _href(slug: str, page: str, query: str = "") -> str:
    path = f"/{slug}/{page}"
    return f"{path}?{query}" if query else path


def _safe_href(raw: str) -> str:
    path = (raw or "").strip()
    if not path.startswith("/") or path.startswith("//") or ".." in path:
        return ""
    return path


def _clip(text: str, limit: int = 36) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text or "（无标题）"
    return text[: limit - 1] + "…"


def parse_turn(
    text: str,
    pending: SuperAiPending | None,
    last_href: str,
    slug: str,
) -> Parsed:
    """把一句话收成白名单意图。认不出就追问，不猜测着去调接口。"""
    raw = (text or "").strip()
    if pending and raw in _CONFIRM:
        return Parsed("confirm_create", "tasks")
    if pending and raw in _CANCEL:
        return Parsed("cancel", "")
    if raw in _OPEN_AGAIN:
        href = _safe_href(last_href)
        if href:
            return Parsed("navigate", "navigate", href=href)
        return Parsed("clarify", "")
    opened = _OPEN.match(raw)
    if opened:
        target = opened.group(1).strip()
        page = _NAV.get(target)
        if page:
            return Parsed("navigate", "navigate", href=_href(slug, page))
        return Parsed("clarify", "", query=target)
    if raw in _HELP or raw.startswith("你能做"):
        return Parsed("help", "")
    created = _CREATE.match(raw)
    if created:
        return Parsed("create_task", "tasks", query=created.group(1).strip())
    doing = _DO.match(raw)
    if doing:
        return Parsed("create_task", "tasks", query=doing.group(1).strip())
    if any(k in raw for k in _TASK_LIST):
        active = any(k in raw for k in ("进行中", "在跑", "执行中"))
        return Parsed("list_tasks", "tasks", active_only=active)
    known = _KNOW.match(raw)
    if known:
        return Parsed("knowledge", "knowledge", query=known.group(1).strip())
    if any(k in raw for k in _SKILLS):
        return Parsed("skills", "skills")
    if any(k in raw for k in _OUTPUTS):
        return Parsed("outputs", "outputs")
    if any(k in raw for k in _FLEET):
        return Parsed("fleet", "fleet")
    if any(k in raw for k in _SYSTEM):
        return Parsed("system", "system")
    return Parsed("unknown", "")


_REVIEW_CANCEL = {"取消评审", "取消联合评审", "停止评审", "停止会诊", "取消会诊", "停止联合评审"}
_REVIEW_STATUS = {"评审进度", "会诊进度", "评审结果", "会诊结果", "专家回复了吗", "评审好了吗",
                  "联合评审进度", "联合评审结果", "专家会诊进度", "专家会诊结果"}


def parse_task_control(text: str) -> Parsed | None:
    """任务闭环管控：查进度、取消、重试、改派。认不出则返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None
    task_id = ""
    found = _TASK_UUID.search(raw)
    if found:
        task_id = found.group(0)
    if any(k in raw for k in _STOP_ALL):
        return Parsed("stop_all", "tasks", query=task_id)
    if any(k in raw for k in _REASSIGN):
        return Parsed("reassign_task", "tasks", query=task_id)
    if any(k in raw for k in _RETRY):
        return Parsed("retry_task", "tasks", query=task_id)
    if raw in {"停止", "取消"} or raw.rstrip("？?。") in _REVIEW_CANCEL or any(k in raw for k in _CANCEL_ONE):
        return Parsed("cancel_task", "tasks", query=task_id)
    if raw.rstrip("？?。") in _REVIEW_STATUS:
        return Parsed("task_status", "tasks", query=task_id)
    asked = any(k in raw for k in _STATUS_ASK) or any(k in raw for k in _THIS_TASK)
    if task_id and (asked or "任务" in raw):
        return Parsed("task_status", "tasks", query=task_id)
    if asked and (any(k in raw for k in _THIS_TASK) or "任务" in raw):
        return Parsed("task_status", "tasks", query=task_id)
    return None


def _finish(
    run_id: str,
    intent: str,
    service: str,
    reply: str,
    *,
    href: str = "",
    pending: SuperAiPending | None = None,
    task_id: str = "",
    task_status: str = "",
    dispatch: bool = False,
    started: float,
    workspace: str,
) -> SuperAiTurnResponse:
    if not (reply or "").strip():
        reply = "我在。"
    logger.info(
        "super_ai turn run_id=%s intent=%s service=%s workspace=%s task_id=%s elapsed_ms=%d",
        run_id,
        intent,
        service or "-",
        workspace,
        task_id or "-",
        int((time.perf_counter() - started) * 1000),
    )
    return SuperAiTurnResponse(
        run_id=run_id,
        reply=reply,
        intent=intent,
        service=service,
        href=href,
        pending=pending,
        task_id=task_id,
        task_status=task_status,
        dispatch=dispatch and bool(task_id),
    )


async def _pick_agent(registry):
    agents = await registry.list_agents()
    if not agents:
        return None
    for agent in agents:
        if agent.is_default:
            return agent
    return agents[0]


async def handle_turn(text: str, *, request_id: str = "", **kwargs) -> SuperAiTurnResponse:
    from app.core.turn_receipts import run_turn

    return await run_turn(_handle_turn, text, request_id, kwargs)


async def _handle_turn(
    text: str,
    *,
    workspace_slug: str,
    pending: SuperAiPending | None,
    last_href: str,
    registry,
    task_manager,
    monitor,
    confirmation_id: str = "",
    session_id: str = "",
    subject_id: str = "local",
    channel: str = "web",
    origin: str = "super_ai",
    client_id: str = "",
) -> SuperAiTurnResponse:
    from app.core import super_ai_session as sessions
    from app.core import work_items as wi_svc

    raw = (text or "").strip()
    slug = _slug(workspace_slug)
    if raw:
        try:
            ext = f"{channel}:{session_id or subject_id}:{uuid.uuid4().hex[:10]}"
            await wi_svc.record_trigger(
                source=channel or "web",
                external_event_id=ext,
                workspace_id=slug,
                owner_id=client_id or subject_id or "local",
                kind="super_ai_turn",
                payload={
                    "text": raw[:2000],
                    "session_id": session_id,
                    "client_id": client_id,
                    "origin": origin,
                },
            )
        except Exception:
            logger.exception("super_ai trigger record failed channel=%s", channel)

    from app.domain.superagent.host import run_super_ai
    from app.CMharness.cmharness.kernel import Trace

    trace = Trace()
    result = await run_super_ai(
        trace,
        text,
        workspace_slug=workspace_slug,
        pending=pending,
        last_href=last_href,
        registry=registry,
        task_manager=task_manager,
        monitor=monitor,
        confirmation_id=confirmation_id,
        session_id=session_id,
        subject_id=subject_id,
        channel=channel,
        origin=origin,
        client_id=client_id,
    )
    if (session_id or "").strip():
        await _store_pending(session_id, result.pending)
    if raw and (session_id or "").strip() and result.intent != "empty":
        try:
            await sessions.remember(session_id, raw, result.reply, task_id=result.task_id)
        except Exception:
            logger.exception("super_ai session write failed session=%s", (session_id or "")[:12])
    try:
        from app.core.chain import append_chain

        await append_chain(
            kind="turn",
            run_id=result.run_id,
            task_id=result.task_id,
            actor_id=client_id or subject_id or "console",
            channel=channel or "web",
            intent=result.intent,
            status=result.task_status,
            summary=raw or result.reply,
            detail={
                "service": result.service,
                "href": result.href,
                "session_id": session_id,
                "reply": result.reply,
                "origin": origin,
                "dispatch": result.dispatch,
                "kernel": "CMharness", "steps": trace.tools,
            },
            follow_task=bool(result.task_id and result.dispatch),
        )
    except Exception:
        logger.exception("super_ai turn record failed channel=%s", channel or "-")
    return result


async def _stop_active_work(
    task_manager,
    *,
    workspace: str,
    run_id: str,
    started: float,
) -> SuperAiTurnResponse:
    """Router stop：取消工作区进行中任务并撤 Mandate。"""
    try:
        items, _total = await task_manager.list_tasks(
            workspace_id=workspace, page=1, page_size=20
        )
    except Exception:
        logger.exception("super_ai stop list failed workspace=%s", workspace)
        items = []
    stopped = 0
    for item in items:
        status = getattr(item, "status", "") or ""
        task_id = getattr(item, "id", "") or ""
        if status not in {"queued", "running"} or not task_id:
            continue
        try:
            await task_manager.cancel_task(task_id)
            stopped += 1
        except Exception:
            logger.exception("super_ai stop cancel failed task_id=%s", task_id)
    if stopped:
        reply = f"已停止 {stopped} 个进行中的任务，并撤销对应授权。"
    else:
        reply = "没有进行中的任务需要停止。"
    logger.info("super_ai router stop applied run_id=%s stopped=%d", run_id, stopped)
    return _finish(run_id, "cancel", "tasks", reply, started=started, workspace=workspace)


async def _resolve_session_task(
    text: str,
    task_id: str,
    task_manager,
    *,
    workspace: str,
    session_id: str,
):
    wanted = (task_id or "").strip()
    if not wanted:
        found = _TASK_UUID.search(text or "")
        if found:
            wanted = found.group(0)
    if not wanted and session_id:
        from app.core import super_ai_session as sessions

        wanted = await sessions.last_task_id(session_id)
    if wanted:
        task = await task_manager.get_task(wanted)
        if task is None:
            return None, f"没有找到任务 {wanted}。"
        if getattr(task, "workspace_id", ""):
            wid = await workspace_service.resolve_workspace_id(workspace)
            if task.workspace_id not in {workspace, wid}:
                return None, "当前工作区没有这条任务。"
        return task, ""
    try:
        items, _total = await task_manager.list_tasks(
            workspace_id=workspace, page=1, page_size=20
        )
    except Exception:
        logger.exception("super_ai resolve task list failed workspace=%s", workspace)
        items = []
    active = [
        item
        for item in items
        if (getattr(item, "status", "") or "") in {"queued", "running"}
    ]
    if len(active) == 1:
        return active[0], ""
    if len(items) == 1:
        return items[0], ""
    if not items:
        return None, "当前没有可操作的任务。"
    return None, "请说明要操作哪一条任务，可以说任务编号，或先问有哪些进行中的任务。"


def _task_status_reply(task) -> str:
    label = _STATUS.get(task.status, task.status or "未知")
    title = _clip(task.prompt)
    if task.status == "completed":
        result = extract_result_text(task.output or "") or "任务已完成。"
        return f"任务「{title}」已完成。{result}"
    if task.status in {"failed", "timeout"}:
        err = extract_result_text(task.error or "") or ("任务执行超时。" if task.status == "timeout" else "任务失败。")
        return f"任务「{title}」{label}。{err}"
    if task.status == "cancelled":
        return f"任务「{title}」已取消。"
    return f"任务「{title}」当前{label}。"


async def _cancel_session_task(
    run_id,
    task_id: str,
    task_manager,
    *,
    started,
    workspace,
    session_id: str,
    text: str = "",
):
    task, err = await _resolve_session_task(
        text, task_id, task_manager, workspace=workspace, session_id=session_id
    )
    if task is None:
        return _finish(run_id, "cancel_task", "tasks", err, started=started, workspace=workspace)
    if task.status in {"completed", "failed", "timeout", "cancelled"}:
        return _finish(
            run_id,
            "cancel_task",
            "tasks",
            _task_status_reply(task),
            href=_href(workspace, "tasks/detail", f"id={task.id}"),
            task_id=task.id,
            task_status=task.status,
            started=started,
            workspace=workspace,
        )
    updated = await task_manager.cancel_task(task.id)
    status = getattr(updated, "status", "") or "cancelled"
    reply = f"已取消任务「{_clip(task.prompt)}」。"
    if status == "running":
        reply = f"已请求取消任务「{_clip(task.prompt)}」，正在停下。"
    logger.info("super_ai cancel task run_id=%s task_id=%s status=%s", run_id, task.id, status)
    return _finish(
        run_id,
        "cancel_task",
        "tasks",
        reply,
        href=_href(workspace, "tasks/detail", f"id={task.id}"),
        task_id=task.id,
        task_status=status,
        started=started,
        workspace=workspace,
    )


async def _handle_task_control(
    run_id,
    raw: str,
    control: Parsed,
    registry,
    task_manager,
    *,
    started,
    workspace,
    session_id: str,
    origin: str,
):
    if control.intent == "stop_all":
        return await _stop_active_work(
            task_manager, workspace=workspace, run_id=run_id, started=started
        )
    if control.intent == "cancel_task":
        return await _cancel_session_task(
            run_id,
            control.query,
            task_manager,
            started=started,
            workspace=workspace,
            session_id=session_id,
            text=raw,
        )
    task, err = await _resolve_session_task(
        raw, control.query, task_manager, workspace=workspace, session_id=session_id
    )
    if task is None:
        return _finish(
            run_id, control.intent, "tasks", err, started=started, workspace=workspace
        )
    href = _href(workspace, "tasks/detail", f"id={task.id}")
    if getattr(task, "lifecycle_status", "") == "consultation":
        from app.domain.superagent.harness import progress

        if control.intent != "task_status":
            reply = "如需更换专家或再评一次，请用「联合评审」发起新一轮。"
        elif task.status == "running":
            reply = "联合评审进度：" + await progress(task.id)
        elif task.status == "completed" and "结果" in raw:
            reply = task.output or "联合评审已完成，可在任务详情中查看完整报告。"
        elif task.status == "completed":
            reply = "联合评审已完成，可在任务详情中查看完整报告。"
        else:
            reply = _task_status_reply(task)
        return _finish(
            run_id, control.intent, "tasks", reply, href=href,
            task_id=task.id, task_status=task.status, started=started, workspace=workspace,
        )
    if control.intent == "task_status":
        logger.info(
            "super_ai task status run_id=%s task_id=%s status=%s",
            run_id,
            task.id,
            task.status,
        )
        return _finish(
            run_id,
            "task_status",
            "tasks",
            _task_status_reply(task),
            href=href,
            task_id=task.id,
            task_status=task.status,
            started=started,
            workspace=workspace,
        )
    if control.intent == "retry_task":
        if task.status not in {"failed", "cancelled", "timeout"}:
            return _finish(
                run_id,
                "retry_task",
                "tasks",
                f"任务「{_clip(task.prompt)}」当前{_STATUS.get(task.status, task.status)}，还不能重试。",
                href=href,
                task_id=task.id,
                task_status=task.status,
                started=started,
                workspace=workspace,
            )
        retried = await task_manager.retry_task(task.id)
        logger.info(
            "super_ai retry task run_id=%s from=%s to=%s",
            run_id,
            task.id,
            retried.id,
        )
        label = _STATUS.get(retried.status, retried.status)
        return _finish(
            run_id,
            "retry_task",
            "tasks",
            f"已重试任务「{_clip(retried.prompt)}」，当前{label}。",
            href=_href(workspace, "tasks/detail", f"id={retried.id}"),
            task_id=retried.id,
            task_status=retried.status,
            dispatch=True,
            started=started,
            workspace=workspace,
        )
    roster = await list_roster(registry, workspace)
    target = _named_agent(raw, roster)
    if target is None:
        labels = "、".join(_role_labels(roster)[:6]) or "已绑定的智能体"
        return _finish(
            run_id,
            "reassign_task",
            "tasks",
            f"要改派给谁？可以说：改派给{labels}。",
            href=href,
            task_id=task.id,
            task_status=task.status,
            started=started,
            workspace=workspace,
        )
    if task.status in {"queued", "running"}:
        stopped = await task_manager.cancel_task(task.id)
        if not stopped or stopped.status != "cancelled":
            return _finish(
                run_id, "reassign_task", "tasks", "原任务尚未确认取消，暂未改派。",
                href=href, task_id=task.id, task_status=getattr(stopped, "status", task.status),
                started=started, workspace=workspace,
            )
    pending = SuperAiPending(
        action="create_task" if target.get("local") else "call_peer",
        prompt=task.prompt,
        agent_id=str(target.get("agent_id") or ""),
        agent_name=str(target.get("name") or target.get("agent_id") or ""),
        runtime=target.get("runtime") if target.get("runtime") in ("openclaw", "hermes") else "openclaw",
        node_id=str(target.get("node_id") or ""),
    )
    if target.get("local"):
        result = await _commit_create(
            run_id,
            pending,
            workspace,
            task_manager,
            started=started,
            workspace=workspace,
            origin=origin,
            session_id=session_id,
        )
    else:
        result = await _commit_peer(
            run_id,
            pending,
            workspace,
            task_manager,
            started=started,
            workspace=workspace,
            origin=origin,
        )
    if not result.task_id:
        result.dispatch = False
        return result
    result.intent = "reassign_task"
    result.dispatch = bool(result.task_id)
    result.reply = (
        f"已把任务「{_clip(task.prompt)}」改派给「{pending.agent_name}」，"
        f"当前{_STATUS.get(result.task_status, result.task_status or '排队')}。"
    )
    logger.info(
        "super_ai reassign run_id=%s from=%s to=%s task_id=%s",
        run_id,
        task.id,
        pending.agent_id,
        result.task_id or "-",
    )
    return result


async def _route_service(
    text: str,
    *,
    workspace_slug: str,
    pending: SuperAiPending | None,
    last_href: str,
    registry,
    task_manager,
    monitor,
    confirmation_id: str = "",
    session_id: str = "",
    subject_id: str = "local",
    channel: str = "web",
    origin: str = "super_ai",
    client_id: str = "",
) -> SuperAiTurnResponse | None:
    started = time.perf_counter()
    from app.core.turn_receipts import current

    turn = current.get()
    run_id = turn.run_id if turn else uuid.uuid4().hex[:12]
    slug = _slug(workspace_slug)
    raw = (text or "").strip()
    if not raw:
        return _finish(
            run_id, "empty", "", "说一句，或按住说话。", started=started, workspace=slug
        )

    # Policy Gate：未授权来源不建单
    from app.domain.superagent import policy as policy_svc
    from app.domain.superagent import controller as work_ctrl
    from app.domain.superagent.router import controller_accept, evaluate

    pol = policy_svc.load_policy()
    gate = policy_svc.gate(
        source=channel or "web",
        actor_id=client_id or subject_id,
        addressed=True,
        policy=pol,
    )
    logger.info("super_ai gate run_id=%s policy=%s reason=%s", run_id, pol.version, gate.reason)
    if not policy_svc.allows_dispatch(gate):
        logger.info(
            "super_ai gate deny run_id=%s reason=%s source=%s",
            run_id,
            gate.reason,
            channel,
        )
        return _finish(
            run_id,
            "clarify",
            "",
            "当前来源未授权使用超级AI，请用已绑定的客户端或控制台。",
            started=started,
            workspace=slug,
        )

    if pending is None and (session_id or "").strip():
        from app.core import super_ai_session as sessions

        saved = await sessions.load_pending(session_id)
        if saved:
            try:
                pending = SuperAiPending(**saved)
            except Exception:
                logger.info("super_ai pending restore skipped session=%s", session_id[:12])
                pending = None

    from app.domain.superagent.harness import parse_review
    from app.CMharness.cmharness.kernel import direct_only

    if parse_review(raw) or direct_only(raw):
        return None

    skip_control = bool(pending) and raw in (_CONFIRM + _CANCEL)
    control = None if skip_control else parse_task_control(raw)
    if control is not None:
        try:
            if raw.rstrip("？?。") in _REVIEW_CANCEL | _REVIEW_STATUS:
                from app.domain.superagent.harness import latest_review

                wid = await workspace_service.resolve_workspace_id(slug)
                control.query = await latest_review(wid or "") if wid or slug == "cyber" else ""
                if not control.query:
                    return _finish(
                        run_id, "clarify", "tasks", "当前会话没有联合评审，请在发起评审的会话中操作。",
                        started=started, workspace=slug,
                    )
            return await _handle_task_control(
                run_id,
                raw,
                control,
                registry,
                task_manager,
                started=started,
                workspace=slug,
                session_id=session_id,
                origin=origin,
            )
        except Exception:
            logger.exception("super_ai task control failed run_id=%s intent=%s", run_id, control.intent)
            return _finish(
                run_id,
                control.intent,
                "tasks",
                "这项任务操作暂时不可用，稍后再试。",
                started=started,
                workspace=slug,
            )

    if not skip_control:
        from app.core.super_ai_console import WRITE_ACTIONS, handle_console, parse_console

        console = parse_console(raw)
        if console is not None:
            try:
                result = await handle_console(
                    run_id,
                    console,
                    registry=registry,
                    monitor=monitor,
                    started=started,
                    workspace=slug,
                    finish=_finish,
                    href=_href,
                )
                await _store_pending(session_id, result.pending)
                return result
            except Exception:
                logger.exception("super_ai console failed run_id=%s intent=%s", run_id, console.get("intent"))
                return _finish(
                    run_id,
                    str(console.get("intent") or "clarify"),
                    "",
                    "这项配置暂时不可用，稍后再试。",
                    started=started,
                    workspace=slug,
                )

    owner = await work_ctrl.resolve_followup(
        session_id=session_id,
        conversation_id=session_id,
        work_item_id="",
    )
    force_new = work_ctrl.looks_like_new_work(raw)

    try:
        suggestion = await evaluate(
            text=raw,
            work_item_id=owner.work_item_id if owner else "",
            policy_version=pol.version,
            force_new=force_new,
        )
        if not controller_accept(
            suggestion, expected_policy=pol.version, actual_policy=pol.version
        ):
            logger.info("super_ai router stale ignored action=%s", suggestion.action)
        elif suggestion.action == "stop":
            logger.info(
                "super_ai router stop subject=%s client=%s reason=%s",
                subject_id,
                client_id or "-",
                suggestion.reason,
            )
            return await _cancel_session_task(
                run_id,
                "",
                task_manager,
                started=started,
                workspace=slug,
                session_id=session_id,
            )
        elif suggestion.action in {"revise", "attach"} and (suggestion.work_item_id or (owner and owner.work_item_id)):
            wid = suggestion.work_item_id or (owner.work_item_id if owner else "")
            attached = await work_ctrl.attach_followup(wid, note=raw)
            if attached:
                from app.core import delivery as delivery_svc
                from app.core import supervisor as attention_svc

                await delivery_svc.enqueue(
                    kind="ack",
                    work_item_id=attached.work_item_id,
                    task_id=attached.task_id,
                    summary="已记入进行中的工作，不重复建单。",
                )
                if suggestion.action == "revise":
                    await attention_svc.open_question(
                        summary=f"工作已修订，请确认是否继续执行：{(raw or '')[:200]}",
                        work_item_id=attached.work_item_id,
                        task_id=attached.task_id,
                        kind="revise_confirm",
                        dedupe_key=f"revise:{attached.work_item_id}:{run_id}",
                    )
                logger.info(
                    "super_ai router %s work_item=%s run_id=%s",
                    suggestion.action,
                    attached.work_item_id,
                    run_id,
                )
                return _finish(
                    run_id,
                    "dispatch",
                    "work_items",
                    "已记到进行中的工作主线，没有新建任务。"
                    + (" 修订待你在「待办」确认。" if suggestion.action == "revise" else ""),
                    task_id=attached.task_id,
                    task_status="active",
                    href=_href(slug, "work-items/detail", f"id={attached.work_item_id}"),
                    started=started,
                    workspace=slug,
                )
        elif suggestion.action == "ignore":
            return _finish(
                run_id, "empty", "", "我在。", started=started, workspace=slug
            )
        elif suggestion.action == "accept" and not policy_svc.allows_dispatch(gate):
            logger.info(
                "super_ai observe would_accept run_id=%s reason=%s",
                run_id,
                gate.reason,
            )
            return _finish(
                run_id,
                "chat",
                "",
                "（observe）已记录请求，当前策略不自动建单。",
                started=started,
                workspace=slug,
            )
    except Exception:
        logger.exception("super_ai router evaluate failed")

    parsed = parse_turn(raw, pending, last_href, slug)
    try:
        if confirmation_id and raw in _CONFIRM:
            return await _commit_confirmation(
                run_id,
                confirmation_id,
                slug,
                task_manager,
                started=started,
                workspace=slug,
                session_id=session_id,
                subject_id=subject_id,
            )
        if parsed.intent == "help":
            return _finish(run_id, "help", "", _HELP_REPLY, started=started, workspace=slug)
        if parsed.intent == "cancel":
            await _store_pending(session_id, None)
            reply = "已取消，没有改动。"
            if pending and pending.action in {"create_task", "call_peer"}:
                reply = "已取消，没有创建任务。"
            return _finish(
                run_id, "cancel", "", reply, started=started, workspace=slug
            )
        if parsed.intent == "clarify":
            if parsed.query:
                reply = f"还不能打开「{parsed.query}」。可以说：打开任务台、知识库、技能、输出物、多端或系统。"
            else:
                reply = "还没有可打开的上一页。"
            return _finish(run_id, "clarify", "", reply, started=started, workspace=slug)
        if parsed.intent == "navigate":
            return _finish(
                run_id,
                "navigate",
                "navigate",
                "可以，从这里进入。",
                href=parsed.href,
                started=started,
                workspace=slug,
            )
        if parsed.intent == "create_task":
            return await _dispatch_local(
                run_id,
                parsed.query,
                registry,
                task_manager,
                started=started,
                workspace=slug,
                origin=origin,
                session_id=session_id,
            )
        if confirmation_id and parsed.intent == "confirm_create":
            return await _commit_confirmation(
                run_id,
                confirmation_id,
                slug,
                task_manager,
                started=started,
                workspace=slug,
                session_id=session_id,
                subject_id=subject_id,
            )
        if parsed.intent == "confirm_create" and pending:
            from app.core.super_ai_console import WRITE_ACTIONS, commit_console

            if pending.action in WRITE_ACTIONS:
                result = await commit_console(
                    run_id,
                    pending,
                    registry=registry,
                    monitor=monitor,
                    started=started,
                    workspace=slug,
                    finish=_finish,
                    href=_href,
                )
                await _store_pending(session_id, None)
                return result
            await _store_pending(session_id, None)
            if pending.action == "call_peer":
                return await _commit_peer(
                    run_id, pending, slug, task_manager, started=started, workspace=slug
                )
            return await _commit_create(
                run_id,
                pending,
                slug,
                task_manager,
                started=started,
                workspace=slug,
                origin=origin,
                session_id=session_id,
            )
        if parsed.intent == "list_tasks":
            return await _list_tasks(
                run_id,
                slug,
                parsed.active_only,
                task_manager,
                started=started,
                workspace=slug,
            )
        if parsed.intent == "knowledge":
            return await _search_knowledge(
                run_id, parsed.query, slug, started=started, workspace=slug
            )
        if parsed.intent == "skills":
            return await _list_skills(run_id, slug, started=started, workspace=slug)
        if parsed.intent == "outputs":
            return await _list_outputs(run_id, slug, started=started, workspace=slug)
        if parsed.intent == "system":
            return await _system(run_id, slug, monitor, started=started, workspace=slug)
        if parsed.intent == "fleet":
            return await _fleet(run_id, slug, started=started, workspace=slug)
    except Exception:
        logger.exception("super_ai failed run_id=%s intent=%s", run_id, parsed.intent)
        return _finish(
            run_id,
            parsed.intent,
            parsed.service,
            "这项服务暂时不可用，稍后再试。",
            started=started,
            workspace=slug,
        )

    return None


_UNKNOWN = (
    "我没对上可调用的服务。可以问进行中的任务、技能、知识库、最近产出、系统是否正常，"
    "也可以说智能体配置、绑定设备、写入知识库或当前设置。"
)


def _role_labels(roster: list[dict]) -> list[str]:
    labels: list[str] = []
    for item in roster:
        for key in ("name", "agent_id"):
            label = str(item.get(key) or "").strip()
            if len(label) >= 2 and label not in labels:
                labels.append(label)
    return labels


def names_role(text: str, roster: list[dict]) -> bool:
    """用户点名了名册里的角色。"""
    raw = text or ""
    folded = raw.lower()
    for label in _role_labels(roster):
        hit = label if label in raw else ""
        if not hit and label.lower() in folded:
            hit = label
        if not hit:
            continue
        idx = raw.lower().find(hit.lower())
        window = raw[max(0, idx - 6) : idx]
        if any(cue in window for cue in _ROLE_CUE):
            return True
    return False


def needs_agent(text: str, roster: list[dict]) -> bool:
    """复杂、专业、指定了角色，或明确要求转交，才交给多端智能体。"""
    raw = (text or "").strip()
    if not raw:
        return False
    if any(phrase in raw for phrase in _HANDOFF):
        return True
    if names_role(raw, roster):
        return True
    return any(word in raw for word in _PROFESSIONAL)


def _claims_handoff(text: str) -> bool:
    raw = text or ""
    return any(mark in raw for mark in ("已交给", "已经交给", "交给了"))


def _named_agent(text: str, shortlist: list[dict]) -> dict | None:
    from app.core.dispatch_rank import _named

    hits = [item for item in shortlist if _named(text, item)]
    agents = {str(item.get("agent_id") or "") for item in hits}
    agents.discard("")
    if len(agents) != 1:
        return None
    agent = next(iter(agents))
    return next(item for item in hits if str(item.get("agent_id") or "") == agent)


def promises_followup(text: str) -> bool:
    """回复答应过一会儿再给结果。这种话不能停在口头上。"""
    raw = text or ""
    return any(phrase in raw for phrase in _PROMISE)


def blocked_dispatch_reply(text: str) -> str:
    """拦住派发时，不把「已交给」或「稍等」当成已经去办。"""
    reply = (text or "").strip()
    if not reply or _claims_handoff(reply) or promises_followup(reply):
        return "这个问题我直接回答，不派给其他智能体。"
    return reply


def _match_roster(roster: list[dict], node_id: str, runtime: str, agent_id: str) -> dict | None:
    for item in roster:
        if (
            str(item.get("node_id") or "") == node_id
            and item.get("runtime") == runtime
            and item.get("agent_id") == agent_id
        ):
            return item
    return None


async def list_roster(registry, workspace_slug: str) -> list[dict]:
    """已绑定且在线的智能体，加上本机注册表。语音端不进可派发名单。"""
    slug = _slug(workspace_slug)
    wid = ""
    try:
        wid = await workspace_service.resolve_workspace_id(slug) or ""
    except Exception:
        logger.info("super_ai roster workspace skipped slug=%s", slug)
    nodes: list[dict] = []
    try:
        nodes = await fleet_service.list_nodes(wid)
    except Exception:
        logger.exception("super_ai roster nodes failed workspace=%s", slug)
    entries: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    self_id = ""
    for node in nodes:
        if (node.get("mode") or "") == "voice":
            continue
        if not node.get("bound") or not node.get("online"):
            continue
        local = bool(node.get("self") or (node.get("mode") or "") == "local")
        node_id = str(node.get("id") or "")
        if local and node_id:
            self_id = node_id
        for agent in node.get("agents") or []:
            if not isinstance(agent, dict):
                continue
            runtime = str(agent.get("runtime") or "")
            agent_id = str(agent.get("id") or "")
            if runtime not in ("openclaw", "hermes") or not agent_id:
                continue
            key = (node_id, runtime, agent_id)
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "node_id": node_id,
                    "runtime": runtime,
                    "agent_id": agent_id,
                    "name": str(agent.get("name") or agent_id),
                    "duty": str(agent.get("duty") or ""),
                    "local": local,
                    "dispatch_node": node,
                }
            )
    try:
        agents = await registry.list_agents()
    except Exception:
        logger.exception("super_ai roster registry failed")
        agents = []
    for agent in agents or []:
        runtime = getattr(agent, "runtime", "") or "openclaw"
        agent_id = getattr(agent, "id", "") or ""
        if runtime not in ("openclaw", "hermes") or not agent_id:
            continue
        if any(
            item["local"] and item["runtime"] == runtime and item["agent_id"] == agent_id
            for item in entries
        ):
            continue
        key = (self_id, runtime, agent_id)
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {
                "node_id": self_id,
                "runtime": runtime,
                "agent_id": agent_id,
                "name": getattr(agent, "name", "") or agent_id,
                "local": True,
            }
        )
    try:
        from app.core import ant as ant_service

        entries = await ant_service.filter_roster(entries, nodes)
    except Exception:
        logger.exception("super_ai ant filter failed workspace=%s", slug)
        return []
    logger.info("super_ai roster count=%d workspace=%s", len(entries), slug)
    return entries


async def _ask_model(
    run_id,
    raw,
    registry,
    task_manager,
    *,
    started,
    workspace,
    session_id: str,
    subject_id: str,
):
    from app.core import super_ai_llm as llm
    from app.core import super_ai_session as sessions

    if not llm.configured():
        return _finish(run_id, "unknown", "", _UNKNOWN, started=started, workspace=workspace)
    knowledge: list[str] = []
    try:
        hits = await _recall_knowledge(raw, workspace)
        knowledge = [knowledge_facts(hit) for hit in hits if knowledge_facts(hit)]
        logger.info("super_ai knowledge run_id=%s hits=%d", run_id, len(knowledge))
    except Exception:
        logger.exception("super_ai knowledge failed run_id=%s", run_id)
    try:
        roster = await list_roster(registry, workspace)
    except Exception:
        logger.exception("super_ai roster failed run_id=%s", run_id)
        roster = []
    history: list[dict[str, str]] = []
    if session_id:
        try:
            history = await sessions.recent(session_id)
        except Exception:
            logger.exception("super_ai session read failed run_id=%s", run_id)
    from app.core.dispatch_rank import prepare_shortlist, record_outcome, resolve_choice

    # 闲聊由超级AI直接回答，不拿职责短名单挡模型。
    # 模型仍要看到真实名册，避免把已注册角色说成空名单。
    from app.CMharness.cmharness.kernel import direct_only

    chat_only = direct_only(raw) or not needs_agent(raw, roster)
    if chat_only:
        shortlist = []
        model_roster = roster
        allow_dispatch = False
        logger.info(
            "super_ai chat run_id=%s dispatch=skip roster=%d",
            run_id,
            len(roster),
        )
    else:
        shortlist = prepare_shortlist(raw, roster)
        logger.info("super_ai shortlist run_id=%s kept=%d", run_id, len(shortlist))
        if shortlist:
            model_roster = shortlist
            allow_dispatch = True
        else:
            model_roster = roster
            allow_dispatch = False
            logger.info(
                "super_ai shortlist empty run_id=%s ask_model=reply roster=%d",
                run_id,
                len(roster),
            )
    decision = await llm.complete(
        run_id=run_id,
        user_text=raw,
        history=history,
        roster=model_roster,
        knowledge=knowledge,
        allow_dispatch=allow_dispatch,
    )
    if decision is None:
        return _finish(run_id, "unknown", "", _UNKNOWN, started=started, workspace=workspace)
    if decision.action != "dispatch" or not allow_dispatch:
        reply = decision.text or "我在。"
        if decision.action == "dispatch" and not allow_dispatch:
            reply = "当前名册没有可派发的候选，未创建任务。"
        if _claims_handoff(reply) or promises_followup(reply) or decision.action == "dispatch":
            reply = blocked_dispatch_reply(reply)
        logger.info("super_ai reply only run_id=%s allow_dispatch=%s", run_id, allow_dispatch)
        return _finish(run_id, "chat", "", reply, started=started, workspace=workspace)
    if not decision.prompt or decision.runtime not in ("openclaw", "hermes"):
        return _finish(
            run_id,
            "chat",
            "",
            decision.text or "要交给哪台已绑定的智能体、做什么？",
            started=started,
            workspace=workspace,
        )
    chosen, status = resolve_choice(
        node_id=decision.node_id,
        runtime=decision.runtime,
        agent_id=decision.agent_id,
        roster=roster,
        shortlist=shortlist,
        text=raw,
    )
    logger.info(
        "super_ai dispatch resolve run_id=%s status=%s agent=%s",
        run_id,
        status,
        (chosen or {}).get("agent_id") or "-",
    )
    if status == "missing" or chosen is None and status != "unmatched":
        return _finish(
            run_id,
            "chat",
            "",
            decision.text or "这个智能体不在已绑定名册里，我没有派发。",
            started=started,
            workspace=workspace,
        )
    if status == "unmatched" or chosen is None:
        reply = (decision.text or "").strip()
        if not reply or _claims_handoff(reply) or promises_followup(reply):
            reply = "当前没有对上可执行的智能体。"
        logger.info("super_ai dispatch unmatched run_id=%s reply=chat", run_id)
        return _finish(
            run_id,
            "chat",
            "",
            reply,
            started=started,
            workspace=workspace,
        )
    rewritten_from = ""
    if status == "rewritten":
        rewritten_from = decision.agent_id
        decision = type(decision)(
            action="dispatch",
            text=decision.text,
            node_id=str(chosen.get("node_id") or ""),
            runtime=str(chosen.get("runtime") or ""),
            agent_id=str(chosen.get("agent_id") or ""),
            prompt=decision.prompt,
        )
    hit = select_equivalent_node(raw, chosen, shortlist)
    record_outcome(
        text=raw,
        agent_id=str(hit.get("agent_id") or ""),
        rewritten_from=rewritten_from,
        squad_id=str(hit.get("squad_id") or ""),
    )
    return await _dispatch_hit(
        run_id,
        hit,
        decision.prompt,
        task_manager,
        started=started,
        workspace=workspace,
        origin="super_ai",
        session_id=session_id,
    )


def select_equivalent_node(text: str, chosen: dict, shortlist: list[dict]) -> dict:
    """Balance replicas of the same role and policy within the same deployment boundary."""
    fields = ("runtime", "agent_id", "local", "kind", "when", "priority", "score")
    peers = [
        entry for entry in shortlist
        if entry.get("dispatch_node") and all(entry.get(key) == chosen.get(key) for key in fields)
    ]
    if not chosen.get("dispatch_node") or not peers:
        return chosen
    mentioned = [
        entry for entry in peers
        if any(
            str(label or "").casefold() in text.casefold()
            for label in (entry.get("node_id"), entry["dispatch_node"].get("name"))
            if len(str(label or "")) > 1
        )
    ]
    if mentioned:
        return mentioned[0] if len(mentioned) == 1 else chosen
    return min(peers, key=lambda entry: fleet_service.dispatch_capacity_key(entry["dispatch_node"]))


async def _dispatch_hit(
    run_id,
    hit: dict,
    prompt: str,
    task_manager,
    *,
    started,
    workspace,
    origin: str = "super_ai",
    session_id: str = "",
):
    """名册命中后直接派发，不再等「确认」。"""
    local = bool(hit.get("local"))
    runtime = hit.get("runtime") if hit.get("runtime") in ("openclaw", "hermes") else "openclaw"
    pending = SuperAiPending(
        action="create_task" if local else "call_peer",
        prompt=prompt,
        agent_id=str(hit.get("agent_id") or ""),
        agent_name=str(hit.get("name") or hit.get("agent_id") or ""),
        runtime=runtime,
        node_id=str(hit.get("node_id") or ""),
    )
    if local:
        result = await _commit_create(
            run_id,
            pending,
            workspace,
            task_manager,
            started=started,
            workspace=workspace,
            origin=origin,
            session_id=session_id,
        )
    else:
        result = await _commit_peer(
            run_id,
            pending,
            workspace,
            task_manager,
            started=started,
            workspace=workspace,
            origin=origin,
        )
    result.intent = "dispatch"
    result.dispatch = bool(result.task_id)
    result.pending = None
    logger.info(
        "super_ai assign run_id=%s node=%s agent=%s task_id=%s local=%s",
        run_id,
        pending.node_id or "-",
        pending.agent_id or "-",
        result.task_id or "-",
        local,
    )
    return result


async def _commit_peer(
    run_id,
    pending: SuperAiPending,
    slug,
    task_manager,
    *,
    started,
    workspace,
    origin: str = "super_ai",
):
    wid = await workspace_service.resolve_workspace_id(slug) or ""
    target = await fleet_service.get_node(pending.node_id)
    if target is not None and (target.mode or "") == "mcp":
        try:
            from app.models.schemas import CreateTaskRequest

            task = await task_manager.create_task(
                CreateTaskRequest(
                    agent_id=pending.agent_id,
                    prompt=pending.prompt,
                    runtime=pending.runtime,
                    workspace_id=wid,
                    node_id=pending.node_id,
                    origin="super_ai" if origin == "super_ai" else "local",
                )
            )
        except (fleet_service.FleetError, ValueError):
            logger.exception(
                "super_ai mcp dispatch failed run_id=%s node=%s agent=%s",
                run_id,
                pending.node_id,
                pending.agent_id,
            )
            return _finish(
                run_id,
                "confirm_create",
                "mcp",
                "暂时不能派到那台设备。",
                dispatch=True,
                started=started,
                workspace=workspace,
            )
        status = str(getattr(task, "status", "") or "queued")
        label = _STATUS.get(status, status)
        name = pending.agent_name or pending.agent_id
        logger.info(
            "super_ai mcp queued run_id=%s node=%s agent=%s task_id=%s",
            run_id,
            pending.node_id,
            pending.agent_id,
            task.id,
        )
        return _finish(
            run_id,
            "confirm_create",
            "mcp",
            f"已交给「{name}」，当前{label}。做完后经 MCP 把结果收回。",
            href=_href(slug, "tasks/detail", f"id={task.id}"),
            task_id=str(task.id or ""),
            task_status=status,
            dispatch=True,
            started=started,
            workspace=workspace,
        )
    try:
        info = await fleet_service.call_peer_as_cloud(
            target=pending.node_id,
            runtime=pending.runtime,
            agent_id=pending.agent_id,
            prompt=pending.prompt,
            task_manager=task_manager,
            workspace_id=wid,
            origin=origin,
        )
    except fleet_service.FleetError:
        logger.exception(
            "super_ai dispatch failed run_id=%s node=%s agent=%s",
            run_id,
            pending.node_id,
            pending.agent_id,
        )
        return _finish(
            run_id,
            "confirm_create",
            "fleet",
            "暂时不能派到那台设备。",
            dispatch=True,
            started=started,
            workspace=workspace,
        )
    status = str(info.get("status") or "queued")
    label = _STATUS.get(status, status)
    name = pending.agent_name or pending.agent_id
    return _finish(
        run_id,
        "confirm_create",
        "fleet",
        f"已交给「{name}」，当前{label}。做完后把结果收成短话发回。",
        href=_href(slug, "tasks/detail", f"id={info['id']}"),
        task_id=str(info.get("id") or ""),
        task_status=status,
        dispatch=True,
        started=started,
        workspace=workspace,
    )


async def _dispatch_local(
    run_id,
    prompt,
    registry,
    task_manager,
    *,
    started,
    workspace,
    origin: str = "super_ai",
    session_id: str = "",
):
    """固定说法的建任务也直接执行。"""
    body = (prompt or "").strip(" ：:，,。")
    if not body:
        return _finish(
            run_id,
            "dispatch",
            "tasks",
            "要我做什么？例如：帮我建一个任务：整理本周输出。",
            started=started,
            workspace=workspace,
        )
    agent = await _pick_agent(registry)
    if not agent:
        return _finish(
            run_id,
            "dispatch",
            "tasks",
            "还没有可用的智能体，暂时不能建任务。",
            started=started,
            workspace=workspace,
        )
    pending = SuperAiPending(
        action="create_task",
        prompt=body,
        agent_id=agent.id,
        agent_name=agent.name or agent.id,
        runtime=agent.runtime,
    )
    result = await _commit_create(
        run_id,
        pending,
        workspace,
        task_manager,
        started=started,
        workspace=workspace,
        origin=origin,
        session_id=session_id,
    )
    result.intent = "dispatch"
    result.dispatch = bool(result.task_id)
    result.pending = None
    logger.info(
        "super_ai assign run_id=%s node=- agent=%s task_id=%s local=True",
        run_id,
        pending.agent_id,
        result.task_id or "-",
    )
    return result


async def _commit_confirmation(
    run_id,
    confirmation_id,
    slug,
    task_manager,
    *,
    started,
    workspace,
    session_id: str,
    subject_id: str,
):
    from app.core.confirmations import ConfirmationError, attach_task, confirm

    try:
        opened = await confirm(
            confirmation_id,
            subject_id=subject_id,
            session_id=session_id,
        )
    except ConfirmationError as exc:
        return _finish(run_id, "confirm_create", "tasks", str(exc), started=started, workspace=workspace)
    if opened.get("task_id"):
        return _finish(
            run_id,
            "confirm_create",
            "tasks",
            "确认过了，还是原来的任务。",
            task_id=opened["task_id"],
            task_status="queued",
            started=started,
            workspace=workspace,
        )
    target = opened.get("target") or {}
    action = target.get("action") if target.get("action") in ("create_task", "call_peer") else "create_task"
    runtime = target.get("runtime") if target.get("runtime") in ("openclaw", "hermes") else "openclaw"
    pending = SuperAiPending(
        action=action,
        prompt=target.get("prompt") or opened.get("summary") or "",
        agent_id=target.get("agent_id") or "",
        agent_name=target.get("agent_name") or "",
        runtime=runtime,
        node_id=str(target.get("node_id") or ""),
    )
    if action == "call_peer":
        result = await _commit_peer(
            run_id,
            pending,
            slug,
            task_manager,
            started=started,
            workspace=workspace,
            origin="super_ai",
        )
    else:
        result = await _commit_create(
            run_id,
            pending,
            slug,
            task_manager,
            started=started,
            workspace=workspace,
            origin="super_ai",
        )
    if target.get("source") == "model":
        result.dispatch = bool(result.task_id)
    if result.task_id:
        await attach_task(confirmation_id, result.task_id)
    result.confirmation_id = confirmation_id
    return result


async def _commit_create(
    run_id,
    pending: SuperAiPending,
    slug,
    task_manager,
    *,
    started,
    workspace,
    origin: str = "super_ai",
    session_id: str = "",
):
    wid = await workspace_service.resolve_workspace_id(slug) or ""
    task = await task_manager.create_task(
        CreateTaskRequest(
            agent_id=pending.agent_id,
            prompt=pending.prompt,
            runtime=pending.runtime,
            workspace_id=wid,
            node_id=pending.node_id or "",
            origin="super_ai" if origin == "super_ai" else "local",
        )
    )
    work_id = ""
    try:
        from app.core import work_items as wi_svc
        from app.core import delivery as delivery_svc
        from app.domain.superagent import controller as work_ctrl

        if session_id:
            await wi_svc.ensure_conversation(session_id, workspace_id=wid or "cyber")
        work_id = await wi_svc.create_work_item(
            title=(pending.prompt or "")[:80],
            goal=pending.prompt or "",
            workspace_id=wid or "cyber",
            conversation_id=session_id or "",
            task_id=task.id,
        )
        await wi_svc.bind_task(work_id, task.id)
        if session_id:
            await work_ctrl.bind_conversation(session_id, work_id)
        await delivery_svc.enqueue(
            kind="ack",
            work_item_id=work_id,
            task_id=task.id,
            summary=f"已接单：{(pending.prompt or '')[:120]}",
        )
        logger.info(
            "super_ai work_item linked run_id=%s work_item=%s task_id=%s",
            run_id,
            work_id,
            task.id,
        )
    except Exception:
        logger.exception("super_ai work_item link failed task_id=%s", task.id)
    label = _STATUS.get(task.status, task.status)
    return _finish(
        run_id,
        "confirm_create",
        "tasks",
        f"已交给「{pending.agent_name or pending.agent_id}」执行，当前{label}。做完后把结果收成短话发回。",
        href=_href(slug, "tasks/detail", f"id={task.id}"),
        task_id=task.id,
        task_status=task.status,
        started=started,
        workspace=workspace,
    )


def extract_result_text(raw: str) -> str:
    """从执行器 JSON 里取出给人看的正文。普通文本原样返回。"""
    text = (raw or "").strip()
    if not text.startswith("{"):
        return text
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text
    inner = data.get("result") if isinstance(data.get("result"), dict) else data
    if not isinstance(inner, dict):
        return text
    payloads = inner.get("payloads")
    if not isinstance(payloads, list):
        return text
    parts = [
        str(item.get("text") or "").strip()
        for item in payloads
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    return "\n".join(parts).strip() or text


def followup_reply(ack: str, status: str, output: str = "", error: str = "") -> str:
    """任务进入终态后，给出要推回来源端的一句。还没结束，或和回执相同，则不推。"""
    status = status or ""
    if status == "completed":
        text = extract_result_text(output or "") or "任务已完成。"
    elif status in {"failed", "timeout"}:
        text = extract_result_text(error or "") or ("任务执行超时。" if status == "timeout" else "任务失败。")
    elif status == "cancelled":
        text = "任务已取消。"
    else:
        return ""
    text = text.strip()
    if not text or text == (ack or "").strip():
        return ""
    if len(text) > 480:
        text = text[:479] + "…"
    return text


def task_spoken(task) -> dict[str, str | bool]:
    """把任务状态收成设备能播的一句。未结束时只报进度。"""
    status = task.status or ""
    done = status in ("completed", "failed", "cancelled", "timeout")
    if status == "completed":
        text = extract_result_text(task.output or "") or "任务已完成。"
    elif status in {"failed", "timeout"}:
        text = followup_reply("", status, error=task.error or "")
    elif status == "cancelled":
        text = "任务已取消。"
    else:
        text = f"任务仍在{_STATUS.get(status, status)}。"
    if len(text) > 480:
        text = text[:479] + "…"
    return {
        "task_id": task.id,
        "status": status,
        "done": done,
        "reply": text,
    }


async def brief_for_device(task, *, actor_id: str = "") -> str:
    """完成结果先转成短话。同一任务只转译一次，写进信息链。"""
    from app.core import super_ai_llm as llm
    from app.core.chain import append_chain, list_chain

    source = extract_result_text(task.output or "") or "任务已完成。"
    rows = await list_chain(task_id=task.id)
    for row in rows:
        if row.kind == "translate" and row.summary:
            logger.info("super_ai brief reuse task_id=%s", task.id)
            return row.summary
    spoken = await llm.summarize_spoken(run_id=(task.id or "")[:12], source=source)
    fallback = spoken is None
    if fallback:
        spoken = source if len(source) <= 480 else source[:479] + "…"
        logger.info("super_ai brief fallback task_id=%s", task.id)
    elif len(spoken) > 480:
        spoken = spoken[:479] + "…"
    await append_chain(
        kind="translate",
        task_id=task.id,
        actor_id="super-ai",
        target_id=actor_id,
        channel="voice",
        status=task.status or "",
        summary=spoken,
        detail={"fallback": fallback},
    )
    return spoken


async def _list_tasks(run_id, slug, active_only, task_manager, *, started, workspace):
    wid = await workspace_service.resolve_workspace_id(slug) or None
    if active_only:
        running, _ = await task_manager.list_tasks(
            1, 20, "running", None, None, wid
        )
        queued, _ = await task_manager.list_tasks(1, 20, "queued", None, None, wid)
        items = list(running) + [t for t in queued if t.id not in {x.id for x in running}]
        title = "进行中"
    else:
        items, _ = await task_manager.list_tasks(1, 8, None, None, None, wid)
        title = "最近"
    if not items:
        reply = f"没有{title}的任务。"
    else:
        lines = [
            f"{i}. {_STATUS.get(t.status, t.status)} · {_clip(t.prompt)}"
            for i, t in enumerate(items[:6], 1)
        ]
        reply = f"{title} {len(items)} 条：\n" + "\n".join(lines)
    return _finish(
        run_id,
        "list_tasks",
        "tasks",
        reply,
        href=_href(slug, "tasks"),
        started=started,
        workspace=workspace,
    )


async def _recall_knowledge(query: str, slug: str):
    wid = await workspace_service.resolve_workspace_id(slug) or None
    return await knowledge_service.search_knowledge(
        query,
        limit=_KNOWLEDGE_TOP_K,
        workspace_id=wid,
        auto_backfill=False,
        min_score=_KNOWLEDGE_MIN_SCORE,
    )


async def _search_knowledge(run_id, query, slug, *, started, workspace):
    q = (query or "").strip()
    if not q:
        return _finish(
            run_id,
            "knowledge",
            "knowledge",
            "要查哪一句？例如：什么是多端绑定。",
            href=_href(slug, "knowledge"),
            started=started,
            workspace=workspace,
        )
    hits = await _recall_knowledge(q, slug)
    if not hits:
        reply = f"知识库里没有和「{q}」相关的条目。"
    else:
        lines = [
            f"{i}. {_clip(knowledge_facts(h) or h.title, 160)}"
            for i, h in enumerate(hits, 1)
        ]
        reply = f"关于「{q}」：\n" + "\n".join(lines)
    return _finish(
        run_id,
        "knowledge",
        "knowledge",
        reply,
        href=_href(slug, "knowledge"),
        started=started,
        workspace=workspace,
    )


async def _list_skills(run_id, slug, *, started, workspace):
    skills = [s for s in scan_all_skills() if not s.archived][:6]
    if not skills:
        reply = "技能目录是空的。"
    else:
        lines = [f"{i}. {s.name}" + (f"：{_clip(s.description, 28)}" if s.description else "") for i, s in enumerate(skills, 1)]
        reply = "可用技能：\n" + "\n".join(lines)
    return _finish(
        run_id,
        "skills",
        "skills",
        reply,
        href=_href(slug, "skills"),
        started=started,
        workspace=workspace,
    )


async def _list_outputs(run_id, slug, *, started, workspace):
    rows = list_recent(limit=5)
    files = [r for r in rows if r.kind == "file"][:5]
    if not files:
        reply = "最近没有输出物。"
    else:
        lines = [f"{i}. {_clip(r.name, 40)}" for i, r in enumerate(files, 1)]
        reply = "最近产出：\n" + "\n".join(lines)
    return _finish(
        run_id,
        "outputs",
        "outputs",
        reply,
        href=_href(slug, "outputs"),
        started=started,
        workspace=workspace,
    )


async def _system(run_id, slug, monitor, *, started, workspace):
    if not monitor.settings.executors_enabled():
        return _finish(
            run_id,
            "system",
            "system",
            "协调器正常，本机没有执行器。",
            href=_href(slug, "system"),
            started=started,
            workspace=workspace,
        )
    status = await monitor.get_system_status(force_refresh=False)
    parts = []
    for pane in status.runtimes or []:
        flag = "可用" if pane.available else "不可用"
        ver = f" {pane.version}" if pane.version else ""
        parts.append(f"{pane.runtime} {flag}{ver}")
    if not parts:
        gate = "可用" if status.gateway.running or status.gateway.probe_ok else "不可用"
        parts.append(f"gateway {gate}")
    err_n = len(status.cron_errors or [])
    reply = "；".join(parts) + f"。会话 {status.sessions_count}，定时异常 {err_n}。"
    return _finish(
        run_id,
        "system",
        "system",
        reply,
        href=_href(slug, "system"),
        started=started,
        workspace=workspace,
    )


async def _fleet(run_id, slug, *, started, workspace):
    wid = await workspace_service.resolve_workspace_id(slug) or ""
    nodes = await fleet_service.list_nodes(wid)
    if not nodes:
        reply = "还没有设备。"
    else:
        lines = [
            f"{i}. {n.get('name') or n.get('id')} · {'在线' if n.get('online') else '离线'}"
            for i, n in enumerate(nodes[:6], 1)
        ]
        reply = f"设备 {len(nodes)} 台：\n" + "\n".join(lines)
    return _finish(
        run_id,
        "fleet",
        "fleet",
        reply,
        href=_href(slug, "fleet"),
        started=started,
        workspace=workspace,
    )
