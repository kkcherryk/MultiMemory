"""Work that runs in the background: send it, get a job id at once, and ask how it went later."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.ask import BATCH_BODY, read_rows
from app.api.deps import Shared, Who, Workspace, get_write_workspace
from app.models.job import Job
from app.schemas.jobs import JobOut
from app.services import jobs
from app.services.auth.secrets import utc_now
from app.services.billing.usage import check
from app.services.store.errors import RecordNotFoundError

router = APIRouter(tags=["jobs"])
MAX_BACKGROUND = 1_000  # a 1 MB body holds about this many short texts


def _out(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        attempts=job.attempts,
        rows=len(job.payload.get("rows", [])),
        result=job.result,
        error=job.error,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


@router.post(
    "/ingest/batch/background",
    status_code=202,
    openapi_extra=BATCH_BODY,
    dependencies=[Depends(get_write_workspace)],
)
async def batch_in_background(request: Request, caller: Who, services: Shared) -> JobOut:
    """Up to 1,000 events, taught by the worker in file order. Answers at once with a job id;
    GET /jobs/{id} says how it went. The plan is checked now and again when the job runs."""
    rows = await read_rows(request, MAX_BACKGROUND)
    async with services.sessions.begin() as session:
        await check(session, caller.workspace_id, "ingests", len(rows), utc_now())
        job = await jobs.enqueue_batch(session, caller.workspace_id, caller.user_id, rows)
        return _out(job)


@router.get("/jobs")
async def recent_jobs(workspace: Workspace, services: Shared) -> list[JobOut]:
    """The 20 newest jobs of this workspace."""
    async with services.sessions() as session:
        return [_out(job) for job in await jobs.recent(session, workspace)]


@router.get("/jobs/{job_id}")
async def job(job_id: UUID, workspace: Workspace, services: Shared) -> JobOut:
    async with services.sessions() as session:
        found = await jobs.get(session, workspace, job_id)
    if found is None:
        raise RecordNotFoundError("No such job in this workspace.")
    return _out(found)
