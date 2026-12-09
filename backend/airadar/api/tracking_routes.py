"""用户订阅与个人默认筛选。用户上下文不会创建公共搜索规则。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user, verify_csrf
from airadar.api.schemas import (
    CandidateOut,
    FeedPreferencesIn,
    FeedPreferencesOut,
    SubscriptionCreate,
    SubscriptionOut,
)
from airadar.core.errors import ConflictError, ResourceNotFound
from airadar.resources.discovery import discover_candidate_from_url
from airadar.storage.models import (
    Entity,
    EntityCandidate,
    User,
    UserFeedPreference,
    UserSubscription,
)

router = APIRouter(prefix="/me", tags=["subscriptions"])


def _subscription_out(
    db: Session, subscription: UserSubscription, candidate_id: int | None = None
) -> SubscriptionOut:
    entity = db.get(Entity, subscription.entity_id) if subscription.entity_id else None
    return SubscriptionOut(
        id=subscription.id,
        entity_id=subscription.entity_id,
        entity_name=entity.name if entity else None,
        keyword=subscription.keyword,
        candidate_id=candidate_id,
        relation=subscription.relation,
        content_types=list(subscription.content_types or []),
        notify=subscription.notify,
    )


@router.get("/subscriptions", response_model=list[SubscriptionOut])
def list_subscriptions(
    db: Session = Depends(db_session), user: User = Depends(get_current_user)
) -> list[SubscriptionOut]:
    rows = db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user.id).order_by(UserSubscription.id)
    ).scalars().all()
    return [_subscription_out(db, row) for row in rows]


@router.post("/subscriptions", response_model=SubscriptionOut, status_code=status.HTTP_201_CREATED)
def create_subscription(
    payload: SubscriptionCreate,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> SubscriptionOut:
    candidate = None
    if payload.url:
        candidate = discover_candidate_from_url(db, payload.url)
        if candidate is None:
            raise ConflictError("目前仅支持识别有效的 GitHub 或 Hugging Face 地址")
    if not payload.entity_id and not (payload.keyword or "").strip() and candidate is None:
        raise ConflictError("请选择实体、输入个人关键词或粘贴仓库地址")
    if payload.entity_id and db.get(Entity, payload.entity_id) is None:
        raise ResourceNotFound("实体不存在")
    count = db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user.id)
    ).scalars().all().__len__()
    if count >= 100:
        raise ConflictError("个人订阅数量已达上限")
    keyword = candidate.name if candidate else payload.keyword.strip() if payload.keyword else None
    existing = db.execute(
        select(UserSubscription).where(
            UserSubscription.user_id == user.id,
            UserSubscription.entity_id == payload.entity_id if payload.entity_id else UserSubscription.entity_id.is_(None),
            UserSubscription.keyword == keyword if keyword else UserSubscription.keyword.is_(None),
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.relation = payload.relation
        existing.content_types = payload.content_types
        existing.notify = payload.notify
        subscription = existing
    else:
        subscription = UserSubscription(
            user_id=user.id,
            entity_id=payload.entity_id,
            keyword=keyword,
            relation=payload.relation,
            content_types=payload.content_types,
            notify=payload.notify,
        )
        db.add(subscription)
        db.flush()
    db.commit()
    db.refresh(subscription)
    return _subscription_out(db, subscription, candidate.id if candidate else None)


@router.delete("/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subscription(
    subscription_id: int,
    response: Response,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> Response:
    subscription = db.get(UserSubscription, subscription_id)
    if subscription is None or subscription.user_id != user.id:
        raise ResourceNotFound("订阅不存在")
    db.delete(subscription)
    db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/feed-preferences", response_model=FeedPreferencesOut)
def get_preferences(
    db: Session = Depends(db_session), user: User = Depends(get_current_user)
) -> FeedPreferencesOut:
    preference = db.get(UserFeedPreference, user.id)
    if preference is None:
        return FeedPreferencesOut(filters={}, content_types=[], updated_at=datetime.now(UTC))
    return FeedPreferencesOut(
        filters=dict(preference.filters or {}),
        content_types=list(preference.content_types or []),
        updated_at=preference.updated_at,
    )


@router.put("/feed-preferences", response_model=FeedPreferencesOut)
def put_preferences(
    payload: FeedPreferencesIn,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> FeedPreferencesOut:
    preference = db.get(UserFeedPreference, user.id)
    if preference is None:
        preference = UserFeedPreference(user_id=user.id)
        db.add(preference)
    preference.filters = payload.filters
    preference.content_types = payload.content_types
    preference.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(preference)
    return FeedPreferencesOut(
        filters=preference.filters,
        content_types=preference.content_types,
        updated_at=preference.updated_at,
    )


discovery_router = APIRouter(tags=["discovery"])


def _public_candidate_out(candidate: EntityCandidate) -> CandidateOut:
    return CandidateOut(
        id=candidate.id,
        name=candidate.name,
        candidate_type=candidate.candidate_type,
        aliases=list(candidate.aliases or []),
        confidence=candidate.confidence,
        official_homepage=candidate.official_homepage,
        github_repo=candidate.github_repo,
        evidence_links=list(candidate.evidence_links or []),
        related_item_count=candidate.related_item_count,
        independent_source_count=candidate.independent_source_count,
        heat_signals=dict(candidate.heat_signals or {}),
        heat_score=candidate.heat_score,
        status=candidate.status,
        created_at=candidate.created_at,
    )


@discovery_router.get("/discovery-candidates", response_model=list[CandidateOut])
def list_public_candidates(
    db: Session = Depends(db_session), _: User = Depends(get_current_user)
) -> list[CandidateOut]:
    rows = db.execute(
        select(EntityCandidate)
        .where(EntityCandidate.status == "pending")
        .order_by(EntityCandidate.heat_score.desc(), EntityCandidate.id.desc())
    ).scalars().all()
    return [_public_candidate_out(candidate) for candidate in rows]


def _follow_candidate(
    db: Session, user: User, candidate_id: int, relation: str
) -> SubscriptionOut:
    candidate = db.get(EntityCandidate, candidate_id)
    if candidate is None or candidate.status != "pending":
        raise ResourceNotFound("候选实体不存在或已审核")
    subscription = db.execute(
        select(UserSubscription).where(
            UserSubscription.user_id == user.id,
            UserSubscription.entity_id.is_(None),
            UserSubscription.keyword == candidate.name,
        )
    ).scalar_one_or_none()
    if subscription is None:
        subscription = UserSubscription(user_id=user.id, keyword=candidate.name)
        db.add(subscription)
        db.flush()
    subscription.relation = relation
    db.commit()
    return _subscription_out(db, subscription, candidate.id)


@discovery_router.post(
    "/discovery-candidates/{candidate_id}/follow",
    response_model=SubscriptionOut,
    status_code=status.HTTP_201_CREATED,
)
def follow_candidate(
    candidate_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> SubscriptionOut:
    return _follow_candidate(db, user, candidate_id, "include")


@discovery_router.post(
    "/discovery-candidates/{candidate_id}/ignore",
    response_model=SubscriptionOut,
    status_code=status.HTTP_201_CREATED,
)
def ignore_candidate(
    candidate_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> SubscriptionOut:
    return _follow_candidate(db, user, candidate_id, "exclude")
