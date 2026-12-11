"""检索条数上限与通道能力分配的测试。"""

from __future__ import annotations

import pytest

from airadar.providers.contracts import SearchRequest, SearchResult
from airadar.providers.search import ResilientSearchProvider


class _FakeProvider:
    """可配置的假通道。"""

    def __init__(self, name: str, count: int, cap: int) -> None:
        self.name = name
        self.count = count
        self._cap = cap
        self.requested: list[int] = []
        self.closed = False

    @property
    def max_results(self) -> int:
        return self._cap

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        self.requested.append(request.limit)
        n = min(request.limit, self.count)
        return [
            SearchResult(
                title=f"{self.name}-{i}",
                url=f"https://{self.name}.example.com/{i}",
                provider=self.name,
            )
            for i in range(n)
        ]

    async def aclose(self) -> None:
        self.closed = True


def _make_provider(primary, extras) -> ResilientSearchProvider:
    provider = ResilientSearchProvider()
    provider._primary = primary
    provider._extras = list(extras)
    return provider


async def test_primary_cap_limits_primary_request():
    """主路请求量不超过它的物理上限，避免无用请求。"""
    primary = _FakeProvider("bing", count=10, cap=10)
    provider = _make_provider(primary, [])

    await provider.search(SearchRequest(query="q", limit=30))

    assert primary.requested == [10], "主路应只请求自己能力上限内的条数"


async def test_extras_fill_gap_left_by_primary():
    """主路给不满时，补充通道补齐缺口。"""
    primary = _FakeProvider("bing", count=10, cap=10)
    extra = _FakeProvider("baidu", count=20, cap=20)
    provider = _make_provider(primary, [extra])

    results = await provider.search(SearchRequest(query="q", limit=30))

    # 主路要 10，缺口 20 交给补充通道
    assert extra.requested == [20]
    assert len(results) == 30
    assert len([r for r in results if r.provider == "bing"]) == 10
    assert len([r for r in results if r.provider == "baidu"]) == 20


async def test_extra_takes_few_when_primary_satisfies_limit():
    """主路已满足条数时，补充通道只取少量用于多样性。"""
    from airadar.providers.search import _EXTRA_SLOTS

    primary = _FakeProvider("bing", count=10, cap=10)
    extra = _FakeProvider("baidu", count=20, cap=20)
    provider = _make_provider(primary, [extra])

    results = await provider.search(SearchRequest(query="q", limit=5))

    assert extra.requested == [_EXTRA_SLOTS], "主路够用时补充通道只应取少量"
    assert len(results) == 5
    # 补充通道的结果只占预留槽位，其余留给主路
    assert len([r for r in results if r.provider == "baidu"]) == _EXTRA_SLOTS
    assert len([r for r in results if r.provider == "bing"]) == 5 - _EXTRA_SLOTS


async def test_extra_request_respects_its_own_cap():
    """补充通道的请求量不超过自己的上限。"""
    primary = _FakeProvider("bing", count=10, cap=10)
    extra = _FakeProvider("zhipu", count=50, cap=50)
    provider = _make_provider(primary, [extra])

    await provider.search(SearchRequest(query="q", limit=100))

    # 缺口 = 100 - 10 = 90，但智谱上限 50
    assert extra.requested == [50]


async def test_extra_slots_capped_when_primary_is_enough():
    """主路够用时，补充通道占比受 _EXTRA_SLOTS 限制。"""
    from airadar.providers.search import _EXTRA_SLOTS

    primary = _FakeProvider("bing", count=30, cap=30)
    extra = _FakeProvider("baidu", count=20, cap=20)
    provider = _make_provider(primary, [extra])

    results = await provider.search(SearchRequest(query="q", limit=30))

    baidu_rows = [r for r in results if r.provider == "baidu"]
    assert len(baidu_rows) == _EXTRA_SLOTS, "补充通道占比应受限，否则主路结果被挤掉"
    assert len([r for r in results if r.provider == "bing"]) == 30 - _EXTRA_SLOTS


async def test_extra_fills_shortfall_beyond_slots():
    """主路给不满时，补充通道要补齐缺口（不受 _EXTRA_SLOTS 限制）。

    Bing 网页版硬上限只有 10 条，用户要 30 条时全靠补充通道补齐。
    """
    primary = _FakeProvider("bing", count=10, cap=10)
    extra = _FakeProvider("baidu", count=20, cap=20)
    provider = _make_provider(primary, [extra])

    results = await provider.search(SearchRequest(query="q", limit=30))

    baidu_rows = [r for r in results if r.provider == "baidu"]
    assert len(baidu_rows) == 20, "主路的缺口应由补充通道补齐"
    assert len(results) == 30


@pytest.mark.parametrize("limit", [1, 5, 10, 20, 30, 50, 100])
async def test_results_never_exceed_limit(limit):
    """无论请求多少条，返回都不超过 limit。"""
    primary = _FakeProvider("bing", count=10, cap=10)
    extra = _FakeProvider("baidu", count=20, cap=20)
    provider = _make_provider(primary, [extra])

    results = await provider.search(SearchRequest(query="q", limit=limit))
    assert len(results) <= limit
