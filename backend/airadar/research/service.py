"""深研任务编排与状态机。

状态：
QUEUED → PLANNING → SEARCHING → EXTRACTING → VERIFYING → WRITING → SUCCEEDED
   │         │          │            │            │          └→ FAILED
   └─────────┴──────────┴────────────┴────────────┴──────────→ CANCELLED
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.core.config import get_settings
from airadar.core.errors import BudgetExceeded
from airadar.core.logging import get_logger
from airadar.providers.contracts import ResearchHandle, ResearchStatus
from airadar.providers.research import get_research_provider
from airadar.providers.search import canonicalize_url
from airadar.storage.models import (
    Evidence,
    Item,
    LearningCard,
    ReportCitation,
    ResearchJob,
    ResearchReport,
    TaskEvent,
    User,
)

logger = get_logger("research")

STAGES = ["planning", "searching", "extracting", "verifying", "writing"]
TERMINAL_STATUSES = {"succeeded", "partial", "incomplete", "failed", "cancelled"}
URL_PATTERN = re.compile(r"https?://[^\s\)\]\"'<>]+")


def build_idempotency_key(
    user_id: int,
    item_id: int,
    question: str,
    mode: str,
    card_version: str,
    snapshot: str,
    *,
    config_id: int = 0,
    config_version: int = 0,
) -> str:
    normalized = " ".join(question.lower().split())
    raw = (
        f"{user_id}|{item_id}|{normalized}|{mode}|{card_version}|{snapshot}|"
        f"{config_id}|{config_version}"
    )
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
    from airadar.providers.model_config import resolve_model_config

    config = resolve_model_config(db)
    card_version = str(card.id) if card is not None else "0"
    snapshot = resource_snapshot_version(db, item.id)
    idempotency_key = build_idempotency_key(
        user.id,
        item.id,
        question,
        mode,
        card_version,
        snapshot,
        config_id=config.id,
        config_version=config.config_version,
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
        model_config_id=config.id,
        model_config_version=config.config_version,
        research_model=config.research_model,
        current_stage="queued",
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    record_event(db, user.id, job.id, "queued", "started")
    db.commit()
    return job, False


def retry_job(db: Session, user: User, job: ResearchJob) -> ResearchJob:
    """失败任务原地重试，并重新解析当前有效默认配置。"""
    from airadar.api.quota import METRIC_RESEARCH, reserve
    from airadar.core.errors import ConflictError
    from airadar.learning.service import resource_snapshot_version
    from airadar.providers.model_config import resolve_model_config

    if job.status not in {"failed", "partial", "incomplete", "cancelled"}:
        raise ConflictError("只有失败、不完整或已取消的任务可以重试")
    config = resolve_model_config(db)
    assert_concurrency(db, user)
    reserve(db, user, METRIC_RESEARCH)
    snapshot = resource_snapshot_version(db, job.item_id)
    job.idempotency_key = build_idempotency_key(
        user.id,
        job.item_id,
        job.question,
        job.mode,
        str(job.card_id or 0),
        snapshot,
        config_id=config.id,
        config_version=config.config_version,
    )
    job.model_config_id = config.id
    job.model_config_version = config.config_version
    job.research_model = config.research_model
    job.status = "queued"
    job.current_stage = "queued"
    job.progress = 0.0
    job.error = None
    job.provider_job_id = None
    job.upstream_cancel_status = None
    job.lease_owner = None
    job.lease_expires_at = None
    job.heartbeat_at = None
    record_event(db, user.id, job.id, "queued", "retry", input_version=str(config.config_version))
    db.commit()
    db.refresh(job)
    return job


async def cancel_job(db: Session, user: User, job: ResearchJob) -> dict:
    """本地取消并尽力取消上游；上游不可取消的状态必须可见。"""
    if job.status in TERMINAL_STATUSES:
        return {"cancelled": False, "detail": f"任务已处于终态: {job.status}"}
    detail = "任务已取消"
    if job.provider_job_id:
        provider = get_research_provider()
        result = await provider.cancel(ResearchHandle(provider_job_id=job.provider_job_id))
        job.upstream_cancel_status = (
            "unsupported" if result.upstream_not_cancellable else "cancelled" if result.cancelled else "failed"
        )
        if result.detail:
            detail = result.detail
    else:
        job.upstream_cancel_status = "not_started"
    job.status = "cancelled"
    job.current_stage = "cancelled"
    job.error = "用户取消"
    record_event(db, user.id, job.id, "cancelled", "cancelled", error=detail)
    db.commit()
    return {"cancelled": True, "detail": detail}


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


def persist_research_result(
    db: Session,
    job: ResearchJob,
    result: ResearchStatus,
    attachments: dict[str, str] | None = None,
) -> ResearchReport:
    """持久化报告、证据与引用映射；证据不闭环时不得标记完整成功。

    attachments 是已归档附件的相对路径映射（kind → 相对 report_dir 的路径），
    由调用方在事务外完成下载后传入，避免网络 IO 占用数据库事务。
    """
    settings = get_settings()
    markdown = (result.report or "").strip()
    report_dir = Path(settings.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"research-job-{job.id}.md"
    report_path.write_text(markdown, encoding="utf-8")

    evidence_dir = Path(settings.evidence_dir) / f"job-{job.id}"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence_by_url: dict[str, Evidence] = {}
    limitations: list[str] = []
    for source in result.sources:
        if urlparse(source.url).scheme not in {"http", "https"}:
            limitations.append(f"已忽略无效来源地址：{source.title}")
            continue
        canonical = canonicalize_url(source.url)
        content = source.content or source.snippet or ""
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        content_path = evidence_dir / f"{digest}.txt"
        content_path.write_text(content, encoding="utf-8")
        evidence = db.execute(
            select(Evidence).where(
                Evidence.job_id == job.id, Evidence.canonical_url == canonical
            )
        ).scalar_one_or_none()
        if evidence is None:
            evidence = Evidence(
                job_id=job.id,
                url=source.url,
                canonical_url=canonical,
                title=source.title or source.url,
                content_path=str(content_path),
                content_hash=digest,
                quote=source.snippet,
                source_type="web",
            )
            db.add(evidence)
            db.flush()
        else:
            evidence.title = source.title or evidence.title
            evidence.content_path = str(content_path)
            evidence.content_hash = digest
            evidence.quote = source.snippet
        evidence_by_url[canonical] = evidence
        evidence_by_url[canonical.rstrip("/")] = evidence
        evidence_by_url[source.url] = evidence
        evidence_by_url[source.url.rstrip("/")] = evidence

    report = db.execute(
        select(ResearchReport)
        .where(ResearchReport.job_id == job.id)
        .order_by(ResearchReport.id.desc())
    ).scalars().first()
    if report is None:
        report = ResearchReport(user_id=job.user_id, job_id=job.id, content_markdown=markdown)
        db.add(report)
        db.flush()
    old_citations = db.execute(
        select(ReportCitation).where(ReportCitation.report_id == report.id)
    ).scalars().all()
    for citation in old_citations:
        db.delete(citation)

    found_urls = set(URL_PATTERN.findall(markdown))
    unmapped: list[str] = []
    for url in sorted(found_urls):
        evidence = evidence_by_url.get(url) or evidence_by_url.get(url.rstrip("/"))
        if evidence is None:
            unmapped.append(url)
            continue
        claim = next(
            (line.strip() for line in markdown.splitlines() if url in line),
            f"引用来源：{evidence.title}",
        )
        db.add(
            ReportCitation(
                report_id=report.id,
                evidence_id=evidence.id,
                claim_text=claim[:2000],
                position={"url": url},
            )
        )
    db.flush()
    citation_count = db.execute(
        select(ReportCitation).where(ReportCitation.report_id == report.id)
    ).scalars().all().__len__()
    if unmapped:
        limitations.append(f"存在 {len(unmapped)} 个未映射到证据的外部 URL")
    if not evidence_by_url:
        limitations.append("上游未返回可验证来源")
    if evidence_by_url and not citation_count:
        limitations.append("报告正文没有可映射到来源证据的引用")
    complete = bool(markdown) and citation_count > 0 and not unmapped
    report.content_markdown = markdown
    report.status = "ready" if complete else "incomplete"
    # 附件路径随报告一起记录；没有可用附件时保持为空，
    # 前端据此决定是否显示下载按钮。
    if attachments:
        report.pdf_path = attachments.get("pdf") or report.pdf_path
        report.docx_path = attachments.get("docx") or report.docx_path
    report.outline = {
        "question": job.question,
        "scope": "围绕用户问题的异步研究",
        "report_path": str(report_path),
        "limitations": limitations,
        "unmapped_urls": unmapped,
    }
    job.status = "succeeded" if complete else "incomplete"
    job.current_stage = "completed" if complete else "verifying"
    job.progress = 1.0 if complete else max(job.progress, 0.9)
    job.error = None if complete else "；".join(limitations) or "报告或证据为空"
    job.lease_owner = None
    job.lease_expires_at = None
    record_event(
        db,
        job.user_id,
        job.id,
        "verifying",
        report.status,
        error=job.error,
        output_path=str(report_path),
    )
    db.flush()
    return report
