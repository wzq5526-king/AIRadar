"""深研任务编排与状态机。

状态：
QUEUED → PLANNING → SEARCHING → EXTRACTING → VERIFYING → WRITING → SUCCEEDED
   │         │          │            │            │          └→ FAILED
   └─────────┴──────────┴────────────┴────────────┴──────────→ CANCELLED
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.errors import BudgetExceeded, JobCancelled
from airadar.core.logging import get_logger
from airadar.storage.models import (
    Evidence,
    Item,
    LearningCard,
    ResearchJob,
    ResearchReport,
    ReportCitation,
    TaskEvent,
    User,
)

logger = get_logger("research")

STAGES = ["planning", "searching", "extracting", "verifying", "writing"]
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}
URL_PATTERN = re.compile(r"https?://[^\s\)\]\"'<>]+")


def build_idempotency_key(
    user_id: int,
    item_id: int,
    question: str,
    mode: str,
    card_version: str,
    snapshot: str,
) -> str:
    normalized = " ".join(question.lower().split())
    raw = f"{user_id}|{item_id}|{normalized}|{mode}|{card_version}|{snapshot}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def record_event(
    db: Session,
    user_id: int,
    job_id: int | None,
    stage: str,
    status: str,
    *,
    input_version: str | None = None,
    output_path: str | None = None,
    error: str | None = None,
) -> TaskEvent:
    event = TaskEvent(
        user_id=user_id,
        job_id=job_id,
        stage=stage,
        status=status,
        input_version=input_version,
        output_path=output_path,
        error=error,
    )
    db.add(event)
    db.flush()
    return event


def active_job_count(db: Session, user_id: int | None = None) -> int:
    """运行中的任务数。用于全局与用户级并发保护。"""
    conditions = [ResearchJob.status.in_(["queued", "planning", "searching", "extracting", "verifying", "writing"])]
    if user_id is not None:
        conditions.append(ResearchJob.user_id == user_id)
    return db.execute(select(ResearchJob).where(*conditions)).scalars().all().__len__()


def assert_concurrency(db: Session, user: User) -> None:
    settings = get_settings()
    if user.is_admin:
        user_limit = settings.user_research_concurrency
    else:
        user_limit = settings.user_research_concurrency
    if active_job_count(db, user.id) >= user_limit:
        raise BudgetExceeded("你已有深研任务在执行，请等待完成后再试")
    if active_job_count(db) >= settings.global_research_concurrency:
        raise BudgetExceeded("当前深研任务已达并发上限，请稍后再试")


def create_job(
    db: Session,
    user: User,
    item: Item,
    question: str,
    mode: str,
    card: LearningCard | None,
    budget: dict | None,
) -> tuple[ResearchJob, bool]:
    """创建或复用深研任务。返回 (任务, 是否复用)。"""
    from airadar.api.quota import METRIC_RESEARCH, reserve
    from airadar.learning.service import resource_snapshot_version

    card_version = str(card.id) if card is not None else "0"
    snapshot = resource_snapshot_version(db, item.id)
    idempotency_key = build_idempotency_key(
        user.id, item.id, question, mode, card_version, snapshot
    )

    existing = db.execute(
        select(ResearchJob).where(ResearchJob.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.status in ("queued",) or existing.status in STAGES:
            return existing, True
        if existing.status == "succeeded":
            return existing, True

    settings = get_settings()
    effective_budget = {
        "max_pages": settings.budget_max_pages,
        "max_searches": settings.budget_max_searches,
        "max_tokens": settings.budget_max_tokens,
        "max_duration_seconds": settings.budget_max_duration_seconds,
    }
    if budget:
        effective_budget.update({k: v for k, v in budget.items() if k in effective_budget})

    assert_concurrency(db, user)
    reserve(db, user, METRIC_RESEARCH)

    job = ResearchJob(
        user_id=user.id,
        item_id=item.id,
        card_id=card.id if card is not None else None,
        question=question,
        mode=mode,
        status="queued",
        budget=effective_budget,
        provider="gpt-researcher",
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    record_event(db, user.id, job.id, "queued", "started")
    db.commit()
    return job, False


def cancel_job(db: Session, user: User, job: ResearchJob) -> dict:
    """协作式取消。任务在检查点停止。"""
    if job.status in TERMINAL_STATUSES:
        return {"cancelled": False, "detail": f"任务已处于终态: {job.status}"}
    job.status = "cancelled"
    job.error = "用户取消"
    record_event(db, user.id, job.id, job.status, "cancelled")
    db.commit()
    return {"cancelled": True, "detail": "任务已取消"}


def verify_citations(db: Session, report: ResearchReport) -> tuple[int, list[str]]:
    """校验报告引用是否都能映射到 Evidence。

    返回 (有效引用数, 未映射的 URL 列表)。
    """
    citations = (
        db.execute(
            select(ReportCitation).where(ReportCitation.report_id == report.id)
        )
        .scalars()
        .all()
    )
    valid_urls = {
        e.canonical_url
        for e in db.execute(
            select(Evidence).where(Evidence.job_id == report.job_id)
        ).scalars()
    }
    valid_urls |= {
        e.url
        for e in db.execute(
            select(Evidence).where(Evidence.job_id == report.job_id)
        ).scalars()
    }

    found = set(URL_PATTERN.findall(report.content_markdown or ""))
    unmapped = sorted(url for url in found if url not in valid_urls and url.rstrip("/") not in
                      {u.rstrip("/") for u in valid_urls})
    return len(citations), unmapped
