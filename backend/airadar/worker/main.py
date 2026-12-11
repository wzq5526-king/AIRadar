"""后台任务 Worker。

V1.0 单 Worker 模式：
- 领取排队的深研任务，使用租约 + 心跳实现崩溃恢复。
- 学习卡在 API 请求内同步生成（成本低、用户等待可接受）。
- 深研为异步长任务，由 Worker 执行。
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import or_, select

from airadar.core.config import get_settings
from airadar.core.logging import configure_logging, get_logger
from airadar.research.service import STAGES, persist_research_result, record_event
from airadar.storage.db import session_scope
from airadar.storage.models import Item, ResearchJob

logger = get_logger("worker")

LEASE_SECONDS = 120
HEARTBEAT_SECONDS = 30
POLL_INTERVAL = 5


async def _renew_lease(job_id: int, worker_id: str) -> None:
    """在长耗时上游调用期间持续续期租约。

    GPT Researcher 同步模式会阻塞数分钟，若期间不续期，
    租约过期的任务会被其它 worker 重复领取，造成重复计费。
    """
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            with session_scope() as db:
                current = db.get(ResearchJob, job_id)
                if current is None or current.lease_owner != worker_id:
                    return
                current.heartbeat_at = datetime.now(UTC)
                current.lease_expires_at = datetime.now(UTC) + timedelta(
                    seconds=LEASE_SECONDS
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker.lease_renew_failed", job_id=job_id, error=str(exc))
            return


async def claim_job(worker_id: str) -> ResearchJob | None:
    """领取一个排队任务并设置租约。"""
    now = datetime.now(UTC)
    with session_scope() as db:
        job = db.execute(
            select(ResearchJob)
            .where(
                or_(
                    ResearchJob.status == "queued",
                    (ResearchJob.status.in_(STAGES))
                    & (ResearchJob.lease_expires_at.is_not(None))
                    & (ResearchJob.lease_expires_at <= now),
                )
            )
            .order_by(ResearchJob.id)
            .limit(1)
        ).scalar_one_or_none()
        if job is None:
            return None

        # SQLite 返回 naive datetime；与会话过期校验保持一致，显式补齐 UTC。
        lease_expires_at = job.lease_expires_at
        if lease_expires_at is not None and lease_expires_at.tzinfo is None:
            lease_expires_at = lease_expires_at.replace(tzinfo=UTC)
        if lease_expires_at is not None and lease_expires_at > now:
            return None

        job.status = "planning"
        job.lease_owner = worker_id
        job.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        job.heartbeat_at = now
        job.attempt += 1
        record_event(db, job.user_id, job.id, "planning", "started")
        db.flush()
        return job


async def _archive_attachments(
    attachments: list, job_id: int
) -> dict[str, str]:
    """下载并归档深研的 PDF / DOCX，返回 kind → 相对路径 的映射。

    相对路径存库，展示时再拼上报告目录，前端拿不到服务器绝对路径。
    下载失败不影响任务本身——Markdown 正文才是主产物。
    """
    if not attachments:
        return {}
    from airadar.research.attachments import download_attachments

    try:
        saved = await download_attachments(attachments, job_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker.attachment_download_failed", error=str(exc)[:150])
        return {}

    settings = get_settings()
    base = Path(settings.report_dir)
    mapping: dict[str, str] = {}
    for item in saved:
        try:
            mapping[item.kind] = str(item.path.relative_to(base))
        except ValueError:
            # 不在报告目录内的文件只记绝对路径
            mapping[item.kind] = str(item.path)
    return mapping


async def run_job(job: ResearchJob, worker_id: str) -> None:
    """执行深研并持久化报告、证据和引用；运行中任务不切换模型配置。"""
    from airadar.api.quota import METRIC_RESEARCH, commit_usage, release
    from airadar.providers.contracts import ResearchRequest
    from airadar.providers.model_config import resolve_model_config
    from airadar.providers.research import get_research_provider
    from airadar.storage.models import User

    settings = get_settings()
    logger.info("worker.job_started", job_id=job.id, user_id=job.user_id, attempt=job.attempt)
    billable_started = False

    try:
        with session_scope() as db:
            config = resolve_model_config(
                db, config_id=job.model_config_id, config_version=job.model_config_version
            )
            model_config = {
                "provider_type": config.provider_type,
                "base_url": config.base_url,
                "api_key": config.api_key,
                "research_model": config.research_model,
                "config_id": config.id,
                "config_version": config.config_version,
            }
        provider = get_research_provider()
        request = ResearchRequest(
            question=job.question,
            mode=job.mode,
            max_pages=job.budget.get("max_pages", settings.budget_max_pages),
            max_searches=job.budget.get("max_searches", settings.budget_max_searches),
            max_duration_seconds=job.budget.get(
                "max_duration_seconds", settings.budget_max_duration_seconds
            ),
            context={"model_config": model_config},
        )
        # 上游同步调用可能阻塞数分钟，期间用后台任务续期租约，
        # 避免任务被其它 worker 重复领取而重复计费。
        lease_task = asyncio.create_task(_renew_lease(job.id, worker_id))
        try:
            handle = await provider.start(request)
        finally:
            lease_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await lease_task
        billable_started = True
        with session_scope() as db:
            current = db.get(ResearchJob, job.id)
            if current is not None:
                current.provider_job_id = handle.provider_job_id
                current.heartbeat_at = datetime.now(UTC)
                user = db.get(User, current.user_id)
                if user is not None:
                    commit_usage(db, user, METRIC_RESEARCH)
                db.commit()

        while True:
            status = await provider.get_status(handle)
            with session_scope() as db:
                current = db.get(ResearchJob, job.id)
                if current is None or current.status == "cancelled":
                    return
                current.heartbeat_at = datetime.now(UTC)
                current.lease_expires_at = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
                current.progress = status.progress
                if status.stage:
                    if current.current_stage != status.stage:
                        record_event(db, current.user_id, current.id, status.stage, "running")
                    current.current_stage = status.stage
                    if status.stage in STAGES:
                        current.status = status.stage
                if status.status == "succeeded":
                    # 附件下载放在事务外：网络 IO 不该占用数据库事务，
                    # 单个附件失败也不影响 Markdown 正文落库。
                    attachment_paths = await _archive_attachments(status.attachments, job.id)
                    persist_research_result(db, current, status, attachment_paths)
                    db.commit()
                    logger.info("worker.job_finished", job_id=job.id, status=current.status)
                    return
                if status.status in ("failed", "cancelled"):
                    current.status = status.status
                    current.current_stage = status.status
                    current.error = status.error
                    current.lease_owner = None
                    current.lease_expires_at = None
                    record_event(db, current.user_id, current.id, current.status, status.status)
                    db.commit()
                    logger.info("worker.job_finished", job_id=job.id, status=status.status)
                    return
                db.commit()
            await asyncio.sleep(HEARTBEAT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker.job_failed", job_id=job.id, error=str(exc))
        with session_scope() as db:
            current = db.get(ResearchJob, job.id)
            if current is not None:
                current.status = "failed"
                current.current_stage = "failed"
                current.error = str(exc)[:500]
                current.lease_owner = None
                current.lease_expires_at = None
                user = db.get(User, current.user_id)
                if user is not None:
                    if billable_started:
                        commit_usage(db, user, METRIC_RESEARCH)
                    else:
                        release(db, user, METRIC_RESEARCH)
                record_event(db, current.user_id, current.id, "failed", "failed", error=str(exc)[:500])
                db.commit()


async def sync_trendradar_periodically(worker_id: str, interval_seconds: int = 900) -> None:
    """定期从 TrendRadar 投影资讯。

    采集是全局共享的，任何一个用户触发都会更新同一份 items 表。
    投影完成后异步补齐英文标题的中文翻译。
    """
    from pathlib import Path

    from airadar.resources.trendradar import sync_items, translate_items_async

    settings = get_settings()
    trendradar_dir = Path(settings.trendradar_output_dir)
    last_sync = 0.0

    while True:
        now = datetime.now(UTC).timestamp()
        if now - last_sync >= interval_seconds:
            last_sync = now
            try:
                with session_scope() as db:
                    result = sync_items(db, trendradar_dir, days=3)
                    if result.get("need_translate"):
                        await translate_items_async(db, list(db.execute(select(Item)).scalars()))
            except Exception as exc:  # noqa: BLE001
                logger.warning("worker.trendradar_sync_failed", error=str(exc))
        await asyncio.sleep(60)


async def sync_dynamic_tracking_periodically() -> None:
    """消费数据库中的实体规则与信源；不同任务独立记录失败和空结果。"""
    from airadar.providers.search import get_search_provider
    from airadar.resources.tracking import (
        ensure_seed_tracking,
        run_due_sources,
        run_due_watch_rules,
    )

    with session_scope() as db:
        ensure_seed_tracking(db)
    while True:
        try:
            await run_due_sources(session_scope)
            await run_due_watch_rules(session_scope, get_search_provider())
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker.dynamic_tracking_failed", error=str(exc))
        await asyncio.sleep(60)


async def main() -> None:
    configure_logging("INFO")
    settings = get_settings()
    worker_id = f"worker-{id(asyncio.current_task())}"

    logger.info(
        "worker.start",
        worker_id=worker_id,
        concurrency=settings.global_research_concurrency,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    # 资讯同步、数据库动态追踪与深研任务并行运行
    sync_task = asyncio.create_task(sync_trendradar_periodically(worker_id))
    tracking_task = asyncio.create_task(sync_dynamic_tracking_periodically())

    try:
        while not stop_event.is_set():
            job = await claim_job(worker_id)
            if job is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL)
                continue
            await run_job(job, worker_id)
    finally:
        sync_task.cancel()
        tracking_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sync_task
        with contextlib.suppress(asyncio.CancelledError):
            await tracking_task

    logger.info("worker.stop", worker_id=worker_id)


if __name__ == "__main__":
    asyncio.run(main())
