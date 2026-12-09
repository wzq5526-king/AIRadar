"""实用资讯分类、筛选、订阅与动态实体测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from airadar.storage.db import session_scope
from airadar.storage.models import Entity, Item, ItemEntity
from tests.secure_payload import login


def _login(client: TestClient, username="alice", password="alice-password-123"):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_arxiv_is_research_not_model_release():
    from airadar.resources.dimensions import classify_dimensions

    paper = classify_dimensions("Model Context Protocol for Language Models", source="arxiv_cs")
    assert paper.primary_type == "research"
    assert paper.event_type != "release"
    release = classify_dimensions("Dify v1.9.0 released with new workflow nodes", source="github")
    assert release.primary_type == "workflow"
    assert release.event_type == "release"
    assert release.version == "1.9.0"


def _seed_items(user_id: int):
    with session_scope() as db:
        entity = Entity(type="workflow", canonical_key="dify", name="Dify", aliases=["dify"])
        db.add(entity)
        db.flush()
        model = Item(
            title="Example Model v2.0 released",
            url="https://example.com/model-v2",
            canonical_url="https://example.com/model-v2",
            summary="Release notes and quickstart documentation",
            source="vendor_blog",
            source_tier="official",
            published_at=datetime.now(UTC),
            score=0.9,
        )
        paper = Item(
            title="A new language model benchmark",
            url="https://arxiv.org/abs/1",
            canonical_url="https://arxiv.org/abs/1",
            source="arxiv_cs",
            source_tier="official",
            published_at=datetime.now(UTC) - timedelta(days=40),
            score=0.8,
        )
        workflow = Item(
            title="Dify v1.9.0 workflow release",
            url="https://github.com/langgenius/dify/releases/1",
            canonical_url="https://github.com/langgenius/dify/releases/1",
            source="github",
            source_tier="official",
            published_at=datetime.now(UTC),
            score=0.7,
        )
        db.add_all([model, paper, workflow])
        db.flush()
        db.add(ItemEntity(item_id=workflow.id, entity_id=entity.id, confidence=1.0))
        db.commit()
        return entity.id, model.id, paper.id, workflow.id


def test_backend_channels_filters_and_recommended_sort(client: TestClient, normal_user):
    from airadar.resources.dimensions import classify_dimensions
    from airadar.storage.models import UserSubscription

    entity_id, model_id, paper_id, workflow_id = _seed_items(normal_user.id)
    with session_scope() as db:
        for item in db.execute(select(Item)).scalars():
            dimensions = classify_dimensions(item.title, item.summary, item.source)
            item.primary_type = dimensions.primary_type
            item.event_type = dimensions.event_type
            item.actionability_score = 0.8
            item.freshness_score = 0.9
        db.add(UserSubscription(user_id=normal_user.id, entity_id=entity_id, relation="include"))
        db.commit()
    _login(client)

    releases = client.get("/api/v1/items?channel=model_release")
    assert releases.status_code == 200, releases.text
    assert [row["id"] for row in releases.json()["items"]] == [model_id]

    papers = client.get("/api/v1/items?primary_type=research&time_range=all")
    assert [row["id"] for row in papers.json()["items"]] == [paper_id]

    recent = client.get("/api/v1/items?time_range=24h")
    assert paper_id not in [row["id"] for row in recent.json()["items"]]

    recommended = client.get("/api/v1/items?sort=recommended&time_range=all")
    assert recommended.json()["items"][0]["id"] == workflow_id
    assert recommended.json()["items"][0]["interest_score"] > 0
    assert recommended.json()["items"][0]["entity_names"] == ["Dify"]


def test_url_subscription_creates_candidate_not_trusted_entity(client: TestClient, normal_user):
    headers = _login(client)
    response = client.post(
        "/api/v1/me/subscriptions",
        headers=headers,
        json={"url": "https://github.com/example/useful-agent", "relation": "include"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["candidate_id"]
    with session_scope() as db:
        from airadar.storage.models import EntityCandidate

        candidate = db.execute(select(EntityCandidate)).scalar_one()
        assert candidate.status == "pending"
        assert db.execute(select(Entity).where(Entity.name == candidate.name)).scalar_one_or_none() is None
    discovered = client.get("/api/v1/discovery-candidates")
    assert discovered.status_code == 200
    assert discovered.json()[0]["status"] == "pending"


def test_subscriptions_and_feed_preferences_are_user_scoped(
    client: TestClient, normal_user, second_user
):
    entity_id, *_ = _seed_items(normal_user.id)
    headers = _login(client)
    created = client.post(
        "/api/v1/me/subscriptions",
        headers=headers,
        json={"entity_id": entity_id, "relation": "include", "content_types": ["workflow"], "notify": True},
    )
    assert created.status_code == 201, created.text
    subscription_id = created.json()["id"]
    saved = client.put(
        "/api/v1/me/feed-preferences",
        headers=headers,
        json={"filters": {"channel": "workflow", "time_range": "7d"}, "content_types": ["workflow", "project"]},
    )
    assert saved.status_code == 200
    assert saved.json()["filters"]["channel"] == "workflow"

    with session_scope() as db:
        from airadar.storage.models import EntityWatchRule, UserSubscription

        db.add(EntityWatchRule(entity_id=entity_id, rule_type="search_query", rule_value="Dify release"))
        db.commit()
        baseline_rules = len(db.execute(select(EntityWatchRule)).scalars().all())
        assert len(db.execute(select(UserSubscription)).scalars().all()) == 1

    _login(client, "bob", "bob-password-123")
    assert client.get("/api/v1/me/subscriptions").json() == []
    created_second = client.post(
        "/api/v1/me/subscriptions",
        headers=_login(client, "bob", "bob-password-123"),
        json={"entity_id": entity_id, "relation": "include"},
    )
    assert created_second.status_code == 201
    with session_scope() as db:
        from airadar.storage.models import EntityWatchRule

        assert len(db.execute(select(EntityWatchRule)).scalars().all()) == baseline_rules
    deleted = client.delete(f"/api/v1/me/subscriptions/{subscription_id}", headers=_login(client, "bob", "bob-password-123"))
    assert deleted.status_code == 404
