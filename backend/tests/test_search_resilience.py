"""检索层韧性测试：主路失败降级、引擎参数下发、兜底解析。"""

from __future__ import annotations

import httpx

from airadar.providers.contracts import SearchRequest, SearchResult
from airadar.providers.search import (
    BingDirectSearchProvider,
    ResilientSearchProvider,
    SearXNGSearchProvider,
)


async def test_searxng_sends_configured_engines(monkeypatch):
    """主路必须显式带上引擎，避免走通到失效引擎。"""
    captured: dict = {}

    class Response:
        status_code = 200

        def json(self):
            return {"results": []}

    class Client:
        async def get(self, url, params=None):
            captured["params"] = params
            return Response()

    provider = SearXNGSearchProvider("http://searxng:8080", engines="360search")
    provider._client = Client()
    await provider.search(SearchRequest(query="RSS", limit=5))

    assert captured["params"]["engines"] == "360search"
    assert captured["params"]["format"] == "json"
    assert captured["params"]["q"] == "RSS"


async def test_resilient_falls_back_when_primary_empty(monkeypatch):
    """主路返回空时必须切到备路。"""
    used: dict = {}

    class Primary:
        async def search(self, request):
            used["primary"] = True
            return []

        async def aclose(self):
            return None

    class Secondary:
        async def search(self, request):
            used["secondary"] = True
            return [
                SearchResult(
                    title="备路结果",
                    url="https://example.com/a",
                    provider="stub",
                )
            ]

        async def aclose(self):
            return None

    provider = ResilientSearchProvider()
    provider._primary = Primary()
    provider._secondary = Secondary()

    results = await provider.search(SearchRequest(query="RSS", limit=5))
    assert used.get("primary") is True
    assert used.get("secondary") is True
    assert len(results) == 1
    assert results[0].title == "备路结果"


async def test_resilient_does_not_fallback_when_primary_has_results():
    """主路有结果时不应额外调用备路，避免无谓的外部请求。"""
    calls: dict = {"secondary": 0}

    class Primary:
        async def search(self, request):
            return [
                SearchResult(
                    title="主路结果",
                    url="https://example.com/b",
                    provider="stub",
                )
            ]

        async def aclose(self):
            return None

    class Secondary:
        async def search(self, request):
            calls["secondary"] += 1
            return []

        async def aclose(self):
            return None

    provider = ResilientSearchProvider()
    provider._primary = Primary()
    provider._secondary = Secondary()

    results = await provider.search(SearchRequest(query="RSS", limit=5))
    assert calls["secondary"] == 0
    assert results[0].title == "主路结果"


async def test_resilient_survives_primary_exception():
    """主路抛异常时不能把异常抛给调用方，应降级到兜底。"""

    class Primary:
        async def search(self, request):
            raise RuntimeError("SearXNG 挂了")

        async def aclose(self):
            return None

    class Secondary:
        async def search(self, request):
            return [
                SearchResult(
                    title="降级成功",
                    url="https://example.com/c",
                    provider="stub",
                )
            ]

        async def aclose(self):
            return None

    provider = ResilientSearchProvider()
    provider._primary = Primary()
    provider._secondary = Secondary()

    results = await provider.search(SearchRequest(query="RSS", limit=5))
    assert results[0].title == "降级成功"


async def test_bing_fallback_parses_result_blocks(monkeypatch):
    """兜底直连必须能解析出标题、链接与摘要。"""
    html = """
    <ol id="b_results">
      <li class="b_algo">
        <h2><a href="https://example.com/one">第一个结果</a></h2>
        <p>这是第一个结果的摘要内容。</p>
      </li>
      <li class="b_algo">
        <h2><a href="https://example.com/two">第二个结果</a></h2>
        <p>这是第二个结果的摘要内容。</p>
      </li>
    </ol>
    """

    class Response:
        status_code = 200
        text = html

    class Client:
        async def get(self, url, params=None):
            return Response()

    provider = BingDirectSearchProvider("https://www.bing.com/search")
    provider._client = Client()
    results = await provider.search(SearchRequest(query="RSS", limit=5))

    assert len(results) == 2
    assert results[0].title == "第一个结果"
    assert results[0].url == "https://example.com/one"
    assert "摘要内容" in (results[0].snippet or "")
    assert results[0].provider == "bing"


async def test_bing_fallback_respects_limit():
    """兜底必须遵守 limit 上限。"""
    blocks = "".join(
        f'<li class="b_algo"><h2><a href="https://example.com/{i}">结果{i}</a></h2></li>'
        for i in range(10)
    )

    class Response:
        status_code = 200
        text = f"<ol id='b_results'>{blocks}</ol>"

    class Client:
        async def get(self, url, params=None):
            return Response()

    provider = BingDirectSearchProvider("https://www.bing.com/search")
    provider._client = Client()
    results = await provider.search(SearchRequest(query="RSS", limit=3))
    assert len(results) == 3


async def test_bing_fallback_handles_http_error():
    """兜底遇到 HTTP 错误时返回空列表而不是抛异常。"""

    class Client:
        async def get(self, url, params=None):
            raise httpx.HTTPError("连接失败")

    provider = BingDirectSearchProvider("https://www.bing.com/search")
    provider._client = Client()
    results = await provider.search(SearchRequest(query="RSS", limit=5))
    assert results == []
