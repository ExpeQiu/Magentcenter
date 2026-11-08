"""云端知识库合并：较新的卡片和 Markdown 覆盖较旧的，删除用墓碑传播，拒绝越出目录的路径。"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("AI_MOCK_MODE", "true")

from app.core import knowledge_sync
from app.models.db import KnowledgeRecord, create_tables, get_session_factory, init_db


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTCENTER_DATA_DIR", str(tmp_path))
    init_db(f"sqlite+aiosqlite:///{tmp_path}/knowledge.db")
    return tmp_path


def _entry(entry_id: str, title: str, updated: datetime) -> dict:
    return {
        "id": entry_id,
        "kind": "shared_fact",
        "layer": "L1",
        "facet": "semantic",
        "source_type": "manual",
        "source_id": f"manual:{entry_id}",
        "title": title,
        "content": title,
        "status": "active",
        "tags_json": "[]",
        "payload_json": "{}",
        "created_at": updated.isoformat() + "Z",
        "updated_at": updated.isoformat() + "Z",
    }


def test_newer_entry_wins_and_tombstone_removes_it(db):
    async def scenario():
        await create_tables()
        older = datetime.utcnow() - timedelta(hours=2)
        newer = datetime.utcnow() - timedelta(minutes=5)
        await knowledge_sync.apply_entries([_entry("k1", "旧标题", older)])
        await knowledge_sync.apply_entries([_entry("k1", "新标题", newer)])
        await knowledge_sync.apply_entries([_entry("k1", "更旧", older)])
        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(KnowledgeRecord, "k1")
            assert row is not None
            assert row.title == "新标题"
        await knowledge_sync.apply_tombstones(
            [{"id": "k1", "deleted_at": datetime.utcnow().isoformat() + "Z"}]
        )
        async with factory() as session:
            assert await session.get(KnowledgeRecord, "k1") is None

    asyncio.run(scenario())


def test_wiki_sync_rejects_escape_and_keeps_newer_file(db, tmp_path):
    root = tmp_path / "personalwiki"
    root.mkdir()
    kept = root / "decisions" / "keep.md"
    kept.parent.mkdir()
    kept.write_text("本地较新", encoding="utf-8")
    future = datetime.utcnow().timestamp() + 3600
    os.utime(kept, (future, future))
    written = knowledge_sync.apply_files(
        root,
        [
            {"path": "../secret.md", "mtime": future + 10, "content": "nope"},
            {"path": "decisions/keep.md", "mtime": 10, "content": "云端较旧"},
            {"path": "profile/me.md", "mtime": 20, "content": "# 我"},
        ],
    )
    assert written == 1
    assert not (tmp_path / "secret.md").exists()
    assert kept.read_text(encoding="utf-8") == "本地较新"
    assert (root / "profile" / "me.md").read_text(encoding="utf-8") == "# 我"


def test_deleted_markdown_tombstone_blocks_older_copy(db, tmp_path, monkeypatch):
    root = tmp_path / "personalwiki"
    note = root / "profile" / "me.md"
    note.parent.mkdir(parents=True)
    note.write_text("第一版", encoding="utf-8")
    os.utime(note, (100, 100))
    monkeypatch.setattr(knowledge_sync, "wiki_root", lambda: root)

    async def scenario():
        await create_tables()
        first = await knowledge_sync.snapshot()
        assert any(item["path"] == "profile/me.md" for item in first["files"])
        note.unlink()
        second = await knowledge_sync.snapshot()
        assert second["file_tombstones"]
        other = tmp_path / "other"
        other.mkdir()
        revived = other / "profile" / "me.md"
        revived.parent.mkdir(parents=True)
        revived.write_text("另一端还留着", encoding="utf-8")
        os.utime(revived, (100, 100))
        removed = knowledge_sync.apply_file_tombstones(other, second["file_tombstones"])
        assert removed == 1
        assert not revived.exists()
        written = knowledge_sync.apply_files(
            other,
            [{"path": "profile/me.md", "mtime": 100, "content": "旧副本"}],
        )
        assert written == 0
        assert not (other / "profile" / "me.md").exists()
        rewritten_at = __import__("time").time() + 60
        written = knowledge_sync.apply_files(
            other,
            [{"path": "profile/me.md", "mtime": rewritten_at, "content": "删后重写"}],
        )
        assert written == 1
        assert (other / "profile" / "me.md").read_text(encoding="utf-8") == "删后重写"

    asyncio.run(scenario())


def test_missing_wiki_root_does_not_record_deletions(db, tmp_path, monkeypatch):
    root = tmp_path / "missing-wiki"
    monkeypatch.setattr(knowledge_sync, "wiki_root", lambda: root)
    knowledge_sync._save_manifest(["profile/me.md"])

    async def scenario():
        await create_tables()
        snap = await knowledge_sync.snapshot()
        assert snap["files"] == []
        assert snap["file_tombstones"] == []
        assert knowledge_sync.load_manifest() == ["profile/me.md"]

    asyncio.run(scenario())


def test_node_can_sync_knowledge_but_not_mine_the_vault():
    from app.core.access import Principal, path_allowed

    node = Principal(kind="node", node_id="mac")
    assert path_allowed(node, "POST", "/api/knowledge/sync")
    assert path_allowed(node, "GET", "/api/knowledge/search")
    assert path_allowed(node, "GET", "/api/knowledge/entries/wiki:profile/me.md")
    assert path_allowed(node, "DELETE", "/api/knowledge/entries/k1")
    assert path_allowed(node, "POST", "/api/knowledge/backfill") is False
    assert path_allowed(node, "POST", "/api/knowledge/mine-vault") is False
    assert path_allowed(Principal(kind="device", node_id="mic"), "POST", "/api/knowledge/sync") is False
