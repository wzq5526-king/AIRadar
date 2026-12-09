"""学习卡接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user, verify_csrf
from airadar.api.schemas import (
    CreateLearningCardOut,
    LearningCardOut,
    ResourceOut,
)
from airadar.core.errors import ItemNotFound, ResourceNotFound
from airadar.learning.service import generate_card
from airadar.storage.models import Item, LearningCard, Resource, User

router = APIRouter(tags=["learning"])


def _card_out(db: Session, card: LearningCard) -> LearningCardOut:
    resources: list[ResourceOut] = []
    ids = list(card.resource_ids or [])
    if ids:
        rows = db.execute(select(Resource).where(Resource.id.in_(ids))).scalars().all()
        by_id = {r.id: r for r in rows}
        for rid in ids:
            r = by_id.get(rid)
            if r is None:
                continue
            resources.append(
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
            )
    return LearningCardOut(
        id=card.id,
        item_id=card.item_id,
        status=card.status,
        overview=card.overview or "",
        why_it_matters=card.why_it_matters or "",
        goals=list(card.goals or []),
        prerequisites=list(card.prerequisites or []),
        steps=list(card.steps or []),
        practices=list(card.practices or []),
        recommended_questions=list(card.recommended_questions or []),
        resources=resources,
        error=card.error,
        model_config_id=card.model_config_id,
        model_config_version=card.model_config_version,
        generation=card.generation,
        created_at=card.created_at,
        updated_at=card.updated_at,
    )


@router.post("/items/{item_id}/learning-card", response_model=CreateLearningCardOut)
async def create_learning_card(
    item_id: int,
    regenerate: bool = Query(default=False),
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> CreateLearningCardOut:
    item = db.get(Item, item_id)
    if item is None:
        raise ItemNotFound("资讯不存在")
    card, reused = await generate_card(db, user, item, regenerate=regenerate)
    return CreateLearningCardOut(card=_card_out(db, card), reused=reused)


@router.get("/learning-cards/{card_id}", response_model=LearningCardOut)
def get_learning_card(
    card_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> LearningCardOut:
    card = db.get(LearningCard, card_id)
    # 越权统一返回 RESOURCE_NOT_FOUND，避免泄露对象是否存在
    if card is None or card.user_id != user.id:
        raise ResourceNotFound("学习卡不存在")
    return _card_out(db, card)
