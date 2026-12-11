"""国内搜索 API 适配器测试。"""

from __future__ import annotations

import json

import httpx
import pytest

from airadar.providers.contracts import SearchRequest
from airadar.providers.search import ResilientSearchProvider, _merge_results
from airadar.providers.search_cn import BaiduSearchProvider, ZhipuSearchProvider


class _Response:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def _zhipu_client(payload: dict, status: int = 200):
    captured: dict = {}

    class Client:
        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return _Response(status, payload)

        async def aclose(self):
            return None

    return Client(), captured


async def test_zhipu_skipped_without_api_key():
    """没有 Key 时直接跳过，不发请求。"""
    provider = ZhipuSearchProvider(api_key="")
    assert provider.enabled is False
    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


async def test_zhipu_parses_search_result():
    """正确解析 search_result 数组。"""
    payload = {
        "search_result": [
            {
                "title": "RSS 订阅介绍",
                "content": "摘要内容",
                "link": "https://example.com/a",
                "media": "少数派",
                "publish_date": "2026-12-01",
            },
            {"title": "缺少链接", "content": "x"},
        ]
    }
    client, captured = _zhipu_client(payload)
    provider = ZhipuSearchProvider(api_key="sk-test")
    provider._client = client

    results = await provider.search(SearchRequest(query="RSS", limit=10))

    assert len(results) == 1
    assert results[0].title == "RSS 订阅介绍"
    assert results[0].url == "https://example.com/a"
    assert results[0].snippet == "摘要内容"
    assert results[0].published_at == "2026-12-01"
    assert results[0].provider == "zhipu"
    # 请求体里必须关闭 query 改写，保证返回用户原词的结果
    assert captured["json"]["search_intent"] is False
    assert captured["json"]["search_query"] == "RSS"


async def test_zhipu_handles_error_payload():
    """上游返回 error 时不抛异常，也不泄露响应体。"""
    payload = {"error": {"code": "1702", "message": "没有可用搜索引擎"}}
    client, _ = _zhipu_client(payload)
    provider = ZhipuSearchProvider(api_key="sk-test")
    provider._client = client

    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


async def test_zhipu_handles_bad_status():
    """非 200 状态返回空列表。"""
    client, _ = _zhipu_client({"error": {"code": "401"}}, status=401)
    provider = ZhipuSearchProvider(api_key="sk-test")
    provider._client = client

    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


async def test_zhipu_handles_network_error():
    """网络异常不抛出。"""

    class Client:
        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            raise httpx.HTTPError("连接失败")

        async def aclose(self):
            return None

    provider = ZhipuSearchProvider(api_key="sk-test")
    provider._client = Client()

    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


async def test_baidu_parses_web_results():
    """正确解析 web_results 数组。"""
    payload = {
        "web_results": [
            {
                "title": "百度结果",
                "url": "https://example.com/b",
                "content": "百度摘要",
                "site_name": "掘金",
                "date": "2026-12-02",
            }
        ]
    }
    client, _ = _zhipu_client(payload)
    provider = BaiduSearchProvider(api_key="sk-test")
    provider._client = client

    results = await provider.search(SearchRequest(query="RSS", limit=10))
    assert len(results) == 1
    assert results[0].title == "百度结果"
    assert results[0].provider == "baidu"
    assert results[0].engine == "百度"


async def test_baidu_skipped_without_api_key():
    """没有 Key 时跳过。"""
    provider = BaiduSearchProvider(api_key="")
    assert provider.enabled is False
    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


def test_merge_dedupes_by_canonical_url():
    """多通道的同一页面要合并，主路优先。"""
    from airadar.providers.contracts import SearchResult

    primary = [
        SearchResult(
            title="主路标题",
            url="https://example.com/x?utm=1",
            provider="bing",
        )
    ]
    extras = [
        SearchResult(
            title="其它通道标题",
            url="https://example.com/x",
            provider="zhipu",
        ),
        SearchResult(
            title="不同页面",
            url="https://example.com/y",
            provider="zhipu",
        ),
    ]

    merged = _merge_results(primary, extras, limit=10)
    assert len(merged) == 2
    # 主路结果保留在前面
    assert merged[0].title == "主路标题"
    assert merged[1].url == "https://example.com/y"


def test_merge_respects_limit():
    """合并结果不超过 limit。"""
    from airadar.providers.contracts import SearchResult

    rows = [
        SearchResult(title=f"t{i}", url=f"https://example.com/{i}", provider="bing")
        for i in range(10)
    ]
    assert len(_merge_results(rows, [], limit=3)) == 3


async def test_provider_skips_unconfigured_extras(monkeypatch):
    """未配置 Key 时不注册国内通道。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "zhipu_api_key", "", raising=False)
    monkeypatch.setattr(settings, "baidu_search_api_key", "", raising=False)

    provider = ResilientSearchProvider()
    assert provider._extras == []
