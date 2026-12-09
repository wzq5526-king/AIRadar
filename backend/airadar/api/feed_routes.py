"""资讯列表与详情。资讯为全局共享数据。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user
from airadar.api.schemas import (
    EntityOut,
    ItemDetailOut,
    ItemListOut,
    ItemOut,
    ResourceOut,
)
from airadar.core.errors import ItemNotFound
from airadar.storage.models import (
    Entity,
    Item,
    ItemEntity,
    LearningCard,
    ResearchJob,
    Resource,
    ResourceLink,
    User,
)

router = APIRouter(tags=["items"])


@router.get("/items", response_model=ItemListOut)
def list_items(
    db: Session = Depends(db_session),
    _: User = Depends(get_current_user),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    source: str | None = None,
    keyword: str | None = None,
    min_score: float | None = None,
) -> ItemListOut:
    conditions = []
    if source:
        conditions.append(Item.source == source)
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(
            or_(Item.title.like(pattern), func.coalesce(Item.summary, "").like(pattern))
        )
    if min_score is not None:
        conditions.append(Item.score >= min_score)

    total = db.execute(select(func.count()).select_from(Item).where(*conditions)).scalar_one()
    rows = (
        db.execute(
            select(Item)
            .where(*conditions)
            .order_by(Item.published_at.desc().nullslast(), Item.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return ItemListOut(
        total=total,
        items=[
            ItemOut(
                id=i.id,
                title=i.title,
                title_zh=i.title_zh,
                url=i.url,
                summary=i.summary,
                source=i.source,
                source_tier=i.source_tier,
                published_at=i.published_at,
                score=i.score,
                tags=list(i.tags or []),
                categories=list(i.categories or []),
            )
            for i in rows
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

    entity_rows = (
        db.execute(
            select(Entity)
            .join(ItemEntity, ItemEntity.entity_id == Entity.id)
            .where(ItemEntity.item_id == item_id)
            .order_by(ItemEntity.confidence.desc())
        )
        .scalars()
        .all()
    )

    resource_rows = (
        db.execute(
            select(Resource)
            .join(ResourceLink, ResourceLink.resource_id == Resource.id)
            .where(ResourceLink.item_id == item_id)
            .order_by(ResourceLink.rank_score.desc())
        )
        .scalars()
        .all()
    )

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

    return ItemDetailOut(
        item=ItemOut(
            id=item.id,
            title=item.title,
            title_zh=item.title_zh,
            url=item.url,
            summary=item.summary,
            source=item.source,
            source_tier=item.source_tier,
            published_at=item.published_at,
            score=item.score,
            tags=list(item.tags or []),
            categories=list(item.categories or []),
        ),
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
