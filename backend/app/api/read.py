"""Reading endpoints. None of them needs the LLM."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AfterValidator, AwareDatetime

from app.api.deps import Reader, Workspace
from app.schemas.api import (
    DecisionOut,
    EntityOut,
    EntityTimeline,
    Graph,
    ImpactOut,
    MemoryDetail,
    MemoryOut,
    Page,
    PredicateOut,
)
from app.schemas.ingestion import no_nul
from app.schemas.store import DecisionAction, MemoryFilter, MemoryStatus
from app.schemas.temporal import FactAt
from app.services import views
from app.services.dependencies.service import list_impacts
from app.services.extraction.predicates import list_predicates
from app.services.store.graph import list_decisions, list_memory_edges
from app.services.store.memories import get_memory, list_memories
from app.services.temporal.queries import as_of, timeline

router = APIRouter(tags=["read"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Search = Annotated[str | None, Query(max_length=200), AfterValidator(lambda v: v and no_nul(v))]


@router.get("/memories")
async def memories(
    session: Reader,
    workspace: Workspace,
    entity_id: UUID | None = None,
    predicate: Search = None,
    status: MemoryStatus | None = None,
    source_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[MemoryOut]:
    """Newest first. `status` is what is stored, `state` is what is true now."""
    wanted = MemoryFilter(
        subject_entity_id=entity_id,
        predicate=predicate,
        status=status,
        source_id=source_id,
        limit=limit,
        offset=offset,
    )
    rows, total = await list_memories(session, workspace, wanted)
    items = await views.memory_views(session, workspace, rows, datetime.now(UTC))
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/memories/{memory_id}")
async def memory(memory_id: UUID, session: Reader, workspace: Workspace) -> MemoryDetail:
    """One fact with its source, its place in the graph, and why it is as it is."""
    row = await get_memory(session, workspace, memory_id)
    [view] = await views.memory_views(session, workspace, [row], datetime.now(UTC))
    edges = await list_memory_edges(session, workspace, memory_id)
    decisions, _ = await list_decisions(session, workspace, memory_id=memory_id, limit=100)
    return MemoryDetail(
        memory=view,
        edges=[views.edge_view(edge) for edge in edges],
        decisions=await views.decision_views(session, workspace, decisions),
    )


@router.get("/entities")
async def entities(
    session: Reader,
    workspace: Workspace,
    search: Search = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[EntityOut]:
    rows, total = await views.list_entities(session, workspace, search, limit, offset)
    items = [EntityOut.model_validate(row) for row in rows]
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/entities/{entity_id}")
async def entity(entity_id: UUID, session: Reader, workspace: Workspace) -> EntityOut:
    return EntityOut.model_validate(await views.get_entity(session, workspace, entity_id))


@router.get("/entities/{entity_id}/now")
async def entity_now(entity_id: UUID, session: Reader, workspace: Workspace) -> list[FactAt]:
    """What is true about it now, worked out from the dates. A profile, built without an LLM."""
    await views.get_entity(session, workspace, entity_id)
    return await as_of(session, workspace, entity_id)


@router.get("/entities/{entity_id}/timeline")
async def entity_timeline(
    entity_id: UUID,
    session: Reader,
    workspace: Workspace,
    at: AwareDatetime | None = None,
    known_at: AwareDatetime | None = None,
    predicate: Search = None,
) -> EntityTimeline:
    """The whole history. `at` decides what counts as past, and `known_at` uses only what the
    system had learned by then."""
    row = await views.get_entity(session, workspace, entity_id)
    found = await timeline(
        session, workspace, entity_id, at, known_at=known_at, predicate=predicate
    )
    return EntityTimeline(entity=EntityOut.model_validate(row), timelines=found)


@router.get("/predicates")
async def predicates(session: Reader, workspace: Workspace) -> list[PredicateOut]:
    rows = await list_predicates(session, workspace)
    return [PredicateOut.model_validate(row) for row in rows]


@router.get("/decisions")
async def decisions(
    session: Reader,
    workspace: Workspace,
    memory_id: UUID | None = None,
    action: DecisionAction | None = None,
    method: Literal["rule", "llm", "human"] | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[DecisionOut]:
    """The audit log, newest first."""
    rows, total = await list_decisions(
        session,
        workspace,
        memory_id=memory_id,
        action=action,
        method=method,
        limit=limit,
        offset=offset,
    )
    items = await views.decision_views(session, workspace, rows)
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/impacts")
async def impacts(
    session: Reader,
    workspace: Workspace,
    at: AwareDatetime | None = None,
    entity_id: UUID | None = None,
) -> list[ImpactOut]:
    """Open alerts: what may suffer because something that it depends on was retired."""
    rows = await list_impacts(session, workspace, at=at, entity_id=entity_id)
    return await views.impact_views(session, workspace, rows)


@router.get("/graph")
async def graph(
    session: Reader,
    workspace: Workspace,
    entity_id: UUID | None = None,
    status: MemoryStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
) -> Graph:
    """The newest memories and everything that joins them. A browser could not draw thousands."""
    return await views.build_graph(
        session, workspace, datetime.now(UTC), entity_id=entity_id, status=status, limit=limit
    )
