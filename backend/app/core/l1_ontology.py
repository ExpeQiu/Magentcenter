"""L1 本体：把「使用者及其当前世界」的含义说清楚。

四步：统一概念、定义关系、规定边界、设置约束。
Markdown 仍是原文；这里只在召回时给出形式化说明。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DOMAIN = "使用者及其当前世界"

# 不同称谓对齐到同一对象。
CONCEPTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("person", "主人", ("主人身份", "主人职业", "主人家庭", "家庭配置", "职业信息", "职业全貌", "执行风格")),
    ("residence", "住所", ("家庭地址", "三地家庭", "三地", "住所")),
    ("family", "家庭", ("儿子", "兴趣班", "家庭")),
    ("schedule", "日程", ("时间规划", "每日时间", "日程")),
)

RELATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "person": (("从属", "当前职业"), ("关联", "住所")),
    "residence": (("关联", "主人"),),
    "family": (("包含", "成员"),),
    "schedule": (("从属", "家庭"),),
}

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)
_STATUS = re.compile(r"(?m)^status:\s*[\"']?([A-Za-z_]+)")
_UNTIL = re.compile(r"(?m)^valid_until:\s*[\"']?([^\"'\n]+)")
_CONSTRAINT = ("铁律", "契约", "必须", "优先", "规则", "强制")
_LOG = ("执行日志", "执行记录", "推报", "提醒")
_JUDGMENT = ("架构", "方法论", "防御")
_OUTSIDE = {"proposals", "agents", "docs"}
_STALE = {"superseded", "draft", "archived"}


def _frontmatter(text: str) -> str:
    match = _FRONTMATTER.search(text or "")
    return match.group(1) if match else ""


def _status(text: str) -> str:
    found = _STATUS.search(_frontmatter(text))
    return (found.group(1).strip().lower() if found else "active") or "active"


def _expired(text: str, now: datetime | None = None) -> bool:
    found = _UNTIL.search(_frontmatter(text))
    if not found:
        return False
    raw = found.group(1).strip()
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        logger.info("l1 ontology ignore bad valid_until value=%s", raw[:40])
        return False
    current = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp <= current


def align_concept(title: str) -> tuple[str, str]:
    text = title or ""
    for concept_id, label, aliases in CONCEPTS:
        if any(alias in text for alias in aliases):
            return concept_id, label
    return "", ""


def boundary(rel: Path, title: str, layer: str) -> tuple[str, str, str] | None:
    """当前世界之外的材料改去它本来的层。已在 L2/L3/notes 的不动。"""
    if layer != "L1":
        return None
    top = rel.parts[0] if rel.parts else ""
    if top == "insights" or any(word in title for word in _JUDGMENT):
        return "L2", "patterns", "判断不属于使用者的当前世界"
    if top in _OUTSIDE or any(word in title for word in _LOG):
        return "notes", "notes", "执行记录和库外材料不进入当前世界"
    return None


def describe(rel: Path, title: str, text: str, layer: str, facet: str) -> dict[str, Any]:
    moved = boundary(rel, title, layer)
    use_layer, use_facet = layer, facet
    scope = DOMAIN
    if moved:
        use_layer, use_facet, scope = moved
    concept, label = ("", "")
    if use_layer == "L1":
        concept, label = align_concept(title)
    status = _status(text)
    current = status not in _STALE and not _expired(text)
    role = "constraint" if concept and any(word in title for word in _CONSTRAINT) else "concept"
    relations = [{"type": kind, "target": target} for kind, target in RELATIONS.get(concept, ())]
    if role == "constraint" and label:
        relations = [{"type": "约束", "target": label}]
    return {
        "domain": DOMAIN if use_layer == "L1" else "",
        "concept": concept,
        "label": label,
        "role": role if concept else "",
        "relations": relations,
        "boundary": scope,
        "status": status,
        "current": current,
        "layer": use_layer,
        "facet": use_facet,
    }


def consolidate(hits: list[Any]) -> list[Any]:
    """同一概念的现行笔记合成一条；过期约束不参与召回。"""
    grouped: dict[str, list[Any]] = {}
    rest: list[Any] = []
    dropped = 0
    for hit in hits:
        onto = (hit.payload or {}).get("ontology") or {}
        if not onto.get("current", True):
            dropped += 1
            logger.info("l1 ontology drop stale id=%s status=%s", hit.id, onto.get("status") or "-")
            continue
        if hit.layer != "L1":
            rest.append(hit)
            continue
        concept = str(onto.get("concept") or "")
        if not concept:
            rest.append(hit)
            continue
        grouped.setdefault(concept, []).append(hit)
    merged = [_merge(concept, group) for concept, group in grouped.items()]
    if merged or dropped:
        logger.info("l1 ontology concepts=%d dropped=%d loose=%d", len(merged), dropped, len(rest))
    return rest + merged


def _merge(concept: str, group: list[Any]) -> Any:
    facts = [hit for hit in group if (hit.payload.get("ontology") or {}).get("role") != "constraint"]
    rules = [hit for hit in group if (hit.payload.get("ontology") or {}).get("role") == "constraint"]
    primary = facts[0] if facts else group[0]
    onto = dict(primary.payload.get("ontology") or {})
    label = str(onto.get("label") or concept)
    rule_names = [hit.title for hit in rules if hit.title]
    relations = onto.get("relations") or []
    relation_text = "、".join(f"{item['type']}{item['target']}" for item in relations if item.get("type"))
    members = []
    for hit in group:
        role = (hit.payload.get("ontology") or {}).get("role") or "concept"
        members.append(
            {
                "id": hit.id,
                "title": hit.title or "",
                "role": role,
                "fact": (hit.snippet or "").strip(),
            }
        )
    fact_text = (primary.snippet or "").strip().rstrip("。")
    tail = []
    if relation_text:
        tail.append(f"关系：{relation_text}")
    if rule_names:
        tail.append(f"约束：{'、'.join(rule_names)}")
    spoken = fact_text
    if tail:
        spoken = f"{fact_text}。{'。'.join(tail)}" if fact_text else "。".join(tail)
    primary.title = label
    primary.snippet = spoken[:280]
    primary.score = max(float(hit.score or 0) for hit in group)
    onto["members"] = members
    onto["constraints"] = rule_names
    primary.payload = {**primary.payload, "ontology": onto, "summary": fact_text[:280]}
    logger.info("l1 ontology align concept=%s members=%d constraints=%d", concept, len(group), len(rule_names))
    return primary
