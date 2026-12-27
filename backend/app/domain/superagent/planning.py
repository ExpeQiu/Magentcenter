"""Eligible specialist selection and factual, workspace-local reliability."""

from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select

from app.CMharness.cmharness.kernel import assign_specialties
from app.core.dispatch_rank import prepare_shortlist, user_tokens
from app.core.fleet import dispatch_capacity_key
from app.models.db import ExpertOutcomeRecord, get_session_factory

_GENERIC = set(
    "帮我 请你 调研 分析 评估 检查 方案 制定 提出 设计 需要 对比 研究 给出 计划 如何 生成 编写 提供 完成 以及 建议 专家 负责 实现".split()
)


async def with_experience(roster: list[dict], workspace_id: str) -> list[dict]:
    """Smooth sparse evidence. Never override eligibility, fit or Ant priority."""
    async with get_session_factory()() as session:
        outcomes = (
            await session.scalars(
                select(ExpertOutcomeRecord)
                .where(ExpertOutcomeRecord.workspace_id == workspace_id)
                .order_by(ExpertOutcomeRecord.created_at.desc())
                .limit(500)
            )
        ).all()
    stats = defaultdict(list)
    for row in outcomes:
        scores = stats[(row.runtime, row.agent_id)]
        if len(scores) < 20:
            scores.append(int(row.state == "usable"))
    ranked = []
    for item in roster:
        scores = stats[item["runtime"], item["agent_id"]]
        ranked.append(
            dict(
                item,
                reliability=(1 + sum(scores)) / (2 + len(scores)),
                samples=len(scores),
            )
        )
    return ranked


def rank(item):
    return (
        -item["score"],
        item.get("priority", 5),
        -item.get("reliability", 0.5),
        dispatch_capacity_key(item.get("dispatch_node") or {}),
    )


def specialists(topic, parts, roster, *, excluded=()):
    """Match distinct deliverables to distinct roles. Prefer scarce skills first."""
    available = prepare_shortlist(topic, roster, limit=len(roster), review=True)
    matches = []
    for part in parts:
        signals = user_tokens(part) - _GENERIC
        hits = []
        for item in available:
            if item["avoid_match"] or item["agent_id"].casefold() in excluded:
                continue
            duty = user_tokens(item["does"] + " " + item["name"])
            overlap = signals & duty
            if overlap:
                hits.append(dict(item, focus=part, score=len(overlap)))
        if hits:
            matches.append(sorted(hits, key=rank))
    return assign_specialties(matches)
