"""资源类型识别。

用于「一次搜索、多类资源」的场景：合并搜索后拿到一批候选结果，
按 URL 与标题特征判断每条属于哪一类资源。

识别依据按可靠性排序：
1. **域名特征**（最可靠）——arxiv.org 一定是论文，github.com 一定是源码；
2. **URL 路径特征**——/docs/、/quickstart 这类路径；
3. **标题关键词**（兜底）——「官方文档」「论文」等字样。
"""

from __future__ import annotations

from urllib.parse import urlparse

# 各类型的判定规则。域名精确匹配优先级最高。
_DOMAIN_RULES: dict[str, tuple[str, ...]] = {
    "paper": (
        "arxiv.org",
        "paperswithcode.com",
        "aclanthology.org",
        "openreview.net",
        "semanticscholar.org",
        "huggingface.co/papers",
    ),
    "source_code": (
        "github.com",
        "gitlab.com",
        "gitee.com",
        "codeberg.org",
        "bitbucket.org",
    ),
    "official_doc": (
        "docs.python.org",
        "developer.mozilla.org",
        "pytorch.org",
        "tensorflow.org",
        "huggingface.co/docs",
        "readthedocs.io",
        "docs.djangoproject.com",
    ),
    "demo": (
        "colab.research.google.com",
        "codesandbox.io",
        "stackblitz.com",
        "replit.com",
        "observablehq.com",
        "streamlit.app",
        "gradio.app",
        "huggingface.co/spaces",
    ),
}

# URL 路径里出现这些片段时判定的类型
_PATH_RULES: tuple[tuple[str, str], ...] = (
    ("/docs/", "official_doc"),
    ("/doc/", "official_doc"),
    ("/documentation", "official_doc"),
    ("/reference", "official_doc"),
    ("/api-reference", "official_doc"),
    ("/quickstart", "demo"),
    ("/tutorial", "tutorial"),
    ("/examples", "demo"),
    ("/example", "demo"),
    ("/getting-started", "tutorial"),
    ("/playground", "demo"),
    ("/demo", "demo"),
)

# 标题关键词兜底。顺序有意义：越靠前越具体。
_TITLE_RULES: tuple[tuple[str, str], ...] = (
    ("arxiv", "paper"),
    ("paper", "paper"),
    ("论文", "paper"),
    ("preprint", "paper"),
    ("github", "source_code"),
    ("gitlab", "source_code"),
    ("源码", "source_code"),
    ("源代码", "source_code"),
    ("repository", "source_code"),
    ("open source", "source_code"),
    ("开源", "source_code"),
    ("official documentation", "official_doc"),
    ("official docs", "official_doc"),
    ("documentation", "official_doc"),
    ("文档", "official_doc"),
    ("api reference", "official_doc"),
    ("quickstart", "demo"),
    ("getting started", "tutorial"),
    ("tutorial", "tutorial"),
    ("教程", "tutorial"),
    ("demo", "demo"),
    ("playground", "demo"),
    ("示例", "demo"),
    ("实战", "tutorial"),
)


def classify_resource(url: str, title: str = "") -> str:
    """判断一条结果属于哪类资源。

    判断不出时返回 "community"——学习卡允许引用不确定类型的资源，
    但置信度会低一些。
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.lower()
    text = (title or "").lower()

    # 1. 域名规则
    for kind, domains in _DOMAIN_RULES.items():
        for domain in domains:
            if host == domain or host.endswith("." + domain):
                # huggingface.co/papers 这类带路径的规则单独处理
                if "/" in domain and domain not in host:
                    continue
                return kind

    # 2. 路径规则
    for fragment, kind in _PATH_RULES:
        if fragment in path:
            return kind

    # 3. 标题关键词兜底
    for keyword, kind in _TITLE_RULES:
        if keyword in text:
            return kind

    return "community"
