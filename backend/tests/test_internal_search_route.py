"""内部检索端点测试：鉴权与返回契约。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from airadar.api.main import create_app
from airadar.core.config import get_settings


@pytest.fixture
def client(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "internal_search_token", "test-token", raising=False)
    app = create_app()
    return TestClient(app)


def test_internal_search_requires_token(client):
    """缺少令牌时必须拒绝，避免留下无保护的内网接口。"""
    response = client.get("/internal/search", params={"query": "RSS"})
    assert response.status_code == 401


def test_internal_search_rejects_wrong_token(client):
    """令牌错误必须拒绝。"""
    response = client.get(
        "/internal/search",
        params={"query": "RSS", "token": "wrong-token"},
    )
    assert response.status_code == 401


def test_internal_search_accepts_header_token(client, monkeypatch):
    """请求头形式的令牌应被接受。"""

    class FakeProvider:
        async def search(self, request):  # noqa: ANN001
            from airadar.providers.contracts import SearchResult

            return [
                SearchResult(
                    title="示例结果",
                    url="https://example.com/a",
                    snippet="摘要内容",
                    provider="bing",
                )
            ]

    import airadar.api.internal_search_routes as routes

    monkeypatch.setattr(routes, "get_search_provider", lambda: FakeProvider())

    response = client.get(
        "/internal/search",
        params={"query": "RSS"},
        headers={"X-Internal-Token": "test-token"},
    )
    assert response.status_code == 200
    body = response.json()
    # 契约须与上游 custom 检索器一致
    assert body == [{"url": "https://example.com/a", "raw_content": "摘要内容"}]


def test_internal_search_accepts_query_token(client, monkeypatch):
    """查询参数形式的令牌应被接受（上游 custom 检索器的传递方式）。"""

    class FakeProvider:
        async def search(self, request):  # noqa: ANN001
            return []

    import airadar.api.internal_search_routes as routes

    monkeypatch.setattr(routes, "get_search_provider", lambda: FakeProvider())

    response = client.get(
        "/internal/search",
        params={"query": "RSS", "token": "test-token"},
    )
    assert response.status_code == 200
    assert response.json() == []


def test_internal_search_disabled_without_token(monkeypatch):
    """未配置令牌时端点直接拒绝服务，而不是放行。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "internal_search_token", "", raising=False)
    app = create_app()
    client = TestClient(app)
    response = client.get(
        "/internal/search",
        params={"query": "RSS", "token": "anything"},
    )
    assert response.status_code == 503
