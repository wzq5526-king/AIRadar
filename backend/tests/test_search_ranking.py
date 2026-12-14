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


# ---------- 噪音过滤 ----------


def test_topic_drift_filters_event_news():
    """搜技术问题时返回的会议新闻稿应被剔除。"""
    from airadar.providers.ranking import topic_drift

    query = "大模型微调 LoRA 实践"
    news = _r("2026昇腾开源软件大会在京成功举办", "https://baijiahao.baidu.com/s?id=1")
    assert topic_drift(query, news) is True


def test_topic_drift_keeps_matching_result():
    """标题命中查询词的不算跑题。"""
    from airadar.providers.ranking import topic_drift

    query = "大模型微调 LoRA 实践"
    good = _r("用昇腾128卡做LoRA微调,训练速度能到什么水平", "https://cj.sina.com.cn/x")
    assert topic_drift(query, good) is False


def test_topic_drift_filters_sales_title():
    """站方推销话术被剔除。"""
    from airadar.providers.ranking import topic_drift

    query = "私有化部署 AI 知识库"
    ad = _r("私有化部署AI知识库系统|2026优质开发厂商推荐", "https://163.com/x")
    assert topic_drift(query, ad) is True


def test_filter_noise_removes_event_news():
    """过滤流程剔除会议新闻。"""
    from airadar.providers.ranking import filter_noise

    query = "大模型微调 LoRA 实践"
    results = [
        _r("昇腾开源软件大会在京成功举办", "https://baijiahao.baidu.com/s?id=1"),
        _r("用昇腾128卡做LoRA微调训练速度实测", "https://cj.sina.com.cn/x"),
    ]
    kept = filter_noise(query, results)
    assert len(kept) == 1
    assert "LoRA" in kept[0].title


def test_filter_noise_keeps_all_when_relevant():
    """相关结果不该被误删。"""
    from airadar.providers.ranking import filter_noise

    query = "RAG 评估指标"
    results = [
        _r("RAG 评估指标 benchmark 完整指南", "https://github.com/a"),
        _r("给 RAG 做自动评测,靠肉眼调 prompt 的日子受够了", "https://example.com/b"),
    ]
    assert len(filter_noise(query, results)) == 2


# ---------- 域名配额分散 ----------


def test_diversify_limits_same_host():
    """同一域名最多占 max_per_host 条。"""
    from airadar.providers.ranking import diversify

    results = [_r(f"A{i}", f"https://163.com/x{i}") for i in range(5)]
    diversified = diversify(results, max_per_host=2)
    assert len(diversified) == 5, "不应丢结果"
    head = diversified[:2]
    assert all("163.com" in r.url for r in head)


def test_diversify_preserves_other_results():
    """不同域名不受影响，顺序稳定。"""
    from airadar.providers.ranking import diversify

    results = [
        _r("A", "https://github.com/a"),
        _r("B", "https://163.com/b"),
        _r("C", "https://163.com/c"),
        _r("D", "https://163.com/d"),
    ]
    diversified = diversify(results, max_per_host=2)
    assert diversified[0].title == "A"
    assert len([r for r in diversified if "163.com" in r.url]) == 3


def test_rerank_diversifies_after_scoring():
    """重排后仍执行域名配额。"""
    from airadar.providers.ranking import rerank

    query = "Agent 框架"
    results = [
        _r("Agent 框架详解", "https://163.com/a"),
        _r("Agent 框架详解二", "https://163.com/b"),
        _r("Agent 框架详解三", "https://163.com/c"),
        _r("Agent 框架源码", "https://github.com/d"),
    ]
    ranked = rerank(query, results, max_per_host=2)
    first_two_hosts = [r.url for r in ranked[:2]]
    assert len(set(first_two_hosts)) == 2, "前两条应来自不同域名"


def test_rerank_never_returns_empty():
    """全部被判为噪音时，宁可返回原始结果。"""
    from airadar.providers.ranking import rerank

    query = "某主题"
    results = [_r("大会圆满举办", "https://news.qq.com/a")]
    assert len(rerank(query, results)) == 1


# ---------- 域名惩罚 ----------


def test_low_quality_host_scored_lower():
    """高频低质站点得分低于同等质量站点。"""
    from airadar.providers.ranking import domain_score

    assert domain_score("https://baijiahao.baidu.com/x") < domain_score("https://github.com/x")
    assert domain_score("https://163.com/x") < domain_score("https://cloud.tencent.com/x")


def test_generic_title_detected():
    """泛标题被识别。"""
    from airadar.providers.ranking import is_generic_title

    assert is_generic_title(_r("一文读懂：大模型RAG", "https://x.com/a")) is True
    assert is_generic_title(_r("RAG 评估指标 3 个方法", "https://x.com/a")) is False


def test_diversify_keeps_top_result_first():
    """软分散不能把最高分的结果挤下去。"""
    from airadar.providers.ranking import diversify

    results = [
        _r("最相关", "https://github.com/best"),
        _r("A", "https://163.com/a"),
        _r("B", "https://163.com/b"),
        _r("C", "https://163.com/c"),
    ]
    diversified = diversify(results, max_per_host=2)
    assert diversified[0].title == "最相关"


def test_diversify_breaks_long_runs():
    """同域名连续超过上限后会被下移。"""
    from airadar.providers.ranking import diversify

    results = [_r(f"T{i}", f"https://163.com/x{i}") for i in range(6)]
    diversified = diversify(results, max_per_host=2)
    hosts = [r.url for r in diversified]
    # 连续同域名不应超过 3 条（上限 2 + 允许的下移窗口）
    run = 1
    for i in range(1, len(hosts)):
        if hosts[i] == hosts[i - 1]:
            run += 1
        else:
            run = 1
        assert run <= 3, f"第 {i} 条附近出现 {run} 条连续同域名"


def test_diversify_keeps_all_results():
    """分散不丢结果。"""
    from airadar.providers.ranking import diversify

    results = [_r(f"T{i}", f"https://h{i}.com/x") for i in range(9)]
    results += [_r(f"X{i}", "https://same.com/x") for i in range(5)]
    assert len(diversify(results, max_per_host=2)) == 14
