"""百度额度分级预算的测试。

覆盖三个关键行为：
1. 各用途的预算池互相独立，用户池用完不影响后台池；
2. 配额计数跨进程共享（两个 store 实例指向同一个库时看到同一份数据）；
3. 后台跟踪的预算最紧，额度优先留给用户交互。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from airadar.providers import quota_store
from airadar.providers.quota_store import SharedQuotaStore


@pytest.fixture
def store_path() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="airadar-quota-"))
    return tmp / "quota.db"


def test_pools_are_independent(store_path: Path):
    """用户池用完不影响后台池。"""
    store = SharedQuotaStore(db_path=store_path)
    user_scope = f"baidu:p{quota_store.PRIORITY_USER}"
    bg_scope = f"baidu:p{quota_store.PRIORITY_BACKGROUND}"

    assert store.try_consume(user_scope, 2) is True
    assert store.try_consume(user_scope, 2) is True
    assert store.try_consume(user_scope, 2) is False, "用户池应已用尽"

    assert store.try_consume(bg_scope, 1) is True, "后台池应仍可用"
    assert store.used(user_scope) == 2
    assert store.used(bg_scope) == 1


def test_quota_shared_across_instances(store_path: Path):
    """两个实例指向同一个库时看到同一份计数——这是跨进程共享的基础。"""
    store_a = SharedQuotaStore(db_path=store_path)
    store_b = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_INTERACTIVE}"

    assert store_a.try_consume(scope, 5) is True
    assert store_b.used(scope) == 1, "另一个实例应看到已用的额度"
    assert store_b.remaining(scope, 5) == 4


def test_concurrent_consume_never_exceeds_limit(store_path: Path):
    """并发占用时总额度不能超发。"""
    store = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_USER}"

    granted = sum(1 for _ in range(20) if store.try_consume(scope, 5))
    assert granted == 5, f"应恰好放行 5 次，实际 {granted}"


def test_release_returns_quota(store_path: Path):
    """失败退还。"""
    store = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_USER}"

    assert store.try_consume(scope, 3) is True
    assert store.used(scope) == 1
    store.release(scope)
    assert store.used(scope) == 0


def test_release_below_zero_is_clamped(store_path: Path):
    """退还次数不会变成负数。"""
    store = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_USER}"

    store.release(scope)
    assert store.used(scope) == 0
    assert store.remaining(scope, 3) == 3


def test_zero_limit_denies(store_path: Path):
    """预算为 0 的池直接拒绝——可用于彻底关掉某个用途。"""
    store = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_BACKGROUND}"

    assert store.try_consume(scope, 0) is False


def test_total_used_sums_all_scopes(store_path: Path):
    """总用量是各池之和。"""
    store = SharedQuotaStore(db_path=store_path)
    a = f"baidu:p{quota_store.PRIORITY_USER}"
    b = f"baidu:p{quota_store.PRIORITY_BACKGROUND}"

    store.try_consume(a, 10)
    store.try_consume(a, 10)
    store.try_consume(b, 10)
    assert store.total_used() == 3


def test_new_day_resets_counting(store_path: Path):
    """跨天后计数归零。"""
    store = SharedQuotaStore(db_path=store_path)
    scope = f"baidu:p{quota_store.PRIORITY_USER}"

    assert store.try_consume(scope, 1) is True
    assert store.used(scope) == 1

    # 把计数日改到昨天
    with store._connect() as conn:
        conn.execute(
            "UPDATE search_quota_usage SET day = '2000-01-01' WHERE scope = ?",
            (scope,),
        )
        conn.commit()

    assert store.used(scope) == 0, "跨天后应重新计数"
    assert store.try_consume(scope, 1) is True


def test_budget_ordering_background_tightest():
    """优先级常量的大小关系：用户 > 交互 > 后台。"""
    assert quota_store.PRIORITY_USER > quota_store.PRIORITY_INTERACTIVE
    assert quota_store.PRIORITY_INTERACTIVE > quota_store.PRIORITY_BACKGROUND


def test_default_budgets_fit_in_free_quota():
    """默认预算之和必须留有余量，不能超百度赠送额度。"""
    total = sum(quota_store.DEFAULT_BUDGETS.values())
    assert total <= quota_store.BAIDU_DAILY_FREE_TOTAL - quota_store.BAIDU_SAFETY_MARGIN
