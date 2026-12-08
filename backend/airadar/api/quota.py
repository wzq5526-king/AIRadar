"""配额预占与释放。

设计要点：
- 预占、计数更新和任务创建在同一事务内完成，避免并发绕过限制。
- 幂等复用不扣配额。
- 未进入任何外部计费调用的任务返还预占；已进入外部计费调用后即使失败也计入当日使用量。
- 唯一 admin 豁免每日次数，但仍受单任务技术安全预算与全局运行并发保护。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.errors import QuotaExceeded
from airadar.storage.models import QuotaPolicy, UsageCounter, User

METRIC_LEARNING_CARD = "learning_card"
METRIC_RESEARCH = "research"

GLOBAL_SUBJECT_ID = 0


def quota_date(moment: datetime | None = None) -> str:
    """按配置时区（默认 Asia/Shanghai）划分配额日。"""
    settings = get_settings()
    tz = ZoneInfo(settings.quota_timezone)
    return (moment or datetime.now(tz)).astimezone(tz).strftime("%Y-%m-%d")


def _effective_limit(
    db: Session, user: User, metric: str, subject_type: str, subject_id: int
) -> int:
    policy = db.execute(
        select(QuotaPolicy).where(
            QuotaPolicy.subject_type == subject_type,
            QuotaPolicy.subject_id == subject_id,
            QuotaPolicy.metric == metric,
        )
    ).scalar_one_or_none()
    if policy is not None:
        return policy.daily_limit

    settings = get_settings()
    if subject_type == "global":
        if metric == METRIC_RESEARCH:
            return settings.global_daily_research_limit
        return settings.global_daily_research_limit
    if metric == METRIC_LEARNING_CARD:
        return settings.user_daily_learning_card_limit
    return settings.user_daily_research_limit


def _get_counter(
    db: Session, subject_type: str, subject_id: int, metric: str, day: str
) -> UsageCounter:
    counter = db.execute(
        select(UsageCounter).where(
            UsageCounter.subject_type == subject_type,
            UsageCounter.subject_id == subject_id,
            UsageCounter.usage_date == day,
            UsageCounter.metric == metric,
        )
    ).scalar_one_or_none()
    if counter is None:
        counter = UsageCounter(
            subject_type=subject_type,
            subject_id=subject_id,
            usage_date=day,
            metric=metric,
            reserved_count=0,
            completed_count=0,
        )
        db.add(counter)
        db.flush()
    return counter


def reserve(
    db: Session,
    user: User,
    metric: str,
    *,
    enforce_global: bool = True,
) -> None:
    """原子预占配额。超限抛 QuotaExceeded，不产生任何计数写入。"""
    settings = get_settings()
    day = quota_date()

    if user.is_admin:
        # admin 不受每日次数限制，但仍受全局运行并发保护（由 worker 层负责）
        return

    user_limit = _effective_limit(db, user, metric, "user", user.id)
    user_counter = _get_counter(db, "user", user.id, metric, day)
    used = user_counter.reserved_count + user_counter.completed_count
    if used >= user_limit:
        raise QuotaExceeded(
            f"今日{_metric_label(metric)}次数已用完（每日 {user_limit} 次），请明天再试"
        )

    if enforce_global and metric == METRIC_RESEARCH:
        global_limit = _effective_limit(db, user, metric, "global", GLOBAL_SUBJECT_ID)
        global_counter = _get_counter(db, "global", GLOBAL_SUBJECT_ID, metric, day)
        global_used = global_counter.reserved_count + global_counter.completed_count
        if global_used >= global_limit:
            raise QuotaExceeded(f"今日全站深研任务已达上限（{global_limit} 次），请稍后再试")

    user_counter.reserved_count += 1
    if enforce_global and metric == METRIC_RESEARCH:
        global_counter.reserved_count += 1
    db.flush()


def release(db: Session, user: User, metric: str, *, enforce_global: bool = True) -> None:
    """任务未进入外部计费调用时返还预占。"""
    if user.is_admin:
        return
    day = quota_date()
    user_counter = _get_counter(db, "user", user.id, metric, day)
    if user_counter.reserved_count > 0:
        user_counter.reserved_count -= 1
    if enforce_global and metric == METRIC_RESEARCH:
        global_counter = _get_counter(db, "global", GLOBAL_SUBJECT_ID, metric, day)
        if global_counter.reserved_count > 0:
            global_counter.reserved_count -= 1
    db.flush()


def commit_usage(db: Session, user: User, metric: str, *, enforce_global: bool = True) -> None:
    """任务已实际发生外部调用，把预占转为已使用。"""
    if user.is_admin:
        return
    day = quota_date()
    user_counter = _get_counter(db, "user", user.id, metric, day)
    if user_counter.reserved_count > 0:
        user_counter.reserved_count -= 1
    user_counter.completed_count += 1
    if enforce_global and metric == METRIC_RESEARCH:
        global_counter = _get_counter(db, "global", GLOBAL_SUBJECT_ID, metric, day)
        if global_counter.reserved_count > 0:
            global_counter.reserved_count -= 1
        global_counter.completed_count += 1
    db.flush()


def usage_summary(db: Session, user: User) -> dict:
    """返回当前账号的配额使用情况，供前端展示。"""
    settings = get_settings()
    day = quota_date()
    if user.is_admin:
        return {
            "quota_date": day,
            "unlimited": True,
            "learning_card": {"used": 0, "limit": None},
            "research": {"used": 0, "limit": None},
            "global_research": {"used": 0, "limit": None},
        }

    card_counter = _get_counter(db, "user", user.id, METRIC_LEARNING_CARD, day)
    research_counter = _get_counter(db, "user", user.id, METRIC_RESEARCH, day)
    global_counter = _get_counter(db, "global", GLOBAL_SUBJECT_ID, METRIC_RESEARCH, day)

    def used(counter: UsageCounter) -> int:
        return counter.reserved_count + counter.completed_count

    return {
        "quota_date": day,
        "unlimited": False,
        "learning_card": {
            "used": used(card_counter),
            "limit": _effective_limit(db, user, METRIC_LEARNING_CARD, "user", user.id),
        },
        "research": {
            "used": used(research_counter),
            "limit": _effective_limit(db, user, METRIC_RESEARCH, "user", user.id),
        },
        "global_research": {
            "used": used(global_counter),
            "limit": _effective_limit(db, user, METRIC_RESEARCH, "global", GLOBAL_SUBJECT_ID),
        },
        "concurrency": {
            "user_research": settings.user_research_concurrency,
            "global_research": settings.global_research_concurrency,
        },
    }


def _metric_label(metric: str) -> str:
    return "学习卡" if metric == METRIC_LEARNING_CARD else "深研"
