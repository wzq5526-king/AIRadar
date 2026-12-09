"""资讯列表与详情。筛选、推荐排序和分页均在服务端对全量结果执行。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user
from airadar.api.schemas import EntityOut, ItemDetailOut, ItemListOut, ItemOut, ResourceOut
from airadar.core.errors import ItemNotFound
from airadar.resources.dimensions import freshness_score
from airadar.storage.models import (
    Entity,
    Item,
    ItemEntity,
    LearningCard,
    ResearchJob,
    Resource,
    ResourceLink,
    User,
    UserSubscription,
)

router = APIRouter(tags=["items"])


def _timestamp(value: datetime | None) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def _interest(
    item: Item, entity_ids: set[int], subscriptions: list[UserSubscription]
) -> tuple[float, bool]:
    score = 0.0
    excluded = False
    text = f"{item.title} {item.title_zh or ''} {item.summary or ''}".lower()
    for subscription in subscriptions:
        matched = False
        if subscription.entity_id and subscription.entity_id in entity_ids:
            matched = True
        if subscription.keyword and subscription.keyword.lower() in text:
            matched = True
        if subscription.content_types and item.primary_type in subscription.content_types:
            matched = True
        if not matched:
            continue
        if subscription.relation == "exclude":
            excluded = True
        else:
            score += 2.0 if subscription.entity_id else 1.0
            if subscription.content_types and item.primary_type in subscription.content_types:
                score += 0.5
    return score, excluded


def _entity_map(db: Session, item_ids: list[int]) -> dict[int, list[tuple[int, str]]]:
    if not item_ids:
        return {}
    rows = db.execute(
        select(ItemEntity.item_id, Entity.id, Entity.name)
        .join(Entity, Entity.id == ItemEntity.entity_id)
        .where(ItemEntity.item_id.in_(item_ids))
        .order_by(ItemEntity.confidence.desc())
    ).all()
    result: dict[int, list[tuple[int, str]]] = {}
    for item_id, entity_id, name in rows:
        result.setdefault(item_id, []).append((entity_id, name))
    return result


def _item_out(
    item: Item,
    entity_names: list[str],
    interest: float,
    recommendation: float,
) -> ItemOut:
    return ItemOut(
        id=item.id,
        title=item.title,
        title_zh=item.title_zh,
        url=item.url,
        summary=item.summary,
        source=item.source,
        source_tier=item.source_tier,
        published_at=item.published_at,
        collected_at=item.created_at,
        time_basis="published" if item.published_at else "collected",
        primary_type=item.primary_type,
        event_type=item.event_type,
        version=item.version,
        score=item.score,
        source_authority_score=item.source_authority_score or item.score,
        actionability_score=item.actionability_score,
        freshness_score=item.freshness_score or freshness_score(item.published_at),
        interest_score=interest,
        recommendation_score=recommendation,
        entity_names=entity_names,
        official_mirror=item.official_mirror,
        tags=list(item.tags or []),
        categories=list(item.categories or []),
    )


@router.get("/items", response_model=ItemListOut)
def list_items(
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    source: str | None = None,
    source_tier: str | None = None,
    keyword: str | None = None,
    min_score: float | None = None,
    primary_type: str | None = None,
    event_type: str | None = None,
    entity_id: int | None = None,
    time_range: str = Query(default="all", pattern="^(24h|7d|30d|all)$"),
    sort: str = Query(default="latest", pattern="^(latest|recommended)$"),
    channel: str = Query(
        default="all",
        pattern="^(follow|model_release|agent|workflow|research|all)$",
    ),
) -> ItemListOut:
    conditions = []
    if source:
        conditions.append(Item.source == source)
    if source_tier:
        conditions.append(Item.source_tier == source_tier)
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(
            or_(
                Item.title.like(pattern),
                func.coalesce(Item.title_zh, "").like(pattern),
                func.coalesce(Item.summary, "").like(pattern),
            )
        )
    if min_score is not None:
        conditions.append(Item.score >= min_score)
    if primary_type:
        conditions.append(Item.primary_type == primary_type)
    if event_type:
        conditions.append(Item.event_type == event_type)
    if entity_id:
        conditions.append(
            Item.id.in_(select(ItemEntity.item_id).where(ItemEntity.entity_id == entity_id))
        )
    if channel == "model_release":
        conditions.extend(
            [Item.primary_type == "model", Item.event_type.in_(["release", "update"])]
        )
    elif channel == "agent":
        conditions.append(Item.primary_type == "agent_tool")
    elif channel == "workflow":
        conditions.append(Item.primary_type.in_(["workflow", "project"]))
    elif channel == "research":
        conditions.append(Item.primary_type == "research")
    if time_range != "all":
        delta = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}[time_range]
        cutoff = datetime.now(UTC) - delta
        conditions.append(func.coalesce(Item.published_at, Item.created_at) >= cutoff)

    rows = db.execute(select(Item).where(*conditions)).scalars().all()
    entity_map = _entity_map(db, [item.id for item in rows])
    subscriptions = db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user.id)
    ).scalars().all()
    scored: list[tuple[Item, float, float]] = []
    for item in rows:
        entities = {entity_id for entity_id, _ in entity_map.get(item.id, [])}
        interest, excluded = _interest(item, entities, subscriptions)
        if excluded or (channel == "follow" and interest <= 0):
            continue
        freshness = item.freshness_score or freshness_score(item.published_at)
        recommendation = (
            0.25 * (item.source_authority_score or item.score)
            + 0.25 * item.actionability_score
            + 0.20 * freshness
            + 0.30 * min(interest, 3.0)
        )
        scored.append((item, interest, recommendation))
    if sort == "recommended":
        scored.sort(
            key=lambda row: (
                row[2],
                _timestamp(row[0].published_at or row[0].created_at),
                row[0].id,
            ),
            reverse=True,
        )
    else:
        scored.sort(
            key=lambda row: (_timestamp(row[0].published_at or row[0].created_at), row[0].id),
            reverse=True,
        )
    total = len(scored)
    start = (page - 1) * page_size
    page_rows = scored[start : start + page_size]
    return ItemListOut(
        total=total,
        items=[
            _item_out(
                item,
                [name for _, name in entity_map.get(item.id, [])],
                interest,
                recommendation,
            )
            for item, interest, recommendation in page_rows
        ],
        page=page,
        page_size=page_size,
    )


@router.get("/items/{item_id}", response_model=ItemDetailOut)
def get_item(
    item_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> ItemDetailOut:
    item = db.get(Item, item_id)
    if item is None:
        raise ItemNotFound("资讯不存在")
    entity_rows = db.execute(
        select(Entity)
        .join(ItemEntity, ItemEntity.entity_id == Entity.id)
        .where(ItemEntity.item_id == item_id)
        .order_by(ItemEntity.confidence.desc())
    ).scalars().all()
    resource_rows = db.execute(
        select(Resource)
        .join(ResourceLink, ResourceLink.resource_id == Resource.id)
        .where(ResourceLink.item_id == item_id)
        .order_by(ResourceLink.rank_score.desc())
    ).scalars().all()
    card = db.execute(
        select(LearningCard)
        .where(LearningCard.item_id == item_id, LearningCard.user_id == user.id)
        .order_by(LearningCard.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    job = db.execute(
        select(ResearchJob)
        .where(ResearchJob.item_id == item_id, ResearchJob.user_id == user.id)
        .order_by(ResearchJob.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    subscriptions = db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user.id)
    ).scalars().all()
    interest, _ = _interest(item, {entity.id for entity in entity_rows}, subscriptions)
    recommendation = (
        0.25 * (item.source_authority_score or item.score)
        + 0.25 * item.actionability_score
        + 0.20 * (item.freshness_score or freshness_score(item.published_at))
        + 0.30 * min(interest, 3.0)
    )
    return ItemDetailOut(
        item=_item_out(item, [entity.name for entity in entity_rows], interest, recommendation),
        entities=[
            EntityOut(
                id=e.id,
                type=e.type,
                canonical_key=e.canonical_key,
                name=e.name,
                aliases=list(e.aliases or []),
                version=e.version,
            )
            for e in entity_rows
        ],
        resources=[
            ResourceOut(
                id=r.id,
                kind=r.kind,
                title=r.title,
                url=r.url,
                canonical_url=r.canonical_url,
                source_tier=r.source_tier,
                confidence=r.confidence,
                health_status=r.health_status,
            )
            for r in resource_rows
        ],
        learning_card_id=card.id if card else None,
        latest_research_job_id=job.id if job else None,
    )
