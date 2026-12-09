"""资讯主类型、事件类型、版本和可解释评分。全过程不调用大模型。"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime

from pydantic import BaseModel


class ContentDimensions(BaseModel):
    primary_type: str
    event_type: str
    version: str | None = None


_RELEASE = re.compile(r"\b(release[sd]?|launch(?:es|ed)?|announc(?:e|ed)|unveil(?:s|ed)?|发布|推出|上线|正式版)\b", re.I)
_UPDATE = re.compile(r"\b(update[sd]?|upgrade[sd]?|beta|rc\b|更新|升级|公测|内测)", re.I)
_TUTORIAL = re.compile(r"\b(tutorial|guide|quickstart|how\s+to|教程|指南|实践|入门)\b", re.I)
_ANALYSIS = re.compile(r"\b(analysis|comparison|benchmark|review|分析|对比|评测|解读)\b", re.I)
_DISCUSSION = re.compile(r"\b(discussion|question|show\s+hn|ask\s+hn|讨论|问答)\b", re.I)
_VERSION = re.compile(r"\bv?(\d+\.\d+(?:\.\d+)?(?:[-+][0-9a-z.-]+)?)\b", re.I)


def classify_dimensions(
    title: str, summary: str | None = None, source: str = ""
) -> ContentDimensions:
    text = f"{title} {summary or ''}".lower()
    title_lower = title.lower()
    if "arxiv" in source.lower() or "arxiv.org" in text:
        primary_type = "research"
    elif any(term in text for term in ("coze", "dify", "workflow", "工作流", "n8n", "flowise")):
        primary_type = "workflow"
    elif any(term in text for term in ("agent", "copilot", "codex", "coding assistant", "cli", "智能体", "编程助手")):
        primary_type = "agent_tool"
    elif any(term in text for term in ("gpt", "claude", "gemini", "qwen", "deepseek", "llama", "kimi", "language model", "foundation model", "大模型", "模型")) or re.search(r"\bmodels?\b", text):
        primary_type = "model"
    elif any(term in text for term in ("langchain", "llamaindex", "pytorch", "tensorflow", "framework", "sdk", "框架")):
        primary_type = "framework"
    elif any(term in text for term in ("github", "open source", "open-source", "repository", "开源项目")):
        primary_type = "project"
    elif any(term in text for term in ("paper", "preprint", "研究", "论文")):
        primary_type = "research"
    elif any(term in text for term in ("gpu", "cuda", "inference", "serving", "算力", "芯片", "部署")):
        primary_type = "infra"
    elif any(term in text for term in ("funding", "acquisition", "investment", "融资", "收购", "投资")):
        primary_type = "industry"
    else:
        primary_type = "other"

    # arXiv 始终保留研究语义，不因标题出现 release/model 而进入发布频道。
    if primary_type == "research":
        event_type = "analysis" if _ANALYSIS.search(title_lower) else "other"
    elif _RELEASE.search(title_lower):
        event_type = "release"
    elif _UPDATE.search(title_lower):
        event_type = "update"
    elif _TUTORIAL.search(text):
        event_type = "tutorial"
    elif _ANALYSIS.search(text):
        event_type = "analysis"
    elif _DISCUSSION.search(text):
        event_type = "discussion"
    else:
        event_type = "other"
    version_match = _VERSION.search(title)
    return ContentDimensions(
        primary_type=primary_type,
        event_type=event_type,
        version=version_match.group(1) if version_match else None,
    )


def actionability_score(title: str, summary: str | None = None) -> float:
    text = f"{title} {summary or ''}".lower()
    signals = {
        "code": ("github.com", "source code", "源码"),
        "docs": ("documentation", "docs", "文档"),
        "demo": ("demo", "playground", "在线体验"),
        "release": ("release", "发布", "版本"),
        "quickstart": ("quickstart", "getting started", "快速开始", "入门"),
        "install": ("pip install", "npm install", "docker", "安装"),
    }
    hits = sum(1 for keywords in signals.values() if any(word in text for word in keywords))
    return min(1.0, 0.2 + hits * 0.2) if hits else 0.0


def freshness_score(published_at: datetime | None, *, now: datetime | None = None) -> float:
    if published_at is None:
        return 0.1
    current = now or datetime.now(UTC)
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    age_hours = max(0.0, (current - published_at).total_seconds() / 3600)
    return round(math.exp(-age_hours / (24 * 14)), 6)
