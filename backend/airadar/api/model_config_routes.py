"""管理员大模型配置接口。敏感 Key 永不进入响应或日志。"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, require_admin, verify_csrf
from airadar.api.schemas import (
    ModelConfigCreate,
    ModelConfigOut,
    ModelConfigPatch,
    ModelConfigTestRequest,
)
from airadar.core.config import get_settings
from airadar.core.errors import ConflictError, ModelConfigUnavailable, ResourceNotFound
from airadar.core.transport import decrypt_payload
from airadar.providers.model_config import model_client_pool
from airadar.storage.models import ModelConfig, ResearchJob, User

router = APIRouter(prefix="/admin/model-configs", tags=["admin", "model-configs"])


def model_config_out(config: ModelConfig) -> ModelConfigOut:
    return ModelConfigOut(
        id=config.id,
        name=config.name,
        provider_type=config.provider_type,
        base_url=config.base_url,
        api_key_configured=bool(config.api_key),
        fast_model=config.fast_model,
        research_model=config.research_model,
        enabled=config.enabled,
        is_default=config.is_default,
        timeout_seconds=config.timeout_seconds,
        max_retries=config.max_retries,
        max_tokens=config.max_tokens,
        reasoning_effort=config.reasoning_effort,
        config_version=config.config_version,
        last_test_status=config.last_test_status,
        last_tested_at=config.last_tested_at,
        last_test_error=config.last_test_error,
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


def _validate_base_url(value: str) -> str:
    parsed = urlparse(value)
    settings = get_settings()
    allowed = parsed.scheme == "https" or (parsed.scheme == "http" and settings.allow_internal_http_llm)
    if not allowed or not parsed.hostname or parsed.username or parsed.password:
        raise ConflictError("模型地址必须是合法 HTTPS 地址；内网 HTTP 需显式启用")
    return value.rstrip("/")


def _get_active(db: Session, config_id: int) -> ModelConfig:
    config = db.get(ModelConfig, config_id)
    if config is None or config.deleted_at is not None:
        raise ResourceNotFound("模型配置不存在")
    return config


def _set_default(db: Session, config: ModelConfig) -> None:
    if not config.enabled:
        raise ConflictError("停用的配置不能设为默认")
    for other in db.execute(select(ModelConfig).where(ModelConfig.deleted_at.is_(None))).scalars():
        other.is_default = other.id == config.id
    config.is_default = True


def _replacement(db: Session, config: ModelConfig, replacement_id: int | None) -> ModelConfig:
    if replacement_id is None or replacement_id == config.id:
        raise ConflictError("停用或删除默认配置前，必须指定另一有效默认配置")
    replacement = _get_active(db, replacement_id)
    if not replacement.enabled:
        raise ConflictError("替代默认配置必须处于启用状态")
    _set_default(db, replacement)
    return replacement


def _sanitize_error(error: Exception | str, secret: str) -> str:
    text = str(error)
    if secret:
        text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(authorization|api[_-]?key)\s*[:=]\s*\S+", r"\1=[REDACTED]", text)
    return text[:240]


async def run_connection_test(config: ModelConfig, role: str) -> dict[str, str | None]:
    """使用最小 chat completion 请求测试指定角色，不记录请求正文。"""
    model = config.fast_model if role == "fast" else config.research_model
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        # 推理模型的思考 token 也会计入输出预算，给足最小额度避免空响应。
        "max_tokens": max(config.max_tokens, 256),
        "reasoning_effort": config.reasoning_effort,
    }
    try:
        async with httpx.AsyncClient(
            base_url=config.base_url,
            headers={"Authorization": f"Bearer {config.api_key}"},
            timeout=httpx.Timeout(config.timeout_seconds, connect=min(10, config.timeout_seconds)),
        ) as client:
            response = await client.post("/v1/chat/completions", json=payload)
        if response.status_code in (401, 403):
            return {"status": "failed", "error": "鉴权失败，请检查模型配置"}
        if response.status_code == 404:
            return {"status": "failed", "error": "模型或接口不存在"}
        if response.status_code == 429:
            return {"status": "failed", "error": "模型服务限流，请稍后重试"}
        if response.status_code >= 400:
            return {"status": "failed", "error": f"模型服务返回错误状态 {response.status_code}"}
        body = response.json()
        choices = body.get("choices") if isinstance(body, dict) else None
        if not isinstance(choices, list) or not choices:
            return {"status": "failed", "error": "模型响应结构不兼容"}
        return {"status": "passed", "error": None}
    except httpx.TimeoutException:
        return {"status": "failed", "error": "连接模型服务超时"}
    except (httpx.HTTPError, ValueError) as exc:
        return {"status": "failed", "error": _sanitize_error(exc, config.api_key)}


@router.get("", response_model=list[ModelConfigOut])
def list_configs(
    db: Session = Depends(db_session), _: User = Depends(require_admin)
) -> list[ModelConfigOut]:
    rows = db.execute(
        select(ModelConfig).where(ModelConfig.deleted_at.is_(None)).order_by(ModelConfig.id)
    ).scalars().all()
    return [model_config_out(config) for config in rows]


@router.post("", response_model=ModelConfigOut, status_code=status.HTTP_201_CREATED)
def create_config(
    payload: ModelConfigCreate,
    request: Request,
    db: Session = Depends(db_session),
    admin: User = Depends(require_admin),
    _: None = Depends(verify_csrf),
) -> ModelConfigOut:
    if db.execute(select(ModelConfig).where(ModelConfig.name == payload.name)).scalar_one_or_none():
        raise ConflictError("配置名称已存在")
    api_key = decrypt_payload(
        db,
        payload.api_key_encrypted,
        purpose="model_config_write",
        method=request.method,
        path=request.url.path,
    )
    config = ModelConfig(
        name=payload.name.strip(),
        provider_type=payload.provider_type,
        base_url=_validate_base_url(payload.base_url),
        api_key=api_key,
        fast_model=payload.fast_model.strip(),
        research_model=payload.research_model.strip(),
        enabled=payload.enabled,
        is_default=False,
        timeout_seconds=payload.timeout_seconds,
        max_retries=payload.max_retries,
        max_tokens=payload.max_tokens,
        reasoning_effort=payload.reasoning_effort,
        created_by=admin.id,
    )
    db.add(config)
    db.flush()
    has_default = db.execute(
        select(ModelConfig).where(ModelConfig.is_default.is_(True), ModelConfig.deleted_at.is_(None))
    ).scalar_one_or_none()
    if payload.is_default or (config.enabled and has_default is None):
        _set_default(db, config)
    db.commit()
    db.refresh(config)
    return model_config_out(config)


@router.get("/{config_id}", response_model=ModelConfigOut)
def get_config(
    config_id: int, db: Session = Depends(db_session), _: User = Depends(require_admin)
) -> ModelConfigOut:
    return model_config_out(_get_active(db, config_id))


@router.patch("/{config_id}", response_model=ModelConfigOut)
async def patch_config(
    config_id: int,
    payload: ModelConfigPatch,
    request: Request,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> ModelConfigOut:
    config = _get_active(db, config_id)
    values = payload.model_dump(exclude_unset=True, exclude={"api_key_encrypted", "replacement_default_id"})
    if "name" in values:
        duplicate = db.execute(
            select(ModelConfig).where(ModelConfig.name == values["name"], ModelConfig.id != config.id)
        ).scalar_one_or_none()
        if duplicate:
            raise ConflictError("配置名称已存在")
    if "base_url" in values:
        values["base_url"] = _validate_base_url(values["base_url"])
    if payload.api_key_encrypted is not None:
        values["api_key"] = decrypt_payload(
            db,
            payload.api_key_encrypted,
            purpose="model_config_write",
            method=request.method,
            path=request.url.path,
        )
    if config.is_default and values.get("enabled") is False:
        _replacement(db, config, payload.replacement_default_id)
    call_fields = {
        "base_url", "api_key", "fast_model", "research_model", "timeout_seconds",
        "max_retries", "max_tokens", "reasoning_effort",
    }
    changed = any(field in values and values[field] != getattr(config, field) for field in call_fields)
    for field, value in values.items():
        if field not in {"enabled", "is_default"}:
            setattr(config, field, value)
    if "enabled" in values:
        config.enabled = values["enabled"]
    if changed:
        config.config_version += 1
        config.last_test_status = "untested"
        config.last_tested_at = None
        config.last_test_error = None
    if payload.is_default is True:
        _set_default(db, config)
    elif payload.is_default is False and config.is_default:
        _replacement(db, config, payload.replacement_default_id)
        config.is_default = False
    db.commit()
    await model_client_pool.invalidate(config.id)
    db.refresh(config)
    return model_config_out(config)


@router.delete("/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_config(
    config_id: int,
    response: Response,
    replacement_default_id: int | None = None,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> Response:
    config = _get_active(db, config_id)
    running = db.execute(
        select(ResearchJob).where(
            ResearchJob.model_config_id == config.id,
            ResearchJob.status.in_(
                ["queued", "planning", "searching", "extracting", "verifying", "writing"]
            ),
        )
    ).scalars().first()
    if running is not None:
        raise ConflictError("配置仍被运行中的深研任务使用，不能删除")
    if config.is_default:
        _replacement(db, config, replacement_default_id)
    config.deleted_at = datetime.now(UTC)
    config.enabled = False
    config.is_default = False
    db.commit()
    await model_client_pool.invalidate(config.id)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/{config_id}/test", response_model=ModelConfigOut)
async def test_config(
    config_id: int,
    payload: ModelConfigTestRequest,
    db: Session = Depends(db_session),
    _: User = Depends(require_admin),
    __: None = Depends(verify_csrf),
) -> ModelConfigOut:
    config = _get_active(db, config_id)
    if not config.enabled:
        raise ModelConfigUnavailable("停用配置不能执行连接测试")
    result = await run_connection_test(config, payload.role)
    config.last_test_status = str(result["status"])
    config.last_test_error = result["error"]
    config.last_tested_at = datetime.now(UTC)
    db.commit()
    db.refresh(config)
    return model_config_out(config)
