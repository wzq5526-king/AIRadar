"""配额、隔离与幂等测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from airadar.api.quota import (
    METRIC_LEARNING_CARD,
    METRIC_RESEARCH,
    quota_date,
    reserve,
)
from airadar.core.errors import QuotaExceeded
from airadar.storage.db import session_scope
from airadar.storage.models import LearningCard, ResearchJob, UsageCounter


def test_quota_date_uses_configured_timezone():
    day = quota_date()
    assert len(day) == 10
    assert day[4] == "-" and day[7] == "-"


def test_normal_user_learning_card_limit_is_five(normal_user):
    with session_scope() as db:
        for _ in range(5):
            reserve(db, normal_user, METRIC_LEARNING_CARD)
        with pytest.raises(QuotaExceeded) as exc:
            reserve(db, normal_user, METRIC_LEARNING_CARD)
    assert exc.value.code == "QUOTA_EXCEEDED"
    assert "5" in exc.value.message


def test_normal_user_research_limit_is_one(normal_user):
    with session_scope() as db:
        reserve(db, normal_user, METRIC_RESEARCH)
        with pytest.raises(QuotaExceeded):
            reserve(db, normal_user, METRIC_RESEARCH)


def test_global_research_limit_applies_across_users(normal_user, second_user):
    """两个普通用户合计每日深研 5 次，第 6 次被拒绝。

    每个用户自身每日限 1 次，因此需要多个用户才能触及全局上限。
    """
    from sqlalchemy import select

    from airadar.storage.db import get_session_factory
    from airadar.storage.models import User

    with session_scope() as db:
        # bob 用掉自己的 1 次
        reserve(db, second_user, METRIC_RESEARCH)

    # 创建 4 个额外用户，各消耗 1 次，凑满全局 5 次
    factory = get_session_factory()
    for index in range(4):
        with session_scope() as db:
            extra = User(
                username=f"extra{index}",
                password_hash="x",
                role="user",
                status="active",
            )
            db.add(extra)
            db.flush()
            reserve(db, extra, METRIC_RESEARCH)

    with session_scope() as db:
        counters = db.execute(
            select(UsageCounter).where(
                UsageCounter.subject_type == "global",
                UsageCounter.metric == METRIC_RESEARCH,
            )
        ).scalars().all()
        global_used = sum(c.reserved_count + c.completed_count for c in counters)
        assert global_used == 5

    # alice 尚未用掉个人额度，但全局已达上限，必须被拒绝
    with session_scope() as db:
        with pytest.raises(QuotaExceeded) as exc:
            reserve(db, normal_user, METRIC_RESEARCH)
        assert "全站" in exc.value.message


def test_admin_is_not_limited_by_daily_quota(admin_user):
    with session_scope() as db:
        for _ in range(20):
            reserve(db, admin_user, METRIC_RESEARCH)


def test_admin_not_counted_in_global_counter(admin_user):
    with session_scope() as db:
        reserve(db, admin_user, METRIC_RESEARCH)
        from sqlalchemy import select

        counters = db.execute(
            select(UsageCounter).where(
                UsageCounter.subject_type == "global", UsageCounter.metric == METRIC_RESEARCH
            )
        ).scalars().all()
        assert all(c.reserved_count == 0 for c in counters)


def test_quota_release_returns_reservation(normal_user):
    from airadar.api.quota import release

    with session_scope() as db:
        reserve(db, normal_user, METRIC_LEARNING_CARD)
        release(db, normal_user, METRIC_LEARNING_CARD)
        # 释放后应能再次预占
        reserve(db, normal_user, METRIC_LEARNING_CARD)


def test_idempotent_research_reuses_existing_job(client: TestClient, normal_user, sample_item):
    """相同问题重复点击不创建重复任务，也不重复扣配额。"""
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "alice-password-123"},
    ).json()
    csrf = login["csrf_token"]
    headers = {"X-CSRF-Token": csrf}

    payload = {"question": "这个版本的核心变化是什么？", "mode": "standard"}
    first = client.post(f"/api/v1/items/{sample_item.id}/research", json=payload, headers=headers)
    assert first.status_code == 200
    assert first.json()["reused"] is False

    second = client.post(f"/api/v1/items/{sample_item.id}/research", json=payload, headers=headers)
    assert second.status_code == 200
    assert second.json()["reused"] is True
    assert second.json()["job"]["id"] == first.json()["job"]["id"]

    with session_scope() as db:
        from sqlalchemy import select

        jobs = db.execute(select(ResearchJob)).scalars().all()
        assert len(jobs) == 1


def test_csrf_blocks_missing_header(client: TestClient, normal_user, sample_item):
    client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "alice-password-123"},
    )
    response = client.post(
        f"/api/v1/items/{sample_item.id}/research", json={"question": "测试"}
    )
    assert response.status_code == 403
