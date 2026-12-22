"""超级AI 会话：JSON 热缓存 + conversations 表持久化（重启可续）。"""

from __future__ import annotations

import json
import logging

from app.core.knowledge import redact_secrets
from app.paths import data_dir

logger = logging.getLogger(__name__)

_LIMIT = 8
_TEXT = 500


def session_path():
    return data_dir() / "super_ai_sessions.json"


def pending_path():
    return data_dir() / "super_ai_pending.json"


def _load() -> dict[str, list[dict[str, str]]]:
    path = session_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("super_ai session unreadable err=%s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for key, rows in data.items():
        if not isinstance(key, str) or not isinstance(rows, list):
            continue
        cleaned = []
        for row in rows[-_LIMIT:]:
            if not isinstance(row, dict):
                continue
            role = row.get("role") if row.get("role") in ("user", "assistant") else "user"
            text = str(row.get("text") or "").strip()
            if text:
                cleaned.append({"role": role, "text": text})
        if cleaned:
            out[key] = cleaned
    return out


def _save(data: dict[str, list[dict[str, str]]]) -> None:
    path = session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _clip(text: str) -> str:
    text = redact_secrets(" ".join((text or "").split()))
    if len(text) <= _TEXT:
        return text
    return text[: _TEXT - 1] + "…"


async def recent(session_id: str) -> list[dict[str, str]]:
    key = (session_id or "").strip()
    if not key:
        return []
    try:
        from app.core.work_items import list_conversation_messages

        rows = await list_conversation_messages(key, limit=_LIMIT, latest=True)
        if rows:
            return [{"role": r["role"], "text": r["content"]} for r in rows if r.get("content")][-_LIMIT:]
    except Exception:
        logger.exception("super_ai session db load failed session=%s", key[:12])
    return list(_load().get(key) or [])


async def remember(session_id: str, user_text: str, reply: str, task_id: str = "") -> None:
    key = (session_id or "").strip()
    if not key:
        return
    data = _load()
    rows = list(data.get(key) or [])
    user = _clip(user_text)
    answer = _clip(reply)
    bound = (task_id or "").strip()
    if user:
        rows.append({"role": "user", "text": user})
    if answer:
        item = {"role": "assistant", "text": answer}
        if bound:
            item["task_id"] = bound
        rows.append(item)
    data[key] = rows[-_LIMIT:]
    if len(data) > 40:
        for old in list(data)[:-40]:
            data.pop(old, None)
    _save(data)
    try:
        from app.core.work_items import append_message, ensure_conversation

        await ensure_conversation(key, title="超级AI")
        if user:
            await append_message(key, role="user", content=user, channel="super-ai")
        if answer:
            await append_message(
                key,
                role="assistant",
                content=answer,
                channel="super-ai",
                task_id=bound,
            )
    except Exception:
        logger.exception("super_ai conversation persist failed session=%s", key[:12])
    logger.info("super_ai session session=%s messages=%d", key[:12], len(data[key]))


async def last_task_id(session_id: str) -> str:
    key = (session_id or "").strip()
    if not key:
        return ""
    try:
        from app.core.work_items import list_conversation_messages

        rows = await list_conversation_messages(key, limit=_LIMIT, latest=True)
        for row in reversed(rows):
            task_id = str(row.get("task_id") or "").strip()
            if task_id:
                return task_id
    except Exception:
        logger.exception("super_ai last task db load failed session=%s", key[:12])
    for row in reversed(_load().get(key) or []):
        task_id = str(row.get("task_id") or "").strip()
        if task_id:
            return task_id
    return ""


def _load_pending_map() -> dict[str, dict]:
    path = pending_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("super_ai pending unreadable err=%s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict] = {}
    for key, row in data.items():
        if isinstance(key, str) and isinstance(row, dict) and row.get("action"):
            out[key] = row
    return out


def _save_pending_map(data: dict[str, dict]) -> None:
    path = pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


async def load_pending(session_id: str) -> dict | None:
    key = (session_id or "").strip()
    if not key:
        return None
    row = _load_pending_map().get(key)
    return dict(row) if row else None


async def save_pending(session_id: str, pending: dict | None) -> None:
    key = (session_id or "").strip()
    if not key:
        return
    data = _load_pending_map()
    if pending:
        data[key] = pending
    else:
        data.pop(key, None)
    if len(data) > 40:
        for old in list(data)[:-40]:
            data.pop(old, None)
    _save_pending_map(data)
    logger.info("super_ai pending session=%s set=%s", key[:12], bool(pending))
