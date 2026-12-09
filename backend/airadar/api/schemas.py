"""API 请求与响应模型。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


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
    score: float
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
    goals: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    practices: list[str] = Field(default_factory=list)
    recommended_questions: list[str] = Field(default_factory=list)
    resources: list[ResourceOut] = Field(default_factory=list)
    error: str | None = None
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
