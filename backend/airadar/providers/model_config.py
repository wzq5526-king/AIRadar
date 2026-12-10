"""数据库模型配置解析与按版本隔离的 LLM 客户端池。"""

from __future__ import annotations

import asyncio

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.errors import ModelConfigUnavailable
from airadar.providers.llm import OpenAICompatibleLLM
from airadar.storage.models import ModelConfig


def ensure_env_config(db: Session) -> ModelConfig | None:
    """仅在数据库从未保存过配置时导入环境变量，重启不得覆盖管理员修改。"""
    count = db.execute(select(func.count()).select_from(ModelConfig)).scalar_one()
    if count:
        return db.execute(select(ModelConfig).order_by(ModelConfig.id)).scalars().first()
    settings = get_settings()
    if not settings.llm_base_url or not settings.llm_fast_model or not settings.llm_research_model:
        return None
    config = ModelConfig(
        name="环境变量初始配置",
        base_url=settings.llm_base_url.rstrip("/"),
        api_key=settings.llm_api_key,
        fast_model=settings.llm_fast_model,
        research_model=settings.llm_research_model,
        enabled=True,
        is_default=True,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        max_tokens=settings.llm_max_tokens,
        reasoning_effort=settings.llm_reasoning_effort,
    )
    db.add(config)
    db.flush()
    return config


def resolve_model_config(
    db: Session,
    *,
    config_id: int | None = None,
    config_version: int | None = None,
) -> ModelConfig:
    ensure_env_config(db)
    if config_id is not None:
        config = db.get(ModelConfig, config_id)
    else:
        config = db.execute(
            select(ModelConfig).where(
                ModelConfig.is_default.is_(True), ModelConfig.deleted_at.is_(None)
            )
        ).scalar_one_or_none()
    if (
        config is None
        or config.deleted_at is not None
        or not config.enabled
        or (config_version is not None and config.config_version != config_version)
    ):
        raise ModelConfigUnavailable("无可用的大模型配置，请联系管理员检查默认配置")
    return config


class ModelClientPool:
    def __init__(self) -> None:
        self._providers: dict[tuple[int, int, str], OpenAICompatibleLLM] = {}
        self._lock = asyncio.Lock()

    async def get(self, config: ModelConfig) -> OpenAICompatibleLLM:
        if config.id is None:
            raise ModelConfigUnavailable("模型配置尚未保存")
        key = (config.id, config.config_version, config.base_url)
        async with self._lock:
            provider = self._providers.get(key)
            if provider is None:
                provider = OpenAICompatibleLLM.from_model_config(config)
                self._providers[key] = provider
            return provider

    async def invalidate(self, config_id: int) -> None:
        async with self._lock:
            keys = [key for key in self._providers if key[0] == config_id]
            providers = [self._providers.pop(key) for key in keys]
        for provider in providers:
            await provider.aclose()

    async def aclose(self) -> None:
        async with self._lock:
            providers = list(self._providers.values())
            self._providers.clear()
        for provider in providers:
            await provider.aclose()


model_client_pool = ModelClientPool()


async def get_configured_llm_provider(
    db: Session,
    *,
    config_id: int | None = None,
    config_version: int | None = None,
) -> tuple[OpenAICompatibleLLM, ModelConfig]:
    config = resolve_model_config(db, config_id=config_id, config_version=config_version)
    provider = await model_client_pool.get(config)
    return provider, config
