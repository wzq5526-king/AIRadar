"""国内搜索 API 适配器。

目前支持智谱（bigmodel）与百度（千帆 AI 搜索）两家的网络搜索。
两家都是按次计费、不计 token；未配置 API Key 时通道自动跳过。

额度与限流策略（关键约束）：
- 百度 AI 搜索每月 1500 次免费额度，按天发放约 50 次。
  免费状态下限流 1 QPS，超额不收费而是返回 429 QUOTA_USER_DAILY_FREE。
- 因此百度通道必须做「本地每日配额闸门」：自己计数，
  达到当日上限就不再发请求，避免在额度已耗尽时反复触发 429。
- 智谱无每日免费额度限制，按次计费（search_std 0.01 元/次），
  但同样需要限流保护，避免并发打爆账号。
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers import quota_store
from airadar.providers.contracts import SearchRequest, SearchResult
from airadar.providers.quota_store import get_quota_store

logger = get_logger("provider")

# 智谱支持的搜索引擎编码 → 展示名。
# 搜狗/夸克覆盖腾讯系内容（新闻、企鹅号、知乎），补充自研索引的盲区。
_ENGINE_NAMES = {
    "search_std": "智谱自研",
    "search_pro": "智谱专业",
    "search_pro_sogou": "搜狗",
    "search_pro_quark": "夸克",
}

# 百度免费额度每天发放约 50 次。这里留一点余量，
# 避免本地计数与百度侧发放节奏不一致时把当天额度用穿。
_BAIDU_DAILY_FREE_LIMIT = 45


def _quota_tz():
    """配额计数使用的时区；读取失败时退回 UTC。"""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(get_settings().quota_timezone)
    except Exception:  # noqa: BLE001
        return UTC


def _seconds_until_midnight() -> int:
    """距离下一次额度重置的秒数。

    百度按天发放免费额度，以北京时间为准。
    用配置的配额时区计算，避免 UTC 与北京时间的边界错位。
    """
    tz = _quota_tz()
    now = datetime.now(tz)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((tomorrow - now).total_seconds()))


class _ChannelCircuitBreaker:
    """通道熔断器：按错误性质决定是否停止后续调用。

    百度的 429 有三种完全不同的含义，混为一谈会导致误判：
    - QUOTA_USER_DAILY_FREE：当日免费额度用尽，次日自动恢复 → 熔断到次日；
    - BILLING_INSUFFICIENT_BALANCE：账户欠费，**不会自动恢复** → 长时间熔断；
    - RATE_LIMIT_SEARCH_QPS：QPS 超限 → 短暂退避即可。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._blocked_until: datetime | None = None
        self._reason: str | None = None

    def allow(self) -> bool:
        with self._lock:
            if self._blocked_until is None:
                return True
            if datetime.now(UTC) >= self._blocked_until:
                # 熔断期结束，复位重试
                self._blocked_until = None
                self._reason = None
                return True
            return False

    def trip(self, reason: str, seconds: int) -> None:
        with self._lock:
            self._blocked_until = datetime.now(UTC) + timedelta(seconds=seconds)
            self._reason = reason

    @property
    def reason(self) -> str | None:
        with self._lock:
            if self._blocked_until is None:
                return None
            if datetime.now(UTC) >= self._blocked_until:
                return None
            return self._reason


class ZhipuSearchProvider:
    """智谱网络搜索。

    端点：POST https://open.bigmodel.cn/api/paas/v4/web_search
    价格：search_std 0.01 元/次、search_pro 0.03 元/次、
    search_pro_sogou / search_pro_quark 0.05 元/次
    """

    def __init__(self, api_key: str | None = None, engine: str | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.zhipu_api_key
        self._base_url = settings.zhipu_search_url
        self._engine = engine or settings.zhipu_search_engine
        self._client: httpx.AsyncClient | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    @property
    def max_results(self) -> int:
        """智谱单次最多 50 条（官方取值范围 1–50）。"""
        return 50

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(
        self,
        request: SearchRequest,
        priority: int = 0,
    ) -> list[SearchResult]:
        if not self._api_key:
            return []

        client = await self._get_client()
        payload = {
            "search_query": request.query,
            "search_engine": self._engine,
            # 显式关闭 query 改写：我们要的就是用户原词的结果，
            # 让模型改写会偏离用户意图。
            "search_intent": False,
            "count": max(1, min(request.limit, 50)),
        }
        try:
            response = await client.post(
                self._base_url,
                json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        except httpx.HTTPError as exc:
            logger.warning("search.zhipu_failed", error=str(exc))
            return []

        if response.status_code != 200:
            # 不把上游响应体原样带出去，避免泄露凭据或内部信息。
            logger.warning(
                "search.zhipu_bad_status",
                status=response.status_code,
                engine=self._engine,
            )
            return []

        try:
            body = response.json()
        except ValueError:
            logger.warning("search.zhipu_invalid_json", engine=self._engine)
            return []

        if isinstance(body, dict) and body.get("error"):
            logger.warning(
                "search.zhipu_error",
                code=str((body["error"] or {}).get("code", ""))[:20],
                engine=self._engine,
            )
            return []

        rows = body.get("search_result") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return []

        engine_name = _ENGINE_NAMES.get(self._engine, self._engine)
        results: list[SearchResult] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("link") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(row.get("title") or url).strip(),
                    url=url,
                    snippet=str(row.get("content") or "").strip() or None,
                    source=str(row.get("media") or engine_name).strip() or engine_name,
                    engine=engine_name,
                    published_at=str(row.get("publish_date") or "").strip() or None,
                    provider="zhipu",
                )
            )
        return results


class BaiduSearchProvider:
    """百度 AI 搜索。

    端点：POST https://qianfan.baidubce.com/v2/ai_search/web_search
    认证：Authorization: Bearer <API Key>（不需要 access_token 交换）
    价格：标准版 0.036 元/次，每月 1500 次免费额度、按天发放约 50 次

    额度策略：只使用免费额度，不开通后付费。
    本地按天计数，达到当日上限（留 5 次余量）后直接跳过，
    避免服务端持续返回 429 QUOTA_USER_DAILY_FREE。
    """

    def __init__(self, api_key: str | None = None, enabled: bool | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.baidu_search_api_key
        # enabled 可显式覆盖配置。默认走全局开关——
        # 2026-12-14 起默认关闭，Key 保留在配置里便于日后恢复。
        self._enabled = (
            settings.baidu_search_enabled if enabled is None else enabled
        )
        self._base_url = settings.baidu_search_url
        self._limit = max(1, min(settings.baidu_daily_free_limit, _BAIDU_DAILY_FREE_LIMIT))
        self._breaker = _ChannelCircuitBreaker()
        self._client: httpx.AsyncClient | None = None
        # 串行化请求：百度免费限流 1 QPS，并发调用只会互相踩踏。
        self._lock = asyncio.Lock()
        # 共享配额存储（跨进程）。原来的内存计数器在 api 与 worker
        # 两个进程间互不相通，导致实际消耗是配置值的倍数。
        self._store = get_quota_store()

    @property
    def enabled(self) -> bool:
        return bool(self._api_key) and self._enabled

    @property
    def remaining(self) -> int:
        """当日剩余可用的免费额度（各预算池剩余之和）。

        各池预算之和不超过百度的赠送额度，所以这个和就是
        「今天还能再调多少次百度」的上限估计。
        """
        budgets = self._budgets()
        if not budgets:
            return 0
        return sum(
            self._store.remaining(scope, limit) for scope, limit in budgets.items()
        )

    def _budgets(self) -> dict[str, int]:
        """各预算池的日上限。key 是配额作用域名。"""
        settings = get_settings()
        return {
            self._scope_for(quota_store.PRIORITY_USER): settings.baidu_quota_user_budget,
            self._scope_for(
                quota_store.PRIORITY_INTERACTIVE
            ): settings.baidu_quota_interactive_budget,
            self._scope_for(
                quota_store.PRIORITY_BACKGROUND
            ): settings.baidu_quota_background_budget,
        }

    def _scope_for(self, priority: int) -> str:
        """把优先级映射成配额作用域名。"""
        return f"baidu:p{priority}"

    def _limit_for(self, priority: int) -> int:
        """该优先级的日预算上限。"""
        return self._budgets().get(self._scope_for(priority), 0)

    @property
    def unavailable_reason(self) -> str | None:
        """通道不可用的原因（未配置 Key / 手动停用 / 欠费 / 当日额度尽 / QPS 限流）。"""
        if not self._api_key:
            return "未配置 API Key"
        if not self._enabled:
            return "已手动停用"
        return self._breaker.reason

    @property
    def max_results(self) -> int:
        """百度标准版单次最多 20 条（top_k 上限）。"""
        return 20

    @staticmethod
    def _extract_error_code(response: httpx.Response) -> str:
        """从 429 响应里读出真实错误码。"""
        try:
            body = response.json()
        except ValueError:
            return ""
        if isinstance(body, dict):
            return str(body.get("code") or "")
        return ""

    def _handle_rate_limit(self, code: str) -> None:
        """按错误性质决定熔断时长。

        - 欠费：不会自动恢复，长熔断并明确告警，避免后台反复打无效请求；
        - 当日免费额度尽：熔断到次日；
        - QPS 超限：只退避一分钟。
        """
        if code == "BILLING_INSUFFICIENT_BALANCE":
            # 欠费需要人工充值，不会自愈。熔断 1 小时，让状态可见。
            self._breaker.trip("账户欠费，需要充值后才能使用", 3600)
            logger.warning("search.baidu_insufficient_balance", remaining=self.remaining)
            return
        if code == "QUOTA_USER_DAILY_FREE":
            seconds = _seconds_until_midnight()
            self._breaker.trip("当日免费额度已用尽，次日自动恢复", seconds)
            logger.info("search.baidu_daily_quota_exhausted", reset_in_seconds=seconds)
            return
        if code.startswith("RATE_LIMIT"):
            self._breaker.trip("QPS 超限，稍后重试", 60)
            logger.warning("search.baidu_qps_limited", remaining=self.remaining)
            return
        self._breaker.trip("上游返回 429", 300)
        logger.warning("search.baidu_rate_limited", code=code, remaining=self.remaining)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(
        self,
        request: SearchRequest,
        priority: int = quota_store.PRIORITY_INTERACTIVE,
    ) -> list[SearchResult]:
        """调用百度搜索。

        priority 决定这次调用从哪个预算池里扣额度：
        - PRIORITY_USER：用户手动搜索，预算最宽；
        - PRIORITY_INTERACTIVE：用户触发的批量任务（学习卡、深研）；
        - PRIORITY_BACKGROUND：后台定时跟踪，预算最紧。

        分级的意义：后台任务持续跑，很容易把额度烧光，
        导致用户手动搜索时无额度可用。
        """
        if not self._api_key or not self._enabled:
            return []

        if not self._breaker.allow():
            # 已熔断（欠费/当日额度尽），不再发请求，避免空耗本地配额。
            return []

        scope = self._scope_for(priority)
        limit = self._limit_for(priority)
        if not self._store.try_consume(scope, limit):
            logger.info(
                "search.baidu_quota_exhausted",
                scope=scope,
                limit=limit,
                used=self._store.used(scope),
                day=datetime.now(UTC).date().isoformat(),
            )
            return []

        client = await self._get_client()
        payload = {
            # 百度只支持单轮输入，content 超过 72 字符会被静默截断。
            "messages": [{"role": "user", "content": request.query[:72]}],
            "search_source": "baidu_search_v2",
            "edition": "standard",
            "resource_type_filter": [
                {"type": "web", "top_k": max(1, min(request.limit, 20))}
            ],
            # 关闭 query 改写：保留用户原词，避免偏离意图。
            "query_policy": {"enable_rewrite": False},
        }
        try:
            # 串行发送：免费额度限 1 QPS。
            async with self._lock:
                response = await client.post(
                    self._base_url,
                    json=payload,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.HTTPError as exc:
            # 请求没成功，退还本地配额
            self._store.release(scope)
            logger.warning("search.baidu_failed", error=str(exc))
            return []

        if response.status_code == 429:
            self._store.release(scope)
            code = self._extract_error_code(response)
            self._handle_rate_limit(code)
            return []

        if response.status_code != 200:
            self._store.release(scope)
            logger.warning("search.baidu_bad_status", status=response.status_code)
            return []

        try:
            body = response.json()
        except ValueError:
            self._store.release(scope)
            logger.warning("search.baidu_invalid_json")
            return []

        if isinstance(body, dict) and body.get("code"):
            code = str(body.get("code"))
            if code in ("QUOTA_USER_DAILY_FREE", "BILLING_INSUFFICIENT_BALANCE"):
                # 这类错误同样意味着本次没有拿到结果，配额应退还并熔断
                self._store.release(scope)
                self._handle_rate_limit(code)
            else:
                self._store.release(scope)
                logger.warning(
                    "search.baidu_error",
                    code=code[:40],
                    remaining=self.remaining,
                )
            return []

        rows = body.get("references") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return []

        results: list[SearchResult] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            snippet = str(row.get("snippet") or row.get("content") or "").strip()
            results.append(
                SearchResult(
                    title=str(row.get("title") or url).strip(),
                    url=url,
                    snippet=snippet or None,
                    source=str(row.get("website") or "百度").strip() or "百度",
                    engine="百度",
                    published_at=str(row.get("date") or "").strip() or None,
                    provider="baidu",
                )
            )
        return results
