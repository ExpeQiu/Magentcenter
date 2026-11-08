"""L1 召回按本体对齐概念，并排除当前世界之外或已失效的笔记。"""

from app.core.wiki_files import list_wiki_hits, search_wiki_hits


def test_l1_aligns_person_and_keeps_constraint(tmp_path, monkeypatch):
    root = tmp_path / "wiki"
    (root / "preferences").mkdir(parents=True)
    (root / "preferences" / "identity.md").write_text("# 主人身份与家庭配置\n\n宁波。\n", encoding="utf-8")
    (root / "preferences" / "job.md").write_text("# 主人职业信息\n\n当前职业。\n", encoding="utf-8")
    (root / "preferences" / "rule.md").write_text("# 主人执行风格五条铁律\n\n先写结论。\n", encoding="utf-8")
    monkeypatch.setattr("app.core.wiki_files.wiki_dir", lambda: str(root))

    hits = list_wiki_hits(layers=["L1"], limit=20)
    assert len(hits) == 1
    hit = hits[0]
    assert hit.title == "主人"
    assert "宁波" in hit.snippet
    assert "铁律" in hit.snippet
    titles = [item["title"] for item in hit.payload["ontology"]["members"]]
    assert "主人职业信息" in titles
    assert hit.payload["ontology"]["concept"] == "person"
    assert any(item["type"] == "关联" for item in hit.payload["ontology"]["relations"])


def test_l1_boundary_moves_logs_and_drops_superseded(tmp_path, monkeypatch):
    root = tmp_path / "wiki"
    (root / "memory").mkdir(parents=True)
    (root / "semantic").mkdir()
    (root / "memory" / "wake.md").write_text("# 2026-10-20 起床提醒执行日志\n\n已推送。\n", encoding="utf-8")
    (root / "semantic" / "old.md").write_text(
        "---\nstatus: superseded\nvalid_until: 2026-09-24T09:15:00+08:00\n---\n# Hermes 记忆体系架构图\n\n旧图。\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.core.wiki_files.wiki_dir", lambda: str(root))

    listed = list_wiki_hits(limit=20)
    assert all(hit.layer != "L1" for hit in listed)
    assert any(hit.layer == "notes" and "执行日志" in hit.title for hit in listed)
    assert all("架构图" not in hit.title for hit in listed)

    found = search_wiki_hits("架构图", ["架构图"], limit=10)
    assert found == []


def test_wiki_keyword_score_prefers_l2(tmp_path, monkeypatch):
    from app.core.knowledge import query_tokens

    root = tmp_path / "wiki"
    (root / "semantic").mkdir(parents=True)
    (root / "decisions").mkdir()
    (root / "semantic" / "fact.md").write_text("# 灰度发布\n\n灰度发布已记录。\n", encoding="utf-8")
    (root / "decisions" / "call.md").write_text("# 灰度发布\n\n灰度发布先小流量。\n", encoding="utf-8")
    monkeypatch.setattr("app.core.wiki_files.wiki_dir", lambda: str(root))

    hits = search_wiki_hits("灰度发布", query_tokens("灰度发布"), limit=5)
    assert hits
    assert hits[0].layer == "L2"
    assert hits[0].score > hits[1].score
