"""用户产物中心：我的报告、我的学习卡、我的收藏。

背景：深研报告与学习卡此前只能通过 item 详情页进入，
用户跑完一次深研后没有入口回看历史产物——产物在流失价值。
这里提供按用户隔离的列表接口，配合前端「我的报告」页面。

设计要点：
- 只返回当前用户自己的产物，用户隔离在 SQL 条件里就做掉，不靠后置过滤；
- 列表不返回正文，只返回概览，正文走单条详情接口；
- 附件下载链接复用 research_routes 的路径安全策略（库中记录 + 目录内校验）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user
from airadar.api.schemas import (
    FavoriteListOut,
    FavoriteOut,
    MyArtifactListOut,
    MyLearningCardOut,
    MyReportOut,
)
from airadar.core.config import get_settings
from airadar.core.errors import ResourceNotFound
from airadar.storage.models import (
    Item,
    LearningCard,
    ReportCitation,
    ResearchJob,
    ResearchReport,
    User,
    UserFavorite,
)

router = APIRouter(prefix="/me", tags=["my-artifacts"])


def _attachment_url(report: ResearchReport, kind: str) -> str | None:
    """生成附件下载地址；文件缺失时返回 None。

    与 research_routes 使用同一套策略：路径取自库中记录，
    再校验是否仍在报告目录内，避免目录穿越。
    """
    stored = report.pdf_path if kind == "pdf" else report.docx_path
    if not stored:
        return None
    base = Path(get_settings().report_dir).resolve()
    target = (base / stored).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return f"/api/v1/research-jobs/{report.job_id}/report/{kind}"


@router.get("/reports", response_model=MyArtifactListOut)
def list_my_reports(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> MyArtifactListOut:
    """我的深研报告列表。

    按创建时间倒序。任务失败、报告未生成的情况也会列出来，
    让用户看到「跑过但没产出」，而不是静默消失。
    """
    total = db.execute(
        select(func.count())
        .select_from(ResearchReport)
        .join(ResearchJob, ResearchJob.id == ResearchReport.job_id)
        .where(ResearchJob.user_id == user.id)
    ).scalar_one()

    rows = db.execute(
        select(ResearchReport, ResearchJob, Item)
        .join(ResearchJob, ResearchJob.id == ResearchReport.job_id)
        .join(Item, Item.id == ResearchJob.item_id)
        .where(ResearchJob.user_id == user.id)
        .order_by(ResearchReport.created_at.desc(), ResearchReport.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[MyReportOut] = []
    for report, job, item in rows:
        citation_count = db.execute(
            select(func.count())
            .select_from(ReportCitation)
            .where(ReportCitation.report_id == report.id)
        ).scalar_one()
        items.append(
            MyReportOut(
                id=report.id,
                job_id=report.job_id,
                item_id=job.item_id,
                item_title=item.title,
                question=job.question,
                status=report.status,
                citation_count=citation_count,
                pdf_url=_attachment_url(report, "pdf"),
                docx_url=_attachment_url(report, "docx"),
                created_at=report.created_at,
            )
        )

    return MyArtifactListOut(total=total, limit=limit, offset=offset, items=items)


@router.get("/learning-cards", response_model=MyArtifactListOut)
def list_my_learning_cards(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> MyArtifactListOut:
    """我的学习卡列表，按最近更新排序。"""
    total = db.execute(
        select(func.count())
        .select_from(LearningCard)
        .where(LearningCard.user_id == user.id)
    ).scalar_one()

    rows = db.execute(
        select(LearningCard, Item)
        .join(Item, Item.id == LearningCard.item_id)
        .where(LearningCard.user_id == user.id)
        .order_by(LearningCard.updated_at.desc(), LearningCard.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[MyLearningCardOut] = []
    for card, item in rows:
        items.append(
            MyLearningCardOut(
                id=card.id,
                item_id=card.item_id,
                item_title=item.title,
                status=card.status,
                overview=(card.overview or "")[:400],
                resource_count=len(card.resource_ids or []),
                created_at=card.created_at,
                updated_at=card.updated_at,
            )
        )

    return MyArtifactListOut(total=total, limit=limit, offset=offset, items=items)


# ---------- 收藏 ----------


@router.get("/favorites", response_model=FavoriteListOut)
def list_my_favorites(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> FavoriteListOut:
    """我的收藏列表，按收藏时间倒序。"""
    total = db.execute(
        select(func.count())
        .select_from(UserFavorite)
        .where(UserFavorite.user_id == user.id)
    ).scalar_one()

    rows = db.execute(
        select(UserFavorite, Item)
        .join(Item, Item.id == UserFavorite.item_id)
        .where(UserFavorite.user_id == user.id)
        .order_by(UserFavorite.created_at.desc(), UserFavorite.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        FavoriteOut(
            id=fav.id,
            item_id=fav.item_id,
            item_title=item.title,
            item_url=item.url,
            source=item.source,
            published_at=item.published_at.isoformat() if item.published_at else None,
            created_at=fav.created_at,
        )
        for fav, item in rows
    ]
    return FavoriteListOut(total=total, limit=limit, offset=offset, items=items)


@router.post("/favorites/{item_id}", response_model=FavoriteOut)
def add_favorite(
    item_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> FavoriteOut:
    """收藏一条资讯。重复收藏是幂等的，返回已有记录。"""
    item = db.get(Item, item_id)
    if item is None:
        raise ResourceNotFound("资讯不存在")

    existing = db.execute(
        select(UserFavorite).where(
            UserFavorite.user_id == user.id, UserFavorite.item_id == item_id
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = UserFavorite(user_id=user.id, item_id=item_id)
        db.add(existing)
        db.flush()
    db.commit()

    return FavoriteOut(
        id=existing.id,
        item_id=item_id,
        item_title=item.title,
        item_url=item.url,
        source=item.source,
        published_at=item.published_at.isoformat() if item.published_at else None,
        created_at=existing.created_at,
    )


@router.delete("/favorites/{item_id}")
def remove_favorite(
    item_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> dict:
    """取消收藏。没收藏过也不算错——前端反复点击要安全。"""
    favorite = db.execute(
        select(UserFavorite).where(
            UserFavorite.user_id == user.id, UserFavorite.item_id == item_id
        )
    ).scalar_one_or_none()
    if favorite is not None:
        db.delete(favorite)
        db.flush()
    db.commit()
    return {"ok": True, "item_id": item_id}


@router.get("/favorites/ids")
def list_favorite_ids(
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> dict:
    """返回当前用户收藏的 item_id 集合。

    feed 页一次拿到全部收藏标记，避免逐条请求。
    """
    rows = db.execute(
        select(UserFavorite.item_id).where(UserFavorite.user_id == user.id)
    ).scalars()
    return {"item_ids": list(rows)}
