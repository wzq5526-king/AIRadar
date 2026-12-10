"""模型配置运行时解析与客户端缓存测试。"""

from __future__ import annotations

import pytest

from airadar.core.config import get_settings
from airadar.storage.db import session_scope
from airadar.storage.models import ModelConfig


def _config(name="default", version=1, enabled=True):
    return ModelConfig(
        id=1,
        name=name,
        base_url="https://llm.example.com",
        api_key="sk-runtime",
        fast_model="fast-v1",
        research_model="research-v1",
        enabled=enabled,
        is_default=True,
        config_version=version,
    )


def test_provider_uses_persisted_model_names_and_limits():
    from airadar.providers.llm import OpenAICompatibleLLM

    provider = OpenAICompatibleLLM.from_model_config(_config())
    assert provider._model_for("fast") == "fast-v1"
    assert provider._model_for("research") == "research-v1"
    assert provider._max_retries == 1 or provider._max_retries == 2


def test_environment_is_imported_only_once():
    from airadar.providers.model_config import ensure_env_config

    settings = get_settings()
    original = (settings.llm_base_url, settings.llm_api_key, settings.llm_fast_model, settings.llm_research_model)
    try:
        settings.llm_base_url = "https://env.example.com"
        settings.llm_api_key = "sk-env"
        settings.llm_fast_model = "env-fast"
        settings.llm_research_model = "env-research"
        with session_scope() as db:
            first = ensure_env_config(db)
            assert first is not None
            assert first.is_default is True
            first.fast_model = "database-fast"
            db.commit()
        with session_scope() as db:
            second = ensure_env_config(db)
            assert second.id == first.id
            assert second.fast_model == "database-fast"
    finally:
        (
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_fast_model,
            settings.llm_research_model,
        ) = original


@pytest.mark.asyncio
async def test_client_cache_is_versioned_and_evicted():
    from airadar.providers.model_config import ModelClientPool

    pool = ModelClientPool()
    config = _config()
    first = await pool.get(config)
    assert await pool.get(config) is first
    config.config_version = 2
    second = await pool.get(config)
    assert second is not first
    await pool.invalidate(config.id)
    third = await pool.get(config)
    assert third is not second
    await pool.aclose()


@pytest.mark.asyncio
async def test_gpt_researcher_uses_rest_report_endpoint():
    """适配器应调用上游 v3.8.0 的 POST /report/ 并解析报告与来源。"""
    from airadar.providers.contracts import ResearchRequest
    from airadar.providers.research import GPTResearcherProvider

    captured: dict = {}

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "research_id": "task-123",
                "report": "## 报告正文\n由 deepseek-flash 生成",
                "research_information": {
                    "source_urls": ["https://example.com/a", "https://example.com/a"],
                    "visited_urls": ["https://example.com/b"],
                },
            }

    class Client:
        async def post(self, url, json=None):
            captured["url"] = url
            captured["payload"] = json
            return Response()

    provider = GPTResearcherProvider("http://gpt-researcher:8000")
    provider._client = Client()
    request = ResearchRequest(
        question="test",
        context={
            "model_config": {
                "config_id": 1,
                "config_version": 1,
                "research_model": "deepseek-flash",
                "api_key": "server-only",
            }
        },
    )
    handle = await provider.start(request)
    assert captured["url"] == "http://gpt-researcher:8000/report/"
    assert captured["payload"]["generate_in_background"] is False
    assert captured["payload"]["task"] == "test"
    # 上游不接收模型配置，密钥绝不能出现在请求体中
    assert "model_config" not in captured["payload"]
    assert "api_key" not in str(captured["payload"])

    status = await provider.get_status(handle)
    assert status.status == "succeeded"
    assert "报告正文" in (status.report or "")
    urls = [source.url for source in status.sources]
    assert urls == ["https://example.com/a", "https://example.com/b"]


@pytest.mark.asyncio
async def test_gpt_researcher_accepts_report_without_model_signature():
    """上游报告不带模型署名时不应误判失败。

    上游没有任务级模型配置回执，模型一致性由部署期环境变量绑定保证，
    因此报告里没有模型名时只记录告警，不中止任务。
    """
    from airadar.providers.contracts import ResearchRequest
    from airadar.providers.research import GPTResearcherProvider

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            # 报告里没有出现本次指定的模型
            return {"research_id": "job-1", "report": "## 报告\n由其它模型生成"}

    class Client:
        async def post(self, url, json=None):
            return Response()

    provider = GPTResearcherProvider("http://gpt-researcher:8000")
    provider._client = Client()
    request = ResearchRequest(
        question="test",
        context={
            "model_config": {
                "config_id": 1,
                "config_version": 1,
                "research_model": "deepseek-flash",
                "api_key": "server-only",
            }
        },
    )
    handle = await provider.start(request)
    status = await provider.get_status(handle)
    assert status.status == "succeeded"
    assert "报告" in (status.report or "")


def test_default_config_resolution_does_not_silently_switch():
    from airadar.core.errors import ModelConfigUnavailable
    from airadar.providers.model_config import resolve_model_config

    with session_scope() as db:
        config = _config(enabled=False)
        db.add(config)
        db.commit()
        config_id = config.id
    with session_scope() as db, pytest.raises(ModelConfigUnavailable):
        resolve_model_config(db, config_id=config_id)
