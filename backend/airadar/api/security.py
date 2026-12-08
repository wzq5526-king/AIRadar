"""认证、会话与密码管理。使用 Argon2id，服务端会话只存 Token 哈希。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.errors import AccountDisabled, AuthRequired, InvalidCredentials
from airadar.storage.models import Session as SessionModel
from airadar.storage.models import User

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False
    return True


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: Session, user: User) -> tuple[SessionModel, str]:
    """创建服务端会话，返回记录与明文 Token（明文只在响应中下发一次）。"""
    settings = get_settings()
    token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    record = SessionModel(
        user_id=user.id,
        token_hash=_token_hash(token),
        csrf_token=csrf_token,
        expires_at=now + timedelta(hours=settings.session_ttl_hours),
        last_seen_at=now,
    )
    db.add(record)
    db.flush()
    return record, token


def resolve_session(db: Session, token: str | None) -> SessionModel:
    """校验会话 Token。无效、过期、撤销一律视为未登录。"""
    if not token:
        raise AuthRequired("请先登录")

    record = db.execute(
        select(SessionModel).where(SessionModel.token_hash == _token_hash(token))
    ).scalar_one_or_none()
    if record is None:
        raise AuthRequired("会话无效，请重新登录")

    now = datetime.now(timezone.utc)
    expires = record.expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires is not None and expires <= now:
        raise AuthRequired("会话已过期，请重新登录")

    if record.revoked_at is not None:
        raise AuthRequired("会话已注销，请重新登录")

    user = record.user
    if user is None or user.status != "active":
        raise AccountDisabled("账号已被停用")

    record.last_seen_at = now
    return record


def revoke_session(db: Session, record: SessionModel) -> None:
    record.revoked_at = datetime.now(timezone.utc)


def revoke_user_sessions(db: Session, user_id: int) -> int:
    """停用账号时立即撤销该用户全部会话。"""
    records = db.execute(
        select(SessionModel).where(
            SessionModel.user_id == user_id, SessionModel.revoked_at.is_(None)
        )
    ).scalars().all()
    now = datetime.now(timezone.utc)
    for record in records:
        record.revoked_at = now
    return len(records)


def authenticate(db: Session, username: str, password: str) -> User:
    user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if user is None:
        # 统一耗时，避免用户名枚举
        verify_password(password, _hasher.hash("dummy-password-for-timing"))
        raise InvalidCredentials("用户名或密码错误")
    if not verify_password(password, user.password_hash):
        raise InvalidCredentials("用户名或密码错误")
    if user.status != "active":
        raise AccountDisabled("账号已被停用")
    return user
