"""数据库驱动的实体追踪、条目 upsert 与调度。公共查询与用户订阅完全分离。"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from xml.etree import ElementTree

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.retention import is_expired
from airadar.providers import quota_store
from airadar.providers.contracts import SearchProvider, SearchRequest, search_with_priority
from airadar.providers.search import canonicalize_url, get_search_provider
from airadar.resources.classify import category_labels, classify_item
from airadar.resources.dimensions import actionability_score, classify_dimensions, freshness_score
from airadar.resources.discovery import discover_candidates_from_item
from airadar.storage.models import (
    Entity,
    EntityWatchRule,
    Item,
    ItemEntity,
    SourceRegistry,
    SourceSyncState,
)

SessionFactory = Callable[[], AbstractContextManager[Session]]
_AUTHORITY = {"official": 1.0, "verified": 0.8, "media": 0.6, "community": 0.4, "unknown": 0.2}


def upsert_tracked_item(
    db: Session,
    *,
    title: str,
    url: str,
    summary: str | None,
    source: str,
    source_tier: str = "unknown",
    published_at: datetime | None = None,
    default_primary_type: str | None = None,
    official_mirror: bool = False,
) -> tuple[Item, bool]:
    canonical = canonicalize_url(url)
    item = db.execute(select(Item).where(Item.canonical_url == canonical)).scalar_one_or_none()
    created = item is None
    now = datetime.now(UTC)

    # 保留策略：只保留近半年的内容。
    # published_at 是内容发布日；没有发布日的（如搜索结果）用
    # 入库时间兜底，避免把刚抓到的内容误判成过期。
    if item is None and is_expired(published_at, fallback_seen_at=now):
        return item, False

    if item is None:
        item = Item(
            title=title,
            url=url,
            canonical_url=canonical,
            source=source,
            first_seen_at=now,
            created_at=now,
        )
        db.add(item)
        db.flush()
    item.title = title
    item.url = url
    item.summary = summary
    item.source = source
    item.source_tier = source_tier
    item.published_at = published_at
    item.last_seen_at = now
    dimensions = classify_dimensions(title, summary, source)
    item.primary_type = default_primary_type or dimensions.primary_type
    item.event_type = dimensions.event_type
    item.version = dimensions.version
    item.score = _AUTHORITY.get(source_tier, 0.2)
    item.source_authority_score = item.score
    item.actionability_score = actionability_score(title, summary)
    item.freshness_score = freshness_score(published_at, now=now)
    item.official_mirror = official_mirror
    item.content_hash = hashlib.sha256(
        f"{title}|{summary or ''}|{canonical}".encode()
    ).hexdigest()
    item.categories = classify_item(title, summary)
    item.tags = category_labels(item.categories)
    db.flush()
    discover_candidates_from_item(db, item)
    return item, created


def link_item_entity(db: Session, item: Item, entity: Entity) -> None:
    link = db.execute(
        select(ItemEntity).where(ItemEntity.item_id == item.id, ItemEntity.entity_id == entity.id)
    ).scalar_one_or_none()
    if link is None:
        db.add(
            ItemEntity(
                item_id=item.id,
                entity_id=entity.id,
                confidence=1.0,
                extraction_method="watch_rule",
            )
        )
        db.flush()


def _as_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _sync_rule(
    db: Session, rule: EntityWatchRule, search_provider: SearchProvider, now: datetime
) -> int:
    rule.last_checked_at = now
    try:
        if rule.rule_type in {"keyword", "search_query"}:
            search_results = await search_with_priority(
                search_provider,
                SearchRequest(
                    query=rule.rule_value,
                    entity=rule.entity_id and str(rule.entity_id),
                    limit=max(1, min(20, rule.daily_search_budget)),
                ),
                # 后台定时任务：用最紧的预算池，把额度留给用户交互
                quota_store.PRIORITY_BACKGROUND,
            )
            results = [
                {
                    "title": row.title,
                    "url": row.url,
                    "summary": row.snippet,
                    "source": row.source or row.engine or row.provider,
                    "source_tier": "official" if row.provider == "official" else "community",
                    "published_at": _published(row.published_at),
                }
                for row in search_results
            ]
        else:
            source = SourceRegistry(
                name=f"entity-rule-{rule.id}",
                adapter_type=rule.rule_type,
                url=rule.rule_value,
                source_tier="official",
            )
            results = [
                {**row, "source": source.name, "source_tier": "official"}
                for row in await _source_rows(source, search_provider)
            ]
    except Exception as exc:  # noqa: BLE001 - 单规则失败不能影响其他规则
        rule.last_error = str(exc)[:500]
        raise
    created_count = 0
    for result in results:
        item, created = upsert_tracked_item(
            db,
            title=result["title"],
            url=result["url"],
            summary=result.get("summary"),
            source=result["source"],
            source_tier=result["source_tier"],
            published_at=result.get("published_at"),
        )
        entity = db.get(Entity, rule.entity_id)
        if entity is not None:
            link_item_entity(db, item, entity)
        created_count += int(created)
    rule.last_success_at = now
    rule.last_error = None if results else "搜索返回空结果"
    return created_count


async def run_due_watch_rules(
    session_scope: SessionFactory,
    search_provider: SearchProvider,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    current = now or datetime.now(UTC)
    with session_scope() as db:
        rules = db.execute(
            select(EntityWatchRule)
            .join(Entity, Entity.id == EntityWatchRule.entity_id)
            .where(EntityWatchRule.enabled.is_(True), Entity.status == "active")
            .order_by(EntityWatchRule.priority, EntityWatchRule.id)
        ).scalars().all()
        due_ids = [
            rule.id
            for rule in rules
            if rule.last_checked_at is None
            or (_as_utc(rule.last_checked_at) + timedelta(seconds=rule.poll_interval_seconds))
            <= current
        ]
    result = {"succeeded": 0, "failed": 0, "created": 0}
    for rule_id in due_ids:
        try:
            with session_scope() as db:
                rule = db.get(EntityWatchRule, rule_id)
                if rule is None:
                    continue
                result["created"] += await _sync_rule(db, rule, search_provider, current)
                result["succeeded"] += 1
        except Exception:  # noqa: BLE001 - 错误已保存到对应规则
            result["failed"] += 1
    return result


def ensure_seed_tracking(db: Session) -> None:
    """初始种子可重复执行；管理员后续修改不会被自动任务覆盖。"""
    seeds = [
        ("Coze", "workflow", "https://github.com/coze-dev/coze-studio", ["coze", "扣子"]),
        ("Dify", "workflow", "https://github.com/langgenius/dify", ["dify"]),
    ]
    for name, entity_type, repository, aliases in seeds:
        entity = db.execute(select(Entity).where(Entity.canonical_key == name.lower())).scalar_one_or_none()
        if entity is None:
            entity = Entity(
                name=name,
                canonical_key=name.lower(),
                type=entity_type,
                aliases=aliases,
                official_homepage=f"https://{name.lower()}.ai",
                github_repo=repository,
                status="active",
                origin="manual",
            )
            db.add(entity)
            db.flush()
            db.add(
                EntityWatchRule(
                    entity_id=entity.id,
                    rule_type="github_repo",
                    rule_value=repository,
                    poll_interval_seconds=1800,
                )
            )
        source_name = f"{name} GitHub Releases"
        if db.execute(select(SourceRegistry).where(SourceRegistry.name == source_name)).scalar_one_or_none() is None:
            source = SourceRegistry(
                name=source_name,
                adapter_type="github_repo",
                url=repository,
                source_tier="official",
                default_primary_type="workflow",
                poll_interval_seconds=1800,
            )
            db.add(source)
            db.flush()
            db.add(SourceSyncState(source_id=source.id))
    db.flush()


def parse_rss(content: str) -> list[dict]:
    """解析 RSS/Atom，保留真实发布时间；不支持的内容直接抛出格式错误。"""
    root = ElementTree.fromstring(content)

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    nodes = [node for node in root.iter() if local(node.tag) in {"item", "entry"}]
    rows: list[dict] = []
    for node in nodes[:50]:
        values: dict[str, str] = {}
        link = ""
        for child in node:
            key = local(child.tag)
            if key == "link":
                link = child.attrib.get("href") or (child.text or "")
            elif child.text:
                values[key] = child.text.strip()
        title = values.get("title", "").strip()
        url = link.strip() or values.get("guid", "").strip()
        if not title or not url:
            continue
        published_at = None
        date_text = values.get("pubDate") or values.get("published") or values.get("updated")
        if date_text:
            published_at = _published(date_text)
            if published_at is None:
                try:
                    published_at = parsedate_to_datetime(date_text)
                except (TypeError, ValueError):
                    published_at = None
        rows.append(
            {
                "title": title,
                "url": url,
                "summary": re.sub(r"<[^>]+>", "", values.get("description") or values.get("summary") or values.get("content") or ""),
                "published_at": published_at,
            }
        )
    return rows


def _github_api_url(url: str) -> str:
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 2:
        raise ValueError("GitHub 仓库地址缺少 owner/repo")
    return f"https://api.github.com/repos/{parts[0]}/{parts[1]}/releases?per_page=20"


async def _source_rows(source: SourceRegistry, search_provider: SearchProvider) -> list[dict]:
    if source.adapter_type == "search_query":
        query = str((source.config or {}).get("query") or source.url)
        results = await search_with_priority(
            search_provider,
            SearchRequest(query=query, limit=20),
            quota_store.PRIORITY_BACKGROUND,
        )
        return [
            {
                "title": row.title,
                "url": row.url,
                "summary": row.snippet,
                "published_at": _published(row.published_at),
            }
            for row in results
        ]
    settings = get_settings()
    headers = {"User-Agent": "AIRadar/1.1", "Accept": "application/json"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    url = _github_api_url(source.url) if source.adapter_type == "github_repo" else source.url
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=10.0), headers=headers, follow_redirects=True
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        if source.adapter_type == "github_repo":
            payload = response.json()
            return [
                {
                    "title": f"{row.get('name') or row.get('tag_name')} released",
                    "url": row.get("html_url"),
                    "summary": (row.get("body") or "")[:5000],
                    "published_at": _published(row.get("published_at")),
                }
                for row in payload[:20]
                if row.get("html_url") and (row.get("name") or row.get("tag_name"))
            ]
        return parse_rss(response.text)


async def sync_source_by_id(
    session_scope: SessionFactory,
    source_id: int,
    search_provider: SearchProvider | None = None,
) -> dict[str, int | str]:
    provider = search_provider or get_search_provider()
    with session_scope() as db:
        source = db.get(SourceRegistry, source_id)
        state = db.execute(
            select(SourceSyncState).where(SourceSyncState.source_id == source_id)
        ).scalar_one_or_none()
        if source is None or not source.enabled:
            return {"status": "disabled", "created": 0}
        if state is None:
            state = SourceSyncState(source_id=source.id)
            db.add(state)
            db.flush()
        now = datetime.now(UTC)
        state.last_checked_at = now
        try:
            rows = await _source_rows(source, provider)
        except Exception as exc:  # noqa: BLE001 - 单信源失败写入健康状态
            state.last_sync_status = "failed"
            state.last_error = str(exc)[:500]
            return {"status": "failed", "created": 0}
        created = 0
        for row in rows:
            _, was_created = upsert_tracked_item(
                db,
                title=row["title"],
                url=row["url"],
                summary=row.get("summary"),
                source=source.name,
                source_tier=source.source_tier,
                published_at=row.get("published_at"),
                default_primary_type=(
                    source.default_primary_type if source.default_primary_type != "other" else None
                ),
                official_mirror=bool((source.config or {}).get("official_mirror")),
            )
            created += int(was_created)
        state.last_sync_status = "succeeded" if rows else "empty"
        state.last_success_at = now
        state.last_error = None if rows else "上游返回空结果"
        state.last_item_count = len(rows)
        state.cursor = {"last_seen_count": len(rows)}
        return {"status": state.last_sync_status, "created": created}


async def run_due_sources(
    session_scope: SessionFactory,
    search_provider: SearchProvider | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    current = now or datetime.now(UTC)
    with session_scope() as db:
        sources = db.execute(
            select(SourceRegistry).where(
                SourceRegistry.enabled.is_(True), SourceRegistry.deleted_at.is_(None)
            )
        ).scalars().all()
        due_ids = []
        for source in sources:
            state = db.execute(
                select(SourceSyncState).where(SourceSyncState.source_id == source.id)
            ).scalar_one_or_none()
            if state is None or state.last_checked_at is None or _as_utc(state.last_checked_at) + timedelta(
                seconds=source.poll_interval_seconds
            ) <= current:
                due_ids.append(source.id)
    result = {"succeeded": 0, "failed": 0, "created": 0}
    for source_id in due_ids:
        sync = await sync_source_by_id(session_scope, source_id, search_provider)
        if sync["status"] == "failed":
            result["failed"] += 1
        elif sync["status"] != "disabled":
            result["succeeded"] += 1
        result["created"] += int(sync["created"])
    return result
