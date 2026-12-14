"""资讯保留策略：只保留近半年的内容。

背景：资讯库会持续增长，而半年以前的资讯对当前的
「今日要点 / 趋势追踪」几乎没有参考价值——它们既不会被
检索命中，也不会出现在报告里，纯占空间。

**判断依据是内容发布日期（published_at），不是入库时间。**
一条昨天才抓到的旧文章（published_at 是三年前）依然属于
过期内容，应该被丢弃；而刚收录、但源头没给发布日期的内容
（搜索结果常见）不应被误杀。

对没有发布日期的内容，用入库时间（created_at / first_seen_at）
兜底：入库也超过半年的，同样清理。这样既不放过真正的旧内容，
也不误伤「新鲜但无日期」的结果。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

# 保留近半年的内容。
RETENTION_DAYS = 183

# 单条清理的批量大小，避免一次删太多导致长时间持锁。
_DELETE_BATCH = 500


def cutoff(months: int = 6) -> datetime:
    """保留期的时间界线（UTC）。"""
    return datetime.now(UTC) - timedelta(days=RETENTION_DAYS)


def is_expired(
    published_at: datetime | None,
    *,
    fallback_seen_at: datetime | None = None,
    now: datetime | None = None,
) -> bool:
    """判断一条内容是否已超出保留期。

    - 有发布日期：按发布日期判断，这是主依据；
    - 无发布日期：按入库时间兜底，兜底也没有就保留（不猜）。
    """
    current = now or datetime.now(UTC)
    limit = current - timedelta(days=RETENTION_DAYS)

    reference = published_at or fallback_seen_at
    if reference is None:
        # 完全没有时间信息：不删。宁可多留，不可误删。
        return False

    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    return reference < limit


def filter_expired(
    items: list,
    *,
    now: datetime | None = None,
) -> tuple[list, list]:
    """把内容分成「保留」与「过期」两组。

    items 里的对象需要有 published_at 属性，以及可选的
    created_at / first_seen_at 作为兜底时间。
    """
    kept: list = []
    expired: list = []
    for item in items:
        fallback = getattr(item, "created_at", None) or getattr(item, "first_seen_at", None)
        if is_expired(
            getattr(item, "published_at", None),
            fallback_seen_at=fallback,
            now=now,
        ):
            expired.append(item)
        else:
            kept.append(item)
    return kept, expired
