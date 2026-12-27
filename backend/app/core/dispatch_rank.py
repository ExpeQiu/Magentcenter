"""按小队和职责把派发名册收成短名单，并校正模型选错的 main。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.paths import data_dir

logger = logging.getLogger(__name__)

SHORTLIST_LIMIT = 8
_ESCALATION = ("升级", "阻塞", "跨团队", "跨队", "千岛湖", "指挥")
_AVOID_MARKS = ("不负责", "不要", "禁止", "别派")
_STOP = {
    "一下",
    "这个",
    "那个",
    "我们",
    "你们",
    "可以",
    "什么",
    "怎么",
    "一个",
    "没有",
    "以及",
    "或者",
}
_HAN = re.compile(r"[\u4e00-\u9fff]{2,}")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,}")
_SPLIT = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9_-]+")
_DUTY_LINE = ("职责", "Role", "Title", "负责", "团队", "定位", "Name")
_TEMPLATE = ("pick something", "fill this", "who am i", "your workspace")


def outcomes_path() -> Path:
    return data_dir() / "dispatch-outcomes.jsonl"


def split_when(text: str) -> tuple[str, str]:
    does: list[str] = []
    avoids: list[str] = []
    for part in re.split(r"[\n;；。]+", text or ""):
        line = part.strip()
        if not line:
            continue
        if any(mark in line for mark in _AVOID_MARKS):
            avoids.append(line)
        else:
            does.append(line)
    return " ".join(does), " ".join(avoids)


def content_tokens(text: str) -> set[str]:
    found: set[str] = set()
    for piece in _SPLIT.split(text or ""):
        piece = piece.strip()
        if 2 <= len(piece) <= 12 and piece.lower() not in _STOP and piece not in _STOP:
            found.add(piece.lower())
    return found


def user_tokens(text: str) -> set[str]:
    found = content_tokens(text)
    for run in _HAN.findall(text or ""):
        for index in range(len(run) - 1):
            gram = run[index : index + 2]
            if gram not in _STOP:
                found.add(gram)
        if 3 <= len(run) <= 8:
            found.add(run)
    for word in _WORD.findall(text or ""):
        found.add(word.lower())
    return found


def _named(text: str, entry: dict[str, Any]) -> bool:
    raw = (text or "").lower()
    for key in ("name", "agent_id"):
        label = str(entry.get(key) or "").strip()
        if len(label) >= 2 and label.lower() in raw:
            return True
    return False


def _bare_main(entry: dict[str, Any]) -> bool:
    return str(entry.get("kind") or "") == "main" or str(entry.get("agent_id") or "") == "main"


def _escalation(text: str) -> bool:
    return any(word in (text or "") for word in _ESCALATION)


def _squad_index(squads: list[Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for squad in squads:
        if isinstance(squad, dict):
            squad_id = str(squad.get("id") or "")
            name = str(squad.get("name") or "")
            leader = str(squad.get("leader") or "")
            members = list(squad.get("members") or [])
            description = str(squad.get("description") or "")
        else:
            squad_id = str(getattr(squad, "id", "") or "")
            name = str(getattr(squad, "name", "") or "")
            leader = str(getattr(squad, "leader", "") or "")
            members = list(getattr(squad, "members", []) or [])
            description = str(getattr(squad, "description", "") or "")
        info = {
            "squad_id": squad_id,
            "squad_name": name,
            "leader": leader,
            "description": description,
            "tokens": content_tokens(f"{name} {description}"),
        }
        for member in members:
            key = str(member or "").strip()
            if key and key not in index:
                index[key] = info
    return index


def _memory_adjust(text: str, agent_id: str, path: Path | None) -> int:
    if path is None or not path.is_file():
        return 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-200:]
    except OSError:
        return 0
    needles = {token for token in user_tokens(text) if len(token) >= 2}
    delta = 0
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        previous = user_tokens(str(row.get("text") or ""))
        if not (needles & previous):
            continue
        if str(row.get("agent_id") or "") == agent_id:
            delta += 2
        if str(row.get("rewritten_from") or "") == agent_id:
            delta -= 3
    return delta


def excerpt_identity(text: str) -> str:
    lines: list[str] = []
    for line in (text or "").splitlines():
        lowered = line.lower()
        if any(mark in lowered for mark in _TEMPLATE):
            continue
        stripped = line.strip(" -*#|>")
        if not stripped or not any(mark in stripped for mark in _DUTY_LINE):
            continue
        lines.append(stripped)
    return " ".join(lines)[:400]


_duty_cache: dict[tuple[str, str], str] = {}


def load_duty_text(entry: dict[str, Any]) -> str:
    runtime = str(entry.get("runtime") or "")
    agent_id = str(entry.get("agent_id") or "")
    if not runtime or not agent_id:
        return ""
    cached = _duty_cache.get((runtime, agent_id))
    if cached is not None:
        return cached
    try:
        from app.core.ant import charter_workspace

        root = charter_workspace(runtime, agent_id)
    except Exception:
        logger.info("dispatch duty skipped runtime=%s agent=%s", runtime, agent_id)
        return ""
    if root is None:
        _duty_cache[(runtime, agent_id)] = ""
        return ""
    identity = root / "IDENTITY.md"
    if identity.is_file():
        try:
            excerpt = excerpt_identity(identity.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            excerpt = ""
        if excerpt:
            _duty_cache[(runtime, agent_id)] = excerpt
            return excerpt
    _duty_cache[(runtime, agent_id)] = ""
    return ""


def prepare_shortlist(
    text: str,
    roster: list[dict[str, Any]],
    *,
    squads: list[Any] | None = None,
    outcomes_path: Path | None = None,
    duty_loader=None,
    limit: int = SHORTLIST_LIMIT,
    explicit_names: frozenset[str] = frozenset(),
    review: bool = False,
) -> list[dict[str, Any]]:
    """只留下职责或小队对得上的候选。对不上时返回空名单，不退回 main。"""
    if squads is None:
        from app.core.squads import load_squads

        squads = load_squads()
    loader = duty_loader if duty_loader is not None else load_duty_text
    index = _squad_index(list(squads or []))
    query = user_tokens(text)
    squad_hits: dict[str, set[str]] = {}
    for info in index.values():
        hit = query & set(info["tokens"])
        if hit:
            squad_hits[info["squad_id"]] = hit
    ranked: list[dict[str, Any]] = []
    for entry in roster:
        agent_id = str(entry.get("agent_id") or "")
        squad = index.get(agent_id) or {}
        reported = str(entry.get("duty") or entry.get("does") or "")
        noted = str(entry.get("when") or "")
        does, avoids = split_when(f"{reported}\n{noted}".strip())
        if not does:
            loaded, extra_avoids = split_when(str(loader(entry) or ""))
            does = loaded
            if extra_avoids:
                avoids = f"{avoids} {extra_avoids}".strip()
        does_tokens = content_tokens(does) | content_tokens(str(entry.get("name") or ""))
        avoid_tokens = content_tokens(avoids)
        if review:
            does_tokens.update(user_tokens(does))
            avoid_tokens.update(user_tokens(re.sub(r"不负责|不要|禁止|别派", " ", avoids)))
        duty_hits = [
            token
            for token in query
            if token in does_tokens
            or (len(token) >= 3 and token in does)
            or (
                len(token) == 2
                and any(token in item and len(item) <= 6 for item in does_tokens)
            )
        ]
        avoid_hits = [token for token in query if token in avoid_tokens or (len(token) >= 3 and token in avoids)]
        named = (
            agent_id.casefold() in explicit_names or str(entry.get("name") or "").casefold() in explicit_names
            if explicit_names else _named(text, entry)
        )
        score = 0
        why: list[str] = []
        if duty_hits and not avoid_hits:
            score += 2 * len(set(duty_hits))
            why.append("职责:" + "、".join(sorted(set(duty_hits))[:4]))
        if avoid_hits:
            score -= 4
            why.append("不负责")
        if named:
            score += 5
            why.append("点名")
        squad_id = str(squad.get("squad_id") or "")
        overlap = squad_hits.get(squad_id) or set()
        if overlap and (overlap & does_tokens or (str(squad.get("squad_name") or "") in (text or "") and squad.get("leader") == agent_id)):
            if squad_id != "command" or _escalation(text) or named:
                score += 3
                why.append(str(squad.get("squad_name") or "小队"))
        score += _memory_adjust(text, agent_id, outcomes_path)
        if _bare_main(entry) and not named and not _escalation(text) and not duty_hits:
            continue
        if score <= 0:
            continue
        ranked.append(
            {
                **entry,
                "does": does,
                "avoids": avoids,
                "squad_id": squad_id,
                "squad_name": str(squad.get("squad_name") or ""),
                "score": score,
                "duty_match": bool(duty_hits),
                "avoid_match": bool(avoid_hits),
                "why": "；".join(why),
            }
        )
    ranked.sort(key=lambda item: (-int(item["score"]), int(item.get("priority") or 5), str(item.get("name") or "")))
    short = ranked[:limit]
    logger.info(
        "dispatch shortlist query_tokens=%d roster=%d kept=%d top=%s",
        len(query),
        len(roster),
        len(short),
        short[0]["agent_id"] if short else "-",
    )
    return short


def _key(entry: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(entry.get("node_id") or ""),
        str(entry.get("runtime") or ""),
        str(entry.get("agent_id") or ""),
    )


def prefer_sub(chosen: dict[str, Any], shortlist: list[dict[str, Any]], text: str) -> dict[str, Any]:
    """用户没点名 main，而同机有对得上的子角色时，改派给分更高的子角色。"""
    if not _bare_main(chosen) or _named(text, chosen):
        return chosen
    subs = [
        item
        for item in shortlist
        if item.get("node_id") == chosen.get("node_id")
        and not _bare_main(item)
        and int(item.get("score") or 0) > 0
    ]
    if not subs:
        return chosen
    best = max(subs, key=lambda item: (int(item.get("score") or 0), -int(item.get("priority") or 5)))
    if int(best.get("score") or 0) >= int(chosen.get("score") or 0):
        return best
    return chosen


def resolve_choice(
    *,
    node_id: str,
    runtime: str,
    agent_id: str,
    roster: list[dict[str, Any]],
    shortlist: list[dict[str, Any]],
    text: str,
) -> tuple[dict[str, Any] | None, str]:
    """missing：不在名册。unmatched：在名册里但没有任何职责候选。rewritten：改到短名单。"""
    hit = None
    for item in roster:
        if _key(item) == (node_id, runtime, agent_id):
            hit = item
            break
    if hit is None:
        return None, "missing"
    ranked = {_key(item): item for item in shortlist}
    chosen = ranked.get(_key(hit))
    if chosen is not None:
        switched = prefer_sub(chosen, shortlist, text)
        status = "kept" if _key(switched) == _key(chosen) else "rewritten"
        return switched, status
    if _named(text, hit):
        return hit, "kept"
    if shortlist:
        top = prefer_sub(shortlist[0], shortlist, text)
        return top, "rewritten"
    return None, "unmatched"


def record_outcome(
    *,
    text: str,
    agent_id: str,
    rewritten_from: str = "",
    squad_id: str = "",
    path: Path | None = None,
) -> None:
    target = path or outcomes_path()
    row = {
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "text": (text or "").strip()[:80],
        "agent_id": agent_id,
        "rewritten_from": rewritten_from,
        "squad_id": squad_id,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        logger.info("dispatch outcome skipped agent=%s", agent_id)
        return
    logger.info(
        "dispatch outcome agent=%s rewritten_from=%s squad=%s",
        agent_id or "-",
        rewritten_from or "-",
        squad_id or "-",
    )
