"""学习卡生成。

约束：
- 模型只能返回 resource_id，不允许直接生成外部 URL。
- 学习卡内容必须与当前资讯一致，不是通用模板。
- 重复点击复用已有结果，不重复扣配额。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airadar.core.errors import LlmSchemaFailed
from airadar.core.logging import get_logger
from airadar.providers import quota_store
from airadar.providers.contracts import (
    FetchRequest,
    SearchRequest,
    StructuredRequest,
    search_with_priority,
)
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

GENERATOR_VERSION = "v2"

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

    overview: str = ""
    why_it_matters: str = ""
    goals: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    practices: list[str] = Field(default_factory=list)
    resource_ids: list[int] = Field(default_factory=list)
    recommended_questions: list[str] = Field(default_factory=list)


CARD_SCHEMA_HINT: dict = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "why_it_matters": {"type": "string"},
        "goals": {"type": "array", "items": {"type": "string"}},
        "prerequisites": {"type": "array", "items": {"type": "string"}},
        "steps": {"type": "array", "items": {"type": "string"}},
        "practices": {"type": "array", "items": {"type": "string"}},
        "resource_ids": {"type": "array", "items": {"type": "integer"}},
        "recommended_questions": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "overview",
        "why_it_matters",
        "goals",
        "prerequisites",
        "steps",
        "practices",
        "resource_ids",
        "recommended_questions",
    ],
}


def _normalize_card_data(data: dict) -> dict:
    """兜底归一化模型输出：把对象型数组元素压成纯文本。

    模型偶尔会把字符串数组的元素写成 {"task": "..."} 这样的对象。
    这里只做可预期的收敛，不掩盖内容缺失；无法提取文本的元素会被丢弃。
    """
    normalized = dict(data)
    string_fields = (
        "goals",
        "prerequisites",
        "steps",
        "practices",
        "recommended_questions",
    )
    for field in string_fields:
        value = normalized.get(field)
        if not isinstance(value, list):
            continue
        items: list[str] = []
        for entry in value:
            if isinstance(entry, str):
                items.append(entry)
            elif isinstance(entry, dict):
                parts = [
                    str(v).strip()
                    for v in entry.values()
                    if isinstance(v, (str, int, float)) and str(v).strip()
                ]
                if parts:
                    items.append("：".join(parts))
            elif isinstance(entry, (int, float)):
                items.append(str(entry))
        normalized[field] = items
    return normalized


def build_idempotency_key(
    user_id: int,
    item_id: int,
    profile_hash: str,
    snapshot: str,
    *,
    config_id: int = 0,
    config_version: int = 0,
    generation: int = 0,
) -> str:
    raw = (
        f"{user_id}|{item_id}|{profile_hash}|{GENERATOR_VERSION}|{snapshot}|"
        f"{config_id}|{config_version}|{generation}"
    )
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
            results = await search_with_priority(
                search_provider,
                SearchRequest(query=query, resource_kinds=[kind], limit=6),
                quota_store.PRIORITY_INTERACTIVE,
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

            fetched = await fetch_provider.fetch(FetchRequest(url=result.url))
            if fetched.status_code != 200 or not fetched.content:
                continue

            # 抓取后才知道 canonical_url，不同原始 URL 可能规范化到同一地址，
            # 需再查一次，否则会撞上 resources.canonical_url 的唯一约束。
            existing = db.execute(
                select(Resource).where(Resource.canonical_url == fetched.canonical_url)
            ).scalar_one_or_none()
            if existing is not None:
                candidates.setdefault(kind, existing)
                continue

            resource = Resource(
                kind=kind,
                title=fetched.title or result.title,
                url=result.url,
                canonical_url=fetched.canonical_url,
                source_tier="community",
                confidence=0.4,
                health_status="healthy",
                last_checked_at=datetime.now(UTC),
                metadata_json={"snippet": result.snippet or "", "chars": len(fetched.content)},
            )
            db.add(resource)
            db.flush()
            candidates[kind] = resource

    return list(candidates.values())


def build_card_prompt(
    item: Item, entities: list[str], resources: list[Resource]
) -> tuple[str, str]:
    resource_block = (
        "\n".join(f"- id={r.id} kind={r.kind} title={r.title}" for r in resources)
        or "（本次未找到可验证的资源）"
    )

    system_prompt = (
        "你是 AIRadar 的快速入门学习规划助手。你只能基于给定资讯与已验证资源生成学习卡。"
        "严格规则：1) 只允许在 resource_ids 中列出给定资源的 id，禁止编造任何 URL；"
        "2) 内容必须围绕当前这条资讯，不得输出通用模板；"
        "3) 只输出一个 JSON 对象，字段为 overview、why_it_matters、goals、prerequisites、"
        "steps、practices、resource_ids、recommended_questions；"
        "4) overview 说明这次发生了什么，why_it_matters 说明为什么值得关注；"
        "5) goals、prerequisites、steps、practices、recommended_questions 这五个字段的值"
        "必须是「字符串数组」，每个元素都是一段纯文本字符串，"
        '严禁把元素写成对象（例如 {"task": "..."}）或嵌套结构；'
        "resource_ids 必须是「整数数组」；"
        "6) goals 2-4 条，prerequisites 1-4 条，steps 3-6 个学习/操作步骤，practices 1-3 条，"
        "每个实践都必须包含可完成的小任务和明确验收标准；"
        "resource_ids 从给定资源 id 中选择 0-8 个，recommended_questions 2-3 条。"
        "没有资源时保留空列表并说明原因，不得用无关链接补齐。"
    )
    type_guidance = {
        "model": "重点说明能力、与旧版差异、适用场景、调用或试用。",
        "agent_tool": "重点说明问题定位、安装、配置，并跑通一个任务。",
        "workflow": "重点说明核心节点、最小工作流和结果验证。",
        "research": "重点说明研究问题、方法、结论、局限和可选复现。",
    }.get(item.primary_type, "重点帮助用户在 10–20 分钟内理解资讯并完成一个小实践。")
    user_prompt = (
        f"资讯标题：{item.title}\n"
        f"内容类型：{item.primary_type}；事件类型：{item.event_type}\n"
        f"来源：{item.source}（级别 {item.source_tier}）\n"
        f"摘要：{item.summary or '无'}\n"
        f"识别到的实体：{', '.join(entities) or '无'}\n"
        f"类型化学习要求：{type_guidance}\n"
        f"可引用资源（只能引用这些 id）：\n{resource_block}\n\n"
        "请生成针对这条资讯的快速入门学习卡，不要扩写成长篇全网研究。"
    )
    return system_prompt, user_prompt


async def generate_card(
    db: Session, user: User, item: Item, *, regenerate: bool = False
) -> tuple[LearningCard, bool]:
    """生成或复用学习卡；配置版本、资源版本和生成代数共同决定幂等键。"""
    from airadar.api.quota import METRIC_LEARNING_CARD, commit_usage, release, reserve
    from airadar.providers.model_config import get_configured_llm_provider

    llm, config = await get_configured_llm_provider(db)
    profile_hash = "default"
    snapshot = resource_snapshot_version(db, item.id)
    generation = 0
    if regenerate:
        generation = (
            db.execute(
                select(func.max(LearningCard.generation)).where(
                    LearningCard.user_id == user.id, LearningCard.item_id == item.id
                )
            ).scalar_one()
            or 0
        ) + 1
    idempotency_key = build_idempotency_key(
        user.id,
        item.id,
        profile_hash,
        snapshot,
        config_id=config.id,
        config_version=config.config_version,
        generation=generation,
    )
    card = db.execute(
        select(LearningCard).where(LearningCard.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if (
        not regenerate
        and card is not None
        and (card.status == "ready" or card.status not in {"idle", "failed"})
    ):
        return card, True

    should_reserve = card is None or card.status == "failed"
    if should_reserve:
        reserve(db, user, METRIC_LEARNING_CARD)
    if card is None:
        card = LearningCard(
            user_id=user.id,
            item_id=item.id,
            profile_hash=profile_hash,
            generator_version=GENERATOR_VERSION,
            idempotency_key=idempotency_key,
        )
        db.add(card)
        db.flush()
    card.status = "resolving"
    card.error = None
    card.resource_snapshot_version = snapshot
    card.model_config_id = config.id
    card.model_config_version = config.config_version
    card.model_name = config.fast_model
    card.generation = generation
    billable_started = False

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
        for resource in resources:
            link = db.execute(
                select(ResourceLink).where(
                    ResourceLink.resource_id == resource.id,
                    ResourceLink.item_id == item.id,
                    ResourceLink.relation == "learning_resource",
                )
            ).scalar_one_or_none()
            if link is None:
                db.add(
                    ResourceLink(
                        resource_id=resource.id,
                        item_id=item.id,
                        relation="learning_resource",
                        confidence=resource.confidence,
                        rank_score=resource.confidence,
                        rank_reason="学习资源搜索与抓取验证",
                    )
                )
        db.flush()
        snapshot = resource_snapshot_version(db, item.id)
        card.resource_snapshot_version = snapshot
        card.idempotency_key = build_idempotency_key(
            user.id,
            item.id,
            profile_hash,
            snapshot,
            config_id=config.id,
            config_version=config.config_version,
            generation=generation,
        )

        card.status = "ranking"
        system_prompt, user_prompt = build_card_prompt(item, entity_names, resources)

        card.status = "generating"
        billable_started = True
        result = await llm.generate_structured(
            request=StructuredRequest(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model_role="fast",
                schema_hint=CARD_SCHEMA_HINT,
                # 学习卡是用户点击后才生成的，属于允许消耗模型额度的用途。
                user_initiated=True,
                purpose="learning_card",
            )
        )

        valid_ids = {r.id for r in resources}
        try:
            draft = CardDraft.model_validate(_normalize_card_data(result.data))
        except Exception as exc:  # noqa: BLE001
            raise LlmSchemaFailed(f"学习卡结构校验失败: {exc}") from exc

        # 只接受确实存在于本次资源集合中的 ID，杜绝编造
        filtered_ids = [rid for rid in draft.resource_ids if rid in valid_ids]

        card.overview = draft.overview
        card.why_it_matters = draft.why_it_matters
        card.goals = draft.goals
        card.prerequisites = draft.prerequisites
        card.steps = draft.steps
        card.practices = draft.practices
        card.resource_ids = filtered_ids
        card.recommended_questions = draft.recommended_questions
        card.status = "ready"
        commit_usage(db, user, METRIC_LEARNING_CARD)
        db.commit()
        db.refresh(card)
        return card, False
    except Exception as exc:  # noqa: BLE001
        card.status = "failed"
        card.error = str(exc)[:500]
        db.commit()
        # 只有尚未进入外部计费调用时才返还预占
        if not billable_started:
            release(db, user, METRIC_LEARNING_CARD)
        else:
            commit_usage(db, user, METRIC_LEARNING_CARD)
        db.commit()
        logger.warning("learning.failed", item_id=item.id, error=str(exc))
        raise
