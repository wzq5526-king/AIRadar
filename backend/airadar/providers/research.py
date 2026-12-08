"""GPT Researcher 深研适配器。通过 HTTP 黑盒接入，不侵入其内部结构。"""

from __future__ import annotations

import uuid

import httpx

from airadar.core.config import get_settings
from airadar.core.logging import get_logger
from airadar.providers.contracts import (
    CancelResult,
    ResearchHandle,
    ResearchRequest,
    ResearchStatus,
)

logger = get_logger("provider.research")


class GPTResearcherProvider:
    """调用 GPT Researcher 的 HTTP 接口执行深研。"""

    def __init__(self, base_url: str | None = None) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.gpt_researcher_base_url).rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def start(self, request: ResearchRequest) -> ResearchHandle:
        client = await self._get_client()
        payload = {
            "task": request.question,
            "report_type": "research_report",
        }
        try:
            response = await client.post(f"{self._base_url}/api/tasks", json=payload)
        except httpx.HTTPError as exc:
            logger.warning("research.start_failed", error=str(exc))
            raise
        response.raise_for_status()
        body = response.json()
        job_id = body.get("job_id") or body.get("id") or uuid.uuid4().hex
        return ResearchHandle(provider_job_id=str(job_id), status="running")

    async def get_status(self, handle: ResearchHandle) -> ResearchStatus:
        client = await self._get_client()
        response = await client.get(f"{self._base_url}/api/tasks/{handle.provider_job_id}")
        response.raise_for_status()
        body = response.json()

        status = str(body.get("status", "running")).lower()
        report = body.get("report")
        sources = body.get("sources") or []

        if status in ("completed", "success", "succeeded"):
            mapped = "succeeded"
        elif status in ("failed", "error"):
            mapped = "failed"
        elif status in ("cancelled", "canceled"):
            mapped = "cancelled"
        else:
            mapped = "running"

        return ResearchStatus(
            status=mapped,
            progress=float(body.get("progress") or 0.0),
            stage=body.get("stage"),
            report=report if isinstance(report, str) else None,
            error=body.get("error"),
            sources=[str(s) for s in sources],
        )

    async def cancel(self, handle: ResearchHandle) -> CancelResult:
        client = await self._get_client()
        try:
            response = await client.post(
                f"{self._base_url}/api/tasks/{handle.provider_job_id}/cancel"
            )
        except httpx.HTTPError as exc:
            return CancelResult(
                cancelled=False,
                upstream_not_cancellable=True,
                detail=f"上游取消请求失败: {exc}",
            )
        if response.status_code == 404:
            return CancelResult(
                cancelled=False,
                upstream_not_cancellable=True,
                detail="上游未提供取消接口，已停止本地后续处理",
            )
        if response.status_code >= 400:
            return CancelResult(
                cancelled=False,
                upstream_not_cancellable=True,
                detail=f"上游返回 {response.status_code}",
            )
        return CancelResult(cancelled=True)


_provider: GPTResearcherProvider | None = None


def get_research_provider() -> GPTResearcherProvider:
    global _provider
    if _provider is None:
        _provider = GPTResearcherProvider()
    return _provider
