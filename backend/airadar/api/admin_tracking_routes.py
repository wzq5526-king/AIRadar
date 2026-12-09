"""管理员实体、信源与候选审核接口。"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, require_admin, verify_csrf
from airadar.api.schemas import (
    AdminEntityCreate,
    AdminEntityOut,
    AdminEntityPatch,
    AdminSourceCreate,
    AdminSourceOut,
    AdminSourcePatch,
    CandidateOut,
    MergeEntityRequest,
    ReviewCandidateRequest,
    WatchRuleOut,
)
from airadar.core.errors import ConflictError, ResourceNotFound
from airadar.storage.models import (
    Entity,
    EntityCandidate,
    EntityWatchRule,
    ItemEntity,
    SourceRegistry,
    SourceSyncState,
    User,
    UserSubscription,
)

router = APIRouter(prefix="/admin", tags=["admin", "tracking"])


def _canonical_key(name: str) -> str:
    return re.sub(r"\W+", "-", name.strip().lower()).strip("-")


def _validate_entity_identity(name: str, homepage: str | None, repository: str | None) -> None:
    if (len(name) <= 4 or name.lower() in {"orca", "t3"}) and not (homepage or repository):
        raise ConflictError("短名称或高歧义名称必须提供官网或仓库用于消歧")


def _rule_out(rule: EntityWatchRule) -> WatchRuleOut:
    return WatchRuleOut(
        id=rule.id,
        rule_type=rule.rule_type,
        rule_value=rule.rule_value,
        enabled=rule.enabled,
        poll_interval_seconds=rule.poll_interval_seconds,
        daily_search_budget=rule.daily_search_budget,
        priority=rule.priority,
        last_checked_at=rule.last_checked_at,
        last_success_at=rule.last_success_at,
        last_error=rule.last_error,
    )


def _entity_out(db: Session, entity: Entity) -> AdminEntityOut:
    rules = db.execute(
        select(EntityWatchRule).where(EntityWatchRule.entity_id == entity.id).order_by(EntityWatchRule.id)
    ).scalars().all()
    return AdminEntityOut(
        id=entity.id,
        name=entity.name,
        canonical_key=entity.canonical_key,
        type=entity.type,
        aliases=list(entity.aliases or []),
        official_homepage=entity.official_homepage,
        docs_url=entity.docs_url,
        github_repo=entity.github_repo,
        status=entity.status,
        origin=entity.origin,
        metadata_schema_version=entity.metadata_schema_version,
        watch_rules=[_rule_out(rule) for rule in rules],
    )


def _add_rules(db: Session, entity_id: int, rules: list) -> None:
    for payload in rules:
        db.add(EntityWatchRule(entity_id=entity_id, **payload.model_dump()))


@router.get("/entities", response_model=list[AdminEntityOut])
def list_entities(
    db: Session = Depends(db_session), _: User = Depends(require_admin)
) -> list[AdminEntityOut]:
    rows = db.execute(select(Entity).order_by(Entity.id)).scalars().all()
    return [_entity_out(db, entity) for entity in rows]


@router.post("/entities", response_model=AdminEntityOut, status_code=status.HTTP_201_CREATED)
def create_entity(
    payload: AdminEntityCreate,
    db: Session = Depends(db_session),
    admin: User = Depends(require_admin),
    _: None = Depends(verify_csrf),
) -> AdminEntityOut:
    _validate_entity_identity(payload.name, payload.official_homepage, payload.github_repo)
    key = _canonical_key(payload.name)
    if db.execute(select(Entity).where(Entity.canonical_key == key)).scalar_one_or_none():
        raise ConflictError("规范实体键已存在；如需合并请使用合并接口")
    entity = Entity(
        name=payload.name.strip(),
        canonical_key=key,
        type=payload.type,
        aliases=payload.aliases,
        official_homepage=payload.official_homepage,
        docs_url=payload.docs_url,
        github_repo=payload.github_repo,
        status="active",
        origin="manual",
        created_by=admin.id,
        reviewed_by=admin.id,
    )
    db.add(entity)
    db.flush()
    _add_rules(db, entity.id, payload.watch_rules)
    db.commit()
    db.refresh(entity)
    return _entity_out(db, entity)


@router.patch("/entities/{entity_id}", response_model=AdminEntityOut)
def patch_entity(
    entity_id: int,
    payload: AdminEntityPatch,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> AdminEntityOut:
    entity = db.get(Entity, entity_id)
    if entity is None:
        raise ResourceNotFound("实体不存在")
    values = payload.model_dump(exclude_unset=True, exclude={"watch_rules"})
    _validate_entity_identity(
        values.get("name", entity.name),
        values.get("official_homepage", entity.official_homepage),
        values.get("github_repo", entity.github_repo),
    )
    for field, value in values.items():
        setattr(entity, field, value)
    if payload.watch_rules is not None:
        for rule in db.execute(
            select(EntityWatchRule).where(EntityWatchRule.entity_id == entity.id)
        ).scalars():
            db.delete(rule)
        _add_rules(db, entity.id, payload.watch_rules)
    entity.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(entity)
    return _entity_out(db, entity)


@router.post("/entities/{entity_id}/merge", response_model=AdminEntityOut)
def merge_entity(
    entity_id: int,
    payload: MergeEntityRequest,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> AdminEntityOut:
    source = db.get(Entity, entity_id)
    target = db.get(Entity, payload.target_id)
    if source is None or target is None or source.id == target.id:
        raise ResourceNotFound("合并源或目标实体不存在")
    for link in db.execute(select(ItemEntity).where(ItemEntity.entity_id == source.id)).scalars():
        duplicate = db.execute(
            select(ItemEntity).where(
                ItemEntity.item_id == link.item_id, ItemEntity.entity_id == target.id
            )
        ).scalar_one_or_none()
        if duplicate:
            db.delete(link)
        else:
            link.entity_id = target.id
    for subscription in db.execute(
        select(UserSubscription).where(UserSubscription.entity_id == source.id)
    ).scalars():
        duplicate = db.execute(
            select(UserSubscription).where(
                UserSubscription.user_id == subscription.user_id,
                UserSubscription.entity_id == target.id,
            )
        ).scalar_one_or_none()
        if duplicate:
            db.delete(subscription)
        else:
            subscription.entity_id = target.id
    source.status = "rejected"
    source.origin = "merged"
    source.metadata_json = {**(source.metadata_json or {}), "merged_into": target.id}
    target.aliases = sorted(set((target.aliases or []) + [source.name] + (source.aliases or [])))
    db.commit()
    return _entity_out(db, target)


def _source_out(db: Session, source: SourceRegistry) -> AdminSourceOut:
    state = db.execute(
        select(SourceSyncState).where(SourceSyncState.source_id == source.id)
    ).scalar_one_or_none()
    return AdminSourceOut(
        id=source.id,
        name=source.name,
        adapter_type=source.adapter_type,
        url=source.url,
        source_tier=source.source_tier,
        default_primary_type=source.default_primary_type,
        poll_interval_seconds=source.poll_interval_seconds,
        enabled=source.enabled,
        config=dict(source.config or {}),
        last_success_at=state.last_success_at if state else None,
        last_error=state.last_error if state else None,
        last_item_count=state.last_item_count if state else 0,
        last_sync_status=state.last_sync_status if state else "never",
    )


@router.get("/sources", response_model=list[AdminSourceOut])
def list_sources(
    db: Session = Depends(db_session), _: User = Depends(require_admin)
) -> list[AdminSourceOut]:
    rows = db.execute(
        select(SourceRegistry).where(SourceRegistry.deleted_at.is_(None)).order_by(SourceRegistry.id)
    ).scalars().all()
    return [_source_out(db, source) for source in rows]


@router.post("/sources", response_model=AdminSourceOut, status_code=status.HTTP_201_CREATED)
def create_source(
    payload: AdminSourceCreate,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> AdminSourceOut:
    if db.execute(select(SourceRegistry).where(SourceRegistry.name == payload.name)).scalar_one_or_none():
        raise ConflictError("信源名称已存在")
    source = SourceRegistry(**payload.model_dump())
    db.add(source)
    db.flush()
    db.add(SourceSyncState(source_id=source.id))
    db.commit()
    db.refresh(source)
    return _source_out(db, source)


@router.patch("/sources/{source_id}", response_model=AdminSourceOut)
def patch_source(
    source_id: int,
    payload: AdminSourcePatch,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> AdminSourceOut:
    source = db.get(SourceRegistry, source_id)
    if source is None or source.deleted_at is not None:
        raise ResourceNotFound("信源不存在")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(source, field, value)
    source.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(source)
    return _source_out(db, source)


@router.post("/sources/{source_id}/sync", response_model=AdminSourceOut)
async def sync_source_now(
    source_id: int,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> AdminSourceOut:
    from airadar.resources.tracking import sync_source_by_id
    from airadar.storage.db import session_scope

    # 先让补搜在独立事务完成，避免当前请求提前持有 SQLite 读事务造成写锁冲突。
    await sync_source_by_id(session_scope, source_id)
    source = db.get(SourceRegistry, source_id)
    if source is None or source.deleted_at is not None:
        raise ResourceNotFound("信源不存在")
    return _source_out(db, source)


def _candidate_out(candidate: EntityCandidate) -> CandidateOut:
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


@router.get("/discovery-candidates", response_model=list[CandidateOut])
def list_candidates(
    status_filter: str | None = None,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
) -> list[CandidateOut]:
    query = select(EntityCandidate)
    if status_filter:
        query = query.where(EntityCandidate.status == status_filter)
    rows = db.execute(query.order_by(EntityCandidate.heat_score.desc(), EntityCandidate.id.desc())).scalars().all()
    return [_candidate_out(candidate) for candidate in rows]


@router.post("/discovery-candidates/{candidate_id}/review", response_model=CandidateOut)
def review_candidate(
    candidate_id: int,
    payload: ReviewCandidateRequest,
    db: Session = Depends(db_session),
    admin: User = Depends(require_admin),
    _: None = Depends(verify_csrf),
) -> CandidateOut:
    candidate = db.get(EntityCandidate, candidate_id)
    if candidate is None:
        raise ResourceNotFound("候选实体不存在")
    if candidate.status != "pending":
        raise ConflictError("候选已审核，不能重复变更审核结果")
    if payload.action == "approve":
        key = _canonical_key(candidate.name)
        if db.execute(select(Entity).where(Entity.canonical_key == key)).scalar_one_or_none():
            raise ConflictError("已存在同名规范键，请改用合并审核")
        entity = Entity(
            name=candidate.name,
            canonical_key=key,
            type=candidate.candidate_type,
            aliases=list(candidate.aliases or []),
            official_homepage=candidate.official_homepage,
            github_repo=candidate.github_repo,
            status="active",
            origin="discovered",
            reviewed_by=admin.id,
        )
        db.add(entity)
        db.flush()
        if candidate.github_repo:
            db.add(
                EntityWatchRule(
                    entity_id=entity.id,
                    rule_type="github_repo",
                    rule_value=candidate.github_repo,
                    poll_interval_seconds=3600,
                )
            )
        candidate.merged_entity_id = entity.id
        candidate.status = "approved"
    elif payload.action == "merge":
        target = db.get(Entity, payload.target_entity_id)
        if target is None:
            raise ResourceNotFound("合并目标实体不存在")
        candidate.merged_entity_id = target.id
        candidate.status = "merged"
    else:
        candidate.status = "rejected"
    candidate.reviewed_by = admin.id
    candidate.reviewed_at = datetime.now(UTC)
    db.commit()
    db.refresh(candidate)
    return _candidate_out(candidate)
