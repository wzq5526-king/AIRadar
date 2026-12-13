"""API 请求与响应模型。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SecretEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kid: str = Field(min_length=8, max_length=64)
    challenge_id: str = Field(min_length=16, max_length=128)
    ciphertext: str = Field(min_length=32, max_length=8192)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password_encrypted: SecretEnvelope


class ChallengeRequest(BaseModel):
    purpose: str = Field(pattern="^(login|model_config_write)$")


class ChallengeOut(BaseModel):
    kid: str
    public_key: str
    public_key_fingerprint: str
    challenge_id: str
    expires_at: datetime
    security_notice: str


class ModelConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    provider_type: str = Field(default="openai_compatible", pattern="^openai_compatible$")
    base_url: str = Field(min_length=8, max_length=1024)
    api_key_encrypted: SecretEnvelope
    fast_model: str = Field(min_length=1, max_length=255)
    research_model: str = Field(min_length=1, max_length=255)
    enabled: bool = True
    is_default: bool = False
    timeout_seconds: float = Field(default=60.0, ge=5, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_tokens: int = Field(default=4096, ge=256, le=200_000)
    reasoning_effort: str = Field(default="high", pattern="^(low|high|max)$")


class ModelConfigPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    base_url: str | None = Field(default=None, min_length=8, max_length=1024)
    api_key_encrypted: SecretEnvelope | None = None
    fast_model: str | None = Field(default=None, min_length=1, max_length=255)
    research_model: str | None = Field(default=None, min_length=1, max_length=255)
    enabled: bool | None = None
    is_default: bool | None = None
    timeout_seconds: float | None = Field(default=None, ge=5, le=300)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    max_tokens: int | None = Field(default=None, ge=256, le=200_000)
    reasoning_effort: str | None = Field(default=None, pattern="^(low|high|max)$")
    replacement_default_id: int | None = None


class ModelConfigTestRequest(BaseModel):
    role: str = Field(default="fast", pattern="^(fast|research)$")


class ModelConfigOut(BaseModel):
    id: int
    name: str
    provider_type: str
    base_url: str
    api_key_configured: bool
    fast_model: str
    research_model: str
    enabled: bool
    is_default: bool
    timeout_seconds: float
    max_retries: int
    max_tokens: int
    reasoning_effort: str
    config_version: int
    last_test_status: str
    last_tested_at: datetime | None = None
    last_test_error: str | None = None
    created_at: datetime
    updated_at: datetime


class LogoutResponse(BaseModel):
    ok: bool = True


class UserOut(BaseModel):
    id: int
    username: str
    role: str
    status: str


class QuotaOut(BaseModel):
    used: int
    limit: int | None


class QuotaSummaryOut(BaseModel):
    quota_date: str
    unlimited: bool
    learning_card: QuotaOut
    research: QuotaOut
    global_research: QuotaOut
    concurrency: dict[str, int] | None = None


class MeOut(BaseModel):
    user: UserOut
    quota: QuotaSummaryOut
    csrf_token: str


class ItemOut(BaseModel):
    id: int
    title: str
    title_zh: str | None = None
    url: str
    summary: str | None = None
    source: str
    source_tier: str
    published_at: datetime | None = None
    collected_at: datetime | None = None
    time_basis: str = "published"
    primary_type: str = "other"
    event_type: str = "other"
    version: str | None = None
    score: float
    source_authority_score: float = 0.0
    actionability_score: float = 0.0
    freshness_score: float = 0.0
    interest_score: float = 0.0
    recommendation_score: float = 0.0
    entity_names: list[str] = Field(default_factory=list)
    official_mirror: bool = False
    tags: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)


class ItemListOut(BaseModel):
    total: int
    items: list[ItemOut]
    page: int
    page_size: int


class EntityOut(BaseModel):
    id: int
    type: str
    canonical_key: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    version: str | None = None


class ResourceOut(BaseModel):
    id: int
    kind: str
    title: str
    url: str
    canonical_url: str
    source_tier: str
    confidence: float
    health_status: str


class ItemDetailOut(BaseModel):
    item: ItemOut
    entities: list[EntityOut] = Field(default_factory=list)
    resources: list[ResourceOut] = Field(default_factory=list)
    learning_card_id: int | None = None
    latest_research_job_id: int | None = None


class LearningCardOut(BaseModel):
    id: int
    item_id: int
    status: str
    overview: str = ""
    why_it_matters: str = ""
    goals: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    practices: list[str] = Field(default_factory=list)
    recommended_questions: list[str] = Field(default_factory=list)
    resources: list[ResourceOut] = Field(default_factory=list)
    error: str | None = None
    model_config_id: int | None = None
    model_config_version: int | None = None
    generation: int = 0
    created_at: datetime
    updated_at: datetime


class CreateLearningCardOut(BaseModel):
    card: LearningCardOut
    reused: bool = False


class CreateResearchRequest(BaseModel):
    question: str | None = Field(default=None, max_length=2000)
    learning_card_id: int | None = None
    mode: str = Field(default="standard", pattern="^(standard|deep)$")
    budget: dict | None = None


class ResearchJobOut(BaseModel):
    id: int
    item_id: int
    question: str
    mode: str
    status: str
    error: str | None = None
    progress: float = 0.0
    current_stage: str | None = None
    model_config_id: int | None = None
    model_config_version: int | None = None
    research_model: str | None = None
    upstream_cancel_status: str | None = None
    created_at: datetime
    updated_at: datetime


class CreateResearchOut(BaseModel):
    job: ResearchJobOut
    reused: bool = False


class TaskEventOut(BaseModel):
    stage: str
    status: str
    error: str | None = None
    created_at: datetime


class ResearchJobDetailOut(BaseModel):
    job: ResearchJobOut
    events: list[TaskEventOut] = Field(default_factory=list)


class CitationOut(BaseModel):
    evidence_id: int
    claim_text: str
    url: str
    title: str
    quote: str | None = None
    source_type: str


class ReportOut(BaseModel):
    id: int
    job_id: int
    content_markdown: str
    status: str
    citations: list[CitationOut] = Field(default_factory=list)
    created_at: datetime
    # 可下载的衍生文件地址（PDF / DOCX）。为空表示该次深研没有生成。
    pdf_url: str | None = None
    docx_url: str | None = None


class MyReportOut(BaseModel):
    """报告中心列表项。

    只列出概览信息，正文通过 /research-jobs/{id}/report 单独取，
    避免列表页把几十份报告的正文全拉回来。
    """

    id: int
    job_id: int
    item_id: int
    item_title: str
    question: str
    status: str
    citation_count: int = 0
    pdf_url: str | None = None
    docx_url: str | None = None
    created_at: datetime


class MyLearningCardOut(BaseModel):
    """学习卡列表项。"""

    id: int
    item_id: int
    item_title: str
    status: str
    overview: str = ""
    resource_count: int = 0
    created_at: datetime
    updated_at: datetime


class MyArtifactListOut(BaseModel):
    """用户产物分页列表。"""

    total: int
    limit: int
    offset: int
    items: list[MyReportOut | MyLearningCardOut] = Field(default_factory=list)


class FavoriteOut(BaseModel):
    id: int
    item_id: int
    item_title: str
    item_url: str
    source: str | None = None
    published_at: str | None = None
    created_at: datetime


class FavoriteListOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[FavoriteOut] = Field(default_factory=list)


class AdminCreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)


class AdminPatchUserRequest(BaseModel):
    status: str | None = Field(default=None, pattern="^(active|disabled)$")
    password: str | None = Field(default=None, min_length=8, max_length=256)
    daily_learning_card_limit: int | None = Field(default=None, ge=0, le=1000)
    daily_research_limit: int | None = Field(default=None, ge=0, le=1000)


class AdminUserOut(UserOut):
    created_at: datetime
    daily_learning_card_limit: int | None = None
    daily_research_limit: int | None = None


class SubscriptionCreate(BaseModel):
    entity_id: int | None = None
    keyword: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, max_length=1024)
    relation: str = Field(default="include", pattern="^(include|exclude)$")
    content_types: list[str] = Field(default_factory=list)
    notify: bool = False


class SubscriptionOut(BaseModel):
    id: int
    entity_id: int | None = None
    entity_name: str | None = None
    keyword: str | None = None
    candidate_id: int | None = None
    relation: str
    content_types: list[str] = Field(default_factory=list)
    notify: bool


class FeedPreferencesIn(BaseModel):
    filters: dict = Field(default_factory=dict)
    content_types: list[str] = Field(default_factory=list)


class FeedPreferencesOut(FeedPreferencesIn):
    updated_at: datetime


class WatchRuleIn(BaseModel):
    rule_type: str = Field(pattern="^(keyword|github_repo|rss|official_page|search_query)$")
    rule_value: str = Field(min_length=1, max_length=1024)
    enabled: bool = True
    poll_interval_seconds: int = Field(default=7200, ge=900, le=86400)
    daily_search_budget: int = Field(default=10, ge=0, le=100)
    priority: int = Field(default=100, ge=1, le=1000)


class WatchRuleOut(WatchRuleIn):
    id: int
    last_checked_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None


class AdminEntityCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str
    aliases: list[str] = Field(default_factory=list)
    official_homepage: str | None = None
    docs_url: str | None = None
    github_repo: str | None = None
    watch_rules: list[WatchRuleIn] = Field(default_factory=list)


class AdminEntityPatch(BaseModel):
    name: str | None = None
    type: str | None = None
    aliases: list[str] | None = None
    official_homepage: str | None = None
    docs_url: str | None = None
    github_repo: str | None = None
    status: str | None = Field(default=None, pattern="^(candidate|active|paused|rejected)$")
    watch_rules: list[WatchRuleIn] | None = None


class AdminEntityOut(BaseModel):
    id: int
    name: str
    canonical_key: str
    type: str
    aliases: list[str]
    official_homepage: str | None = None
    docs_url: str | None = None
    github_repo: str | None = None
    status: str
    origin: str
    metadata_schema_version: int
    watch_rules: list[WatchRuleOut] = Field(default_factory=list)


class MergeEntityRequest(BaseModel):
    target_id: int


class AdminSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    adapter_type: str = Field(pattern="^(rss|github_repo|official_page|search_query)$")
    url: str = Field(min_length=1, max_length=1024)
    source_tier: str = "unknown"
    default_primary_type: str = "other"
    poll_interval_seconds: int = Field(default=1800, ge=300, le=86400)
    enabled: bool = True
    config: dict = Field(default_factory=dict)


class AdminSourcePatch(BaseModel):
    name: str | None = None
    source_tier: str | None = None
    default_primary_type: str | None = None
    poll_interval_seconds: int | None = Field(default=None, ge=300, le=86400)
    enabled: bool | None = None
    config: dict | None = None


class AdminSourceOut(BaseModel):
    id: int
    name: str
    adapter_type: str
    url: str
    source_tier: str
    default_primary_type: str
    poll_interval_seconds: int
    enabled: bool
    config: dict
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_item_count: int = 0
    last_sync_status: str = "never"


class CandidateOut(BaseModel):
    id: int
    name: str
    candidate_type: str
    aliases: list[str]
    confidence: float
    official_homepage: str | None = None
    github_repo: str | None = None
    evidence_links: list[str]
    related_item_count: int
    independent_source_count: int
    heat_signals: dict
    heat_score: float
    status: str
    created_at: datetime


class ReviewCandidateRequest(BaseModel):
    action: str = Field(pattern="^(approve|reject|merge)$")
    target_entity_id: int | None = None


class SearchResultOut(BaseModel):
    """主动搜索的单条结果。"""

    title: str
    url: str
    snippet: str | None = None
    source: str | None = None
    engine: str | None = None
    published_at: str | None = None
    # 该结果是否已在资讯库中（用于前端标记「已收录」）
    in_library: bool = False
    item_id: int | None = None


class ManualSearchOut(BaseModel):
    """主动搜索响应。"""

    query: str
    results: list[SearchResultOut]
    total: int
    # 实际生效的检索通道，便于用户了解结果来源
    engine_used: str | None = None
    degraded: bool = False
