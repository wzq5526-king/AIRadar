"""搜索结果相关性重排。

背景：实测发现 Bing 对中文技术类 query 的排序质量很差——
搜「RAG 评估指标」返回的前 10 条里混着百度百科、GEO 软文营销报告，
完全跑题。原因是 Bing 只做标题字面匹配，不理解「评估指标」这类
意图词。

这里在检索通道之上加一层重排，不改上游请求：

1. **查询构造**：给中文技术 query 补上下文词（如「RAG 评估指标」
   → 「RAG 评估指标 benchmark」），缩小上游的语义空间，
   让返回的候选本身更相关；
2. **重排打分**：按查询词覆盖率、域名权威度、标题质量打分，
   把真正相关的排到前面；
3. **降噪**：过滤明显的营销软文与低质聚合页。

打分只做排序，不做删除——删除交给调用方按需决定，
避免误杀边缘但有用的结果。
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from airadar.providers.contracts import SearchResult

# 域名权威度：官方文档与代码托管优先于个人博客与聚合站。
# 只覆盖技术资讯里最常见的一批站点，不追求穷尽。
_DOMAIN_TIERS: dict[str, int] = {
    "github.com": 100,
    "docs.langchain.com": 95,
    "docs.langchain.org.cn": 95,
    "langchain.com": 92,
    "langchain-cn.com": 90,
    "llamaindex.ai": 92,
    "python.org": 92,
    "pytorch.org": 92,
    "huggingface.co": 90,
    "arxiv.org": 90,
    "readthedocs.io": 85,
    "readthedocs.org": 85,
    "microsoft.com": 85,
    "docs.microsoft.com": 85,
    "learn.microsoft.com": 85,
    "developer.mozilla.org": 85,
    "cloud.tencent.com": 75,
    "developer.aliyun.com": 75,
    "aws.amazon.com": 78,
    "cloud.google.com": 78,
    "ai.google.dev": 80,
    "platform.openai.com": 80,
    "docs.anthropic.com": 80,
    "openai.com": 78,
    "anthropic.com": 78,
    "datawhalechina.github.io": 72,
    "www.zhihu.com": 65,
    "zhuanlan.zhihu.com": 65,
    "zhihu.com": 65,
    "juejin.cn": 62,
    "www.cnblogs.com": 60,
    "cnblogs.com": 60,
    "blog.csdn.net": 50,
    "download.csdn.net": 40,
    "www.runoob.com": 45,
    "runoob.com": 45,
    "baike.baidu.com": 30,
    "baijiahao.baidu.com": 35,
    "www.163.com": 30,
    "www.sohu.com": 28,
    "www.toutiao.com": 25,
}

# 明显是营销软文/通稿的关键词，命中则大幅降权。
# 这些页面在中文技术检索里占比很高但几乎不含有效信息。
_NOISE_TITLE_PATTERNS = (
    "软文",
    "发稿",
    "营销",
    "推广",
    "广告",
    "怎么收费",
    "报价",
    "行业研究报告",
    "白皮书",
    "落地推广",
    "投放",
    "运营指南",
    "引流",
    "获客",
    "承接",
    "代运营",
)

# 中文停用词：出现在标题里不代表匹配，但参与分词会稀释覆盖率。
_STOPWORDS = frozenset(
    ["的", "了", "和", "与", "及", "或", "在", "是", "为", "对", "从", "到", "就", "都", "而", "也", "你", "我", "他", "她", "它", "如何", "什么", "怎么", "哪些", "哪个", "是否", "可以", "应该", "需要", "使用", "进行", "一个", "一种", "the", "a", "an", "of", "for", "and", "or", "in", "on", "at", "to", "is", "are", "was", "were", "be", "been", "with", "how", "what", "why", "which", "when", "where", "who", "does", "do"]
)

# 标题中的分隔符，切词时当边界。
_SPLIT_RE = re.compile(r"[\s\-_/,，、。：:；;！!？?（）()\[\]【】\"'`|+]+")

# 查询构造时补的上下文词：意图词 → 技术检索更聚焦的限定词。
# 只在 query 缺少技术上下文时补，避免把普通问题也改写成技术检索。
_QUERY_HINTS: dict[str, str] = {
    "评估": "评测 benchmark 指标 方法",
    "评测": "benchmark 指标 方法",
    "对比": "对比 优缺点 选型",
    "框架": "框架 选型 架构",
    "选型": "选型 对比 优缺点",
    "教程": "教程 实践 示例",
    "入门": "入门 快速开始 tutorial",
    "部署": "部署 实践 配置",
    "最佳实践": "最佳实践 经验 技巧",
}


def _tokens(text: str) -> list[str]:
    """切词并去掉停用词。"""
    if not text:
        return []
    parts = [p for p in _SPLIT_RE.split(text.lower()) if p]
    kept = [p for p in parts if p not in _STOPWORDS and len(p) > 1]
    # 中文没有空格，短语常被切成长度 1 的碎片，这里补回双字组合
    if text and re.search(r"[\u4e00-\u9fff]", text):
        chars = re.sub(r"[^\u4e00-\u9fff]", "", text)
        for i in range(len(chars) - 1):
            bigram = chars[i : i + 2]
            if bigram not in kept:
                kept.append(bigram)
    return kept


def build_query(query: str) -> str:
    """给查询补上下文词，让上游返回的候选更聚焦。

    只在命中意图词且原查询较短时才补——长查询本身信息量足够，
    追加只会稀释相关性。
    """
    original = query or ""
    cleaned = original.strip()
    if not cleaned or len(cleaned) > 40:
        return original
    for intent, hint in _QUERY_HINTS.items():
        if intent in cleaned:
            # 已经有技术上下文就别重复加
            if any(word in cleaned.lower() for word in ("benchmark", "实践", "实践", "教程", "tutorial", "架构")):
                return cleaned
            return f"{cleaned} {hint}"
    return cleaned


def domain_score(url: str) -> int:
    """域名权威度得分。未知站点给基线分。"""
    host = urlparse(url).netloc.lower()
    if not host:
        return 30
    host = host.removeprefix("www.")
    if host in _DOMAIN_TIERS:
        return _DOMAIN_TIERS[host]
    # 二级域名逐级回退匹配，例如 blog.csdn.net 命中 csdn.net
    parts = host.split(".")
    for i in range(1, len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in _DOMAIN_TIERS:
            return _DOMAIN_TIERS[candidate] - 5
    # github.io 下的项目页（文档站）给中等分
    if host.endswith(".github.io"):
        return 70
    return 50


def coverage_score(query: str, result: SearchResult) -> float:
    """查询词覆盖率：标题命中查询词的比例。

    标题是搜索结果里最强的相关信号——上游排序失准时，
    标题命中度能有效把真相关的结果提上来。
    """
    query_tokens = set(_tokens(query))
    if not query_tokens:
        return 0.0
    title_tokens = set(_tokens(result.title or ""))
    if not title_tokens:
        return 0.0
    hit = len(query_tokens & title_tokens)
    return hit / len(query_tokens)


def title_quality(result: SearchResult) -> float:
    """标题质量：长度适中、无营销词、有信息量。

    过短通常是站点名（如「GitHub」「知乎」），过长往往是堆砌关键词。
    阈值取 8 字：中文技术标题很少比这更短而有信息量。
    """
    title = (result.title or "").strip()
    if not title:
        return 0.0
    score = 1.0
    length = len(title)
    if length < 8:
        score -= 0.4
    elif length > 60:
        score -= 0.3
    if any(pattern in title for pattern in _NOISE_TITLE_PATTERNS):
        score -= 1.2
    if "|" in title or " - " in title:
        # 站点名后缀，如「xxx教程 | 菜鸟教程」
        score -= 0.1
    return max(0.0, score)


def relevance_score(query: str, result: SearchResult) -> float:
    """综合相关性得分。

    权重取向：查询覆盖率最高（决定「是不是在答这个问题」），
    域名权威度次之（决定「内容可不可信」），标题质量做微调。
    """
    coverage = coverage_score(query, result)
    domain = domain_score(result.url) / 100.0
    quality = title_quality(result)
    return coverage * 0.55 + domain * 0.30 + quality * 0.15


def rerank(query: str, results: list[SearchResult]) -> list[SearchResult]:
    """按相关性重排。

    稳定排序：得分相同保持原有顺序（上游顺序本身也含信息）。
    """
    if len(results) <= 1:
        return results
    scored = [(relevance_score(query, r), i, r) for i, r in enumerate(results)]
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in scored]


def is_noise(result: SearchResult) -> bool:
    """是否属于明显的营销软文。

    供调用方决定是否丢弃；重排本身只降权不删除。
    """
    title = result.title or ""
    return any(pattern in title for pattern in _NOISE_TITLE_PATTERNS)
