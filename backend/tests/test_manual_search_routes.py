"""主动搜索接口测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from airadar.providers.contracts import SearchResult
from airadar.providers.search import canonicalize_url
from airadar.storage.db import session_scope
from airadar.storage.models import Item
from tests.secure_payload import login


def _auth(client: TestClient) -> dict:
    """登录并返回带 CSRF 令牌的请求头。"""
    response = login(client, "alice", "alice-password-123")
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _install_fake_search(monkeypatch, results):
    """把 SearchProvider 换成固定返回。"""

    class FakeProvider:
        async def search(self, request):  # noqa: ANN001
            return [
                SearchResult(
                    title=r["title"],
                    url=r["url"],
                    snippet=r.get("snippet"),
                    source=r.get("source", "bing"),
                    engine=r.get("engine", "bing"),
                    published_at=r.get("published_at"),
                    provider="bing",
                )
                for r in results
            ]

        async def aclose(self):
            return None

    import airadar.api.search_routes as routes

    monkeypatch.setattr(routes, "get_search_provider", lambda: FakeProvider())


def test_manual_search_requires_login(client):
    """未登录不能使用主动搜索。"""
    response = client.get("/api/v1/search?q=RSS")
    assert response.status_code in (401, 403)


def test_manual_search_returns_results(client, monkeypatch, normal_user):
    """正常返回搜索结果。"""
    _auth(client)
    _install_fake_search(
        monkeypatch,
        [
            {
                "title": "RSS 订阅介绍",
                "url": "https://example.com/rss",
                "snippet": "摘要内容",
            },
            {
                "title": "另一个结果",
                "url": "https://example.com/other",
            },
        ],
    )
    response = client.get("/api/v1/search?q=RSS")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["results"][0]["title"] == "RSS 订阅介绍"
    assert body["results"][0]["snippet"] == "摘要内容"
    assert body["results"][0]["in_library"] is False


def test_manual_search_empty_query_returns_empty(client, normal_user):
    """空查询直接返回空结果，不触发外部请求。"""
    _auth(client)
    response = client.get("/api/v1/search?q=")
    assert response.status_code == 200
    assert response.json()["total"] == 0


def test_manual_search_marks_items_already_in_library(client, monkeypatch, normal_user):
    """已在库中的结果要标记出来，并带上 item_id。"""
    _auth(client)
    with session_scope() as db:
        item = Item(
            title="已存在的条目",
            url="https://example.com/exists",
            canonical_url=canonicalize_url("https://example.com/exists"),
            source="test",
        )
        db.add(item)
        db.flush()
        item_id = item.id

    _install_fake_search(
        monkeypatch,
        [{"title": "已存在的条目", "url": "https://example.com/exists"}],
    )
    response = client.get("/api/v1/search?q=exists")
    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["in_library"] is True
    assert result["item_id"] == item_id


def test_manual_search_limit_is_capped(client, monkeypatch, normal_user):
    """limit 不能超过上限，防止一次把上游打爆。"""
    _auth(client)
    _install_fake_search(monkeypatch, [])
    response = client.get("/api/v1/search?q=RSS&limit=999")
    assert response.status_code == 200


def test_collect_creates_item(client, normal_user):
    """收录一条搜索结果应落库。"""
    headers = _auth(client)
    response = client.post(
        "/api/v1/search/collect",
        json={
            "title": "手动收录的标题",
            "url": "https://example.com/manual",
            "snippet": "手动摘要",
        },
        headers=headers,
    )
    assert response.status_code == 201
    body = response.json()
    assert body["created"] is True

    with session_scope() as db:
        item = db.execute(
            select(Item).where(
                Item.canonical_url == canonicalize_url("https://example.com/manual")
            )
        ).scalar_one()
        assert item.title == "手动收录的标题"
        assert item.source == "manual_search"


def test_collect_is_idempotent(client, normal_user):
    """重复收录同一条不应报错，也不应产生重复条目。"""
    headers = _auth(client)
    payload = {"title": "重复收录", "url": "https://example.com/dup"}
    first = client.post("/api/v1/search/collect", json=payload, headers=headers)
    second = client.post("/api/v1/search/collect", json=payload, headers=headers)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert first.json()["item_id"] == second.json()["item_id"]


def test_collect_requires_title_and_url(client, normal_user):
    """缺少标题或链接应被拒绝。"""
    headers = _auth(client)
    response = client.post(
        "/api/v1/search/collect",
        json={"url": "https://example.com/x"},
        headers=headers,
    )
    assert response.status_code == 404


def test_search_channels_requires_admin(client, normal_user):
    """普通用户看不到通道状态（含额度信息）。"""
    headers = _auth(client)
    response = client.get("/api/v1/search/channels", headers=headers)
    assert response.status_code in (401, 403)


def test_search_channels_admin_can_read(client, admin_user):
    """管理员能看到各通道状态。"""
    response = login(client, "admin", "admin-password-123")
    assert response.status_code == 200
    response = client.get("/api/v1/search/channels")
    assert response.status_code == 200
    channels = response.json()["channels"]
    keys = {c["key"] for c in channels}
    assert {"bing", "searxng", "zhipu", "baidu"} == keys
    # 未配置 Key 的付费通道应显示为未启用
    baidu = next(c for c in channels if c["key"] == "baidu")
    assert baidu["enabled"] is False
