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
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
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
        self._max_tokens = max_tokens if max_tokens is not None else settings.llm_max_tokens
        self._reasoning_effort = (
            reasoning_effort if reasoning_effort is not None else settings.llm_reasoning_effort
        )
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
            max_tokens=config.max_tokens,
            reasoning_effort=config.reasoning_effort,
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

        if not request.user_initiated:
            # 成本保护：模型调用必须来自用户显式操作，禁止任何自动触发。
            raise LlmSchemaFailed(
                "模型调用必须由用户显式触发（user_initiated=True），已阻止自动调用"
            )

        if request.purpose is None:
            # 审计保护：用途未标注的调用一律拒绝，
            # 保证「只有学习卡与深度研究消耗模型额度」这条约束可追溯。
            raise LlmSchemaFailed(
                "模型调用必须标注用途（learning_card / deep_research / connection_test），"
                "已阻止未标注的调用"
            )

        model = self._model_for(request.model_role)
        if not model:
            raise LlmSchemaFailed("未配置模型名称，无法生成结构化结果")

        payload: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": request.max_tokens or self._max_tokens,
            "response_format": {"type": "json_object"},
        }
        if request.reasoning_effort:
            # 推理模型用 reasoning_effort 控制思考深度；温度对推理模型无效，
            # 统一不下发 temperature，避免不同厂商对推理模型的温度处理差异。
            payload["reasoning_effort"] = request.reasoning_effort
        if request.schema_hint is not None:
            payload["response_format"]["schema"] = request.schema_hint

        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        text, usage = await self._post_with_retry(payload, request_id)
        elapsed = round(time.monotonic() - started, 3)

        data = self._parse_json_object(text)
        if data is None and request.schema_hint is not None:
            # 结构化输出不符合预期时，最多做一次修复重试：把错误信息回传给模型。
            logger.warning(
                "llm.schema_repair",
                request_id=request_id,
                model=model,
                reason="模型输出无法解析为 JSON 对象",
            )
            repair_payload = dict(payload)
            repair_payload["messages"] = [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
                {
                    "role": "user",
                    "content": (
                        "上一次输出不符合要求：不是合法的 JSON 对象。"
                        "请只输出一个 JSON 对象，不要包含任何解释文字或代码块标记。"
                    ),
                },
            ]
            text, usage = await self._post_with_retry(repair_payload, request_id)
            elapsed = round(time.monotonic() - started, 3)
            data = self._parse_json_object(text)

        if data is None:
            raise LlmSchemaFailed("模型输出不是合法 JSON 对象")

        logger.info(
            "llm.call",
            request_id=request_id,
            model=model,
            role=request.model_role,
            purpose=request.purpose,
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

    async def check_connection(self, role: str) -> None:
        """最小化连通性检查，不要求返回结构化内容。

        与 generate_structured 共用同一套成本闸门与客户端，
        保证「所有模型调用都可审计」这条约束不被绕过。
        """
        if not self._base_url:
            raise LlmSchemaFailed("未配置云端大模型地址，无法测试连通性")

        model = self._model_for(role)
        if not model:
            raise LlmSchemaFailed("未配置模型名称，无法测试连通性")

        payload: dict = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            # 推理模型的思考 token 也计入输出预算，给足最小额度避免空响应。
            "max_tokens": max(self._max_tokens, 256),
            "reasoning_effort": self._reasoning_effort,
        }
        request_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        _, usage = await self._post_with_retry(payload, request_id)
        logger.info(
            "llm.connection_test",
            request_id=request_id,
            model=model,
            role=role,
            elapsed_seconds=round(time.monotonic() - started, 3),
            completion_tokens=usage.get("completion_tokens", 0),
        )

    @staticmethod
    def _parse_json_object(text: str) -> dict | None:
        """解析模型输出为 JSON 对象；容忍 ```json 代码块包裹。"""
        candidate = (text or "").strip()
        if not candidate:
            return None
        if candidate.startswith("```"):
            # 去掉 markdown 代码块围栏
            candidate = candidate.strip("`")
            if candidate.lower().startswith("json"):
                candidate = candidate[4:]
            candidate = candidate.strip()
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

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
