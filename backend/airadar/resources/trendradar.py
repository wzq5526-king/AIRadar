"""TrendRadar Item 投影。

只读上游 SQLite，不修改 TrendRadar 的任何表。
按 PRD 第 9.3 节要求，通过独立适配器对接，保持上游可随时合并更新。
"""

from __future__ import annotations

import html
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.logging import get_logger
from airadar.core.retention import is_expired
from airadar.providers.search import canonicalize_url
from airadar.resources.classify import category_labels, classify_item
from airadar.resources.dimensions import actionability_score, classify_dimensions, freshness_score
from airadar.storage.models import Item

logger = get_logger("trendradar")

# AI 相关性判定：标题命中任一即视为 AI 领域资讯。
# TrendRadar 侧已把信源收敛到 AI 垂直源，这里是第二道闸门，
# 防止个别源混入的泛科技/社会新闻进入资讯流。
AI_KEYWORDS = (
    # 模型与厂商
    "ai",
    "artificial intelligence",
    "machine learning",
    "deep learning",
    "neural network",
    "llm",
    "gpt",
    "chatgpt",
    "claude",
    "gemini",
    "llama",
    "qwen",
    "deepseek",
    "mistral",
    "mixtral",
    "grok",
    "kimi",
    "moonshot",
    "doubao",
    "ernie",
    "hunyuan",
    "openai",
    "anthropic",
    "meta ai",
    "nvidia",
    "transformer",
    "diffusion",
    "multimodal",
    "foundation model",
    # 技术与工程
    "fine-tun",
    "fine tun",
    "rag",
    "inference",
    "training",
    "embedding",
    "vector database",
    "agent",
    "mcp",
    "copilot",
    "prompt",
    "context window",
    "token",
    "benchmark",
    "reinforcement learning",
    "rlhf",
    "distillation",
    "quantization",
    "vllm",
    "pytorch",
    "tensorflow",
    "langchain",
    "llamaindex",
    "transformers",
    "diffusers",
    "accelerate",
    "peft",
    "cuda",
    "gpu",
    "tpu",
    # 中文
    "人工智能",
    "大模型",
    "大語模型",
    "机器学习",
    "机器学习",
    "深度学习",
    "神经网络",
    "智能体",
    "多模态",
    "推理模型",
    "微调",
    "预训练",
    "开源模型",
    "算力",
    "芯片",
    "英伟达",
    "参数",
    "算法",
)

# 平台 ID → 来源级别。官方/一手来源级别更高。
OFFICIAL_PLATFORMS = {
    "openai",
    "anthropic",
    "google",
    "deepseek",
    "qwen",
    "github",
    "huggingface",
    "arxiv",
    "hackernews",
    "hugging-face",
    # RSS 源 ID（TrendRadar 的 rss feeds 用 id 标识平台）
    "openai-news",
    "huggingface-blog",
    "arxiv-ai-ml",
    "nvidia-blog",
    "aws-ml-blog",
}

VERIFIED_PLATFORMS = {
    "36kr",
    "jiqizhixin",
    "qbitai",
    "infoq",
    "infoq-cn",
    "csdn",
    "cnbeta",
    "ithome",
    "solidot",
}

MEDIA_PLATFORMS = {
    "the-decoder",
    "techcrunch",
    "techcrunch-ai",
    "venturebeat",
    "huxiu",
    "tmtpost",
    "geekpark",
}

# AI 垂直信源的可读名称集合。
# 只有这些源的条目属于「专业 AI 资讯」，社区源命中关键词的多是蹭热点内容。
#
# 名称必须与 TrendRadar 配置里的 feeds[].name 完全一致，否则条目会被
# vertical_only 过滤掉（表现为「抓到了但一条都没进库」）。
# 2026-12-11 调整：Google AI 博客与 GitHub AI & ML 在本网络下频繁
# SSL 失败/限流，已换为 InfoQ 中文、TechCrunch AI、AWS 机器学习博客、
# NVIDIA 博客；三个 arXiv RSS 合并为 arXiv API 一次多分类查询。
AI_VERTICAL_SOURCES = {
    "Hugging Face 博客",
    "OpenAI 官方",
    "arXiv AI 与机器学习",
    "InfoQ 中文",
    "TechCrunch AI",
    "AWS 机器学习博客",
    "NVIDIA 博客",
    "机器之心",
    "量子位",
    "InfoQ",
    "36氪",
}


def classify_source_tier(platform_id: str) -> str:
    """根据平台判断来源级别。"""
    key = (platform_id or "").strip().lower()
    if key in OFFICIAL_PLATFORMS:
        return "official"
    if key in VERIFIED_PLATFORMS:
        return "verified"
    if key in MEDIA_PLATFORMS:
        return "media"
    return "community"


def is_ai_related(title: str, summary: str | None = None) -> bool:
    """判断一条资讯是否属于 AI 领域。

    只看标题命中 AI 关键词。摘要不参与判断——
    RSS 摘要常含站点导航、版权声明等噪声，反而会引入误判。
    """
    if not title:
        return False
    lowered = title.lower()
    return any(keyword in lowered for keyword in AI_KEYWORDS)


def _clean_summary(raw: str | None) -> str | None:
    """清洗 RSS 摘要。

    RSS 摘要常带 HTML 标签和站点导航噪声，这里剥离标签并截断，
    让学习卡生成能直接用这段摘要作为素材。
    """
    if not raw:
        return None
    text = re.sub(r"(?s)<(script|style).*?</\1>", " ", raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text[:600]


def relevance_score(title: str, platform_id: str) -> float:
    """给 AI 资讯打分：来源级别主导，关键词密度仅作微调。

    分值范围 0.1 - 1.0，用于资讯流排序。

    设计要点：官方一手源（模型厂商、框架官方博客、arXiv）的内容价值
    普遍高于社区讨论，所以来源级别给足权重差；关键词命中数只做
    0.05 以内的微调，避免"标题里 AI 出现多次"的水货靠关键词密度虚高。
    """
    tier = classify_source_tier(platform_id)
    base = {
        "official": 0.80,
        "verified": 0.65,
        "media": 0.55,
        "community": 0.40,
    }[tier]
    lowered = (title or "").lower()
    hits = sum(1 for keyword in AI_KEYWORDS if keyword in lowered)
    # 命中越多说明越核心，但收益递减，最多加 0.05
    bonus = min(hits, 5) * 0.01
    return round(min(base + bonus, 1.0), 3)


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def read_trendradar_items(db_dir: Path, days: int = 3) -> list[dict]:
    """读取 TrendRadar 最近的资讯条目。

    TrendRadar 分两个存储：
      - output/news/YYYY-MM-DD.db  热榜平台数据（news_items 表）
      - output/rss/YYYY-MM-DD.db   RSS 订阅数据（rss_items 表，含 summary）

    两者合并返回，platform_id 统一用平台/源 ID，source_name 存可读名称。
    日期按配置的时区（默认 Asia/Shanghai）计算，与 TrendRadar 的分库口径保持一致。
    """
    from airadar.core.config import get_settings

    settings = get_settings()
    try:
        local_tz = ZoneInfo(settings.quota_timezone)
    except Exception:  # noqa: BLE001
        local_tz = UTC

    today = datetime.now(local_tz)
    rows: list[dict] = []

    for offset in range(days):
        day = today - timedelta(days=offset)
        stamp = day.strftime("%Y-%m-%d")
        rows.extend(_read_news_db(db_dir / "news" / f"{stamp}.db"))
        rows.extend(_read_rss_db(db_dir / "rss" / f"{stamp}.db"))

    return rows


def _read_news_db(db_path: Path) -> list[dict]:
    """读取热榜平台数据（news_items 表）。"""
    if not db_path.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        query = """
            SELECT n.id, n.title, n.url, n.platform_id, n.rank,
                   n.first_crawl_time, n.last_crawl_time,
                   p.name AS platform_name
            FROM news_items n
            LEFT JOIN platforms p ON p.id = n.platform_id
            WHERE n.url IS NOT NULL AND n.url != ''
            ORDER BY n.rank ASC
        """
        rows = [
            {
                "external_item_id": f"trendradar:news:{row['id']}",
                "title": row["title"],
                "summary": None,
                "url": row["url"],
                "platform_id": row["platform_id"] or "unknown",
                "source_name": row["platform_name"] or row["platform_id"] or "unknown",
                "rank": row["rank"] or 0,
                "published_at": _parse_time(row["last_crawl_time"]),
            }
            for row in conn.execute(query)
        ]
        conn.close()
        return rows
    except sqlite3.Error as exc:
        logger.warning("trendradar.news_read_failed", path=str(db_path), error=str(exc))
        return []


def _read_rss_db(db_path: Path) -> list[dict]:
    """读取 RSS 订阅数据（rss_items 表，含 summary 正文摘要）。"""
    if not db_path.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        query = """
            SELECT i.id, i.title, i.summary, i.url, i.feed_id, i.published_at,
                   i.last_crawl_time, f.name AS feed_name
            FROM rss_items i
            LEFT JOIN rss_feeds f ON f.id = i.feed_id
            WHERE i.url IS NOT NULL AND i.url != ''
        """
        rows = [
            {
                "external_item_id": f"trendradar:rss:{row['id']}",
                "title": row["title"],
                "summary": row["summary"],
                "url": row["url"],
                "platform_id": row["feed_id"] or "unknown",
                "source_name": row["feed_name"] or row["feed_id"] or "unknown",
                "rank": 0,
                "published_at": _parse_time(row["published_at"]) or _parse_time(row["last_crawl_time"]),
            }
            for row in conn.execute(query)
        ]
        conn.close()
        return rows
    except sqlite3.Error as exc:
        logger.warning("trendradar.rss_read_failed", path=str(db_path), error=str(exc))
        return []


async def translate_items_async(db: Session, items: list[Item]) -> int:
    """异步翻译一批条目的标题，写入 title_zh 并提交。

    返回成功翻译的条数。翻译失败不影响其他条目。
    """
    import asyncio

    from airadar.providers.translate import TranslationError, translate_text

    targets = [
        item
        for item in items
        if item.title and not _is_chinese(item.title) and not item.title_zh
    ]
    if not targets:
        return 0

    logger.info("translate.start", count=len(targets))
    sem = asyncio.Semaphore(3)  # 并发限制，避免触发 API 限流
    succeeded = 0

    async def translate_one(item: Item) -> None:
        nonlocal succeeded
        async with sem:
            try:
                result = await translate_text(item.title, "en", "zh-CN")
            except TranslationError as exc:
                logger.warning("translate.failed", item_id=item.id, error=str(exc))
                return
            item.title_zh = result[:512]
            succeeded += 1

    await asyncio.gather(*(translate_one(item) for item in targets))
    db.commit()
    logger.info("translate.done", translated=succeeded, total=len(targets))
    return succeeded


def _is_chinese(text: str) -> bool:
    """判断文本是否含中文。"""
    return any("一" <= ch <= "鿿" for ch in text)


def sync_items(
    db: Session,
    db_dir: Path,
    days: int = 3,
    ai_only: bool = True,
    vertical_only: bool = True,
) -> dict:
    """把 TrendRadar 资讯投影到 AIRadar 的 items 表。

    同一 canonical_url 只保留一条记录，重复执行是幂等的。

    两道过滤闸门：
      ai_only=True      非 AI 领域条目不入库（标题关键词判定）
      vertical_only=True 只接受 AI 垂直信源的条目

    vertical_only 是必要的：社区源（微博、知乎、头条等）里命中 AI 关键词的
    多是蹭热点内容，如"用AI将24岁牺牲的英雄带到航展"，对学习无价值。

    同时为每条资讯写入分类（categories / tags）。
    英文标题的翻译由 translate_items_async 单独执行，不在此处进行——
    网络请求不应阻塞入库流程。
    """
    source_rows = read_trendradar_items(db_dir, days=days)
    created = 0
    updated = 0
    skipped = 0
    filtered = 0
    not_vertical = 0
    need_translate = 0

    for row in source_rows:
        canonical = canonicalize_url(row["url"])
        if not canonical or not canonical.startswith(("http://", "https://")):
            skipped += 1
            continue

        if ai_only and not is_ai_related(row["title"], row.get("summary")):
            filtered += 1
            continue

        if vertical_only and row["source_name"] not in AI_VERTICAL_SOURCES:
            not_vertical += 1
            continue

        existing = db.execute(select(Item).where(Item.canonical_url == canonical)).scalar_one_or_none()
        tier = classify_source_tier(row["platform_id"])
        score = relevance_score(row["title"], row["platform_id"])
        # 排名靠前说明在源站更受关注，作为微调
        rank_bonus = max(0.0, 0.05 - min(row["rank"], 20) * 0.0025)
        score = round(min(score + rank_bonus, 1.0), 3)

        # 分类：判断这条资讯属于技术/模型/框架等哪一类
        categories = classify_item(row["title"])
        tags = category_labels(categories)
        summary = _clean_summary(row.get("summary"))
        dimensions = classify_dimensions(row["title"], summary, row["platform_id"])
        utility = actionability_score(row["title"], summary)
        freshness = freshness_score(row["published_at"])

        # 保留策略：只保留近半年的内容。
        # RSS 的 published_at 是内容发布日；缺失时用 last_crawl_time
        # （源站抓取时间）兜底——它比「当前时间」更能反映内容新旧。
        if existing is None and is_expired(
            row.get("published_at"),
            fallback_seen_at=row.get("last_crawl_time") or datetime.now(UTC),
        ):
            skipped += 1
            continue

        if existing is None:
            db.add(
                Item(
                    external_item_id=row["external_item_id"],
                    title=row["title"],
                    url=row["url"],
                    canonical_url=canonical,
                    summary=summary,
                    source=row["source_name"],
                    source_tier=tier,
                    published_at=row["published_at"],
                    primary_type=dimensions.primary_type,
                    event_type=dimensions.event_type,
                    version=dimensions.version,
                    source_authority_score=score,
                    actionability_score=utility,
                    freshness_score=freshness,
                    first_seen_at=datetime.now(UTC),
                    last_seen_at=datetime.now(UTC),
                    score=score,
                    tags=tags,
                    categories=categories,
                    upstream_version="v6.12.0",
                )
            )
            created += 1
            if not _is_chinese(row["title"]):
                need_translate += 1
        else:
            existing.title = row["title"]
            existing.score = max(existing.score, score)
            existing.source_tier = tier
            existing.categories = categories
            existing.tags = tags
            existing.primary_type = dimensions.primary_type
            existing.event_type = dimensions.event_type
            existing.version = dimensions.version
            existing.source_authority_score = score
            existing.actionability_score = utility
            existing.freshness_score = freshness
            existing.last_seen_at = datetime.now(UTC)
            if row.get("summary"):
                existing.summary = _clean_summary(row["summary"])
            if row["published_at"]:
                existing.published_at = row["published_at"]
            if not existing.title_zh and not _is_chinese(row["title"]):
                need_translate += 1
            updated += 1

    db.commit()

    result = {
        "read": len(source_rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "filtered": filtered,
        "not_vertical": not_vertical,
        "need_translate": need_translate,
    }
    logger.info("trendradar.synced", **result)
    return result
