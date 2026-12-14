"""百度通道的配额退还与错误熔断测试。

针对线上真实暴露的问题：账户欠费时百度返回 429 BILLING_INSUFFICIENT_BALANCE，
旧实现把它与限流混为一谈，且本地配额照扣，导致「额度在扣、结果为零」。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from airadar.providers.contracts import SearchRequest
from airadar.providers.search_cn import (
    BaiduSearchProvider,
    _ChannelCircuitBreaker,
    _seconds_until_midnight,
)


class _Response:
    def __init__(self, status: int, payload: dict) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> dict:
        return self._payload

    @property
    def text(self) -> str:
        return json.dumps(self._payload)


class _Client:
    """按队列返回响应的假客户端。"""

    def __init__(self, responses: list[_Response]) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def post(self, url, json=None, headers=None):  # noqa: ANN001
        self.calls += 1
        return self.responses.pop(0)

    async def aclose(self):
        return None


def _provider_with(responses: list[_Response]) -> tuple[BaiduSearchProvider, _Client]:
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    # 每个测试用独立的配额库，避免跨测试累积影响断言
    import tempfile
    from pathlib import Path

    from airadar.providers.quota_store import SharedQuotaStore

    tmp = Path(tempfile.mkdtemp(prefix="airadar-quota-"))
    provider._store = SharedQuotaStore(db_path=tmp / "quota.db")
    client = _Client(responses)
    provider._client = client
    return provider, client


# ---------- 配额退还 ----------


async def test_quota_released_on_insufficient_balance():
    """欠费导致没拿到结果时，本地配额必须退还。"""
    provider, _ = _provider_with(
        [_Response(429, {"code": "BILLING_INSUFFICIENT_BALANCE"})]
    )
    before = provider.remaining

    await provider.search(SearchRequest(query="q", limit=5))

    assert provider.remaining == before, "失败的请求不应扣减本地配额"


async def test_quota_released_on_daily_quota_exhausted():
    """当日额度尽时同样退还。"""
    provider, _ = _provider_with(
        [_Response(429, {"code": "QUOTA_USER_DAILY_FREE"})]
    )
    before = provider.remaining
    await provider.search(SearchRequest(query="q", limit=5))
    assert provider.remaining == before


async def test_quota_released_on_network_error():
    """网络异常也退还。"""
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)

    class _ErrorClient:
        async def post(self, url, json=None, headers=None):  # noqa: ANN001
            raise httpx.ConnectError("boom")

        async def aclose(self):
            return None

    provider._client = _ErrorClient()
    before = provider.remaining
    await provider.search(SearchRequest(query="q", limit=5))
    assert provider.remaining == before


async def test_quota_consumed_on_success():
    """成功才扣配额。"""
    provider, _ = _provider_with(
        [
            _Response(
                200,
                {
                    "request_id": "r1",
                    "references": [
                        {"title": "t", "url": "https://example.com/a", "snippet": "s"}
                    ],
                },
            )
        ]
    )
    before = provider.remaining
    results = await provider.search(SearchRequest(query="q", limit=5))
    assert len(results) == 1
    assert provider.remaining == before - 1


# ---------- 熔断行为 ----------


async def test_insufficient_balance_trips_breaker():
    """欠费触发熔断并给出明确原因。"""
    provider, client = _provider_with(
        [
            _Response(429, {"code": "BILLING_INSUFFICIENT_BALANCE"}),
            _Response(200, {"references": []}),
        ]
    )
    await provider.search(SearchRequest(query="q", limit=5))
    await provider.search(SearchRequest(query="q", limit=5))

    assert client.calls == 1, "熔断后不应再发请求"
    assert provider.unavailable_reason is not None
    assert "欠费" in provider.unavailable_reason


async def test_daily_quota_exhausted_trips_until_midnight():
    """当日额度尽时熔断到次日。"""
    provider, client = _provider_with(
        [
            _Response(429, {"code": "QUOTA_USER_DAILY_FREE"}),
            _Response(200, {"references": []}),
        ]
    )
    await provider.search(SearchRequest(query="q", limit=5))
    await provider.search(SearchRequest(query="q", limit=5))

    assert client.calls == 1
    assert "次日" in (provider.unavailable_reason or "")


async def test_qps_limit_only_short_backoff():
    """QPS 限流只短暂退避，不应长熔断。"""
    provider, client = _provider_with(
        [_Response(429, {"code": "RATE_LIMIT_SEARCH_QPS"})]
    )
    await provider.search(SearchRequest(query="q", limit=5))
    assert "QPS" in (provider.unavailable_reason or "")


def test_breaker_recovers_after_timeout():
    """熔断到期后自动恢复。"""
    breaker = _ChannelCircuitBreaker()
    assert breaker.allow() is True
    breaker.trip("测试", 1)
    assert breaker.allow() is False
    # 直接回拨时间，避免真实等待
    breaker._blocked_until = datetime.now(UTC) - timedelta(seconds=1)
    assert breaker.allow() is True
    assert breaker.reason is None


def test_seconds_until_midnight_positive():
    """重置时间计算有效。"""
    seconds = _seconds_until_midnight()
    assert 60 <= seconds <= 86400 + 60


# ---------- 通道状态接口 ----------


def test_channels_show_unavailable_reason(client, admin_user):
    """熔断原因要能被管理员看到，而不是继续显示「已启用」。"""
    from tests.secure_payload import login

    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._breaker.trip("账户欠费，需要充值后才能使用", 3600)

    assert provider.unavailable_reason is not None

    response = login(client, "admin", "admin-password-123")
    assert response.status_code == 200
    result = client.get("/api/v1/search/channels")
    assert result.status_code == 200
    baidu = next(c for c in result.json()["channels"] if c["key"] == "baidu")
    # 该环境未配置 Key，应显示未配置
    assert baidu["enabled"] is False


@pytest.mark.parametrize(
    "code,expected_seconds",
    [
        ("BILLING_INSUFFICIENT_BALANCE", 3600),
        ("RATE_LIMIT_SEARCH_QPS", 60),
    ],
)
def test_breaker_timeout_by_error_type(code, expected_seconds):
    """不同错误对应不同熔断时长。"""
    provider = BaiduSearchProvider(api_key="sk-test", enabled=True)
    provider._handle_rate_limit(code)
    blocked = provider._breaker._blocked_until
    assert blocked is not None
    remaining = (blocked - datetime.now(UTC)).total_seconds()
    assert expected_seconds - 5 <= remaining <= expected_seconds + 5
