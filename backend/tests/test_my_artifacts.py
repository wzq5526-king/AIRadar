"""报告中心与收藏功能的测试。"""

from __future__ import annotations

from airadar.storage.db import session_scope
from airadar.storage.models import (
    Evidence,
    Item,
    LearningCard,
    ReportCitation,
    ResearchJob,
    ResearchReport,
    User,
    UserFavorite,
)
from tests.secure_payload import login

BASE = "/api/v1"


def _auth(client, username: str = "alice", password: str = "alice-password-123") -> dict:
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _make_item(db, title: str = "示例资讯") -> Item:
    item = Item(
        title=title,
        url=f"https://example.com/{title}",
        canonical_url=f"https://example.com/{title}",
        source="测试来源",
    )
    db.add(item)
    db.flush()
    return item


def _make_report(db, user: User, item: Item, question: str = "研究问题") -> ResearchReport:
    job = ResearchJob(
        user_id=user.id,
        item_id=item.id,
        question=question,
        status="succeeded",
        idempotency_key=f"job-{question}-{user.id}",
    )
    db.add(job)
    db.flush()

    # 证据必须挂在真实 job 上（外键约束），否则 citation 无从引用
    evidence = Evidence(
        job_id=job.id,
        url="https://example.com/evidence",
        canonical_url="https://example.com/evidence",
        title="证据",
        content_path="/tmp/evidence.txt",
        content_hash="hash",
        source_type="web",
    )
    db.add(evidence)
    db.flush()

    report = ResearchReport(
        user_id=user.id,
        job_id=job.id,
        content_markdown="# 报告正文",
        status="ready",
    )
    db.add(report)
    db.flush()
    db.add(
        ReportCitation(
            report_id=report.id,
            evidence_id=evidence.id,
            claim_text="结论",
            position={},
        )
    )
    db.flush()
    return report


# ---------- 报告中心 ----------


def test_list_my_reports_returns_own_reports(client, normal_user, admin_user):
    """列表只返回自己的报告。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db)
        alice = db.get(User, normal_user.id)
        admin = db.get(User, admin_user.id)
        _make_report(db, alice, item, "Alice 的问题")
        _make_report(db, admin, item, "Admin 的问题")
        db.commit()

    response = client.get(f"{BASE}/me/reports", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1, "不应看到别人的报告"
    assert body["items"][0]["question"] == "Alice 的问题"
    assert body["items"][0]["citation_count"] == 1


def test_list_my_reports_requires_login(client):
    """未登录不能查看。"""
    response = client.get(f"{BASE}/me/reports")
    assert response.status_code in (401, 403)


def test_list_my_reports_pagination(client, normal_user):
    """分页参数生效。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db)
        alice = db.get(User, normal_user.id)
        for i in range(5):
            _make_report(db, alice, item, f"问题{i}")
        db.commit()

    response = client.get(f"{BASE}/me/reports?limit=2&offset=0", headers=headers)
    body = response.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2

    response = client.get(f"{BASE}/me/reports?limit=2&offset=4", headers=headers)
    assert len(response.json()["items"]) == 1


def test_list_my_learning_cards(client, normal_user):
    """学习卡列表按用户隔离。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db, "学习卡资讯")
        alice = db.get(User, normal_user.id)
        card = LearningCard(
            user_id=alice.id,
            item_id=item.id,
            status="ready",
            overview="这是概览",
            resource_ids=[1, 2, 3],
            idempotency_key="card-1",
        )
        db.add(card)
        db.commit()

    response = client.get(f"{BASE}/me/learning-cards", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    entry = body["items"][0]
    assert entry["overview"] == "这是概览"
    assert entry["resource_count"] == 3
    assert entry["item_title"] == "学习卡资讯"


# ---------- 收藏 ----------


def test_add_favorite_is_idempotent(client, normal_user):
    """重复收藏返回同一条记录，不报错。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db, "收藏目标")
        item_id = item.id
        db.commit()

    first = client.post(f"{BASE}/me/favorites/{item_id}", headers=headers)
    assert first.status_code == 200, first.text
    second = client.post(f"{BASE}/me/favorites/{item_id}", headers=headers)
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"], "重复收藏应复用同一条记录"


def test_remove_favorite(client, normal_user):
    """取消收藏。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db, "取消收藏目标")
        item_id = item.id
        db.commit()

    client.post(f"{BASE}/me/favorites/{item_id}", headers=headers)
    response = client.delete(f"{BASE}/me/favorites/{item_id}", headers=headers)
    assert response.status_code == 200

    listed = client.get(f"{BASE}/me/favorites", headers=headers)
    assert listed.json()["total"] == 0


def test_remove_favorite_twice_is_safe(client, normal_user):
    """没收藏过就取消，不报错——前端反复点击要安全。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db, "未收藏目标")
        item_id = item.id
        db.commit()

    response = client.delete(f"{BASE}/me/favorites/{item_id}", headers=headers)
    assert response.status_code == 200


def test_favorite_nonexistent_item(client, normal_user):
    """收藏不存在的资讯返回 404。"""
    headers = _auth(client)
    response = client.post(f"{BASE}/me/favorites/999999", headers=headers)
    assert response.status_code == 404


def test_favorites_are_user_isolated(client, normal_user, admin_user):
    """收藏列表只返回自己的。"""
    headers = _auth(client)
    with session_scope() as db:
        item = _make_item(db, "共享资讯")
        item_id = item.id
        admin = db.get(User, admin_user.id)
        db.add(UserFavorite(user_id=admin.id, item_id=item_id))
        db.commit()

    client.post(f"{BASE}/me/favorites/{item_id}", headers=headers)
    response = client.get(f"{BASE}/me/favorites", headers=headers)
    assert response.json()["total"] == 1


def test_list_favorite_ids(client, normal_user):
    """收藏 id 集合接口供 feed 页一次取回。"""
    headers = _auth(client)
    with session_scope() as db:
        item1 = _make_item(db, "A")
        item2 = _make_item(db, "B")
        ids = [item1.id, item2.id]
        db.commit()

    for item_id in ids:
        client.post(f"{BASE}/me/favorites/{item_id}", headers=headers)

    response = client.get(f"{BASE}/me/favorites/ids", headers=headers)
    assert response.status_code == 200
    assert set(response.json()["item_ids"]) == set(ids)


def test_favorites_require_login(client):
    """未登录不能收藏。"""
    response = client.post(f"{BASE}/me/favorites/1")
    assert response.status_code in (401, 403)


# ---------- 百度通道开关 ----------


def test_baidu_disabled_skips_channel(monkeypatch):
    """百度停用后不再调用。"""
    from airadar.providers.search_cn import BaiduSearchProvider

    provider = BaiduSearchProvider(api_key="sk-test")
    monkeypatch.setattr(provider, "_enabled", False, raising=False)

    assert provider.enabled is False
    assert "停用" in (provider.unavailable_reason or "")


async def test_baidu_disabled_returns_no_results(monkeypatch):
    """停用时不发请求，直接返回空。"""
    from airadar.providers.contracts import SearchRequest
    from airadar.providers.search_cn import BaiduSearchProvider

    provider = BaiduSearchProvider(api_key="sk-test")
    monkeypatch.setattr(provider, "_enabled", False, raising=False)

    assert await provider.search(SearchRequest(query="q", limit=5)) == []
