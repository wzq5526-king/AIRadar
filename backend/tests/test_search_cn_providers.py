"""国内搜索 API 适配器测试。"""

from __future__ import annotations

import httpx

from airadar.core.config import get_settings
from airadar.providers import quota_store
from airadar.providers.contracts import SearchRequest
from airadar.providers.quota_store import SharedQuotaStore
from airadar.providers.search import ResilientSearchProvider, _merge_results
from airadar.providers.search_cn import (
    BaiduSearchProvider,
    ZhipuSearchProvider,
)


def _isolated_store() -> SharedQuotaStore:
    """每个测试用独立的配额库，避免相互干扰。"""
    import tempfile
    from pathlib import Path

    tmp = Path(tempfile.mkdtemp(prefix="airadar-quota-"))
    return SharedQuotaStore(db_path=tmp / "quota.db")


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


async def test_baidu_parses_references():
    """正确解析 references 数组。"""
    payload = {
        "request_id": "req-123",
        "references": [
            {
                "id": 1,
                "title": "百度结果",
                "url": "https://example.com/b",
                "snippet": "百度摘要",
                "website": "掘金",
                "date": "2026-12-02",
            }
        ],
    }
    client, captured = _zhipu_client(payload)
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._client = client

    results = await provider.search(SearchRequest(query="RSS", limit=10))
    assert len(results) == 1
    assert results[0].title == "百度结果"
    assert results[0].snippet == "百度摘要"
    assert results[0].source == "掘金"
    assert results[0].published_at == "2026-12-02"
    assert results[0].provider == "baidu"
    assert results[0].engine == "百度"

    # 请求体必须符合百度真实协议：messages + search_source + resource_type_filter
    body = captured["json"]
    assert body["messages"] == [{"role": "user", "content": "RSS"}]
    assert body["search_source"] == "baidu_search_v2"
    assert body["edition"] == "standard"
    assert body["resource_type_filter"][0]["type"] == "web"


async def test_baidu_truncates_long_query():
    """content 超过 72 字符会被百度静默截断，这里主动截断。"""
    payload = {"references": []}
    client, captured = _zhipu_client(payload)
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._client = client

    long_query = "很长的关键词" * 20
    await provider.search(SearchRequest(query=long_query, limit=5))
    assert len(captured["json"]["messages"][0]["content"]) == 72


async def test_baidu_respects_daily_quota():
    """达到当日额度上限后不再发请求。"""
    calls = {"count": 0}

    class Client:
        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            calls["count"] += 1
            return _Response(200, {"references": []})

        async def aclose(self):
            return None

    store = _isolated_store()
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._store = store
    provider._client = Client()
    # 该优先级的日预算设为 3
    scope = provider._scope_for(quota_store.PRIORITY_INTERACTIVE)
    provider._budgets = lambda: {scope: 3}

    for _ in range(10):
        await provider.search(
            SearchRequest(query="RSS", limit=5),
            priority=quota_store.PRIORITY_INTERACTIVE,
        )

    assert calls["count"] == 3, "超出每日额度后仍在发请求"


async def test_baidu_quota_resets_next_day():
    """跨天之后额度重新可用。"""
    store = _isolated_store()
    scope = "baidu:p-test"
    assert store.try_consume(scope, 2) is True
    assert store.try_consume(scope, 2) is True
    assert store.try_consume(scope, 2) is False

    # 模拟跨天：把计数日改成昨天
    with store._connect() as conn:
        conn.execute(
            "UPDATE search_quota_usage SET day = ? WHERE scope = ?",
            ("2000-01-01", scope),
        )
        conn.commit()

    assert store.try_consume(scope, 2) is True


async def test_baidu_priority_scopes_are_independent():
    """不同优先级的预算池互相独立。"""
    store = _isolated_store()
    assert store.try_consume("baidu:p100", 1) is True
    assert store.try_consume("baidu:p100", 1) is False
    # 用户池用完了，后台池仍然可用
    assert store.try_consume("baidu:p40", 1) is True
    assert store.used("baidu:p100") == 1
    assert store.used("baidu:p40") == 1


async def test_baidu_background_budget_is_tighter():
    """后台任务的预算应比用户任务紧。"""
    settings = get_settings()
    assert settings.baidu_quota_background_budget < settings.baidu_quota_user_budget
    # 且各池合计不超过百度的赠送额度
    total = (
        settings.baidu_quota_user_budget
        + settings.baidu_quota_interactive_budget
        + settings.baidu_quota_background_budget
    )
    assert total <= quota_store.BAIDU_DAILY_FREE_TOTAL - quota_store.BAIDU_SAFETY_MARGIN


async def test_baidu_release_returns_quota():
    """请求失败时额度要退还。"""
    store = _isolated_store()
    scope = "baidu:p100"
    assert store.try_consume(scope, 5) is True
    assert store.used(scope) == 1
    store.release(scope)
    assert store.used(scope) == 0


async def test_baidu_handles_quota_exhausted_response():
    """服务端返回 429 时不抛异常，直接返回空。"""

    class Client:
        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            return _Response(429, {"code": "QUOTA_USER_DAILY_FREE"})

        async def aclose(self):
            return None

    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._client = Client()

    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


async def test_baidu_handles_error_code_in_body():
    """响应体带 code 时视为失败。"""
    client, _ = _zhipu_client({"code": "QUOTA_USER_DAILY_FREE", "message": "额度用尽"})
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._client = client

    assert await provider.search(SearchRequest(query="RSS", limit=5)) == []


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

    merged = _merge_results(primary, extras, limit=10, extra_slots=3)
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
    assert len(_merge_results(rows, [], limit=3, extra_slots=0)) == 3


async def test_provider_skips_unconfigured_extras(monkeypatch):
    """未配置 Key 时不注册国内通道。"""
    from airadar.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "zhipu_api_key", "", raising=False)
    monkeypatch.setattr(settings, "baidu_search_api_key", "", raising=False)

    provider = ResilientSearchProvider()
    assert provider._extras == []


def test_extra_channel_results_are_not_squeezed_out():
    """补充通道的结果不能被主路挤掉。

    付费通道按次计费，若主路占满名额，补充结果全被截掉等于白花额度。
    """
    from airadar.providers.contracts import SearchResult

    primary = [
        SearchResult(
            title=f"主路{i}", url=f"https://example.com/p{i}", provider="bing"
        )
        for i in range(10)
    ]
    extras = [
        SearchResult(
            title=f"补充{i}", url=f"https://baidu.com/x{i}", provider="baidu"
        )
        for i in range(3)
    ]

    merged = _merge_results(primary, extras, limit=8, extra_slots=3)

    baidu_rows = [r for r in merged if r.provider == "baidu"]
    assert len(baidu_rows) == 3, "补充通道结果被主路挤掉了"
    assert len(merged) == 8
    # 主路仍占多数
    assert len([r for r in merged if r.provider == "bing"]) == 5


def test_extra_slots_limited_by_available_extras():
    """补充通道实际返回的条数少于预留时，不留空位。"""
    from airadar.providers.contracts import SearchResult

    primary = [
        SearchResult(title=f"主路{i}", url=f"https://example.com/p{i}", provider="bing")
        for i in range(5)
    ]
    extras = [
        SearchResult(title="补充0", url="https://baidu.com/x0", provider="baidu")
    ]

    merged = _merge_results(primary, extras, limit=5, extra_slots=3)
    assert len(merged) == 5
    assert len([r for r in merged if r.provider == "baidu"]) == 1


def test_dedup_across_channels_keeps_primary_version():
    """同一页面被两个通道收录时保留主路版本，且不重复。"""
    from airadar.providers.contracts import SearchResult

    primary = [
        SearchResult(
            title="主路标题",
            url="https://example.com/same",
            provider="bing",
        )
    ]
    extras = [
        SearchResult(
            title="百度标题",
            url="https://example.com/same?from=baidu",
            provider="baidu",
        )
    ]

    merged = _merge_results(primary, extras, limit=10, extra_slots=3)
    assert len(merged) == 1
    assert merged[0].title == "主路标题"


async def test_baidu_disabled_by_default():
    """百度通道默认关闭。

    2026-12-14 起停用：SearXNG 备路单独可用（实测 5 个查询全部返回
    10 条），覆盖面不比百度差，且没有按次计费的成本。
    Key 保留在配置里，恢复时把 baidu_search_enabled 改回 true 即可。
    """
    from airadar.core.config import get_settings

    settings = get_settings()
    assert settings.baidu_search_enabled is False, "百度通道应默认关闭"

    # 默认构造的通道应处于停用状态
    provider = BaiduSearchProvider(api_key="sk-test")
    assert provider.enabled is False
    assert provider.unavailable_reason == "已手动停用"

    # Key 都没配时，报「未配置 API Key」更贴近真实原因
    no_key = BaiduSearchProvider(api_key="")
    assert no_key.enabled is False
    assert no_key.unavailable_reason == "未配置 API Key"


async def test_baidu_can_be_enabled_explicitly():
    """显式启用时通道可用——这是日后恢复的路径。"""
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    assert provider.enabled is True
    assert provider.unavailable_reason is None
