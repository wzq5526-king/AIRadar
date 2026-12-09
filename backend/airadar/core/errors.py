"""稳定错误码与统一异常。错误响应不泄露内部细节。"""

from __future__ import annotations

from typing import Any

from fastapi import status
from fastapi.responses import JSONResponse


class AiradarError(Exception):
    """业务异常基类。message 为面向用户的中文说明。"""

    code = "INTERNAL_ERROR"
    http_status = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, message: str = "", *, detail: str | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        self.detail = detail

    def to_response(self) -> JSONResponse:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            payload["detail"] = self.detail
        return JSONResponse(status_code=self.http_status, content=payload)


class AuthRequired(AiradarError):
    code = "AUTH_REQUIRED"
    http_status = status.HTTP_401_UNAUTHORIZED


class Forbidden(AiradarError):
    code = "FORBIDDEN"
    http_status = status.HTTP_403_FORBIDDEN


class AccountDisabled(AiradarError):
    code = "ACCOUNT_DISABLED"
    http_status = status.HTTP_403_FORBIDDEN


class InvalidCredentials(AiradarError):
    code = "INVALID_CREDENTIALS"
    http_status = status.HTTP_401_UNAUTHORIZED


class QuotaExceeded(AiradarError):
    code = "QUOTA_EXCEEDED"
    http_status = status.HTTP_429_TOO_MANY_REQUESTS


class ItemNotFound(AiradarError):
    code = "ITEM_NOT_FOUND"
    http_status = status.HTTP_404_NOT_FOUND


class ResourceNotFound(AiradarError):
    code = "RESOURCE_NOT_FOUND"
    http_status = status.HTTP_404_NOT_FOUND


class UserNotFound(AiradarError):
    code = "USER_NOT_FOUND"
    http_status = status.HTTP_404_NOT_FOUND


class ConflictError(AiradarError):
    code = "CONFLICT"
    http_status = status.HTTP_409_CONFLICT


class UpstreamTimeout(AiradarError):
    code = "UPSTREAM_TIMEOUT"
    http_status = status.HTTP_504_GATEWAY_TIMEOUT


class UpstreamRateLimited(AiradarError):
    code = "UPSTREAM_RATE_LIMITED"
    http_status = status.HTTP_429_TOO_MANY_REQUESTS


class LlmSchemaFailed(AiradarError):
    code = "LLM_SCHEMA_FAILED"
    http_status = status.HTTP_502_BAD_GATEWAY


class JobCancelled(AiradarError):
    code = "JOB_CANCELLED"
    http_status = status.HTTP_409_CONFLICT


class BudgetExceeded(AiradarError):
    code = "BUDGET_EXCEEDED"
    http_status = status.HTTP_429_TOO_MANY_REQUESTS


class EvidenceMissing(AiradarError):
    code = "EVIDENCE_MISSING"
    http_status = status.HTTP_409_CONFLICT


class SecurePayloadInvalid(AiradarError):
    code = "SECURE_PAYLOAD_INVALID"
    http_status = status.HTTP_400_BAD_REQUEST


class ModelConfigUnavailable(AiradarError):
    code = "MODEL_CONFIG_UNAVAILABLE"
    http_status = status.HTTP_503_SERVICE_UNAVAILABLE
