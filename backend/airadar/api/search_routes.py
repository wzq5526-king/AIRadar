"""用户主动搜索。

与后台的定时同步相互独立：
- 定时同步按上游节奏把信源内容投影进资讯库；
- 主动搜索由用户在界面上点按触发，实时检索并可选收录。

搜索本身不消耗大模型额度（只有学习卡与深度研究会），
因此这里不走模型调用闸门，也不需要配额预留。
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user, require_admin, verify_csrf
from airadar.api.schemas import ManualSearchOut, SearchResultOut
from airadar.core.errors import ResourceNotFound
from airadar.core.logging import get_logger
from airadar.core.retention import is_expired
from airadar.providers import quota_store
from airadar.providers.contracts import SearchRequest, search_with_priority
from airadar.providers.quota_store import get_quota_store
from airadar.providers.search import canonicalize_url, get_search_provider
from airadar.storage.models import Item, User

logger = get_logger("api.search")

router = APIRouter(prefix="/search", tags=["search"])


@router.get("/channels", response_model=dict)
def search_channels(_: User = Depends(require_admin)) -> dict:
    """返回各检索通道的启用状态与额度情况（管理员可见）。

    百度通道按天发放免费额度，管理员需要能看到剩余量，
    避免额度用尽后不知情地拿不到补充结果。
    """
    from airadar.core.config import get_settings

    settings = get_settings()
    provider = get_search_provider()

    channels = [
        {
            "name": "Bing 直连",
            "key": "bing",
            "enabled": True,
            "note": "免费主路，无需 Key",
        },
        {
            "name": "SearXNG",
            "key": "searxng",
            "enabled": True,
            "note": f"免费备路，引擎：{settings.search_engines}",
        },
        {
            "name": "智谱搜索",
            "key": "zhipu",
            "enabled": bool(settings.zhipu_api_key),
            "note": (
                f"按次计费 0.01 元起，引擎 {settings.zhipu_search_engine}"
                if settings.zhipu_api_key
                else "未配置 API Key"
            ),
        },
        {
            "name": "百度搜索",
            "key": "baidu",
            # 熔断（欠费/额度尽）时标记为不可用，而不是继续显示「已启用」，
            # 否则管理员看到「已启用」却拿不到结果，无法定位问题。
            "enabled": bool(settings.baidu_search_api_key)
            and settings.baidu_search_enabled
            and provider.baidu_unavailable_reason is None,
            "note": (
                (provider.baidu_unavailable_reason or _baidu_quota_note(provider))
                if settings.baidu_search_api_key
                else "未配置 API Key"
            ),
        },
    ]
    return {"channels": channels}


def _baidu_quota_note(provider) -> str:
    """百度的额度状态摘要。"""
    store = get_quota_store()
    budgets = provider._baidu._budgets()
    used_total = store.total_used()
    parts = [
        f"{name.replace('baidu:p', '池')} {store.used(name)}/{limit}"
        for name, limit in budgets.items()
    ]
    return f"今日已用 {used_total} 次 · " + " · ".join(parts)


@router.get("/channels/baidu-quota")
def baidu_quota() -> dict:
    """百度免费额度的实时消耗明细。

    额度是跨进程共享的日预算（api 与 worker 共用一份计数），
    这里能看到各用途池分别用了多少。
    """
    provider = get_search_provider()
    store = get_quota_store()
    budgets = provider._baidu._budgets()
    return {
        "day": store._today(),
        "total_used": store.total_used(),
        "total_limit": sum(budgets.values()),
        "pools": [
            {
                "scope": scope,
                "priority": scope.replace("baidu:p", ""),
                "used": store.used(scope),
                "limit": limit,
                "remaining": store.remaining(scope, limit),
            }
            for scope, limit in budgets.items()
        ],
    }

# 单次主动搜索返回上限。
# 各通道物理上限不同：Bing 网页版固定 10 条、百度标准版 20 条、智谱 50 条。
# 提高上限的价值在于多通道叠加能给出更多不同来源的结果，
# 同时避免单次拉太多把上游打爆。
_MAX_LIMIT = 50


def _parse_published(value: str | None) -> datetime | None:
    """把上游返回的时间字符串解析成 datetime。

    不同引擎的格式差异很大，这里只认几种常见形态，
    解析不了就返回 None，不让格式问题影响搜索本身。
    """
    if not value:
        return None
    text = value.strip()
    # 先尝试纯日期
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[: len(fmt) + 2].strip(), fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@router.get("", response_model=ManualSearchOut)
async def manual_search(
    q: str,
    limit: int = 10,
    db: Session = Depends(db_session),
    _: User = Depends(get_current_user),
) -> ManualSearchOut:
    """按关键词实时检索。

    走统一的 SearchProvider，因此后续接入国内搜索 API 时
    这里无需改动即可自动获得更多结果来源。
    """
    query = q.strip()
    if not query:
        return ManualSearchOut(query="", results=[], total=0)

    limit = max(1, min(limit, _MAX_LIMIT))
    provider = get_search_provider()
    # 用户主动搜索：用最高优先级的额度池
    raw_results = await search_with_priority(
        provider,
        SearchRequest(query=query, limit=limit),
        quota_store.PRIORITY_USER,
    )

    # 一次查询拿全库的规范化 URL，避免逐条查库。
    canonical_urls = [canonicalize_url(row.url) for row in raw_results if row.url]
    existing: dict[str, Item] = {}
    if canonical_urls:
        rows = db.execute(
            select(Item).where(Item.canonical_url.in_(canonical_urls))
        ).scalars().all()
        existing = {row.canonical_url: row for row in rows}

    results: list[SearchResultOut] = []
    for row in raw_results:
        if not row.url:
            continue
        canonical = canonicalize_url(row.url)
        matched = existing.get(canonical)
        results.append(
            SearchResultOut(
                title=row.title or row.url,
                url=row.url,
                snippet=row.snippet,
                source=row.source,
                engine=row.engine,
                published_at=row.published_at,
                in_library=matched is not None,
                item_id=matched.id if matched is not None else None,
            )
        )

    engines = {row.engine for row in raw_results if row.engine}
    engine_used = ",".join(sorted(engines)) if engines else None
    # 全部结果都来自备路时，标记为降级，便于前端提示用户。
    degraded = bool(raw_results) and engines == {"searxng"}

    logger.info(
        "search.manual",
        query=query[:80],
        count=len(results),
        engines=engine_used,
        degraded=degraded,
    )
    return ManualSearchOut(
        query=query,
        results=results,
        total=len(results),
        engine_used=engine_used,
        degraded=degraded,
    )


@router.post("/collect", status_code=status.HTTP_201_CREATED)
def collect_search_result(
    payload: dict,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    __: None = Depends(verify_csrf),
) -> dict:
    """把一条搜索结果收录进资讯库。

    只收标题、链接与摘要，不抓取正文——避免一次点击触发大量外部请求。
    需要完整正文时，走既有的信源同步流程。
    """
    url = str(payload.get("url") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not url or not title:
        raise ResourceNotFound("缺少标题或链接，无法收录")

    canonical = canonicalize_url(url)
    existing = db.execute(
        select(Item).where(Item.canonical_url == canonical)
    ).scalar_one_or_none()
    if existing is not None:
        return {"item_id": existing.id, "created": False}

    snippet = str(payload.get("snippet") or "").strip() or None
    published = _parse_published(payload.get("published_at"))
    now = datetime.now(UTC)

    # 保留策略：只收近半年的内容。
    # 判断依据是内容发布日期；没有发布日期时用当前时间兜底
    # （手动收录的内容是用户当下看到的，视为新鲜）。
    if is_expired(published, fallback_seen_at=now):
        raise ResourceNotFound("该内容发布时间超过保留期（半年），不予收录")

    item = Item(
        title=title[:512],
        url=url[:1024],
        canonical_url=canonical,
        summary=snippet,
        source=str(payload.get("source") or "manual_search")[:128],
        source_tier="community",
        published_at=published,
        primary_type="other",
        event_type="other",
        first_seen_at=now,
        last_seen_at=now,
        tags=["手动收录"],
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    logger.info("search.collected", item_id=item.id, user_id=user.id, source=item.source)
    return {"item_id": item.id, "created": True}
