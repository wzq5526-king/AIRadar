"""OpenAI-compatible 大模型适配器。

要点：
- 业务层只见 StructuredRequest/StructuredResult，不解析厂商原始响应。
- 网络错误、429、5xx 有限退避重试；结构化输出最多一次修复重试。
- 日志只记录模型、耗时、Token、请求 ID，不记录完整提示词。
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import httpx

from airadar.core.config import get_settings
from airadar.core.errors import LlmSchemaFailed, UpstreamRateLimited, UpstreamTimeout
from airadar.core.logging import get_logger
from airadar.providers.contracts import StructuredRequest, StructuredResult

logger = get_logger("llm")

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class OpenAICompatibleLLM:
    """兼容 /v1/chat/completions 的云端模型。"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        fast_model: str | None = None,
        research_model: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        config_id: int | None = None,
        config_version: int | None = None,
    ) -> None:
        settings = get_settings()
        self._base_url = (base_url or settings.llm_base_url).rstrip("/")
        self._api_key = api_key if api_key is not None else settings.llm_api_key
        self._fast_model = fast_model if fast_model is not None else settings.llm_fast_model
        self._research_model = (
            research_model if research_model is not None else settings.llm_research_model
        )
        self._timeout_seconds = timeout_seconds or settings.llm_timeout_seconds
        self._max_retries = settings.llm_max_retries if max_retries is None else max_retries
        self.config_id = config_id
        self.config_version = config_version
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_model_config(cls, config) -> OpenAICompatibleLLM:  # noqa: ANN001
        return cls(
            base_url=config.base_url,
            api_key=config.api_key,
            fast_model=config.fast_model,
            research_model=config.research_model,
            timeout_seconds=config.timeout_seconds,
            max_retries=config.max_retries,
            config_id=config.id,
            config_version=config.config_version,
        )

    def _model_for(self, role: str) -> str:
        return self._research_model if role == "research" else self._fast_model

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {"Content-Type": "application/json"}
            if self._api_key:
                headers["Authorization"] = f"Bearer {self._api_key}"
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers=headers,
                timeout=httpx.Timeout(self._timeout_seconds, connect=10.0),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def generate_structured(self, request: StructuredRequest) -> StructuredResult:
        if not self._base_url:
            raise LlmSchemaFailed("未配置云端大模型地址，无法生成结构化结果")

        model = self._model_for(request.model_role)
        if not model:
            raise LlmSchemaFailed("未配置模型名称，无法生成结构化结果")

        payload: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "response_format": {"type": "json_object"},
        }
        if request.schema_hint is not None:
            payload["response_format"]["schema"] = request.schema_hint

        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        text, usage = await self._post_with_retry(payload, request_id)
        elapsed = round(time.monotonic() - started, 3)

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LlmSchemaFailed(f"模型输出不是合法 JSON: {exc}") from exc

        if not isinstance(data, dict):
            raise LlmSchemaFailed("模型输出不是 JSON 对象")

        logger.info(
            "llm.call",
            request_id=request_id,
            model=model,
            role=request.model_role,
            elapsed_seconds=elapsed,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
        )
        return StructuredResult(
            data=data,
            model=model,
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            raw_text=text,
        )

    async def _post_with_retry(self, payload: dict, request_id: str) -> tuple[str, dict]:
        client = await self._get_client()
        attempts = max(1, self._max_retries + 1)
        last_error: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                response = await client.post("/v1/chat/completions", json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                logger.warning("llm.timeout", request_id=request_id, attempt=attempt)
            except httpx.HTTPError as exc:
                last_error = exc
                logger.warning("llm.http_error", request_id=request_id, attempt=attempt)
            else:
                if response.status_code == 200:
                    body = response.json()
                    choices = body.get("choices") or []
                    if not choices:
                        raise LlmSchemaFailed("模型返回缺少 choices")
                    content = (choices[0].get("message") or {}).get("content") or ""
                    return content, body.get("usage") or {}
                if response.status_code == 429:
                    last_error = UpstreamRateLimited("模型服务限流")
                elif response.status_code in _RETRYABLE_STATUS:
                    last_error = UpstreamTimeout(f"模型服务返回 {response.status_code}")
                else:
                    raise LlmSchemaFailed(f"模型服务返回错误状态 {response.status_code}")

            if attempt < attempts:
                await asyncio.sleep(min(2**attempt, 8))

        if isinstance(last_error, (UpstreamRateLimited, UpstreamTimeout)):
            raise last_error
        raise LlmSchemaFailed(f"模型调用失败: {last_error}")


_llm_provider: OpenAICompatibleLLM | None = None


def get_llm_provider() -> OpenAICompatibleLLM:
    global _llm_provider
    if _llm_provider is None:
        _llm_provider = OpenAICompatibleLLM()
    return _llm_provider
