"""Provider 统一契约。业务层不得直接依赖厂商专用响应结构。"""

from __future__ import annotations

import inspect
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

ResourceKind = Literal[
    "official_doc",
    "paper",
    "source_code",
    "demo",
    "tutorial",
    "video",
    "community",
    "reference",
]


class SearchRequest(BaseModel):
    query: str
    resource_kinds: list[ResourceKind] | None = None
    entity: str | None = None
    version: str | None = None
    language: str = "zh"
    domain_allowlist: list[str] | None = None
    limit: int = 10


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str | None = None
    source: str | None = None
    engine: str | None = None
    published_at: str | None = None
    provider: str


class FetchRequest(BaseModel):
    url: str
    timeout_seconds: float = 20.0
    max_bytes: int = 3_000_000
    allowed_domains: list[str] | None = None


class FetchedDocument(BaseModel):
    url: str
    canonical_url: str
    title: str | None = None
    content: str = ""
    content_hash: str = ""
    content_type: str | None = None
    status_code: int = 200
    fetched_at: str
    error: str | None = None


class StructuredRequest(BaseModel):
    system_prompt: str
    user_prompt: str
    schema_hint: dict[str, Any] | None = None
    model_role: Literal["fast", "research"] = "fast"
    max_tokens: int = 4096
    reasoning_effort: Literal["low", "high", "max"] | None = "high"
    # 成本闸门：只有用户显式点击触发的请求才允许真正调用模型。
    # 任何自动路径（同步、轮询、后台任务）都必须保持 False，
    # 以免在无人确认时消耗模型额度。
    user_initiated: bool = False
    # 调用用途，仅用于日志审计。当前允许的用途只有学习卡与深度研究，
    # 新增用途时必须在 code review 中确认不会自动触发。
    purpose: Literal["learning_card", "deep_research", "connection_test"] | None = None


class StructuredResult(BaseModel):
    data: dict[str, Any]
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw_text: str = ""


class ResearchRequest(BaseModel):
    question: str
    topic: str | None = None
    mode: str = "standard"
    max_pages: int = 20
    max_searches: int = 8
    max_duration_seconds: int = 900
    context: dict[str, Any] = Field(default_factory=dict)


class ResearchHandle(BaseModel):
    provider_job_id: str
    status: str = "running"
    provider: str = "gpt-researcher"


class ResearchSource(BaseModel):
    url: str
    title: str
    snippet: str | None = None
    content: str = ""


class ResearchAttachment(BaseModel):
    """深研报告的可下载衍生文件。

    上游 GPT Researcher 在同步模式下会一并生成 PDF 与 DOCX，
    这里只记录其可访问地址，由 AIRadar 侧下载并归档。
    """

    kind: Literal["pdf", "docx", "md"]
    url: str
    size_bytes: int | None = None


class ResearchStatus(BaseModel):
    status: str
    progress: float = 0.0
    stage: str | None = None
    report: str | None = None
    error: str | None = None
    sources: list[ResearchSource] = Field(default_factory=list)
    # PDF / DOCX 等衍生文件（上游生成，AIRadar 下载归档）
    attachments: list[ResearchAttachment] = Field(default_factory=list)


class CancelResult(BaseModel):
    cancelled: bool
    upstream_not_cancellable: bool = False
    detail: str | None = None


@runtime_checkable
class SearchProvider(Protocol):
    async def search(
        self,
        request: SearchRequest,
        priority: int = 0,
    ) -> list[SearchResult]:
        """检索。

        priority 用于按次计费通道的额度分级：数值越大优先级越高，
        优先动用额度。不支持分级的通道忽略该参数。
        """
        ...

    @property
    def max_results(self) -> int:
        """该通道单次最多能返回多少条结果。

        聚合层据此按通道能力分配请求量：主路能力不足时，
        用补充通道补齐用户要求的条数。缺省 10。
        """
        return 10


@runtime_checkable
class FetchProvider(Protocol):
    async def fetch(self, request: FetchRequest) -> FetchedDocument: ...


@runtime_checkable
class ResearchProvider(Protocol):
    async def start(self, request: ResearchRequest) -> ResearchHandle: ...

    async def get_status(self, handle: ResearchHandle) -> ResearchStatus: ...

    async def cancel(self, handle: ResearchHandle) -> CancelResult: ...


@runtime_checkable
class LLMProvider(Protocol):
    async def generate_structured(self, request: StructuredRequest) -> StructuredResult: ...


def supports_priority(provider: object) -> bool:
    """判断通道是否支持 priority 参数。

    外部替换进来的 provider（测试替身、自定义实现）签名可能只有
    request 一个参数，直接传 priority 会 TypeError。
    """
    try:
        signature = inspect.signature(provider.search)  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        return False
    for name, param in signature.parameters.items():
        if name == "priority":
            return True
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


async def search_with_priority(
    provider: SearchProvider,
    request: SearchRequest,
    priority: int,
) -> list[SearchResult]:
    """按通道能力调用 search——支持则传优先级，否则只传 request。"""
    if supports_priority(provider):
        return await provider.search(request, priority=priority)
    return await provider.search(request)
