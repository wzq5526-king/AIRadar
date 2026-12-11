"""深研任务接口。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from airadar.api.deps import db_session, get_current_user, verify_csrf
from airadar.api.schemas import (
    CitationOut,
    CreateResearchOut,
    CreateResearchRequest,
    ReportOut,
    ResearchJobDetailOut,
    ResearchJobOut,
    TaskEventOut,
)
from airadar.core.config import get_settings
from airadar.core.errors import ItemNotFound, ResourceNotFound
from airadar.research.service import cancel_job, create_job, retry_job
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

router = APIRouter(tags=["research"])


def _job_out(job: ResearchJob) -> ResearchJobOut:
    return ResearchJobOut(
        id=job.id,
        item_id=job.item_id,
        question=job.question,
        mode=job.mode,
        status=job.status,
        error=job.error,
        progress=job.progress,
        current_stage=job.current_stage,
        model_config_id=job.model_config_id,
        model_config_version=job.model_config_version,
        research_model=job.research_model,
        upstream_cancel_status=job.upstream_cancel_status,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.post("/items/{item_id}/research", response_model=CreateResearchOut)
def create_research(
    item_id: int,
    payload: CreateResearchRequest,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> CreateResearchOut:
    item = db.get(Item, item_id)
    if item is None:
        raise ItemNotFound("资讯不存在")

    card = None
    question = (payload.question or "").strip()
    if payload.learning_card_id is not None:
        card = db.get(LearningCard, payload.learning_card_id)
        if card is None or card.user_id != user.id:
            raise ResourceNotFound("学习卡不存在")
        if not question:
            questions = list(card.recommended_questions or [])
            question = questions[0] if questions else f"如何学习和使用：{item.title}"
    if not question:
        question = f"如何学习和使用：{item.title}"

    job, reused = create_job(
        db, user, item, question, payload.mode, card, payload.budget
    )
    return CreateResearchOut(job=_job_out(job), reused=reused)


@router.get("/research-jobs/{job_id}", response_model=ResearchJobDetailOut)
def get_research_job(
    job_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> ResearchJobDetailOut:
    job = db.get(ResearchJob, job_id)
    if job is None or job.user_id != user.id:
        raise ResourceNotFound("任务不存在")
    events = (
        db.execute(
            select(TaskEvent)
            .where(TaskEvent.job_id == job_id)
            .order_by(TaskEvent.id)
        )
        .scalars()
        .all()
    )
    return ResearchJobDetailOut(
        job=_job_out(job),
        events=[
            TaskEventOut(
                stage=e.stage, status=e.status, error=e.error, created_at=e.created_at
            )
            for e in events
        ],
    )


@router.post("/research-jobs/{job_id}/retry", response_model=CreateResearchOut)
def retry_research(
    job_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> CreateResearchOut:
    job = db.get(ResearchJob, job_id)
    if job is None or job.user_id != user.id:
        raise ResourceNotFound("任务不存在")
    retried = retry_job(db, user, job)
    return CreateResearchOut(job=_job_out(retried), reused=False)


@router.post("/research-jobs/{job_id}/cancel")
async def cancel_research(
    job_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
    _: None = Depends(verify_csrf),
) -> dict:
    job = db.get(ResearchJob, job_id)
    if job is None or job.user_id != user.id:
        raise ResourceNotFound("任务不存在")
    return await cancel_job(db, user, job)


@router.get("/research-jobs/{job_id}/report", response_model=ReportOut)
def get_report(
    job_id: int,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> ReportOut:
    job = db.get(ResearchJob, job_id)
    if job is None or job.user_id != user.id:
        raise ResourceNotFound("任务不存在")

    report = db.execute(
        select(ResearchReport).where(ResearchReport.job_id == job_id).order_by(ResearchReport.id.desc())
    ).scalars().first()
    if report is None:
        raise ResourceNotFound("报告尚未生成")

    citations = (
        db.execute(
            select(ReportCitation).where(ReportCitation.report_id == report.id)
        )
        .scalars()
        .all()
    )
    evidence_by_id = {
        e.id: e
        for e in db.execute(
            select(Evidence).where(Evidence.id.in_([c.evidence_id for c in citations] or [0]))
        ).scalars()
    }

    return ReportOut(
        id=report.id,
        job_id=report.job_id,
        content_markdown=report.content_markdown,
        status=report.status,
        citations=[
            CitationOut(
                evidence_id=c.evidence_id,
                claim_text=c.claim_text,
                url=evidence_by_id[c.evidence_id].url if c.evidence_id in evidence_by_id else "",
                title=evidence_by_id[c.evidence_id].title if c.evidence_id in evidence_by_id else "",
                quote=evidence_by_id[c.evidence_id].quote if c.evidence_id in evidence_by_id else None,
                source_type=(
                    evidence_by_id[c.evidence_id].source_type
                    if c.evidence_id in evidence_by_id
                    else "unknown"
                ),
            )
            for c in citations
        ],
        created_at=report.created_at,
        pdf_url=_attachment_url(report, "pdf"),
        docx_url=_attachment_url(report, "docx"),
    )


def _attachment_url(report: ResearchReport, kind: str) -> str | None:
    """生成附件下载地址；文件缺失时返回 None。

    这里只按 kind 取库里存的路径，不接受用户传入的文件名，
    避免目录穿越。
    """
    stored = report.pdf_path if kind == "pdf" else report.docx_path
    if not stored:
        return None
    base = Path(get_settings().report_dir).resolve()
    target = (base / stored).resolve()
    # 双保险：路径必须仍在报告目录内，且文件确实存在
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return f"/api/v1/research-jobs/{report.job_id}/report/{kind}"


@router.get("/research-jobs/{job_id}/report/{kind}")
def download_report_attachment(
    job_id: int,
    kind: str,
    db: Session = Depends(db_session),
    user: User = Depends(get_current_user),
) -> FileResponse:
    """下载深研报告的 PDF / DOCX。

    只允许下载自己的任务产物；文件名由库中记录决定，
    不接受用户传入路径。
    """
    if kind not in ("pdf", "docx"):
        raise ResourceNotFound("不支持的文件类型")

    job = db.get(ResearchJob, job_id)
    if job is None or job.user_id != user.id:
        raise ResourceNotFound("任务不存在")

    report = db.execute(
        select(ResearchReport)
        .where(ResearchReport.job_id == job_id)
        .order_by(ResearchReport.id.desc())
    ).scalars().first()
    if report is None:
        raise ResourceNotFound("报告尚未生成")

    stored = report.pdf_path if kind == "pdf" else report.docx_path
    if not stored:
        raise ResourceNotFound("该报告没有可下载的附件")

    base = Path(get_settings().report_dir).resolve()
    target = (base / stored).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise ResourceNotFound("附件文件不存在")

    media = "application/pdf" if kind == "pdf" else (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return FileResponse(
        path=target,
        media_type=media,
        filename=f"research-job-{job_id}.{kind}",
    )
