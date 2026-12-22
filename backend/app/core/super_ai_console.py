"""超级AI 控制台写入：先说明改动，确认后才落库。"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.core import ant as ant_service
from app.core import content_roots
from app.core import fleet as fleet_service
from app.core import knowledge as knowledge_service
from app.core import super_ai_llm as llm
from app.core import workspaces as workspace_service
from app.core.knowledge import KnowledgeEntryCreate, redact_secrets
from app.models.schemas import SuperAiPending

logger = logging.getLogger(__name__)

WRITE_ACTIONS = {
    "ant_rule",
    "ant_policy",
    "fleet_bind",
    "fleet_unbind",
    "fleet_remove",
    "knowledge_write",
    "settings_roots",
    "settings_alert",
    "settings_provider",
}

_READ_ANT = ("智能体配置", "分派规则", "登记册", "Ant配置", "ant配置", "有哪些智能体")
_READ_SETTINGS = ("当前设置", "告警设置", "超级AI设置", "超级AI模型", "内容目录", "系统设置")
_SECRET = re.compile(
    r"(api[_-]?key|\bkey\b|密钥|令牌|enroll[_-]?token|handshake|webhook|飞书地址|飞书机器人)",
    re.I,
)
_KNOWLEDGE_WRITE = re.compile(
    r"^(?:请)?(?:写入知识库|记到知识库|写进知识库|知识库写入)\s*[:：]?\s*(.+)$"
)
_PATH = re.compile(r"(?:改成|设为|改为|换成)\s*[:：]?\s*(\S.+)$")
_PRIORITY = re.compile(r"优先级\s*(?:改成|设为|改为|换成)?\s*([1-9])")
_WHEN = re.compile(
    r"(?:何时派|什么时候派|分派条件|何时分派|什么时候分派)\s*(?:改成|设为|改为|换成|写成)\s*[:：]?\s*(.+)$"
)
_MODEL = re.compile(r"(?:超级AI)?模型\s*(?:改成|设为|改为|换成)\s*[:：]?\s*(\S+)")
_BASE = re.compile(r"(?:超级AI)?(?:地址|接口)\s*(?:改成|设为|改为|换成)\s*[:：]?\s*(\S+)")
_INTERVAL = re.compile(r"(?:告警间隔|定时间隔)\s*(?:改成|设为|改为|换成)?\s*(\d+)\s*秒?")
_DISK = re.compile(r"(?:磁盘告警|磁盘阈值)\s*(?:改成|设为|改为|换成)?\s*(\d+)\s*%?")


def parse_console(text: str) -> dict[str, Any] | None:
    """认出控制台读写。认不出返回 None。密钥和令牌直接拒绝。"""
    raw = (text or "").strip()
    if not raw:
        return None
    if _SECRET.search(raw) and any(
        k in raw for k in ("改", "设", "填", "写", "换", "配置", "Key", "key")
    ):
        return {"intent": "refuse_secret", "query": raw}
    if any(k in raw for k in _READ_ANT) and not any(
        k in raw for k in ("停用", "启用", "改", "设", "绑定", "解绑")
    ):
        return {"intent": "ant_status", "query": raw}
    if any(k in raw for k in _READ_SETTINGS) and not any(
        k in raw for k in ("改成", "设为", "改为", "换成", "打开", "关闭", "改")
    ):
        return {"intent": "settings_status", "query": raw}
    known = _KNOWLEDGE_WRITE.match(raw)
    if known:
        return {"intent": "knowledge_write", "query": known.group(1).strip()}
    if any(k in raw for k in ("移除设备", "删掉设备", "去掉设备记录", "删除设备记录")):
        return {"intent": "fleet_remove", "query": raw}
    if any(k in raw for k in ("解除绑定", "解绑", "取消绑定")):
        return {"intent": "fleet_unbind", "query": raw}
    if (
        raw.startswith("绑定")
        or any(k in raw for k in ("绑定这台", "绑定本机", "绑定设备"))
    ) and "智能体配置" not in raw:
        return {"intent": "fleet_bind", "query": raw}
    if "只派" in raw and ("main" in raw.lower() or "主智能体" in raw or "主角色" in raw):
        return {"intent": "ant_policy", "query": raw, "strategy": "main_only"}
    if "先对子角色" in raw or ("策略" in raw and "子角色" in raw):
        return {"intent": "ant_policy", "query": raw, "strategy": "role_first"}
    if any(k in raw for k in ("知识库目录", "技能目录", "输出物目录", "输出目录")):
        path = _PATH.search(raw)
        if path:
            key = "knowledge_wiki_dir"
            if "技能" in raw:
                key = "skills_catalog_dir"
            elif "输出" in raw:
                key = "outputs_vault_dir"
            return {"intent": "settings_roots", "query": raw, "root_key": key, "path": path.group(1).strip()}
    if "定时告警" in raw or "cron告警" in raw.lower():
        if any(k in raw for k in ("关闭", "停用", "关掉")):
            return {"intent": "settings_alert", "query": raw, "cron_alert_enabled": False}
        if any(k in raw for k in ("打开", "开启", "启用")):
            return {"intent": "settings_alert", "query": raw, "cron_alert_enabled": True}
    if "网关告警" in raw:
        if any(k in raw for k in ("关闭", "停用", "关掉")):
            return {"intent": "settings_alert", "query": raw, "gateway_alert_enabled": False}
        if any(k in raw for k in ("打开", "开启", "启用")):
            return {"intent": "settings_alert", "query": raw, "gateway_alert_enabled": True}
    interval = _INTERVAL.search(raw)
    if interval:
        return {"intent": "settings_alert", "query": raw, "cron_alert_interval": int(interval.group(1))}
    disk = _DISK.search(raw)
    if disk:
        return {"intent": "settings_alert", "query": raw, "disk_alert_threshold": int(disk.group(1))}
    model = _MODEL.search(raw)
    if model and ("超级AI" in raw or "模型" in raw):
        return {"intent": "settings_provider", "query": raw, "model": model.group(1).strip()}
    base = _BASE.search(raw)
    if base and "超级AI" in raw:
        return {"intent": "settings_provider", "query": raw, "base_url": base.group(1).strip()}
    alertish = any(k in raw for k in ("告警", "目录", "模型", "超级AI"))
    if not alertish and any(k in raw for k in ("停用", "禁用")) and "任务" not in raw:
        return {"intent": "ant_rule", "query": raw, "enabled": False}
    if not alertish and (re.search(r"(?:^|把|将)启用", raw) or raw.startswith("启用")):
        return {"intent": "ant_rule", "query": raw, "enabled": True}
    when = _WHEN.search(raw)
    if when:
        return {"intent": "ant_rule", "query": raw, "when_text": when.group(1).strip()}
    rank = _PRIORITY.search(raw)
    if rank and not alertish:
        return {"intent": "ant_rule", "query": raw, "priority": int(rank.group(1))}
    return None


def _clip(text: str, limit: int = 36) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text or "（无标题）"
    return text[: limit - 1] + "…"


def _labels_in(text: str, rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    hits: list[tuple[int, dict[str, Any]]] = []
    folded = text.lower()
    for row in rows:
        best = 0
        for key in keys:
            label = str(row.get(key) or "").strip()
            if len(label) < 2:
                continue
            if label in text or label.lower() in folded:
                best = max(best, len(label))
        if best:
            hits.append((best, row))
    if not hits:
        return []
    longest = max(item[0] for item in hits)
    return [row for size, row in hits if size == longest]


async def _workspace_id(slug: str) -> str:
    return (await workspace_service.resolve_workspace_id(slug)) or ""


async def _ant_agents(workspace_id: str) -> list[dict[str, Any]]:
    nodes = await fleet_service.list_nodes(workspace_id)
    rules_ready: list[dict[str, Any]] = []
    for node in nodes:
        if not ant_service.eligible_for_ant(node):
            continue
        node_id = str(node.get("id") or "")
        for agent in ant_service._union_agents(node):
            rule = await ant_service.read_rule(
                node_id=node_id,
                runtime=agent["runtime"],
                agent_id=agent["agent_id"],
            )
            rules_ready.append(
                {
                    **agent,
                    "node_id": node_id,
                    "node_name": str(node.get("name") or node_id),
                    "enabled": rule["enabled"],
                    "when_text": rule["when_text"],
                    "priority": rule["priority"],
                    "strategy": await ant_service.read_policy(node_id),
                    "bound": bool(node.get("bound")),
                    "online": bool(node.get("online")),
                }
            )
    return rules_ready


async def _nodes(workspace_id: str) -> list[dict[str, Any]]:
    return await fleet_service.list_nodes(workspace_id)


def _pending(action: str, prompt: str, **kwargs: Any) -> SuperAiPending:
    runtime = kwargs.pop("runtime", "openclaw")
    if runtime not in ("openclaw", "hermes"):
        runtime = "openclaw"
    payload = kwargs.pop("payload", {}) or {}
    return SuperAiPending(
        action=action,  # type: ignore[arg-type]
        prompt=prompt,
        agent_id=str(kwargs.get("agent_id") or ""),
        agent_name=str(kwargs.get("agent_name") or ""),
        runtime=runtime,
        node_id=str(kwargs.get("node_id") or ""),
        payload=payload,
    )


async def handle_console(
    run_id: str,
    parsed: dict[str, Any],
    *,
    registry,
    monitor,
    started: float,
    workspace: str,
    finish,
    href,
) -> Any:
    intent = parsed["intent"]
    if intent == "refuse_secret":
        return finish(
            run_id,
            "clarify",
            "settings",
            "密钥、令牌和告警地址不进对话。请在系统页填写，我只能告诉你已配置或未配置。",
            started=started,
            workspace=workspace,
        )
    if intent == "ant_status":
        return await _ant_status(run_id, workspace, started=started, finish=finish, href=href)
    if intent == "settings_status":
        return await _settings_status(
            run_id, monitor, workspace, started=started, finish=finish, href=href
        )
    try:
        pending = await _propose(parsed, registry=registry, workspace=workspace)
    except ValueError as exc:
        return finish(
            run_id,
            "clarify",
            intent,
            str(exc),
            started=started,
            workspace=workspace,
        )
    logger.info(
        "super_ai console propose run_id=%s action=%s node=%s agent=%s",
        run_id,
        pending.action,
        pending.node_id or "-",
        pending.agent_id or "-",
    )
    page = {
        "ant_rule": "ant",
        "ant_policy": "ant",
        "fleet_bind": "fleet",
        "fleet_unbind": "fleet",
        "fleet_remove": "fleet",
        "knowledge_write": "knowledge",
        "settings_roots": "system",
        "settings_alert": "system",
        "settings_provider": "system",
    }.get(pending.action, "system")
    return finish(
        run_id,
        "confirm_write",
        pending.action,
        f"将要{pending.prompt}。回「确认」后才会写入，回「取消」则不动。",
        href=href(workspace, page),
        pending=pending,
        started=started,
        workspace=workspace,
    )


async def commit_console(
    run_id: str,
    pending: SuperAiPending,
    *,
    registry,
    monitor,
    started: float,
    workspace: str,
    finish,
    href,
) -> Any:
    try:
        reply, page = await _apply(pending, registry=registry, monitor=monitor, workspace=workspace)
    except Exception as exc:
        logger.info("super_ai console write failed run_id=%s action=%s err=%s", run_id, pending.action, exc)
        return finish(
            run_id,
            pending.action,
            pending.action,
            f"没有写成：{exc}",
            started=started,
            workspace=workspace,
        )
    logger.info(
        "super_ai console wrote run_id=%s action=%s node=%s agent=%s",
        run_id,
        pending.action,
        pending.node_id or "-",
        pending.agent_id or "-",
    )
    return finish(
        run_id,
        pending.action,
        pending.action,
        reply,
        href=href(workspace, page),
        started=started,
        workspace=workspace,
    )


async def _ant_status(run_id, workspace, *, started, finish, href):
    wid = await _workspace_id(workspace)
    rows = await _ant_agents(wid)
    if not rows:
        reply = "还没有可配置的电脑端智能体。"
    else:
        lines = []
        for item in rows[:8]:
            flag = "启用" if item["enabled"] else "停用"
            when = item["when_text"] or "未写何时派"
            lines.append(
                f"{item['name']} · {item['node_name']} · {flag} · 优先级{item['priority']} · {when}"
            )
        reply = "智能体配置：\n" + "\n".join(lines)
    return finish(
        run_id,
        "ant_status",
        "ant",
        reply,
        href=href(workspace, "ant"),
        started=started,
        workspace=workspace,
    )


async def _settings_status(run_id, monitor, workspace, *, started, finish, href):
    provider = llm.public_provider()
    roots = content_roots.snapshot()
    settings = monitor.settings
    key_flag = "已配置" if provider.get("api_key_set") else "未配置"
    reply = (
        f"超级AI 模型 {provider.get('model') or '未设'}，Key {key_flag}。"
        f"知识库目录 {roots.get('knowledge_wiki_dir') or '默认'}。"
        f"定时告警 {'开' if settings.cron_alert_enabled else '关'}，"
        f"网关告警 {'开' if settings.gateway_alert_enabled else '关'}。"
    )
    return finish(
        run_id,
        "settings_status",
        "settings",
        reply,
        href=href(workspace, "system"),
        started=started,
        workspace=workspace,
    )


async def _propose(parsed: dict[str, Any], *, registry, workspace: str) -> SuperAiPending:
    intent = parsed["intent"]
    raw = parsed.get("query") or ""
    wid = await _workspace_id(workspace)
    if intent == "knowledge_write":
        body = redact_secrets(raw).strip()
        if len(body) < 2:
            raise ValueError("要写入知识库的内容太短。可以说：写入知识库：家庭地址是宁波。")
        title = _clip(body, 24)
        return _pending(
            "knowledge_write",
            f"把「{title}」写入知识库",
            payload={"title": title, "summary": body[:500], "workspace_id": wid},
        )
    if intent in {"ant_rule", "ant_policy"}:
        agents = await _ant_agents(wid)
        if intent == "ant_policy":
            nodes = []
            seen = set()
            for item in agents:
                if item["node_id"] in seen:
                    continue
                seen.add(item["node_id"])
                nodes.append({"id": item["node_id"], "name": item["node_name"]})
            hits = _labels_in(raw, nodes, ("name", "id"))
            if not hits and len(nodes) == 1:
                hits = nodes
            if len(hits) != 1:
                names = "、".join(n["name"] for n in nodes[:6]) or "已绑定电脑"
                raise ValueError(f"要改哪台设备的策略？可以说：把{names.split('、')[0]}改成只派 main。")
            node = hits[0]
            strategy = parsed["strategy"]
            label = "只派 main" if strategy == "main_only" else "先对子角色"
            return _pending(
                "ant_policy",
                f"把「{node['name']}」的策略改成{label}",
                node_id=node["id"],
                payload={"strategy": strategy},
            )
        hits = _labels_in(raw, agents, ("name", "agent_id"))
        if not hits and len(agents) == 1:
            hits = agents
        if len(hits) != 1:
            names = "、".join(a["name"] for a in agents[:6]) or "已绑定智能体"
            raise ValueError(f"要改哪一个智能体？可以说：停用{names.split('、')[0]}。")
        agent = hits[0]
        payload: dict[str, Any] = {
            "enabled": agent["enabled"],
            "when_text": agent["when_text"],
            "priority": agent["priority"],
        }
        bits = [f"「{agent['name']}」"]
        if "enabled" in parsed:
            payload["enabled"] = bool(parsed["enabled"])
            bits.append("启用" if parsed["enabled"] else "停用")
        if "when_text" in parsed:
            payload["when_text"] = str(parsed["when_text"])[:200]
            bits.append(f"何时派改成{payload['when_text']}")
        if "priority" in parsed:
            payload["priority"] = int(parsed["priority"])
            bits.append(f"优先级改成{payload['priority']}")
        return _pending(
            "ant_rule",
            "".join(bits) if len(bits) > 1 else f"更新{bits[0]}的分派规则",
            agent_id=agent["agent_id"],
            agent_name=agent["name"],
            runtime=agent["runtime"],
            node_id=agent["node_id"],
            payload=payload,
        )
    if intent in {"fleet_bind", "fleet_unbind", "fleet_remove"}:
        nodes = await _nodes(wid)
        hits = _labels_in(raw, nodes, ("name", "id", "hostname"))
        if intent == "fleet_bind":
            pool = [n for n in nodes if not n.get("bound")]
            if "本机" in raw:
                pool = [n for n in nodes if n.get("self") or n.get("mode") == "local"] or pool
            if not hits and len(pool) == 1:
                hits = pool
            if not hits and not pool:
                scan = await fleet_service.scan_host(registry)
                agents = scan.get("agents") or []
                if not agents:
                    raise ValueError("还没有可绑定的设备。请先让那一端完成登记并上报智能体。")
                names = "、".join(str(a.get("name") or a.get("id")) for a in agents[:6])
                return _pending(
                    "fleet_bind",
                    f"绑定本机智能体 {names}",
                    node_id=str(scan.get("node_id") or ""),
                    payload={"name": scan.get("name") or "", "agents": agents, "workspace_id": wid},
                )
            if len(hits) != 1:
                names = "、".join(str(n.get("name") or n.get("id")) for n in (pool or nodes)[:6])
                raise ValueError(f"要绑定哪一台？可以说：绑定{names.split('、')[0] or '这台设备'}。")
            node = hits[0]
            agents = list(node.get("seen") or node.get("agents") or [])
            named = _labels_in(raw, [{"name": a.get("name"), "id": a.get("id"), **a} for a in agents], ("name", "id"))
            picks = named or agents
            if not picks:
                raise ValueError("这台设备还没有上报可绑定的智能体。")
            labels = "、".join(str(a.get("name") or a.get("id")) for a in picks[:6])
            return _pending(
                "fleet_bind",
                f"绑定「{node.get('name') or node.get('id')}」上的 {labels}",
                node_id=str(node.get("id") or ""),
                payload={
                    "name": node.get("name") or "",
                    "agents": picks,
                    "workspace_id": wid,
                },
            )
        if not hits and len(nodes) == 1:
            hits = nodes
        if len(hits) != 1:
            names = "、".join(str(n.get("name") or n.get("id")) for n in nodes[:6]) or "已登记设备"
            verb = "解除绑定" if intent == "fleet_unbind" else "移除"
            raise ValueError(f"要{verb}哪一台？可以说：{verb}{names.split('、')[0]}。")
        node = hits[0]
        if intent == "fleet_remove" and node.get("bound"):
            raise ValueError("请先解除绑定，再移除设备记录。")
        verb = "解除绑定" if intent == "fleet_unbind" else "移除记录"
        return _pending(
            intent,
            f"{verb}「{node.get('name') or node.get('id')}」",
            node_id=str(node.get("id") or ""),
        )
    if intent == "settings_roots":
        key = parsed["root_key"]
        path = parsed["path"]
        labels = {
            "knowledge_wiki_dir": "知识库目录",
            "skills_catalog_dir": "技能目录",
            "outputs_vault_dir": "输出物目录",
        }
        return _pending(
            "settings_roots",
            f"把{labels[key]}改成 {path}",
            payload={key: path},
        )
    if intent == "settings_alert":
        payload = {
            k: parsed[k]
            for k in (
                "cron_alert_enabled",
                "gateway_alert_enabled",
                "cron_alert_interval",
                "disk_alert_threshold",
            )
            if k in parsed
        }
        bits = []
        if "cron_alert_enabled" in payload:
            bits.append("打开定时告警" if payload["cron_alert_enabled"] else "关闭定时告警")
        if "gateway_alert_enabled" in payload:
            bits.append("打开网关告警" if payload["gateway_alert_enabled"] else "关闭网关告警")
        if "cron_alert_interval" in payload:
            bits.append(f"告警间隔改成 {payload['cron_alert_interval']} 秒")
        if "disk_alert_threshold" in payload:
            bits.append(f"磁盘阈值改成 {payload['disk_alert_threshold']}%")
        return _pending("settings_alert", "，".join(bits) or "更新告警设置", payload=payload)
    if intent == "settings_provider":
        current = llm.public_provider()
        payload = {}
        bits = []
        if parsed.get("model"):
            payload["model"] = parsed["model"]
            bits.append(f"模型改成 {parsed['model']}")
        if parsed.get("base_url"):
            payload["base_url"] = parsed["base_url"]
            bits.append("更新超级AI 地址")
        if not payload:
            raise ValueError("要改模型还是地址？可以说：把超级AI模型改成 MiniMax-M4。")
        payload.setdefault("model", current.get("model") or "")
        payload.setdefault("base_url", current.get("base_url") or "")
        return _pending("settings_provider", "，".join(bits), payload=payload)
    raise ValueError("还不能执行这项改动。")


async def _apply(pending: SuperAiPending, *, registry, monitor, workspace: str) -> tuple[str, str]:
    payload = pending.payload or {}
    if pending.action == "ant_rule":
        saved = await ant_service.save_rule(
            node_id=pending.node_id,
            runtime=pending.runtime,
            agent_id=pending.agent_id,
            enabled=bool(payload.get("enabled", True)),
            when_text=str(payload.get("when_text") or ""),
            priority=int(payload.get("priority") or 5),
        )
        flag = "启用" if saved["enabled"] else "停用"
        return (
            f"已更新「{pending.agent_name or pending.agent_id}」：{flag}，优先级 {saved['priority']}。",
            "ant",
        )
    if pending.action == "ant_policy":
        saved = await ant_service.save_policy(
            node_id=pending.node_id, strategy=str(payload.get("strategy") or "role_first")
        )
        label = "只派 main" if saved["strategy"] == "main_only" else "先对子角色"
        return f"已把该设备策略改成{label}。", "ant"
    if pending.action == "fleet_bind":
        info = await fleet_service.bind_selection(
            node_id=pending.node_id,
            name=str(payload.get("name") or ""),
            picks=list(payload.get("agents") or []),
            registry=registry,
            workspace_id=str(payload.get("workspace_id") or ""),
        )
        return f"已绑定「{info.get('name') or pending.node_id}」。", "fleet"
    if pending.action == "fleet_unbind":
        info = await fleet_service.unbind_node(pending.node_id)
        return f"已解除绑定「{info.get('name') or pending.node_id}」。", "fleet"
    if pending.action == "fleet_remove":
        await fleet_service.remove_node(pending.node_id)
        return "已移除该设备记录。", "fleet"
    if pending.action == "knowledge_write":
        hit = await knowledge_service.create_entry(
            KnowledgeEntryCreate(
                kind="shared_fact",
                title=str(payload.get("title") or pending.prompt),
                summary=str(payload.get("summary") or ""),
                workspace_id=str(payload.get("workspace_id") or ""),
                source_type="super_ai",
            )
        )
        return f"已写入知识库：{_clip(hit.title, 24)}。", "knowledge"
    if pending.action == "settings_roots":
        content_roots.update(
            knowledge_wiki_dir=payload.get("knowledge_wiki_dir"),
            skills_catalog_dir=payload.get("skills_catalog_dir"),
            outputs_vault_dir=payload.get("outputs_vault_dir"),
        )
        return "已更新内容目录。", "system"
    if pending.action == "settings_alert":
        from app.core.alert_settings_store import save_alert_settings

        settings = monitor.settings
        if "cron_alert_enabled" in payload:
            settings.cron_alert_enabled = bool(payload["cron_alert_enabled"])
        if "gateway_alert_enabled" in payload:
            settings.gateway_alert_enabled = bool(payload["gateway_alert_enabled"])
        if "cron_alert_interval" in payload:
            interval = int(payload["cron_alert_interval"])
            if interval < 60:
                raise ValueError("告警间隔至少 60 秒")
            settings.cron_alert_interval = interval
        if "disk_alert_threshold" in payload:
            disk = int(payload["disk_alert_threshold"])
            if disk < 0 or disk > 100:
                raise ValueError("磁盘阈值要在 0 到 100 之间")
            settings.disk_alert_threshold = disk
        save_alert_settings(settings)
        return "已更新告警设置。", "system"
    if pending.action == "settings_provider":
        saved = llm.save_provider(
            base_url=str(payload.get("base_url") or ""),
            model=str(payload.get("model") or ""),
            api_key=None,
        )
        key_flag = "已配置" if saved.get("api_key_set") else "未配置"
        return f"已更新超级AI 模型为 {saved.get('model') or '未设'}，Key {key_flag}。", "system"
    raise ValueError("未知写入")
