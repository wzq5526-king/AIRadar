"""认证与管理接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user, require_admin, verify_csrf
from airadar.api.quota import (
    METRIC_LEARNING_CARD,
    METRIC_RESEARCH,
    usage_summary,
)
from airadar.api.schemas import (
    AdminCreateUserRequest,
    AdminPatchUserRequest,
    AdminUserOut,
    LoginRequest,
    LogoutResponse,
    MeOut,
    QuotaOut,
    QuotaSummaryOut,
    UserOut,
)
from airadar.api.security import (
    authenticate,
    create_session,
    hash_password,
    revoke_session,
    revoke_user_sessions,
)
from airadar.core.config import get_settings
from airadar.core.errors import ConflictError, UserNotFound
from airadar.core.transport import decrypt_payload
from airadar.storage.models import QuotaPolicy, User

router = APIRouter(tags=["auth"])


@router.post("/auth/login", response_model=MeOut)
def login(
    payload: LoginRequest, request: Request, response: Response, db: Session = Depends(db_session)
) -> MeOut:
    settings = get_settings()
    password = decrypt_payload(
        db,
        payload.password_encrypted,
        purpose="login",
        method=request.method,
        path=request.url.path,
    )
    user = authenticate(db, payload.username, password)
    record, token = create_session(db, user)
    db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_same_site,
        path="/",
    )
    request.state.session = record
    quota = usage_summary(db, user)
    return MeOut(
        user=UserOut(id=user.id, username=user.username, role=user.role, status=user.status),
        quota=QuotaSummaryOut(
            quota_date=quota["quota_date"],
            unlimited=quota["unlimited"],
            learning_card=QuotaOut(**quota["learning_card"]),
            research=QuotaOut(**quota["research"]),
            global_research=QuotaOut(**quota["global_research"]),
            concurrency=quota.get("concurrency"),
        ),
        csrf_token=record.csrf_token,
    )


@router.post("/auth/logout", response_model=LogoutResponse)
def logout(
    request: Request, response: Response, db: Session = Depends(db_session)
) -> LogoutResponse:
    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        from airadar.api.security import resolve_session  # 局部导入避免循环

        try:
            record = resolve_session(db, token)
        except Exception:  # noqa: BLE001
            record = None
        if record is not None:
            revoke_session(db, record)
            db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")
    return LogoutResponse()


@router.get("/auth/me", response_model=MeOut)
def me(
    request: Request,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> MeOut:
    quota = usage_summary(db, user)
    session_record = getattr(request.state, "session", None)
    return MeOut(
        user=UserOut(id=user.id, username=user.username, role=user.role, status=user.status),
        quota=QuotaSummaryOut(
            quota_date=quota["quota_date"],
            unlimited=quota["unlimited"],
            learning_card=QuotaOut(**quota["learning_card"]),
            research=QuotaOut(**quota["research"]),
            global_research=QuotaOut(**quota["global_research"]),
            concurrency=quota.get("concurrency"),
        ),
        csrf_token=session_record.csrf_token if session_record else "",
    )


# --------------------------------------------------------------------------
# 管理接口
# --------------------------------------------------------------------------
admin_router = APIRouter(prefix="/admin", tags=["admin"])


def _policy_value(db: Session, user_id: int, metric: str) -> int | None:
    policy = db.execute(
        select(QuotaPolicy).where(
            QuotaPolicy.subject_type == "user",
            QuotaPolicy.subject_id == user_id,
            QuotaPolicy.metric == metric,
        )
    ).scalar_one_or_none()
    return policy.daily_limit if policy else None


@admin_router.get("/users", response_model=list[AdminUserOut])
def list_users(db: Session = Depends(db_session), _: User = Depends(require_admin)) -> list[AdminUserOut]:
    users = db.execute(select(User).order_by(User.id)).scalars().all()
    settings = get_settings()
    return [
        AdminUserOut(
            id=u.id,
            username=u.username,
            role=u.role,
            status=u.status,
            created_at=u.created_at,
            daily_learning_card_limit=_policy_value(db, u.id, METRIC_LEARNING_CARD)
            if _policy_value(db, u.id, METRIC_LEARNING_CARD) is not None
            else settings.user_daily_learning_card_limit,
            daily_research_limit=_policy_value(db, u.id, METRIC_RESEARCH)
            if _policy_value(db, u.id, METRIC_RESEARCH) is not None
            else settings.user_daily_research_limit,
        )
        for u in users
    ]


@admin_router.post(
    "/users", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED
)
def create_user(
    payload: AdminCreateUserRequest,
    db: Session = Depends(db_session),
    admin: User = Depends(require_admin),
    _: None = Depends(verify_csrf),
) -> AdminUserOut:
    exists = db.execute(select(User).where(User.username == payload.username)).scalar_one_or_none()
    if exists is not None:
        raise ConflictError("用户名已存在")
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role="user",
        status="active",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return AdminUserOut(
        id=user.id,
        username=user.username,
        role=user.role,
        status=user.status,
        created_at=user.created_at,
    )


@admin_router.patch("/users/{user_id}", response_model=AdminUserOut)
def patch_user(
    user_id: int,
    payload: AdminPatchUserRequest,
    db: Session = Depends(db_session),
    admin: User = Depends(require_admin),
    _: None = Depends(verify_csrf),
) -> AdminUserOut:
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        raise UserNotFound("用户不存在")
    if user.is_admin and payload.status == "disabled":
        raise ConflictError("不能停用唯一的 admin 账号")

    if payload.status is not None:
        user.status = payload.status
        if payload.status == "disabled":
            revoke_user_sessions(db, user.id)
    if payload.password:
        user.password_hash = hash_password(payload.password)
        revoke_user_sessions(db, user.id)

    settings = get_settings()
    if payload.daily_learning_card_limit is not None:
        _upsert_policy(db, user.id, METRIC_LEARNING_CARD, payload.daily_learning_card_limit, admin.id)
    if payload.daily_research_limit is not None:
        _upsert_policy(db, user.id, METRIC_RESEARCH, payload.daily_research_limit, admin.id)

    db.commit()
    db.refresh(user)
    return AdminUserOut(
        id=user.id,
        username=user.username,
        role=user.role,
        status=user.status,
        created_at=user.created_at,
        daily_learning_card_limit=_policy_value(db, user.id, METRIC_LEARNING_CARD)
        if _policy_value(db, user.id, METRIC_LEARNING_CARD) is not None
        else settings.user_daily_learning_card_limit,
        daily_research_limit=_policy_value(db, user.id, METRIC_RESEARCH)
        if _policy_value(db, user.id, METRIC_RESEARCH) is not None
        else settings.user_daily_research_limit,
    )


def _upsert_policy(db: Session, user_id: int, metric: str, limit: int, updated_by: int) -> None:
    policy = db.execute(
        select(QuotaPolicy).where(
            QuotaPolicy.subject_type == "user",
            QuotaPolicy.subject_id == user_id,
            QuotaPolicy.metric == metric,
        )
    ).scalar_one_or_none()
    if policy is None:
        policy = QuotaPolicy(
            subject_type="user", subject_id=user_id, metric=metric, daily_limit=limit
        )
        db.add(policy)
    else:
        policy.daily_limit = limit
    policy.updated_by = updated_by
