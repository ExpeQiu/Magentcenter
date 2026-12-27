"""In-process CMharness host. The caller owns I/O, identity and durable storage."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .hostturn import CHAT_CAPS, chat_steps
from .runner import TaskError

MAX_EXPERTS = 3
MAX_EXTRA_CALLS = 1
_NO_HANDOFF = re.compile(
    r"(?:不要|别|无需|不用|不必|禁止|不允许|不准|不能).{0,6}(?:转交|转派|分派|分配|派发|委派|联系|调用|找|交给|智能体|专家|评审|Agent)|(?:你自己|你直接|只需你|仅由你)(?:回答|分析|处理)",
    re.I,
)
_ANALYSIS = re.compile(
    r"分析|评估|调研|审查|评审|论证|规划|设计|制定|研究|对比|检查|评测|复盘"
)
_SIDE_EFFECT = re.compile(
    r"发送|发布|上线|删除|执行命令|下单|付款|写入|提交|修改文件|部署到"
)
_SPLIT = re.compile(
    r"[，,；;。\n、]|以及|同时|并且|并(?=制定|评估|分析|设计|给出|提出|检查|调研)|和|与"
)


def direct_only(goal: str) -> bool:
    return bool(_NO_HANDOFF.search(goal))


def decompose(goal: str) -> list[str]:
    """Only multi-part analysis requests are candidates for implicit delegation."""
    if direct_only(goal) or _SIDE_EFFECT.search(goal) or not _ANALYSIS.search(goal):
        return []
    parts = list(
        dict.fromkeys(p.strip() for p in _SPLIT.split(goal) if len(p.strip()) >= 2)
    )
    return parts if 2 <= len(parts) <= 8 else []


@dataclass
class Trace:
    turn: int = 0
    tools: list[str] = field(default_factory=list)

    def emit(self, event, **fields):
        if event == "tool_requested":
            self.tools.append(fields["name"])


async def run_turn(goal, *, service, plan, consult, respond, trace):
    """Service resolution precedes planning. Tool names never come from user/model text."""
    tools = {"service": service, "plan": plan, "consult": consult, "respond": respond}
    max_bytes = CHAT_CAPS["bytes"]
    steps = chat_steps(goal, {"turns": 4, "calls": 3, "bytes": max_bytes}, [], trace)
    result = None
    selected = "service"
    try:
        request = next(steps)
        while True:
            kind, first, _ = request
            if kind == "decide":
                if result is None:
                    value = {"type": "call_tool", "name": selected, "args": {}}
                else:
                    # Keep the typed host envelope (including task IDs) outside the model.
                    text = (result.reply or "").strip() or "我在。"
                    encoded = text.encode("utf-8")
                    if len(encoded) > max_bytes:
                        text = (
                            encoded[: max_bytes - 3].decode("utf-8", errors="ignore")
                            + "…"
                        )
                    value = {"type": "finish", "text": text}
            else:
                if first != selected or first not in tools or first in trace.tools[:-1]:
                    raise TaskError("invalid_action", "不允许重复执行宿主动作")
                outcome = await tools[first]()
                if first == "plan":
                    selected = "consult" if outcome else "respond"
                elif first == "service" and outcome is None:
                    selected = "plan"
                else:
                    result = outcome
                value = {"ok": True, "text": selected if result is None else "done"}
            try:
                request = steps.send(value)
            except StopIteration as done:
                result.reply = done.value
                return result
    finally:
        steps.close()


def reflect(rows: list[dict], *, expired: bool, remaining: int) -> dict | None:
    """Replan a single missing specialty, or ask the original author for support."""
    if expired or remaining < 1 or any(row.get("round", 1) > 1 for row in rows):
        return None
    for row in rows:
        if row["state"] in {"failed", "empty", "timeout", "unsent"} and not row.get(
            "named"
        ):
            return {"mode": "replace", "source": row["id"], "focus": row["focus"]}
    for row in rows:
        if row["state"] == "incomplete":
            return {"mode": "clarify", "source": row["id"], "focus": row["focus"]}
    return None


def assign_specialties(matches: list[list[dict]]) -> list[dict]:
    """Prefer the most constrained parts first. Replicas are not extra experts."""
    selected, seen, duties = [], set(), set()
    for candidates in sorted(matches, key=len):
        for item in candidates:
            identity = item["agent_id"].casefold()
            duty = (item["does"] or item["name"]).strip().casefold()
            if identity in seen or duty in duties:
                continue
            selected.append(item)
            seen.add(identity)
            duties.add(duty)
            break
        if len(selected) == MAX_EXPERTS:
            break
    return selected


def conflicting_verdicts(opinions: list[dict]) -> bool:
    """Only flag directly opposed recommendations for the same stated action."""
    stances = {}
    for item in opinions:
        match = re.match(
            r"^(?:结论[：:]\s*)?(不?)(建议|支持|同意)([^，,；;。\n]{2,40})(?:[，,；;。\n]|$)",
            item["text"].strip(),
        )
        if match:
            key = match[3].strip()
            negative = bool(match[1])
            if key in stances and stances[key] != negative:
                return True
            stances[key] = negative
    return False
