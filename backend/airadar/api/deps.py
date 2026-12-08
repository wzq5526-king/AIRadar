"""FastAPI 依赖：会话解析、当前用户、管理员校验。"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from airadar.api.security import resolve_session
from airadar.core.config import get_settings
from airadar.core.errors import Forbidden
from airadar.storage.db import get_db
from airadar.storage.models import Session as SessionModel
from airadar.storage.models import User


def db_session() -> Iterator[Session]:
    yield from get_db()


def get_current_session(
    request: Request, db: Session = Depends(db_session)
) -> SessionModel:
    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)
    record = resolve_session(db, token)
    request.state.session = record
    return record


def get_current_user(
    session_record: SessionModel = Depends(get_current_session),
) -> User:
    return session_record.user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise Forbidden("该操作仅管理员可用")
    return user


def verify_csrf(
    request: Request,
    session_record: SessionModel = Depends(get_current_session),
) -> None:
    """变更请求的 CSRF 校验。Cookie 会话模式下必须携带会话内的 CSRF Token。

    依赖 get_current_session 而不是 get_current_user，确保 request.state.session 已就绪。
    """
    settings = get_settings()
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    supplied = request.headers.get(settings.csrf_header_name)
    if not supplied or supplied != session_record.csrf_token:
        raise Forbidden("CSRF 校验失败，请刷新页面后重试")
