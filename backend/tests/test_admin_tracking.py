"""管理员实体、信源和候选发现测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from airadar.storage.db import session_scope
from airadar.storage.models import Entity, Item, ItemEntity
from tests.secure_payload import login


def _headers(client: TestClient, username="admin", password="admin-password-123"):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_admin_manages_entities_aliases_and_watch_rules(client: TestClient, admin_user):
    headers = _headers(client)
    payload = {
        "name": "Dify",
        "type": "workflow",
        "aliases": ["dify", "Dify AI"],
        "official_homepage": "https://dify.ai",
        "docs_url": "https://docs.dify.ai",
        "github_repo": "https://github.com/langgenius/dify",
        "watch_rules": [
            {
                "rule_type": "github_repo",
                "rule_value": "langgenius/dify",
                "poll_interval_seconds": 1800,
                "daily_search_budget": 10,
                "priority": 10,
            }
        ],
    }
    created = client.post("/api/v1/admin/entities", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    entity = created.json()
    assert entity["status"] == "active"
    assert entity["origin"] == "manual"
    assert entity["watch_rules"][0]["rule_value"] == "langgenius/dify"

    listed = client.get("/api/v1/admin/entities", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "Dify"
    paused = client.patch(
        f"/api/v1/admin/entities/{entity['id']}", headers=headers, json={"status": "paused", "aliases": ["dify"]}
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    ambiguous = client.post("/api/v1/admin/entities", headers=headers, json={"name": "T3", "type": "tool"})
    assert ambiguous.status_code == 409


def test_entity_merge_preserves_item_links(client: TestClient, admin_user, sample_item):
    headers = _headers(client)
    with session_scope() as db:
        source = Entity(type="tool", canonical_key="old-name", name="Old Name", status="active")
        target = Entity(type="tool", canonical_key="new-name", name="New Name", status="active")
        db.add_all([source, target])
        db.flush()
        db.add(ItemEntity(item_id=sample_item.id, entity_id=source.id, confidence=0.9))
        db.commit()
        source_id, target_id = source.id, target.id
    response = client.post(
        f"/api/v1/admin/entities/{source_id}/merge", headers=headers, json={"target_id": target_id}
    )
    assert response.status_code == 200, response.text
    with session_scope() as db:
        links = db.execute(select(ItemEntity)).scalars().all()
        assert len(links) == 1
        assert links[0].entity_id == target_id
        assert db.get(Entity, source_id).status == "rejected"


def test_admin_source_registry_and_permissions(client: TestClient, admin_user, normal_user):
    headers = _headers(client)
    created = client.post(
        "/api/v1/admin/sources",
        headers=headers,
        json={
            "name": "Dify Releases",
            "adapter_type": "github_repo",
            "url": "https://github.com/langgenius/dify/releases",
            "source_tier": "official",
            "default_primary_type": "workflow",
            "poll_interval_seconds": 1800,
            "enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    assert created.json()["last_sync_status"] == "never"
    disabled = client.patch(f"/api/v1/admin/sources/{source_id}", headers=headers, json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False

    _headers(client, "alice", "alice-password-123")
    assert client.get("/api/v1/admin/entities").status_code == 403
    assert client.get("/api/v1/admin/sources").status_code == 403


def test_manual_source_sync_uses_database_registry(client: TestClient, admin_user, monkeypatch):
    from airadar.providers.contracts import SearchResult

    class Search:
        async def search(self, request):
            return [SearchResult(title="Useful Agent v1.0.0 released", url="https://example.com/agent-v1", snippet="Docs and demo", provider="fake")]

    monkeypatch.setattr("airadar.resources.tracking.get_search_provider", lambda: Search())
    headers = _headers(client)
    created = client.post(
        "/api/v1/admin/sources",
        headers=headers,
        json={"name": "Agent search", "adapter_type": "search_query", "url": "useful agent release", "source_tier": "community"},
    )
    source_id = created.json()["id"]
    synced = client.post(f"/api/v1/admin/sources/{source_id}/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["last_item_count"] == 1
    assert synced.json()["last_sync_status"] == "succeeded"


def test_discovery_requires_evidence_and_admin_review(client: TestClient, admin_user):
    from airadar.resources.discovery import discover_candidates_from_item
    from airadar.storage.models import EntityCandidate

    with session_scope() as db:
        item = Item(
            title="NewAgent: a practical open source agent",
            url="https://github.com/example/newagent",
            canonical_url="https://github.com/example/newagent",
            summary="Includes documentation, demo and quickstart",
            source="github",
        )
        db.add(item)
        db.flush()
        candidates = discover_candidates_from_item(db, item)
        assert len(candidates) == 1
        candidate_id = candidates[0].id
        assert candidates[0].status == "pending"
        assert candidates[0].github_repo == item.url
        ambiguous = Item(
            title="T3 is trending",
            url="https://news.example.com/t3",
            canonical_url="https://news.example.com/t3",
            source="community",
        )
        db.add(ambiguous)
        db.flush()
        assert discover_candidates_from_item(db, ambiguous) == []
        assert db.execute(select(Entity).where(Entity.name == "NewAgent")).scalar_one_or_none() is None

    headers = _headers(client)
    listed = client.get("/api/v1/admin/discovery-candidates", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["evidence_links"]
    approved = client.post(
        f"/api/v1/admin/discovery-candidates/{candidate_id}/review",
        headers=headers,
        json={"action": "approve"},
    )
    assert approved.status_code == 200, approved.text
    with session_scope() as db:
        candidate = db.get(EntityCandidate, candidate_id)
        assert candidate.status == "approved"
        entity = db.execute(select(Entity).where(Entity.name == candidate.name)).scalar_one()
        assert entity.status == "active"
        assert entity.origin == "discovered"


def test_database_watch_rule_sync_is_idempotent():
    import asyncio

    from airadar.providers.contracts import SearchResult
    from airadar.resources.tracking import run_due_watch_rules
    from airadar.storage.models import EntityWatchRule

    class Search:
        def __init__(self):
            self.calls = 0

        async def search(self, request):
            self.calls += 1
            return [
                SearchResult(
                    title="Dify v2.0.0 released with quickstart",
                    url="https://github.com/langgenius/dify/releases/v2.0.0",
                    snippet="Release documentation and demo",
                    provider="fake",
                )
            ]

    with session_scope() as db:
        entity = Entity(type="workflow", canonical_key="dify", name="Dify", status="active")
        db.add(entity)
        db.flush()
        db.add(
            EntityWatchRule(
                entity_id=entity.id,
                rule_type="search_query",
                rule_value="Dify release",
                poll_interval_seconds=900,
            )
        )
        db.commit()
        entity_id = entity.id
    search = Search()
    first = asyncio.run(run_due_watch_rules(session_scope, search))
    assert first["succeeded"] == 1
    second = asyncio.run(run_due_watch_rules(session_scope, search))
    assert second["succeeded"] == 0
    assert search.calls == 1
    with session_scope() as db:
        items = db.execute(select(Item)).scalars().all()
        assert len(items) == 1
        assert items[0].primary_type == "workflow"
        assert items[0].event_type == "release"
        assert items[0].version == "2.0.0"
        links = db.execute(select(ItemEntity)).scalars().all()
        assert len(links) == 1
        assert links[0].entity_id == entity_id
        candidates = db.execute(select(__import__("airadar.storage.models", fromlist=["EntityCandidate"]).EntityCandidate)).scalars().all()
        assert len(candidates) == 1
        assert candidates[0].status == "pending"


def test_source_sync_exposes_empty_and_failure_states():
    import asyncio

    from airadar.resources.tracking import run_due_sources
    from airadar.storage.models import SourceRegistry, SourceSyncState

    class Search:
        async def search(self, request):
            if request.query == "bad-source":
                raise RuntimeError("rate limited")
            return []

    with session_scope() as db:
        empty = SourceRegistry(name="empty", adapter_type="search_query", url="empty-source", enabled=True)
        bad = SourceRegistry(name="bad", adapter_type="search_query", url="bad-source", enabled=True)
        db.add_all([empty, bad])
        db.flush()
        db.add_all([SourceSyncState(source_id=empty.id), SourceSyncState(source_id=bad.id)])
        db.commit()
        empty_id, bad_id = empty.id, bad.id
    result = asyncio.run(run_due_sources(session_scope, Search()))
    assert result["succeeded"] == 1
    assert result["failed"] == 1
    with session_scope() as db:
        empty_state = db.execute(select(SourceSyncState).where(SourceSyncState.source_id == empty_id)).scalar_one()
        bad_state = db.execute(select(SourceSyncState).where(SourceSyncState.source_id == bad_id)).scalar_one()
        assert empty_state.last_sync_status == "empty"
        assert bad_state.last_sync_status == "failed"
        assert "rate limited" in bad_state.last_error


def test_rss_adapter_preserves_real_publish_time():
    from airadar.resources.tracking import parse_rss

    rows = parse_rss(
        """<?xml version="1.0"?><rss version="2.0"><channel><item>
        <title>Example v1.2.0 released</title><link>https://example.com/v1.2.0</link>
        <description>Quickstart and documentation</description>
        <pubDate>Wed, 09 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
    )
    assert len(rows) == 1
    assert rows[0]["url"] == "https://example.com/v1.2.0"
    assert rows[0]["published_at"].year == 2026


def test_seed_entities_and_release_sources_are_idempotent():
    from airadar.resources.tracking import ensure_seed_tracking
    from airadar.storage.models import EntityWatchRule, SourceRegistry

    with session_scope() as db:
        ensure_seed_tracking(db)
        ensure_seed_tracking(db)
        names = {entity.name for entity in db.execute(select(Entity)).scalars()}
        assert {"Coze", "Dify"}.issubset(names)
        assert db.execute(select(EntityWatchRule)).scalars().all()
        assert db.execute(select(SourceRegistry)).scalars().all()


def test_heat_score_is_explainable():
    from airadar.resources.discovery import compute_heat_score

    active = compute_heat_score(
        {"star_growth": 100, "recent_release": True, "maintained": True, "independent_sources": 3, "has_docs": True, "topic_relevance": 1.0}
    )
    dormant = compute_heat_score({"star_growth": 0, "independent_sources": 0, "topic_relevance": 0.2})
    assert active.score > dormant.score
    assert active.reasons
