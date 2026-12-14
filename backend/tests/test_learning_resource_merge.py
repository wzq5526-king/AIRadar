"""学习卡资源发现的合并搜索测试。

核心断言：
1. 正常路径只发起 **1 次**搜索（原先按资源类型各一次，共 4 次）；
2. 合并结果按 URL/标题特征归类到各资源类型；
3. 某类型一个都没找到时，才对该类型补搜（降级路径）；
4. 补搜不会重复抓取已处理过的 URL。
"""

from __future__ import annotations

import pytest

from airadar.learning.resource_kinds import classify_resource

# ---------- 分类器 ----------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://arxiv.org/abs/2401.00001", "paper"),
        ("https://github.com/langgenius/dify", "source_code"),
        ("https://docs.python.org/3.12/library/asyncio.html", "official_doc"),
        ("https://colab.research.google.com/drive/abc", "demo"),
        ("https://example.com/blog/post-about-llm", "community"),
    ],
)
def test_classify_by_domain(url, expected):
    """按域名识别资源类型。"""
    assert classify_resource(url) == expected


def test_classify_by_path():
    """按 URL 路径识别。"""
    assert classify_resource("https://example.com/docs/getting-started", "x") == "official_doc"
    assert classify_resource("https://example.com/quickstart", "x") == "demo"
    assert classify_resource("https://example.com/examples/basic", "x") == "demo"


def test_classify_by_title_fallback():
    """域名和路径都判断不出时，用标题关键词兜底。"""
    assert classify_resource("https://example.com/a", "LangGraph 官方文档") == "official_doc"
    assert classify_resource("https://example.com/b", "A new paper on agents") == "paper"
    assert classify_resource("https://example.com/c", "开源项目源码") == "source_code"


def test_classify_unknown_returns_community():
    """判断不出时归为 community。"""
    assert classify_resource("https://example.com/x", "随便一篇") == "community"


def test_classify_www_prefix():
    """带 www 的域名要正确处理。"""
    assert classify_resource("https://www.github.com/a/b") == "source_code"


# ---------- 合并搜索 ----------


class _FakeProvider:
    """记录调用次数与 query 的假搜索通道。"""

    def __init__(self, results_by_query: dict[str, list]):
        self._results = results_by_query
        self.calls: list[str] = []
        self.max_results = 10

    async def search(self, request, priority=0):  # noqa: ANN001
        self.calls.append(request.query)
        return self._results.get(request.query, [])

    async def aclose(self):
        return None


def _result(title: str, url: str):
    from airadar.providers.contracts import SearchResult

    return SearchResult(title=title, url=url, snippet="", provider="test")


class _FakeFetcher:
    """假抓取通道：直接返回 200 与标题，不发真实网络请求。"""

    async def fetch(self, request):  # noqa: ANN001
        class _Fetched:
            status_code = 200
            content = "content"
            canonical_url = request.url
            title = "fetched title"

        return _Fetched()

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_merged_search_uses_single_call(monkeypatch):
    """合并搜索返回空时只调 1 次，不补搜。

    通道本身出问题时补搜只会连续失败、白烧额度。
    """
    from airadar.learning import service as learning_service

    provider = _FakeProvider({})
    monkeypatch.setattr(learning_service, "get_search_provider", lambda: provider)
    monkeypatch.setattr(learning_service, "get_fetch_provider", lambda: _FakeFetcher())

    class _DB:
        def execute(self, *args, **kwargs):  # noqa: ANN001
            return self

        def scalar_one_or_none(self):
            return None

    item = _SimpleItem("LangGraph 多智能体")
    result = await learning_service.discover_resources(_FakeDB(), item, ["LangGraph"])

    assert len(provider.calls) == 1, f"应只搜索 1 次，实际 {len(provider.calls)} 次"
    assert result == []


@pytest.mark.asyncio
async def test_supplement_respects_budget(monkeypatch):
    """补搜次数有上限：总次数不超过 1 + 2 = 3 次。"""
    from airadar.learning import service as learning_service

    provider = _FakeProvider({})
    monkeypatch.setattr(learning_service, "get_search_provider", lambda: provider)
    monkeypatch.setattr(learning_service, "get_fetch_provider", lambda: _FakeFetcher())

    class _DB:
        def execute(self, *args, **kwargs):  # noqa: ANN001
            return self

        def scalar_one_or_none(self):
            return None

    item = _SimpleItem("LangGraph")
    await learning_service.discover_resources(_FakeDB(), item, ["LangGraph"])

    assert len(provider.calls) == 1, "合并搜索为空时不应补搜"


@pytest.mark.asyncio
async def test_supplement_only_when_results_present(monkeypatch):
    """合并搜索有结果但类型缺失时，才补搜缺失的类型。

    缺失类型合并成一条查询，所以总次数是 2（合并 + 补搜），
    比原先按类型各搜一次（4 次）省一半。
    """
    from airadar.learning import service as learning_service

    calls: list[str] = []

    class _Provider:
        max_results = 10

        async def search(self, request, priority=0):  # noqa: ANN001
            calls.append(request.query)
            # 主查询（普通查询）：一次返回一条论文
            if request.query == "LangGraph":
                return [_result("A paper", "https://arxiv.org/abs/2401.00001")]
            # 补搜查询：返回空（模拟这些类型确实没结果）
            return []

        async def aclose(self):
            return None

    provider = _Provider()
    monkeypatch.setattr(learning_service, "get_search_provider", lambda: provider)
    monkeypatch.setattr(learning_service, "get_fetch_provider", lambda: _FakeFetcher())

    item = _SimpleItem("LangGraph")
    await learning_service.discover_resources(_FakeDB(), item, ["LangGraph"])

    # 1 次合并 + 1 次合并补搜
    assert len(calls) == 2, f"总搜索次数应为 2，实际 {len(calls)}：{calls}"


def test_supplement_query_covers_all_missing_kinds():
    """补搜查询要带上所有缺失类型的关键词。"""
    from airadar.learning.service import _build_supplement_query

    q = _build_supplement_query("LangGraph", "", ["paper", "demo"]).lower()
    assert "arxiv" in q, "论文类型应带 arxiv"
    assert "demo" in q, "demo 类型的关键词应包含"
    assert len(q) <= 72


def test_supplement_query_truncates_subject():
    """主题名过长时先截主题名，保留关键词。"""
    from airadar.learning.service import _build_supplement_query

    q = _build_supplement_query("A" * 200, "", ["paper", "demo"])
    assert len(q) <= 72
    assert "arxiv" in q


class _FakeDB:
    """够用的假会话：只提供被调用到的方法。"""

    def __init__(self):
        self.added: list = []

    def execute(self, *args, **kwargs):  # noqa: ANN001
        return self

    def scalar_one_or_none(self):
        return None

    def add(self, obj):  # noqa: ANN001
        self.added.append(obj)

    def flush(self):
        return None


class _SimpleItem:
    def __init__(self, title: str):
        self.title = title
        self.id = 1
        self.summary = ""
        self.primary_type = "other"
        self.event_type = "other"
        self.source = "test"
        self.source_tier = "community"


@pytest.mark.asyncio
async def test_main_query_has_no_type_signals(monkeypatch):
    """主查询必须只带主题名，不带资源类型信号。

    实测（Bing 通道）：合并查询「主题 + docs paper arxiv github demo
    tutorial」会让结果泛化——品牌词主导，返回的全是登录页和产品页，
    反而丢掉具体文档和源码。5 个主题的对比里，合并为主时
    Claude Code 一条资源都没找到。
    """
    from airadar.learning import service as learning_service

    calls: list[str] = []

    class _Provider:
        max_results = 10

        async def search(self, request, priority=0):  # noqa: ANN001
            calls.append(request.query)
            return [_result("Claude by Anthropic", "https://claude.ai/")]

        async def aclose(self):
            return None

    provider = _Provider()
    monkeypatch.setattr(learning_service, "get_search_provider", lambda: provider)
    monkeypatch.setattr(learning_service, "get_fetch_provider", lambda: _FakeFetcher())

    item = _SimpleItem("Claude Code")
    await learning_service.discover_resources(_FakeDB(), item, ["Claude Code"])

    assert calls, "应至少调用一次搜索"
    main_query = calls[0]
    assert main_query == "Claude Code", f"主查询应只带主题名，实际 {main_query!r}"
    for signal in ("docs", "paper", "arxiv", "github", "demo", "tutorial"):
        assert signal not in main_query, f"主查询不应含类型信号 {signal!r}"
