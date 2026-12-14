"""百度免费额度的共享预算管理。

背景：2026-12-14 查实三个问题——
1. 百度赠送额度只有 50 次/天（每月 1500 次按天发放），超出即扣费；
2. 原本的本地闸门是**进程内内存计数器**，api 与 worker 各持一份、
   互不相通。worker 的实体跟踪每 30 分钟烧 3 次，api 侧完全不知情，
   实际消耗远超预期；
3. 各调用点（手动搜索 / 学习卡 / 深研 / 后台跟踪）都直接抢同一份额度，
   后台任务把额度烧光后，人工交互式搜索就没得用了。

这里的做法：把额度做成**跨进程共享的日预算**，并按用途分级。
高优先用途（用户交互）可以动用全部预算，低优先用途（后台跟踪）
只能动用自己那份配额，留出余量给用户。

存储用 SQLite 表，和主业务库同目录——两个容器都挂载 /data，
天然共享，且不引入额外中间件。
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from airadar.core.config import get_settings

# 用途分级。数字越大优先级越高。
# 预算按优先级从高到低依次扣减——高优先级有优先权用掉共享池。
PRIORITY_USER = 100       # 用户手动搜索
PRIORITY_INTERACTIVE = 80  # 学习卡、深研（用户触发）
PRIORITY_BACKGROUND = 40  # 后台实体跟踪

# 各优先级的日预算上限。合计不应超过百度的赠送额度。
# 默认值来自配置，缺省时用这些保守估计。
DEFAULT_BUDGETS = {
    PRIORITY_USER: 20,
    PRIORITY_INTERACTIVE: 15,
    PRIORITY_BACKGROUND: 5,
}

# 百度赠送额度（每月 1500 次按天发放 ≈ 50 次/天）。
# 留 5 次余量，防止本地计数与百度发放节奏不一致把当天额度用穿。
BAIDU_DAILY_FREE_TOTAL = 50
BAIDU_SAFETY_MARGIN = 5


def _quota_tz() -> ZoneInfo:
    """配额计数时区；读取失败退回 UTC。"""
    try:
        return ZoneInfo(get_settings().quota_timezone)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


class SharedQuotaStore:
    """跨进程共享的日配额存储。

    用 SQLite 落地而非内存：api 与 worker 是两个容器/进程，
    内存计数器各自为政会导致实际消耗是配置值的 N 倍。
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = db_path or self._default_path()
        self._tz = self._resolve_tz()
        self._ensure_schema()

    @staticmethod
    def _default_path() -> Path:
        """配额表放在业务库旁边，容器间共享 /data 即可共享配额。"""
        settings = get_settings()
        url = settings.database_url
        if url.startswith("sqlite:///"):
            raw = url[len("sqlite:///") :]
            return Path(raw).parent / "search_quota.db"
        return Path(settings.cache_dir) / "search_quota.db"

    @staticmethod
    def _resolve_tz():
        try:
            return ZoneInfo(get_settings().quota_timezone)
        except Exception:  # noqa: BLE001
            from datetime import UTC

            return UTC

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=10.0)
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    def _ensure_schema(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_quota_usage (
                    day TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (day, scope)
                )
                """
            )

    def _today(self) -> str:
        return datetime.now(self._tz).date().isoformat()

    def used(self, scope: str) -> int:
        """某用途今天已用的次数。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT used FROM search_quota_usage WHERE day = ? AND scope = ?",
                (self._today(), scope),
            ).fetchone()
        return int(row[0]) if row else 0

    def total_used(self) -> int:
        """今天所有用途合计已用。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(used), 0) FROM search_quota_usage WHERE day = ?",
                (self._today(),),
            ).fetchone()
        return int(row[0] if row else 0)

    def try_consume(self, scope: str, limit: int) -> bool:
        """尝试占用一次额度。

        limit 是该用途的日预算上限。成功返回 True。
        用 SQLite 的条件更新保证并发下不会超发——多进程同时调用时，
        只有一条 UPDATE 能拿到额度，其余返回 False。
        """
        if limit <= 0:
            return False
        day = self._today()
        now = datetime.now(self._tz).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO search_quota_usage (day, scope, used, updated_at)
                    VALUES (?, ?, 0, ?)
                    ON CONFLICT(day, scope) DO NOTHING
                    """,
                    (day, scope, now),
                )
                cursor = conn.execute(
                    """
                    UPDATE search_quota_usage
                    SET used = used + 1, updated_at = ?
                    WHERE day = ? AND scope = ? AND used < ?
                    """,
                    (now, day, scope, limit),
                )
                conn.commit()
                return cursor.rowcount > 0
            finally:
                conn.close()

    def release(self, scope: str) -> None:
        """退还一次额度（请求失败时调用）。

        请求失败说明没真正用掉百度那边的额度，本地必须退回，
        否则会出现「显示还有额度、实际已被百度扣光」的偏差。
        """
        day = self._today()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE search_quota_usage
                    SET used = MAX(0, used - 1), updated_at = ?
                    WHERE day = ? AND scope = ?
                    """,
                    (datetime.now(self._tz).isoformat(), day, scope),
                )
                conn.commit()
            finally:
                conn.close()

    def remaining(self, scope: str, limit: int) -> int:
        """某用途今天还剩多少次。"""
        return max(0, limit - self.used(scope))

    def reset_day(self) -> None:
        """清空今天的使用计数（调试用）。"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM search_quota_usage WHERE day = ?", (self._today(),))
                conn.commit()
            finally:
                conn.close()


_store: SharedQuotaStore | None = None
_store_lock = threading.Lock()


def get_quota_store() -> SharedQuotaStore:
    """全局单例。"""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = SharedQuotaStore()
    return _store
