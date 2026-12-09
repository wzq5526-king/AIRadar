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

from sqlalchemy import select

from airadar.core.config import get_settings
from airadar.core.logging import configure_logging, get_logger
from airadar.research.service import record_event
from airadar.storage.db import session_scope
from airadar.storage.models import Item, ResearchJob

logger = get_logger("worker")

LEASE_SECONDS = 120
HEARTBEAT_SECONDS = 30
POLL_INTERVAL = 5


async def claim_job(worker_id: str) -> ResearchJob | None:
    """领取一个排队任务并设置租约。"""
    now = datetime.now(UTC)
    with session_scope() as db:
        job = db.execute(
            select(ResearchJob)
            .where(ResearchJob.status == "queued")
            .order_by(ResearchJob.id)
            .limit(1)
        ).scalar_one_or_none()
        if job is None:
            return None

        # 租约过期的任务可以重新领取
        if job.lease_expires_at is not None and job.lease_expires_at > now:
            return None

        job.status = "planning"
        job.lease_owner = worker_id
        job.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        job.heartbeat_at = now
        job.attempt += 1
        record_event(db, job.user_id, job.id, "planning", "started")
        db.flush()
        return job


async def run_job(job: ResearchJob, worker_id: str) -> None:
    """执行一个深研任务。"""
    settings = get_settings()
    logger.info("worker.job_started", job_id=job.id, user_id=job.user_id, attempt=job.attempt)

    try:
        from airadar.providers.research import get_research_provider

        provider = get_research_provider()
        request = __import__(
            "airadar.providers.contracts", fromlist=["ResearchRequest"]
        ).ResearchRequest(
            question=job.question,
            max_pages=job.budget.get("max_pages", settings.budget_max_pages),
            max_searches=job.budget.get("max_searches", settings.budget_max_searches),
            max_duration_seconds=job.budget.get(
                "max_duration_seconds", settings.budget_max_duration_seconds
            ),
        )
        handle = await provider.start(request)

        with session_scope() as db:
            current = db.get(ResearchJob, job.id)
            if current is not None:
                current.provider_job_id = handle.provider_job_id
                current.heartbeat_at = datetime.now(UTC)
                db.commit()

        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            status = await provider.get_status(handle)
            with session_scope() as db:
                current = db.get(ResearchJob, job.id)
                if current is None:
                    return
                current.heartbeat_at = datetime.now(UTC)
                current.lease_expires_at = datetime.now(UTC) + timedelta(
                    seconds=LEASE_SECONDS
                )
                if status.status in ("succeeded", "failed", "cancelled"):
                    current.status = status.status
                    current.error = status.error
                    current.lease_owner = None
                    current.lease_expires_at = None
                    record_event(db, current.user_id, current.id, current.status, status.status)
                    db.commit()
                    logger.info(
                        "worker.job_finished",
                        job_id=job.id,
                        status=status.status,
                    )
                    return
                db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker.job_failed", job_id=job.id, error=str(exc))
        with session_scope() as db:
            current = db.get(ResearchJob, job.id)
            if current is not None:
                current.status = "failed"
                current.error = str(exc)[:500]
                current.lease_owner = None
                current.lease_expires_at = None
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

    # 资讯同步与深研任务并行运行
    sync_task = asyncio.create_task(sync_trendradar_periodically(worker_id))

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
        with contextlib.suppress(asyncio.CancelledError):
            await sync_task

    logger.info("worker.stop", worker_id=worker_id)


if __name__ == "__main__":
    asyncio.run(main())
