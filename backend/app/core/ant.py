"""云端 Ant：登记册与分派规则。超级 AI 只派给规则允许的智能体。"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.models.db import AntPolicyRecord, AntRuleRecord, get_session_factory

logger = logging.getLogger(__name__)

STRATEGIES = ("role_first", "main_only")
_WHEN_LIMIT = 200
_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")
_CHARTER_NAMES = ("Agent.md", "AGENTS.md", "agents.md")
_CHARTER_LIMIT = 100_000


def rule_key(node_id: str, runtime: str, agent_id: str) -> str:
    return f"{node_id}|{runtime}|{agent_id}"


def clamp_priority(value: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 5
    return min(9, max(1, number))


def kind_of(node_id: str, runtime: str, agent_id: str, mains: dict[str, tuple[str, str]]) -> str:
    """绑定列表第一个是 main；其余是子角色。尚未绑定的 main 这个 id 也视作主智能体。"""
    if mains.get(node_id) == (runtime, agent_id):
        return "main"
    if agent_id == "main":
        return "main"
    return "sub"


def apply_dispatch(
    entries: list[dict],
    *,
    mains: dict[str, tuple[str, str]],
    rules: dict[str, dict[str, Any]],
    policies: dict[str, str],
) -> list[dict]:
    """去掉停用的、以及「只派 main」设备上的子角色。保留 when 与优先级给模型。"""
    kept: list[dict] = []
    for item in entries:
        node_id = str(item.get("node_id") or "")
        runtime = str(item.get("runtime") or "")
        agent_id = str(item.get("agent_id") or "")
        rule = rules.get(rule_key(node_id, runtime, agent_id)) or {}
        if rule.get("enabled") is False:
            continue
        kind = kind_of(node_id, runtime, agent_id, mains)
        strategy = policies.get(node_id) or "role_first"
        if strategy == "main_only" and kind != "main":
            continue
        kept.append(
            {
                **item,
                "kind": kind,
                "when": str(rule.get("when_text") or ""),
                "priority": clamp_priority(rule.get("priority", 5)),
            }
        )
    kept.sort(key=lambda row: (int(row.get("priority") or 5), str(row.get("name") or "")))
    return kept


_COMPUTER_PLATFORMS = {"darwin", "win32", "windows"}


def endpoint_kind(node: dict) -> str:
    """与侧栏同一套分组：语音、本地 PC 智能体平台、其余归智能硬件。"""
    mode = str(node.get("mode") or "")
    if mode == "voice":
        return "voice"
    if mode in ("mcp", "local") or node.get("self") is True:
        return "pc"
    platform = str(node.get("platform") or "").strip().lower()
    if node.get("bound") and platform in _COMPUTER_PLATFORMS:
        return "pc"
    return "hardware"


def eligible_for_ant(node: dict) -> bool:
    """智能硬件和语音设备归 IOT，不进 Ant。"""
    return endpoint_kind(node) == "pc"


def _mains_from_nodes(nodes: list[dict]) -> dict[str, tuple[str, str]]:
    mains: dict[str, tuple[str, str]] = {}
    for node in nodes:
        agents = node.get("agents") or []
        if not agents or not isinstance(agents[0], dict):
            continue
        runtime = str(agents[0].get("runtime") or "")
        agent_id = str(agents[0].get("id") or "")
        node_id = str(node.get("id") or "")
        if node_id and runtime and agent_id:
            mains[node_id] = (runtime, agent_id)
    return mains


async def _load_rules() -> dict[str, dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(AntRuleRecord))).scalars().all()
    return {
        row.id: {
            "enabled": bool(row.enabled),
            "when_text": row.when_text or "",
            "priority": clamp_priority(row.priority),
        }
        for row in rows
    }


async def _load_policies() -> dict[str, str]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(AntPolicyRecord))).scalars().all()
    out: dict[str, str] = {}
    for row in rows:
        strategy = row.strategy if row.strategy in STRATEGIES else "role_first"
        out[row.node_id] = strategy
    return out


async def filter_roster(entries: list[dict], nodes: list[dict]) -> list[dict]:
    known = {str(node.get("id") or ""): node for node in nodes}
    entries = [
        item
        for item in entries
        if str(item.get("node_id") or "") not in known
        or eligible_for_ant(known[str(item.get("node_id") or "")])
    ]
    rules = await _load_rules()
    policies = await _load_policies()
    filtered = apply_dispatch(
        entries,
        mains=_mains_from_nodes(nodes),
        rules=rules,
        policies=policies,
    )
    logger.info(
        "ant roster in=%d out=%d rules=%d policies=%d",
        len(entries),
        len(filtered),
        len(rules),
        len(policies),
    )
    return filtered


def _union_agents(node: dict) -> list[dict[str, Any]]:
    """已绑定的在前，仅发现、尚未绑定的补在后面。"""
    bound = [item for item in (node.get("agents") or []) if isinstance(item, dict)]
    seen = [item for item in (node.get("seen") or []) if isinstance(item, dict)]
    out: list[dict[str, Any]] = []
    keys: set[tuple[str, str]] = set()
    for source, presence in ((bound, "bound"), (seen, "seen")):
        for agent in source:
            runtime = str(agent.get("runtime") or "")
            agent_id = str(agent.get("id") or "")
            if runtime not in ("openclaw", "hermes") or not agent_id:
                continue
            key = (runtime, agent_id)
            if key in keys:
                continue
            keys.add(key)
            out.append(
                {
                    "runtime": runtime,
                    "agent_id": agent_id,
                    "name": str(agent.get("name") or agent_id),
                    "model": str(agent.get("model") or ""),
                    "duty": str(agent.get("duty") or ""),
                    "presence": presence,
                }
            )
    return out


async def forget_agents(node_id: str, agents: list[dict]) -> int:
    """子智能体已从设备上报里消失时，删掉它的分派规则。"""
    node_id = (node_id or "").strip().lower()
    keys: list[str] = []
    for agent in agents:
        runtime = str(agent.get("runtime") or "")
        agent_id = str(agent.get("id") or agent.get("agent_id") or "")
        if runtime in ("openclaw", "hermes") and agent_id:
            keys.append(rule_key(node_id, runtime, agent_id))
    if not node_id or not keys:
        return 0
    factory = get_session_factory()
    removed = 0
    async with factory() as session:
        for key in keys:
            row = await session.get(AntRuleRecord, key)
            if row is None:
                continue
            await session.delete(row)
            removed += 1
        if removed:
            await session.commit()
    if removed:
        logger.info("ant rules forgotten node=%s count=%d", node_id, removed)
    return removed


async def catalog(workspace_id: str = "") -> dict[str, Any]:
    from app.core import fleet as fleet_service

    nodes = await fleet_service.list_nodes(workspace_id)
    rules = await _load_rules()
    policies = await _load_policies()
    ant_nodes = [node for node in nodes if eligible_for_ant(node)]
    mains = _mains_from_nodes(ant_nodes)
    devices: list[dict[str, Any]] = []
    agent_count = 0
    skipped_offline = 0
    for node in ant_nodes:
        if not node.get("online"):
            skipped_offline += 1
            continue
        node_id = str(node.get("id") or "")
        strategy = policies.get(node_id) or "role_first"
        online = bool(node.get("online"))
        bound = bool(node.get("bound"))
        agents: list[dict[str, Any]] = []
        for agent in _union_agents(node):
            runtime = agent["runtime"]
            agent_id = agent["agent_id"]
            rule = rules.get(rule_key(node_id, runtime, agent_id)) or {}
            enabled = True if "enabled" not in rule else bool(rule["enabled"])
            kind = kind_of(node_id, runtime, agent_id, mains)
            callable_now = (
                bound
                and online
                and agent["presence"] == "bound"
                and enabled
                and not (strategy == "main_only" and kind != "main")
            )
            agents.append(
                {
                    **agent,
                    "kind": kind,
                    "enabled": enabled,
                    "when_text": str(rule.get("when_text") or ""),
                    "priority": clamp_priority(rule.get("priority", 5)),
                    "callable": callable_now,
                }
            )
            agent_count += 1
        devices.append(
            {
                "node_id": node_id,
                "name": str(node.get("name") or node_id),
                "online": online,
                "bound": bound,
                "mode": str(node.get("mode") or ""),
                "strategy": strategy,
                "running_count": int(node.get("running_count") or 0),
                "queued_count": int(node.get("queued_count") or 0),
                "agents": agents,
            }
        )
    logger.info(
        "ant catalog devices=%d agents=%d skipped_offline=%d workspace=%s",
        len(devices),
        agent_count,
        skipped_offline,
        workspace_id or "-",
    )
    return {"devices": devices, "agent_count": agent_count}


async def save_rule(
    *,
    node_id: str,
    runtime: str,
    agent_id: str,
    enabled: bool,
    when_text: str,
    priority: int,
) -> dict[str, Any]:
    node_id = (node_id or "").strip().lower()
    runtime = (runtime or "").strip()
    agent_id = (agent_id or "").strip()
    if runtime not in ("openclaw", "hermes") or not node_id or not agent_id:
        raise ValueError("需要设备、运行时和智能体")
    text = (when_text or "").strip()[:_WHEN_LIMIT]
    rank = clamp_priority(priority)
    key = rule_key(node_id, runtime, agent_id)
    factory = get_session_factory()
    async with factory() as session:
        row = await session.get(AntRuleRecord, key)
        if row is None:
            row = AntRuleRecord(
                id=key,
                node_id=node_id,
                runtime=runtime,
                agent_id=agent_id,
            )
            session.add(row)
        row.enabled = 1 if enabled else 0
        row.when_text = text
        row.priority = rank
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
    logger.info(
        "ant rule saved node=%s runtime=%s agent=%s enabled=%s priority=%s",
        node_id,
        runtime,
        agent_id,
        enabled,
        rank,
    )
    return {
        "node_id": node_id,
        "runtime": runtime,
        "agent_id": agent_id,
        "enabled": enabled,
        "when_text": text,
        "priority": rank,
    }


async def read_rule(*, node_id: str, runtime: str, agent_id: str) -> dict[str, Any]:
    rules = await _load_rules()
    rule = rules.get(rule_key(node_id, runtime, agent_id)) or {}
    return {
        "enabled": True if "enabled" not in rule else bool(rule["enabled"]),
        "when_text": str(rule.get("when_text") or ""),
        "priority": clamp_priority(rule.get("priority", 5)),
    }


async def read_policy(node_id: str) -> str:
    policies = await _load_policies()
    strategy = policies.get((node_id or "").strip().lower()) or "role_first"
    return strategy if strategy in STRATEGIES else "role_first"


async def save_policy(*, node_id: str, strategy: str) -> dict[str, Any]:
    node_id = (node_id or "").strip().lower()
    if not node_id:
        raise ValueError("需要设备")
    if strategy not in STRATEGIES:
        raise ValueError("策略只能是 role_first 或 main_only")
    factory = get_session_factory()
    async with factory() as session:
        row = await session.get(AntPolicyRecord, node_id)
        if row is None:
            row = AntPolicyRecord(node_id=node_id)
            session.add(row)
        row.strategy = strategy
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
    logger.info("ant policy saved node=%s strategy=%s", node_id, strategy)
    return {"node_id": node_id, "strategy": strategy}


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _configured_openclaw_workspace(agent_id: str, config_path: Path | None) -> Path | None:
    path = config_path or (Path.home() / ".openclaw" / "openclaw.json")
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    entries = ((data.get("agents") or {}).get("entries") or {})
    entry = entries.get(agent_id)
    if not isinstance(entry, dict):
        return None
    raw = str(entry.get("workspace") or "").strip()
    if not raw:
        return None
    workspace = Path(raw).expanduser()
    if workspace.is_dir():
        return workspace
    return None


def charter_workspace(
    runtime: str,
    agent_id: str,
    *,
    openclaw_root: Path | None = None,
    hermes_root: Path | None = None,
    config_path: Path | None = None,
) -> Path | None:
    """只接受该智能体自己的工作区，不接受调用方传入的路径。"""
    if runtime == "openclaw":
        configured = _configured_openclaw_workspace(agent_id, config_path)
        if configured is not None:
            return configured
        root = openclaw_root or (Path.home() / ".openclaw" / "agents")
        candidate = root / agent_id
        if candidate.is_dir() and _inside(candidate, root):
            return candidate
        return None
    if runtime == "hermes":
        root = hermes_root or Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
        for relative in (Path("profiles") / agent_id, Path("agents") / agent_id):
            candidate = root / relative
            if candidate.is_dir() and _inside(candidate, root):
                return candidate
        return None
    return None


def read_charter(
    runtime: str,
    agent_id: str,
    *,
    openclaw_root: Path | None = None,
    hermes_root: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    runtime = (runtime or "").strip()
    agent_id = (agent_id or "").strip()
    if runtime not in ("openclaw", "hermes") or not _AGENT_ID_RE.match(agent_id):
        raise ValueError("需要运行时和智能体")
    workspace = charter_workspace(
        runtime,
        agent_id,
        openclaw_root=openclaw_root,
        hermes_root=hermes_root,
        config_path=config_path,
    )
    found = ""
    content = ""
    if workspace is not None:
        for name in _CHARTER_NAMES:
            path = workspace / name
            if not path.is_file() or not _inside(path, workspace):
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
            if len(content) > _CHARTER_LIMIT:
                content = content[:_CHARTER_LIMIT] + "\n\n…（已截断）"
            found = path.name
            break
    logger.info(
        "ant charter runtime=%s agent=%s found=%s bytes=%d",
        runtime,
        agent_id,
        bool(found),
        len(content),
    )
    return {
        "runtime": runtime,
        "agent_id": agent_id,
        "filename": found,
        "content": content,
        "found": bool(found),
    }
