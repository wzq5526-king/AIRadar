"""GPT Researcher 深研适配器。通过 HTTP 黑盒接入，不侵入其内部结构。"""

from __future__ import annotations

import uuid

import httpx

from airadar.core.config import get_settings
from airadar.core.errors import ModelConfigUnavailable
from airadar.core.logging import get_logger
from airadar.providers.contracts import (
    CancelResult,
    ResearchHandle,
    ResearchRequest,
    ResearchSource,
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
        model_config = request.context.get("model_config")
        if isinstance(model_config, dict):
            # 仅服务端到服务端传递；该对象绝不进入浏览器响应或任务事件。
            payload["model_config"] = model_config
        try:
            response = await client.post(f"{self._base_url}/api/tasks", json=payload)
        except httpx.HTTPError as exc:
            logger.warning("research.start_failed", error=str(exc))
            raise
        response.raise_for_status()
        body = response.json()
        job_id = body.get("job_id") or body.get("id") or uuid.uuid4().hex
        if isinstance(model_config, dict):
            applied = body.get("model_config_applied")
            confirmed = isinstance(applied, dict) and all(
                applied.get(field) == model_config.get(field)
                for field in ("config_id", "config_version")
            )
            if not confirmed:
                handle = ResearchHandle(provider_job_id=str(job_id), status="running")
                # 上游可能已创建任务，尽力取消，避免它在旧环境变量配置下继续计费。
                await self.cancel(handle)
                raise ModelConfigUnavailable(
                    "GPT Researcher 未确认应用任务级模型配置；请完成 Provider/服务适配后重试"
                )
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
            sources=[
                ResearchSource(
                    url=str(s.get("url") or s.get("link") or ""),
                    title=str(s.get("title") or s.get("url") or s.get("link") or "未命名来源"),
                    snippet=s.get("snippet") or s.get("content"),
                    content=str(s.get("content") or ""),
                )
                if isinstance(s, dict)
                else ResearchSource(url=str(s), title=str(s))
                for s in sources
                if (isinstance(s, dict) and (s.get("url") or s.get("link"))) or isinstance(s, str)
            ],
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
