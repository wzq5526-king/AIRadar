"""资讯保留策略（近半年）的测试。

核心语义：
- 判断依据是**内容发布日期**，不是入库时间；
- 没有发布日期时用入库时间兜底；
- 两者都没有时保留——宁可多留，不可误删。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from airadar.core.retention import (
    RETENTION_DAYS,
    cutoff,
    filter_expired,
    is_expired,
)


def _ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


class _FakeItem:
    def __init__(self, published_at=None, created_at=None, first_seen_at=None):
        self.published_at = published_at
        self.created_at = created_at
        self.first_seen_at = first_seen_at


def test_retention_window_is_half_year():
    """保留期约半年。"""
    assert 180 <= RETENTION_DAYS <= 186


def test_recent_content_kept():
    """近期内容保留。"""
    assert is_expired(_ago(10), fallback_seen_at=_ago(10)) is False


def test_old_content_expired():
    """半年前的过期内容被判定为过期。"""
    assert is_expired(_ago(200), fallback_seen_at=_ago(200)) is True


def test_boundary_uses_published_at_not_fallback():
    """有发布日期时以发布日期为准，即使入库时间是新的。

    这条很关键：一条昨天才抓到的三年前旧文章，仍属于过期内容。
    """
    assert is_expired(_ago(400), fallback_seen_at=_ago(1)) is True


def test_no_published_at_uses_fallback():
    """没有发布日期时用入库时间兜底。"""
    assert is_expired(None, fallback_seen_at=_ago(400)) is True
    assert is_expired(None, fallback_seen_at=_ago(5)) is False


def test_no_dates_at_all_is_kept():
    """完全没时间信息的保留——宁可多留，不可误删。"""
    assert is_expired(None, fallback_seen_at=None) is False


def test_naive_datetime_treated_as_utc():
    """naive 时间按 UTC 处理，不会因时区比较抛异常。"""
    naive = datetime.now() - timedelta(days=400)
    assert is_expired(naive) is True


def test_filter_expired_splits_correctly():
    """分组结果正确。"""
    items = [
        _FakeItem(published_at=_ago(10)),
        _FakeItem(published_at=_ago(300)),
        _FakeItem(published_at=None, created_at=_ago(400)),
        _FakeItem(published_at=None, created_at=_ago(3)),
        _FakeItem(published_at=None),
    ]
    kept, expired = filter_expired(items)
    assert len(kept) == 3, f"应保留 3 条，实际 {len(kept)}"
    assert len(expired) == 2, f"应过期 2 条，实际 {len(expired)}"


def test_first_seen_at_used_when_created_at_missing():
    """created_at 缺失时用 first_seen_at 兜底。"""
    item = _FakeItem(published_at=None, first_seen_at=_ago(400))
    assert is_expired(item.published_at, fallback_seen_at=item.first_seen_at) is True


def test_cutoff_is_in_the_past():
    """时间界线在过去。"""
    assert cutoff() < datetime.now(UTC)
