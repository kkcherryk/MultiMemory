"""The background job queue: saving jobs, claiming them, and running them.

A worker claims a job by setting a lease (run_after = now + LEASE). If the worker dies, the lease
runs out and another worker takes the job again. So a job runs at least once, maybe twice. For a
batch that is safe: a text taught a second time is found to be a duplicate and merged, not stored
twice (Module 3).
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.job import Job
from app.schemas.ingestion import IngestRequest
from app.services.auth.secrets import utc_now
from app.services.billing.usage import PlanLimitError, metered
from app.services.extraction.batch import Ingester, Row, ingest_batch
from app.services.llm.provider import LLMConfigError

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=15)  # a batch of 50 texts with a slow LLM fits easily
MAX_ATTEMPTS = 3
RETRY_AFTER = [timedelta(minutes=1), timedelta(minutes=5)]


def rows_to_payload(rows: list[Row]) -> dict[str, Any]:
    return {
        "rows": [
            {"invalid": row} if isinstance(row, str) else row.model_dump(mode="json")
            for row in rows
        ]
    }


def rows_from_payload(payload: dict[str, Any]) -> list[Row]:
    return [
        str(item["invalid"]) if "invalid" in item else IngestRequest.model_validate(item)
        for item in payload["rows"]
    ]


async def enqueue_batch(
    session: AsyncSession, workspace_id: UUID, user_id: UUID | None, rows: list[Row]
) -> Job:
    job = Job(
        workspace_id=workspace_id,
        kind="ingest_batch",
        payload=rows_to_payload(rows),
        created_by=user_id,
    )
    session.add(job)
    await session.flush()
    await session.refresh(job)
    return job


async def get(session: AsyncSession, workspace_id: UUID, job_id: UUID) -> Job | None:
    job = await session.get(Job, job_id)
    return job if job is not None and job.workspace_id == workspace_id else None


async def recent(session: AsyncSession, workspace_id: UUID, limit: int = 20) -> list[Job]:
    rows = await session.scalars(
        select(Job)
        .where(Job.workspace_id == workspace_id)
        .order_by(Job.created_at.desc())
        .limit(limit)
    )
    return list(rows)


async def claim(sessions: async_sessionmaker[AsyncSession], now: datetime) -> Job | None:
    """Takes the oldest due job, or one whose worker stopped answering."""
    async with sessions.begin() as session:
        job = await session.scalar(
            select(Job)
            .where(
                or_(Job.status == "queued", Job.status == "running"),
                Job.run_after <= now,
            )
            .order_by(Job.run_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.run_after = now + LEASE
        return job


async def _finish(
    sessions: async_sessionmaker[AsyncSession],
    job_id: UUID,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    retry_at: datetime | None = None,
) -> None:
    async with sessions.begin() as session:
        job = await session.get(Job, job_id)
        if job is None:
            return
        if retry_at is not None:
            job.status, job.run_after, job.error = "queued", retry_at, error
            return
        job.status = "failed" if error else "done"
        job.result, job.error, job.finished_at = result, error, utc_now()


async def run(
    sessions: async_sessionmaker[AsyncSession], ingester: Ingester, job: Job, now: datetime
) -> None:
    if job.attempts > MAX_ATTEMPTS:  # its worker died every time
        await _finish(sessions, job.id, error="The job failed 3 times. Try again later.")
        return
    try:
        rows = rows_from_payload(job.payload)
        async with metered(sessions, job.workspace_id, "ingests", len(rows), now):
            outcome = await ingest_batch(ingester, job.workspace_id, rows)
    except (PlanLimitError, LLMConfigError) as error:
        await _finish(sessions, job.id, error=str(error))  # trying again will not help
    except Exception as error:  # the database or the LLM failed for the whole batch
        logger.warning("Job %s failed: %s", job.id, type(error).__name__)
        if job.attempts >= MAX_ATTEMPTS:
            await _finish(sessions, job.id, error="The job failed 3 times. Try again later.")
        else:
            wait = RETRY_AFTER[min(job.attempts, len(RETRY_AFTER)) - 1]
            await _finish(sessions, job.id, error="Failed; trying again.", retry_at=now + wait)
    else:
        await _finish(sessions, job.id, result=outcome.model_dump(mode="json"))


async def run_due(sessions: async_sessionmaker[AsyncSession], ingester: Ingester) -> int:
    """Runs jobs until none is due. Returns how many ran."""
    count = 0
    while (job := await claim(sessions, utc_now())) is not None:
        await run(sessions, ingester, job, utc_now())
        count += 1
    return count


async def run_forever(
    sessions: async_sessionmaker[AsyncSession], ingester: Ingester, every: float = 2.0
) -> None:
    while True:
        try:
            await run_due(sessions, ingester)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # the database may be down for a moment
            logger.warning("Job round failed: %s", type(error).__name__)
        await asyncio.sleep(every)
