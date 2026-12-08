"""TrendRadar Item 投影。

只读上游 SQLite，不修改 TrendRadar 的任何表。
按 PRD 第 9.3 节要求，通过独立适配器对接，保持上游可随时合并更新。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.logging import get_logger
from airadar.providers.search import canonicalize_url
from airadar.storage.models import Item

logger = get_logger("trendradar")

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
}

VERIFIED_PLATFORMS = {
    "36kr",
    "jiqizhixin",
    "qbitai",
    "infoq",
    "csdn",
    "cnbeta",
    "ithome",
    "solidot",
}

MEDIA_PLATFORMS = {
    "the-decoder",
    "techcrunch",
    "venturebeat",
    "huxiu",
    "tmtpost",
    "geekpark",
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
    """读取 TrendRadar 最近的新闻条目。

    TrendRadar 按天分库（output/news/YYYY-MM-DD.db），这里读取最近若干天的库。
    日期按配置的时区（默认 Asia/Shanghai）计算，与 TrendRadar 的分库口径保持一致。
    """
    from airadar.core.config import get_settings

    news_dir = db_dir / "news"
    if not news_dir.is_dir():
        logger.warning("trendradar.news_dir_missing", path=str(news_dir))
        return []

    settings = get_settings()
    try:
        local_tz = ZoneInfo(settings.quota_timezone)
    except Exception:  # noqa: BLE001
        local_tz = UTC

    today = datetime.now(local_tz)
    rows: list[dict] = []

    for offset in range(days):
        day = today - timedelta(days=offset)
        db_path = news_dir / f"{day.strftime('%Y-%m-%d')}.db"
        if not db_path.exists():
            continue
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
            for row in conn.execute(query):
                rows.append(
                    {
                        "external_item_id": f"trendradar:{row['id']}",
                        "title": row["title"],
                        "url": row["url"],
                        "platform_id": row["platform_id"] or "unknown",
                        "platform_name": row["platform_name"] or row["platform_id"] or "unknown",
                        "rank": row["rank"] or 0,
                        "published_at": _parse_time(row["last_crawl_time"]),
                    }
                )
            conn.close()
        except sqlite3.Error as exc:
            logger.warning("trendradar.read_failed", path=str(db_path), error=str(exc))

    return rows


def sync_items(db: Session, db_dir: Path, days: int = 3) -> dict:
    """把 TrendRadar 资讯投影到 AIRadar 的 items 表。

    同一 canonical_url 只保留一条记录，重复执行是幂等的。
    """
    source_rows = read_trendradar_items(db_dir, days=days)
    created = 0
    updated = 0
    skipped = 0

    for row in source_rows:
        canonical = canonicalize_url(row["url"])
        if not canonical or canonical.startswith(("http://", "https://")) is False:
            skipped += 1
            continue

        existing = db.execute(select(Item).where(Item.canonical_url == canonical)).scalar_one_or_none()
        tier = classify_source_tier(row["platform_id"])
        # 排名越靠前，初始评分越高（0-1 之间）
        score = max(0.1, 1.0 - min(row["rank"], 100) / 100.0)

        if existing is None:
            db.add(
                Item(
                    external_item_id=row["external_item_id"],
                    title=row["title"],
                    url=row["url"],
                    canonical_url=canonical,
                    summary=None,
                    source=row["platform_name"],
                    source_tier=tier,
                    published_at=row["published_at"],
                    score=score,
                    tags=[row["platform_id"]] if row["platform_id"] else [],
                    upstream_version="v6.12.0",
                )
            )
            created += 1
        else:
            existing.title = row["title"]
            existing.score = max(existing.score, score)
            if row["published_at"]:
                existing.published_at = row["published_at"]
            updated += 1

    db.commit()
    result = {"read": len(source_rows), "created": created, "updated": updated, "skipped": skipped}
    logger.info("trendradar.synced", **result)
    return result
