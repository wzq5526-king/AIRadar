"""学习卡生成。

约束：
- 模型只能返回 resource_id，不允许直接生成外部 URL。
- 学习卡内容必须与当前资讯一致，不是通用模板。
- 重复点击复用已有结果，不重复扣配额。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.errors import ItemNotFound, LlmSchemaFailed
from airadar.core.logging import get_logger
from airadar.providers.contracts import SearchRequest, StructuredRequest
from airadar.providers.search import get_fetch_provider, get_search_provider
from airadar.storage.models import (
    Entity,
    Item,
    ItemEntity,
    LearningCard,
    Resource,
    ResourceLink,
    User,
)

logger = get_logger("learning")

GENERATOR_VERSION = "v1"

CARD_STATUS_FLOW = {
    "idle": "resolving",
    "resolving": "searching",
    "searching": "fetching",
    "fetching": "ranking",
    "ranking": "generating",
    "generating": "ready",
}

RESOURCE_KIND_HINTS = {
    "official_doc": ["official documentation", "docs", "reference"],
    "paper": ["paper", "arxiv", "research"],
    "source_code": ["github", "repository", "source code"],
    "demo": ["demo", "example", "playground", "quickstart"],
}


class CardDraft(BaseModel):
    """模型输出的结构化草稿。只允许引用资源 ID。"""

    goals: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    practices: list[str] = Field(default_factory=list)
    resource_ids: list[int] = Field(default_factory=list)
    recommended_questions: list[str] = Field(default_factory=list)


def build_idempotency_key(user_id: int, item_id: int, profile_hash: str, snapshot: str) -> str:
    raw = f"{user_id}|{item_id}|{profile_hash}|{GENERATOR_VERSION}|{snapshot}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def resource_snapshot_version(db: Session, item_id: int) -> str:
    """资源集合的版本号。资源变化会使旧学习卡失效并触发重新生成。"""
    rows = db.execute(
        select(Resource.id, Resource.canonical_url)
        .join(ResourceLink, ResourceLink.resource_id == Resource.id)
        .where(ResourceLink.item_id == item_id)
        .order_by(Resource.id)
    ).all()
    raw = "|".join(f"{r.id}:{r.canonical_url}" for r in rows)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def discover_resources(db: Session, item: Item, entity_names: list[str]) -> list[Resource]:
    """发现并验证候选资源，结果写入全局资源表。"""
    search_provider = get_search_provider()
    fetch_provider = get_fetch_provider()

    subject = entity_names[0] if entity_names else item.title[:60]
    version_hint = ""
    for name in entity_names:
        entity = db.execute(
            select(Resource).where(Resource.canonical_url.like(f"%{name}%")).limit(1)
        ).scalar_one_or_none()
        if entity is not None:
            version_hint = name
            break

    candidates: dict[str, Resource] = {}
    for kind, keywords in RESOURCE_KIND_HINTS.items():
        query = f"{subject} {version_hint} {' '.join(keywords)}".strip()
        try:
            results = await search_provider.search(
                SearchRequest(query=query, resource_kinds=[kind], limit=6)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("learning.search_failed", kind=kind, error=str(exc))
            continue

        for result in results:
            existing = db.execute(
                select(Resource).where(Resource.canonical_url == result.url)
            ).scalar_one_or_none()
            if existing is not None:
                candidates.setdefault(kind, existing)
                continue

            fetched = await fetch_provider.fetch(result.url)
            if fetched.status_code != 200 or not fetched.content:
                continue

            resource = Resource(
                kind=kind,
                title=fetched.title or result.title,
                url=result.url,
                canonical_url=fetched.canonical_url,
                source_tier="community",
                confidence=0.4,
                health_status="healthy",
                last_checked_at=datetime.now(timezone.utc),
                metadata_json={"snippet": result.snippet or "", "chars": len(fetched.content)},
            )
            db.add(resource)
            db.flush()
            candidates[kind] = resource

    return list(candidates.values())


def build_card_prompt(item: Item, entities: list[str], resources: list[Resource]) -> tuple[str, str]:
    resource_block = "\n".join(
        f"- id={r.id} kind={r.kind} title={r.title}" for r in resources
    ) or "（本次未找到可验证的资源）"

    system_prompt = (
        "你是 AIRadar 的学习规划助手。你只能基于给定资讯与已验证资源生成学习卡。"
        "严格规则：1) 只允许在 resource_ids 中列出给定资源的 id，禁止编造任何 URL；"
        "2) 内容必须围绕当前这条资讯，不得输出通用模板；"
        "3) 只输出 JSON，字段为 goals、prerequisites、steps、practices、resource_ids、recommended_questions；"
        "4) goals 2-4 条，prerequisites 1-4 条，steps 3-6 条，practices 1-3 条，"
        "resource_ids 从给定资源 id 中选择 2-8 个，recommended_questions 2-3 条。"
    )
    user_prompt = (
        f"资讯标题：{item.title}\n"
        f"来源：{item.source}（级别 {item.source_tier}）\n"
        f"摘要：{item.summary or '无'}\n"
        f"识别到的实体：{', '.join(entities) or '无'}\n"
        f"可引用资源（只能引用这些 id）：\n{resource_block}\n\n"
        "请生成针对这条资讯的学习卡。"
    )
    return system_prompt, user_prompt


async def generate_card(
    db: Session, user: User, item: Item, *, regenerate: bool = False
) -> tuple[LearningCard, bool]:
    """生成或复用学习卡。返回 (卡片, 是否复用)。"""
    from airadar.api.quota import METRIC_LEARNING_CARD, release, reserve
    from airadar.providers.llm import get_llm_provider

    profile_hash = "default"
    snapshot = resource_snapshot_version(db, item.id)
    idempotency_key = build_idempotency_key(user.id, item.id, profile_hash, snapshot)

    if not regenerate:
        existing = db.execute(
            select(LearningCard).where(LearningCard.idempotency_key == idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            if existing.status == "ready":
                return existing, True
            if existing.status == "failed":
                existing.status = "idle"
                existing.error = None

    card = db.execute(
        select(LearningCard).where(LearningCard.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if card is None:
        # 预占配额与创建记录在同一事务中
        reserve(db, user, METRIC_LEARNING_CARD)
        card = LearningCard(
            user_id=user.id,
            item_id=item.id,
            profile_hash=profile_hash,
            status="resolving",
            generator_version=GENERATOR_VERSION,
            resource_snapshot_version=snapshot,
            idempotency_key=idempotency_key,
        )
        db.add(card)
        db.flush()
    else:
        card.status = "resolving"
        card.error = None

    try:
        entity_rows = (
            db.execute(
                select(Entity)
                .join(ItemEntity, ItemEntity.entity_id == Entity.id)
                .where(ItemEntity.item_id == item.id)
                .order_by(ItemEntity.confidence.desc())
            )
            .scalars()
            .all()
        )
        entity_names = [e.name for e in entity_rows]

        card.status = "searching"
        resources = await discover_resources(db, item, entity_names)

        card.status = "ranking"
        system_prompt, user_prompt = build_card_prompt(item, entity_names, resources)

        card.status = "generating"
        llm = get_llm_provider()
        result = await llm.generate_structured(
            request=StructuredRequest(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model_role="fast",
            )
        )

        valid_ids = {r.id for r in resources}
        try:
            draft = CardDraft.model_validate(result.data)
        except Exception as exc:  # noqa: BLE001
            raise LlmSchemaFailed(f"学习卡结构校验失败: {exc}") from exc

        # 只接受确实存在于本次资源集合中的 ID，杜绝编造
        filtered_ids = [rid for rid in draft.resource_ids if rid in valid_ids]

        card.goals = draft.goals
        card.prerequisites = draft.prerequisites
        card.steps = draft.steps
        card.practices = draft.practices
        card.resource_ids = filtered_ids
        card.recommended_questions = draft.recommended_questions
        card.status = "ready"
        db.commit()
        db.refresh(card)
        return card, False
    except Exception as exc:  # noqa: BLE001
        card.status = "failed"
        card.error = str(exc)[:500]
        db.commit()
        # 未产生外部计费调用，返还预占
        release(db, user, METRIC_LEARNING_CARD)
        db.commit()
        logger.warning("learning.failed", item_id=item.id, error=str(exc))
        raise
