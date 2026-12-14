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
from airadar.learning.resource_kinds import classify_resource
from airadar.providers import quota_store
from airadar.providers.contracts import (
    FetchRequest,
    SearchRequest,
    SearchResult,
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
    # 教程类资源：搜索能稳定拿到高质量实战文章（runoob 的 quick-start、
    # csdn 的实战教程），不加进来会被当成「非目标类型」直接丢弃。
    "tutorial": ["tutorial", "quick start", "how to", "实战", "教程"],
}

# 合并搜索时一次取多少条结果。
# 原先是 4 种类型各 6 条（24 条候选），但学习卡最多只引用 8 个资源，
# 24 条里绝大多数用不上。取 16 条足够覆盖 4 类各 2-3 条。
_MERGED_SEARCH_LIMIT = 16

# 每种资源类型最多保留几条。
_PER_KIND_LIMIT = 3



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
    """发现并验证候选资源，结果写入全局资源表。

    搜索次数：正常路径只调 1 次。原先按资源类型各调一次（4 次），
    但百度这类按次计费的通道，4 次就是 4 份额度——实测一天生成
    几张学习卡就能吃掉整个交互预算。

    现在把 4 组关键词合成一条查询，一次拿回一批候选，
    再按 URL/标题特征本地分类到各类型。只有当某类型一个都没
    找到时，才对该类型补搜一次（降级路径，最多再花 4 次，
    但只在合并搜索失效时才发生）。
    """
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

    # --- 第一次：合并搜索 ---
    merged_query = _build_merged_query(subject, version_hint)
    candidates: dict[str, Resource] = {}
    # 记录每类已找到几个，用于补搜时决定还要几条
    per_kind_counts: dict[str, int] = {}
    # 已经处理过的 URL，避免重复抓取
    seen_urls: set[str] = set()

    try:
        merged_results = await search_with_priority(
            search_provider,
            SearchRequest(query=merged_query, limit=_MERGED_SEARCH_LIMIT),
            quota_store.PRIORITY_INTERACTIVE,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("learning.search_failed", kind="merged", error=str(exc))
        merged_results = []

    for result in merged_results:
        kind = classify_resource(result.url, result.title or "")
        if kind not in RESOURCE_KIND_HINTS:
            # 不属于目标类型的（如 video、community）跳过
            continue
        if per_kind_counts.get(kind, 0) >= _PER_KIND_LIMIT:
            continue
        seen_urls.add(result.url)
        resource = await _verify_and_store(
            db, fetch_provider, result, kind
        )
        if resource is not None:
            candidates.setdefault(kind, resource)
            per_kind_counts[kind] = per_kind_counts.get(kind, 0) + 1

    # --- 降级：某类型一个都没找到时，单独补搜 ---
    # 关键约束：合并搜索一条都没返回时**不补搜**。
    # 那种情况说明搜索通道本身出了问题（限流、额度尽、关键词全不匹配），
    # 再补搜 4 次只会连续失败 4 次，白烧 4 份额度还拿不到结果。
    if merged_results:
        missing_kinds = [k for k in RESOURCE_KIND_HINTS if not candidates.get(k)]
        if missing_kinds:
            logger.info(
                "learning.search_supplement",
                missing=",".join(missing_kinds),
                found=len(candidates),
            )
        # 缺失类型**合并成一条查询**再补搜一次——它们本来都是
        # 「没搜到」而不是「搜错了」，一条带多组关键词的查询就能覆盖。
        # 补搜次数固定为 1，总次数 = 1（合并）+ 1（补搜）= 2，
        # 比原先按类型各搜一次（4 次）省一半。
        if missing_kinds:
            supplement_query = _build_supplement_query(subject, version_hint, missing_kinds)
            try:
                extra = await search_with_priority(
                    search_provider,
                    SearchRequest(query=supplement_query, limit=_MERGED_SEARCH_LIMIT),
                    quota_store.PRIORITY_INTERACTIVE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("learning.search_failed", kind="supplement", error=str(exc))
                extra = []

            for result in extra:
                if result.url in seen_urls:
                    continue
                seen_urls.add(result.url)
                kind = classify_resource(result.url, result.title or "")
                if kind not in missing_kinds:
                    continue
                if per_kind_counts.get(kind, 0) >= _PER_KIND_LIMIT:
                    continue
                resource = await _verify_and_store(db, fetch_provider, result, kind)
                if resource is not None:
                    candidates.setdefault(kind, resource)
                    per_kind_counts[kind] = per_kind_counts.get(kind, 0) + 1

    return list(candidates.values())


def _build_merged_query(subject: str, version_hint: str) -> str:
    """把 4 组类型关键词合成一条查询。

    百度会按 query 长度截断（**72 字符**），超出会被静默截断——
    实测取每组 2 个词会到 80 字符，末尾的 "demo example" 直接被切掉。

    所以选词要精炼：每组取最具检索价值的词，且整体控制在 72 字符内。
    选词规则经过实测对比：
    - paper 组必须带 "arxiv"——只带 "paper" 会被前面的词稀释，
      实测 5 个主题的论文命中率合并策略 0/5，分类策略 4/5；
    - "official documentation" 太长，用 "official docs" 替代；
    - demo 组用 "demo" 即可，"playground" 收益不明显。
    """
    core = f"{subject} {version_hint}".strip()
    # 五类资源的检索信号。控制在 72 字符内是硬约束——
    # 百度超出会静默截断，末尾的词直接消失。
    hints = "official docs paper arxiv github demo tutorial"
    query = f"{core} {hints}".strip()
    # 兜底：主题名本身可能很长（模型名 + 版本号），
    # 截断时要保证 hints 完整，否则恰好丢掉最有效的 "arxiv"
    if len(query) > 72:
        budget = 72 - len(hints) - 1
        query = (
            f"{core[:budget].strip()} {hints}" if budget > 0 else f"{core[:71]} arxiv"
        )
    return query


def _build_supplement_query(
    subject: str, version_hint: str, missing_kinds: list[str]
) -> str:
    """为缺失的资源类型构造一条合并的补搜查询。

    只带缺失类型的关键词——带全了会稀释信号。
    同样受百度 72 字符截断限制。
    """
    core = f"{subject} {version_hint}".strip()
    # 每种缺失类型取 2 个词，够用且不至于太长
    hints = " ".join(
        " ".join(RESOURCE_KIND_HINTS[kind][:2]) for kind in missing_kinds
    )
    query = f"{core} {hints}".strip()
    if len(query) > 72:
        budget = 72 - len(hints) - 1
        query = (
            f"{core[:budget].strip()} {hints}" if budget > 0 else f"{core[:71]} {hints}"
        )
    return query


async def _verify_and_store(
    db: Session,
    fetch_provider,
    result: SearchResult,
    kind: str,
) -> Resource | None:
    """抓取验证候选 URL，通过后写入资源表。

    返回已存在的资源对象，或新建的资源；验证不通过返回 None。
    """
    existing = db.execute(
        select(Resource).where(Resource.canonical_url == result.url)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    fetched = await fetch_provider.fetch(FetchRequest(url=result.url))
    if fetched.status_code != 200 or not fetched.content:
        return None

    # 抓取后才知道 canonical_url，不同原始 URL 可能规范化到同一地址，
    # 需再查一次，否则会撞上 resources.canonical_url 的唯一约束。
    existing = db.execute(
        select(Resource).where(Resource.canonical_url == fetched.canonical_url)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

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
    return resource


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
