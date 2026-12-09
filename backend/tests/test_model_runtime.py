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
async def test_gpt_researcher_must_confirm_dynamic_config():
    from airadar.core.errors import ModelConfigUnavailable
    from airadar.providers.contracts import ResearchRequest
    from airadar.providers.research import GPTResearcherProvider

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"job_id": "job-without-config-confirmation"}

    class Client:
        async def post(self, url, json=None):
            if json is not None:
                assert json["model_config"]["config_version"] == 1
            return Response()

    provider = GPTResearcherProvider("http://gpt-researcher:8000")
    provider._client = Client()
    request = ResearchRequest(
        question="test",
        context={"model_config": {"config_id": 1, "config_version": 1, "api_key": "server-only"}},
    )
    with pytest.raises(ModelConfigUnavailable):
        await provider.start(request)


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
