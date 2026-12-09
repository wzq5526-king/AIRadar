"""SealedBox 一次性挑战接口。"""

from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from airadar.api.deps import db_session
from airadar.api.schemas import ChallengeOut, ChallengeRequest
from airadar.api.security import resolve_session
from airadar.core.config import get_settings
from airadar.core.errors import Forbidden, UpstreamRateLimited
from airadar.core.transport import create_challenge

router = APIRouter(tags=["security"])


def _check_rate_limit(request: Request, purpose: str) -> None:
    settings = get_settings()
    buckets = request.app.state.challenge_rate_buckets
    key = (request.client.host if request.client else "unknown", purpose)
    now = time.monotonic()
    bucket = buckets[key]
    while bucket and now - bucket[0] >= 60:
        bucket.popleft()
    if len(bucket) >= settings.challenge_rate_limit_per_minute:
        raise UpstreamRateLimited("加密挑战请求过于频繁，请稍后重试")
    bucket.append(now)


@router.post("/security/challenges", response_model=ChallengeOut, status_code=status.HTTP_201_CREATED)
def issue_challenge(
    payload: ChallengeRequest,
    request: Request,
    db: Session = Depends(db_session),
) -> ChallengeOut:
    if payload.purpose == "model_config_write":
        settings = get_settings()
        token = request.cookies.get(settings.session_cookie_name)
        session = resolve_session(db, token)
        if not session.user.is_admin:
            raise Forbidden("该操作仅管理员可用")
        supplied = request.headers.get(settings.csrf_header_name, "")
        if not supplied or not secrets.compare_digest(supplied, session.csrf_token):
            raise Forbidden("CSRF 校验失败，请刷新页面后重试")
    _check_rate_limit(request, payload.purpose)
    result = create_challenge(db, payload.purpose)
    db.commit()
    return ChallengeOut(**result)
