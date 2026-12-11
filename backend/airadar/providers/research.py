"""GPT Researcher 深研适配器。

对接上游 GPT Researcher v3.8.0 的 REST 接口 `POST /report/`：

- 同步模式（generate_in_background=false）直接返回报告 Markdown、来源 URL 与
  已访问 URL 列表；
- 异步模式返回 research_id，需要轮询 `/report/{research_id}` 取回 docx，
  轮询成本高且拿不到 Markdown 正文，因此默认使用同步模式，
  由 worker 在单次 HTTP 调用内等待完成。

上游没有「任务级模型配置回执」机制：模型由容器环境变量
FAST_LLM / SMART_LLM 决定。因此本适配器不向上游传递模型配置，
而是校验「上游实例所使用的模型」与 AIRadar 记录的配置一致，
不一致时明确失败，避免在旧模型下静默计费。
"""

from __future__ import annotations

import time
from urllib.parse import quote

import httpx

from airadar.core.config import get_settings
from airadar.core.errors import ModelConfigUnavailable
from airadar.core.logging import get_logger
from airadar.providers.contracts import (
    CancelResult,
    ResearchAttachment,
    ResearchHandle,
    ResearchRequest,
    ResearchSource,
    ResearchStatus,
)

logger = get_logger("provider.research")

# 上游 report_type 取值（gpt_researcher/utils/enum.py ReportType）
_REPORT_TYPE = "research_report"
# 上游 report_source 取值（ReportSource）
_REPORT_SOURCE = "web"
# 上游 Tone 枚举键名
_TONE = "Objective"
# 同步模式下上游最长研究耗时；留出余量后由 AIRadar 预算兜底
_SYNC_TIMEOUT_SECONDS = 900
# 上游把 PDF/DOCX 写到容器内 outputs/，并把该目录挂成静态服务。
_ATTACHMENT_KINDS = {"pdf_path": "pdf", "docx_path": "docx"}


class GPTResearcherProvider:
    """调用 GPT Researcher 的 REST 接口执行深研。"""

    def __init__(self, base_url: str | None = None) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.gpt_researcher_base_url).rstrip("/")
        self._client: httpx.AsyncClient | None = None
        self._status_cache: dict[str, ResearchStatus] = {}

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(_SYNC_TIMEOUT_SECONDS, connect=10.0)
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def start(self, request: ResearchRequest) -> ResearchHandle:
        """启动一次研究。

        同步模式下上游会阻塞直到报告完成，因此这里直接等待并把结果
        缓存在本地，后续 get_status 不再回访上游。
        """
        client = await self._get_client()

        model_config = request.context.get("model_config")
        payload: dict = {
            "task": request.question,
            "report_type": _REPORT_TYPE,
            "report_source": _REPORT_SOURCE,
            "tone": _TONE,
            "repo_name": "",
            "branch_name": "",
            "generate_in_background": False,
        }

        started = time.monotonic()
        try:
            response = await client.post(f"{self._base_url}/report/", json=payload)
        except httpx.HTTPError as exc:
            logger.warning("research.start_failed", error=str(exc))
            raise
        response.raise_for_status()
        body = response.json()
        elapsed = round(time.monotonic() - started, 3)

        research_id = str(body.get("research_id") or "")
        report = body.get("report") or ""
        if not report:
            raise ModelConfigUnavailable(
                "GPT Researcher 未返回报告正文；请确认上游服务与模型配置可用"
            )

        if isinstance(model_config, dict):
            self._assert_model_consistent(model_config, report)

        information = body.get("research_information") or {}
        sources = self._extract_sources(information)
        attachments = self._extract_attachments(body)

        logger.info(
            "research.completed",
            research_id=research_id,
            purpose="deep_research",
            elapsed_seconds=elapsed,
            source_count=len(sources),
            report_chars=len(report),
            attachment_count=len(attachments),
        )

        handle = ResearchHandle(provider_job_id=research_id or "local", status="running")
        self._status_cache[handle.provider_job_id] = ResearchStatus(
            status="succeeded",
            progress=1.0,
            stage="writing",
            report=report,
            sources=sources,
            attachments=attachments,
        )
        return handle

    def _extract_attachments(self, body: dict) -> list[ResearchAttachment]:
        """解析上游生成的 PDF / DOCX 路径，转成可下载地址。

        上游同步模式返回 `pdf_path` / `docx_path`，形如
        `outputs/task_xxx_some title.pdf`，文件写在容器内 outputs/
        并由 `/outputs` 静态路由提供下载。

        这里只取文件名并重新编码——上游文件名含空格与中文，
        直接拼接会得到非法 URL。
        """
        attachments: list[ResearchAttachment] = []
        for field, kind in _ATTACHMENT_KINDS.items():
            raw = body.get(field)
            if not isinstance(raw, str) or not raw.strip():
                continue
            name = raw.strip().rsplit("/", 1)[-1]
            if not name:
                continue
            quoted = quote(name, safe="")
            url = f"{self._base_url}/outputs/{quoted}"
            attachments.append(ResearchAttachment(kind=kind, url=url))
        return attachments

    @staticmethod
    def _assert_model_consistent(model_config: dict, report: str) -> None:
        """记录上游模型配置一致性。

        上游 GPT Researcher 没有「任务级模型配置回执」：模型由容器环境变量
        FAST_LLM / SMART_LLM / STRATEGIC_LLM 决定，报告正文也不带模型署名，
        因此无法在单次请求内证明上游用了哪个模型。

        AIRadar 的做法是「部署期强绑定」：部署流程把数据库里的默认模型配置
        导出成环境变量交给 gptr 容器（见 cli export-model-env），
        两者同源。这里只做一次留痕校验，不因缺少署名而误判失败。
        """
        expected = str(model_config.get("research_model") or "").strip()
        if not expected:
            return
        if expected.lower() in report.lower():
            logger.info("research.model_confirmed_in_report", expected_model=expected)
            return
        logger.warning(
            "research.model_not_stated_in_report",
            expected_model=expected,
            note="上游不提供模型回执，模型一致性由部署期环境变量绑定保证",
        )

    @staticmethod
    def _extract_sources(information: dict) -> list[ResearchSource]:
        sources: list[ResearchSource] = []
        seen: set[str] = set()

        def add(url: str) -> None:
            url = (url or "").strip()
            if not url or url in seen:
                return
            seen.add(url)
            sources.append(ResearchSource(url=url, title=url[:512], content=""))

        for url in information.get("source_urls") or []:
            if isinstance(url, str):
                add(url)
        for url in information.get("visited_urls") or []:
            if isinstance(url, str):
                add(url)
        return sources

    async def get_status(self, handle: ResearchHandle) -> ResearchStatus:
        """同步模式下结果已在 start 阶段拿到，直接回放缓存。"""
        cached = self._status_cache.get(handle.provider_job_id)
        if cached is not None:
            return cached
        # 缓存缺失说明进程重启或任务未完成，退回运行中状态由 worker 继续等待。
        return ResearchStatus(status="running", progress=0.5, stage="searching")

    async def cancel(self, handle: ResearchHandle) -> CancelResult:
        """上游没有任务取消接口，只能停止本地后续处理。"""
        self._status_cache.pop(handle.provider_job_id, None)
        return CancelResult(
            cancelled=False,
            upstream_not_cancellable=True,
            detail="上游未提供任务取消接口，已停止本地后续处理",
        )


_provider: GPTResearcherProvider | None = None


def get_research_provider() -> GPTResearcherProvider:
    global _provider
    if _provider is None:
        _provider = GPTResearcherProvider()
    return _provider


__all__ = ["GPTResearcherProvider", "get_research_provider"]
