"""The endpoints that use the LLM: facts in, questions answered."""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import (
    Metering,
    Shared,
    Workspace,
    WriteWorkspace,
    get_memory_service,
    get_query_service,
)
from app.schemas.api import IngestResponse
from app.schemas.ingestion import BatchResult, IngestRequest
from app.schemas.retrieval import QueryAnswer, QueryRequest
from app.services.extraction.batch import (
    BatchFormatError,
    Row,
    ingest_batch,
    parse_csv,
    parse_json,
)
from app.services.retrieval import cache
from app.services.retrieval.service import QueryService
from app.services.store.service import MemoryService

router = APIRouter(tags=["ingest and ask"])


async def read_rows(request: Request, limit: int) -> list[Row]:
    try:
        content = (await request.body()).decode("utf-8")
    except UnicodeDecodeError as error:
        raise BatchFormatError("the file must be UTF-8 text") from error
    is_csv = request.headers.get("content-type", "").lower().startswith("text/csv")
    rows = parse_csv(content) if is_csv else parse_json(content)
    if len(rows) > limit:
        raise BatchFormatError(f"too many events (limit {limit})")
    return rows


MAX_BATCH = 50  # each row needs an LLM call, and the caller is waiting
BATCH_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {"type": "array", "maxItems": MAX_BATCH, "items": {"type": "object"}},
                "example": [{"text": "Server A uses Python 3.12"}],
            },
            "text/csv": {
                "schema": {"type": "string"},
                "example": "text,source_type,source_name\nServer A uses Python 3.12,api,demo\n",
            },
        },
    }
}


@router.post("/ingest", status_code=201)
async def ingest(
    body: IngestRequest,
    workspace: WriteWorkspace,
    service: Annotated[MemoryService, Depends(get_memory_service)],
    meter: Metering,
) -> IngestResponse:
    """Reads the facts in a text and decides what each one does to what is already known."""
    async with meter(workspace, "ingests"):
        return IngestResponse(facts=await service.ingest(workspace, body))


@router.post("/ingest/batch", openapi_extra=BATCH_BODY)
async def batch(
    request: Request,
    workspace: WriteWorkspace,
    service: Annotated[MemoryService, Depends(get_memory_service)],
    meter: Metering,
) -> BatchResult:
    """Up to 50 events as JSON or CSV, in order. A bad row is reported and the others still run.
    For more, or to not wait, use /ingest/batch/background."""
    rows = await read_rows(request, MAX_BATCH)
    # Every row counts, also one that fails: it was read, and may have used the LLM.
    async with meter(workspace, "ingests", len(rows)):
        return await ingest_batch(service, workspace, rows)


@router.post("/query")
async def query(
    body: QueryRequest,
    workspace: Workspace,
    service: Annotated[QueryService, Depends(get_query_service)],
    meter: Metering,
    services: Shared,
) -> QueryAnswer:
    """Answers with citations. Changes no memory; counts toward the plan's questions.

    The same question is answered from a cache while nothing in the workspace changed."""
    answers = services.answers
    cache_key = None
    if answers.enabled:
        async with services.sessions() as session:
            state = await cache.fingerprint(session, workspace)
        cache_key = cache.key(workspace, state, body, time.time())
    async with meter(workspace, "queries"):  # a reused answer is still a question asked
        if cache_key and (known := answers.get(cache_key)) is not None:
            return known
        answer = await service.ask(workspace, body)
    if cache_key:
        answers.put(cache_key, answer)
    return answer
