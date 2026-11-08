"""个人知识库以云端为准。其他端查询云端，并按更新时间双向同步卡片和 Markdown。"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.core.content_roots import wiki_dir
from app.models.db import KnowledgeRecord, get_session_factory
from app.paths import data_dir

logger = logging.getLogger(__name__)

MAX_FILES = 200
MAX_BYTES = 200_000
_SKIP_DIRS = {".git", "node_modules", ".obsidian", "__pycache__"}


def _tombstone_path() -> Path:
    return data_dir() / "knowledge_tombstones.json"


def load_tombstones() -> list[dict[str, str]]:
    path = _tombstone_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("knowledge tombstones unreadable err=%s", exc)
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        entry_id = str(item.get("id") or "")
        deleted_at = str(item.get("deleted_at") or "")
        if entry_id and deleted_at:
            out.append({"id": entry_id, "deleted_at": deleted_at})
    return out


def remember_tombstone(entry_id: str, deleted_at: str = "") -> None:
    entry_id = (entry_id or "").strip()
    if not entry_id:
        return
    stamp = deleted_at or datetime.utcnow().isoformat() + "Z"
    rows = [item for item in load_tombstones() if item["id"] != entry_id]
    rows.append({"id": entry_id, "deleted_at": stamp})
    path = _tombstone_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("knowledge tombstone id=%s at=%s", entry_id, stamp)


def remote_link() -> tuple[str, str] | None:
    """已绑定的远端云端。本机就是云端，或还没连上时，不转发。"""
    if get_settings().normalized_profile() == "cloud":
        return None
    from app.core.fleet import _read_link_file, is_self_cloud, link_token_path

    saved = _read_link_file()
    if str(saved.get("state") or "") != "ok":
        return None
    url = str(saved.get("cloud_url") or "").strip().rstrip("/")
    if not url or is_self_cloud(url):
        return None
    token_path = link_token_path()
    token = token_path.read_text(encoding="utf-8").strip() if token_path.is_file() else ""
    return url, token


def sync_label() -> str:
    if get_settings().normalized_profile() == "cloud":
        return "authority"
    if remote_link():
        return "linked"
    return "local"


def _parse_time(value: str | datetime | None) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = (value or "").strip().replace("Z", "")
    if not text:
        return datetime.min
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        return datetime.min


def _iso(value: datetime | None) -> str:
    if not value:
        return ""
    return value.isoformat() + "Z"


def entry_payload(rec: KnowledgeRecord) -> dict[str, Any]:
    return {
        "id": rec.id,
        "kind": rec.kind or "",
        "layer": rec.layer or "",
        "facet": rec.facet or "",
        "source_type": rec.source_type or "",
        "source_id": rec.source_id or "",
        "runtime": rec.runtime or "",
        "agent_id": rec.agent_id or "",
        "session_id": rec.session_id or "",
        "workspace_id": rec.workspace_id or "",
        "title": rec.title or "",
        "content": rec.content or "",
        "status": rec.status or "",
        "tags_json": rec.tags_json or "[]",
        "payload_json": rec.payload_json or "{}",
        "embedding_json": rec.embedding_json or "",
        "availability": rec.availability or "",
        "node_id": rec.node_id or "",
        "access_scope": rec.access_scope or "",
        "created_at": _iso(rec.created_at),
        "updated_at": _iso(rec.updated_at),
    }


async def dump_entries() -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(select(KnowledgeRecord))).scalars().all()
    return [entry_payload(row) for row in rows]


async def apply_entries(items: list[dict[str, Any]]) -> int:
    """较新的 updated_at 覆盖本地。返回写入条数。"""
    if not items:
        return 0
    written = 0
    factory = get_session_factory()
    async with factory() as session:
        for item in items:
            if not isinstance(item, dict):
                continue
            entry_id = str(item.get("id") or "").strip()
            if not entry_id:
                continue
            incoming_at = _parse_time(str(item.get("updated_at") or ""))
            existing = await session.get(KnowledgeRecord, entry_id)
            if existing and _parse_time(existing.updated_at) >= incoming_at:
                continue
            rec = existing or KnowledgeRecord(id=entry_id)
            rec.kind = str(item.get("kind") or rec.kind or "archive")
            rec.layer = str(item.get("layer") or "")
            rec.facet = str(item.get("facet") or "")
            rec.source_type = str(item.get("source_type") or "")
            rec.source_id = str(item.get("source_id") or "")
            rec.runtime = str(item.get("runtime") or "")
            rec.agent_id = str(item.get("agent_id") or "")
            rec.session_id = str(item.get("session_id") or "")
            rec.workspace_id = str(item.get("workspace_id") or "")
            rec.title = str(item.get("title") or "")[:256]
            rec.content = str(item.get("content") or "")
            rec.status = str(item.get("status") or "")
            rec.tags_json = str(item.get("tags_json") or "[]")
            rec.payload_json = str(item.get("payload_json") or "{}")
            rec.embedding_json = str(item.get("embedding_json") or "")
            rec.availability = str(item.get("availability") or "")
            rec.node_id = str(item.get("node_id") or "")
            rec.access_scope = str(item.get("access_scope") or "")
            created = _parse_time(str(item.get("created_at") or ""))
            rec.created_at = created if created != datetime.min else (rec.created_at or datetime.utcnow())
            rec.updated_at = incoming_at if incoming_at != datetime.min else datetime.utcnow()
            if existing is None:
                session.add(rec)
            written += 1
        await session.commit()
    if written:
        logger.info("knowledge entries applied count=%d", written)
    return written


async def apply_tombstones(items: list[dict[str, str]]) -> int:
    removed = 0
    factory = get_session_factory()
    async with factory() as session:
        for item in items:
            if not isinstance(item, dict):
                continue
            entry_id = str(item.get("id") or "")
            if not entry_id:
                continue
            deleted_at = _parse_time(str(item.get("deleted_at") or ""))
            rec = await session.get(KnowledgeRecord, entry_id)
            if rec and _parse_time(rec.updated_at) > deleted_at:
                continue
            if rec:
                await session.delete(rec)
                removed += 1
            remember_tombstone(entry_id, str(item.get("deleted_at") or ""))
        await session.commit()
    if removed:
        logger.info("knowledge tombstones applied removed=%d", removed)
    return removed


def safe_rel(rel: str) -> Path | None:
    text = (rel or "").strip().replace("\\", "/")
    if not text or text.startswith("/"):
        return None
    path = Path(text)
    if path.is_absolute() or ".." in path.parts:
        return None
    if path.suffix.lower() != ".md":
        return None
    return path


def collect_files(root: Path) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.md")):
        if any(part in _SKIP_DIRS or part.startswith(".") for part in path.parts):
            continue
        if len(files) >= MAX_FILES:
            logger.info("knowledge file sync capped root=%s max=%d", root, MAX_FILES)
            break
        try:
            if path.stat().st_size > MAX_BYTES:
                logger.info("knowledge file skip large path=%s", path)
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning("knowledge file read failed path=%s err=%s", path, exc)
            continue
        rel = path.relative_to(root).as_posix()
        files.append(
            {
                "path": rel,
                "mtime": path.stat().st_mtime,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "content": text,
            }
        )
    return files


def apply_files(root: Path, files: list[dict[str, Any]]) -> int:
    if not files:
        return 0
    root.mkdir(parents=True, exist_ok=True)
    written = 0
    for item in files:
        if not isinstance(item, dict):
            continue
        rel = safe_rel(str(item.get("path") or ""))
        if rel is None:
            logger.warning("knowledge file rejected path=%s", item.get("path"))
            continue
        dest = root / rel
        incoming_mtime = float(item.get("mtime") or 0)
        try:
            if dest.is_file() and dest.stat().st_mtime >= incoming_mtime:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(str(item.get("content") or ""), encoding="utf-8")
            if incoming_mtime > 0:
                os_utime(dest, incoming_mtime)
            written += 1
        except OSError as exc:
            logger.warning("knowledge file write failed path=%s err=%s", dest, exc)
    if written:
        logger.info("knowledge files applied root=%s count=%d", root, written)
    return written


def os_utime(path: Path, mtime: float) -> None:
    import os

    os.utime(path, (mtime, mtime))


async def cloud_json(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> Any | None:
    target = remote_link()
    if not target:
        return None
    url, token = target
    headers = {"X-Node-Token": token} if token else {}
    query = {key: value for key, value in (params or {}).items() if value is not None}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.request(
                method,
                url + path,
                params=query or None,
                json=body,
                headers=headers,
            )
    except Exception as exc:
        logger.warning("knowledge cloud query failed path=%s err=%s", path, exc)
        return None
    if resp.status_code >= 400:
        logger.warning(
            "knowledge cloud query status=%s path=%s body=%s",
            resp.status_code,
            path,
            resp.text[:200],
        )
        return None
    if not resp.content:
        return {}
    try:
        return resp.json()
    except json.JSONDecodeError:
        logger.warning("knowledge cloud query not json path=%s", path)
        return None


async def snapshot() -> dict[str, Any]:
    root = Path(wiki_dir()) if wiki_dir() else data_dir() / "personalwiki"
    return {
        "entries": await dump_entries(),
        "tombstones": load_tombstones(),
        "files": collect_files(root),
    }


async def accept_remote(payload: dict[str, Any]) -> dict[str, Any]:
    entries = payload.get("entries") if isinstance(payload.get("entries"), list) else []
    tombstones = payload.get("tombstones") if isinstance(payload.get("tombstones"), list) else []
    files = payload.get("files") if isinstance(payload.get("files"), list) else []
    applied_entries = await apply_entries(entries)
    applied_tombstones = await apply_tombstones(tombstones)
    root = Path(wiki_dir()) if wiki_dir() else data_dir() / "personalwiki"
    applied_files = apply_files(root, files)
    logger.info(
        "knowledge sync accept entries=%d tombstones=%d files=%d",
        applied_entries,
        applied_tombstones,
        applied_files,
    )
    current = await snapshot()
    current["applied"] = {
        "entries": applied_entries,
        "tombstones": applied_tombstones,
        "files": applied_files,
    }
    return current


async def sync_once() -> dict[str, Any]:
    target = remote_link()
    if not target:
        return {"status": sync_label()}
    url, token = target
    local = await snapshot()
    headers = {"X-Node-Token": token} if token else {}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url + "/api/knowledge/sync", json=local, headers=headers)
    except Exception as exc:
        logger.warning("knowledge sync failed cloud=%s err=%s", url, exc)
        return {"status": "offline", "error": str(exc)}
    if resp.status_code >= 400:
        logger.warning("knowledge sync status=%s cloud=%s", resp.status_code, url)
        return {"status": "error", "http_status": resp.status_code}
    try:
        remote = resp.json()
    except json.JSONDecodeError:
        return {"status": "error", "error": "not json"}
    if not isinstance(remote, dict):
        return {"status": "error", "error": "not object"}
    await apply_entries(remote.get("entries") or [])
    await apply_tombstones(remote.get("tombstones") or [])
    root = Path(wiki_dir()) if wiki_dir() else data_dir() / "personalwiki"
    apply_files(root, remote.get("files") or [])
    logger.info(
        "knowledge sync ok cloud=%s pushed_entries=%d pulled_entries=%d files=%d",
        url,
        len(local["entries"]),
        len(remote.get("entries") or []),
        len(remote.get("files") or []),
    )
    return {"status": "ok", "cloud": url}
