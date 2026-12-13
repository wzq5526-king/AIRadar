"""搜索结果相关性重排的测试。"""

from __future__ import annotations

from airadar.providers.contracts import SearchResult
from airadar.providers.ranking import (
    build_query,
    coverage_score,
    domain_score,
    is_noise,
    rerank,
    title_quality,
)


def _r(title: str, url: str, provider: str = "bing") -> SearchResult:
    return SearchResult(title=title, url=url, provider=provider)


# ---------- 查询构造 ----------


def test_build_query_adds_context_for_intent_words():
    """意图词补上下文，缩小上游语义空间。"""
    assert "benchmark" in build_query("RAG 评估指标")
    assert "对比" in build_query("Agent 框架对比")
    assert "教程" in build_query("LangChain 教程")


def test_build_query_leaves_normal_query_alone():
    """普通查询不改写。"""
    assert build_query("今天北京天气") == "今天北京天气"
    assert build_query("Python 装饰器") == "Python 装饰器"


def test_build_query_keeps_long_query():
    """长查询本身信息量足够，不追加。"""
    long_query = "如何使用 LangChain 搭建一个带记忆的 Agent 并接入向量数据库做检索"
    assert build_query(long_query) == long_query


def test_build_query_empty():
    """空查询安全。"""
    assert build_query("") == ""
    assert build_query("   ") == "   "


def test_build_query_avoids_duplicate_context():
    """已有技术上下文时不重复追加。"""
    result = build_query("RAG 评估 benchmark")
    assert result.count("benchmark") == 1


# ---------- 域名权威度 ----------


def test_domain_score_prefers_official_docs():
    """官方文档分高于个人博客。"""
    assert domain_score("https://github.com/foo/bar") > domain_score("https://blog.csdn.net/x")
    assert domain_score("https://docs.langchain.com/x") > domain_score("https://www.runoob.com/x")


def test_domain_score_handles_unknown():
    """未知站点给基线分，不报错。"""
    assert domain_score("https://unknown-site-xyz.com/a") > 0
    assert domain_score("") > 0


def test_domain_score_subdomain_fallback():
    """二级域名能回退匹配。"""
    assert domain_score("https://blog.csdn.net/article") == domain_score("https://csdn.net/x")


# ---------- 覆盖率 ----------


def test_coverage_score_higher_for_matching_title():
    """标题命中查询词则覆盖率更高。"""
    query = "RAG 评估指标"
    hit = _r("RAG 评估指标有哪些", "https://example.com/a")
    miss = _r("百度百科 检索增强生成", "https://baike.baidu.com/x")
    assert coverage_score(query, hit) > coverage_score(query, miss)


def test_coverage_score_handles_chinese():
    """中文短语能正确切词匹配。"""
    query = "LangChain 教程"
    result = _r("LangChain 中文教程", "https://example.com/a")
    assert coverage_score(query, result) > 0


# ---------- 标题质量 ----------


def test_title_quality_penalizes_noise():
    """营销软文标题被压低。"""
    normal = title_quality(_r("RAG 评估指标综述", "https://example.com/a"))
    noise = title_quality(_r("从争排名到争采信：GEO 软文发稿的核心概念", "https://x.com/a"))
    assert normal > noise


def test_title_quality_penalizes_too_short():
    """过短标题（站点名）被压低。"""
    assert title_quality(_r("GitHub", "https://github.com/x")) < title_quality(
        _r("RAG 评估指标完整指南", "https://example.com/x")
    )


def test_is_noise_detects_marketing():
    """识别营销软文。"""
    assert is_noise(_r("智能搜索生成行业研究报告", "https://x.com/a")) is True
    assert is_noise(_r("RAG 评估指标综述", "https://example.com/a")) is False


# ---------- 重排 ----------


def test_rerank_promotes_relevant_result():
    """相关的结果被提到前面。"""
    query = "RAG 评估指标"
    results = [
        _r("百度百科 检索增强生成", "https://baike.baidu.com/x"),
        _r("从争排名到争采信：GEO软文发稿", "https://biz.ifeng.com/x"),
        _r("RAG 评估指标 benchmark 方法综述", "https://github.com/a/b"),
    ]
    ranked = rerank(query, results)
    assert "RAG 评估指标" in ranked[0].title


def test_rerank_is_stable_for_equal_scores():
    """同分保持原顺序。"""
    query = "test"
    results = [
        _r("Same Title A", "https://example.com/a"),
        _r("Same Title B", "https://example.com/b"),
    ]
    ranked = rerank(query, results)
    assert [r.title for r in ranked] == ["Same Title A", "Same Title B"]


def test_rerank_keeps_all_results():
    """重排不丢结果。"""
    query = "q"
    results = [_r(f"Result {i}", f"https://example.com/{i}") for i in range(8)]
    assert len(rerank(query, results)) == 8


def test_rerank_empty():
    """空列表安全。"""
    assert rerank("q", []) == []


def test_rerank_single():
    """单条安全。"""
    single = [_r("Only", "https://example.com/a")]
    assert rerank("q", single) == single


# ---------- URL 归一化 ----------


def test_canonicalize_merges_zhihu_domains():
    """知乎两种域名指向同一篇文章，应归一化成一条。"""
    from airadar.providers.search import canonicalize_url

    a = canonicalize_url("https://www.zhihu.com/p/675509396")
    b = canonicalize_url("https://zhuanlan.zhihu.com/p/675509396")
    assert a == b, "知乎专栏的两种域名应归一化"


def test_canonicalize_keeps_other_sites_distinct():
    """其它站点不受影响。"""
    from airadar.providers.search import canonicalize_url

    a = canonicalize_url("https://zhihu.com/p/1")
    b = canonicalize_url("https://cnblogs.com/p/1")
    assert a != b
