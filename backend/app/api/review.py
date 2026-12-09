"""What a human can change: conflicts and trust. No LLM is needed."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter

from app.api.deps import AdminWorkspace, Reader, Shared, Workspace, WriteWorkspace
from app.api.read import Limit, Offset
from app.core.config import get_settings
from app.schemas.api import (
    ConflictOut,
    DecisionOut,
    FlagRequest,
    Page,
    ResolveRequest,
    SourceOut,
    TrustRequest,
)
from app.services import views
from app.services.resolution.human import flag, last_flag, list_conflicts, load_case, resolve
from app.services.store.graph import list_decisions
from app.services.store.memories import get_memory
from app.services.store.sources import list_sources, set_trust
from app.services.trust import refresh_after_trust

router = APIRouter(tags=["review"])


@router.get("/conflicts")
async def conflicts(
    session: Reader, workspace: Workspace, limit: Limit = 20, offset: Offset = 0
) -> Page[ConflictOut]:
    """Facts that the engine could not settle, oldest first."""
    rows, total = await list_conflicts(session, workspace, limit, offset)
    limits = get_settings().resolution
    now = datetime.now(UTC)
    items = []
    for row in rows:
        case = await load_case(session, workspace, row.id, limits)
        existing = [await get_memory(session, workspace, c.id) for c in case.decided]
        [memory, *others] = await views.memory_views(session, workspace, [row, *existing], now)
        decisions, _ = await list_decisions(session, workspace, memory_id=row.id, limit=100)
        why = next((d.explanation for d in decisions if d.new_memory_id == row.id), "")
        items.append(
            ConflictOut(
                memory=memory,
                existing=others,
                explanation=why,
                version=case.version,
                flagged=await last_flag(session, workspace, row.id) is not None,
            )
        )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/conflicts/{memory_id}/resolve")
async def resolve_conflict(
    memory_id: UUID, body: ResolveRequest, services: Shared, workspace: WriteWorkspace
) -> DecisionOut:
    """Answers: replace (it changed), correct (the old one was never true), older (the new text
    describes an earlier state), reject, keep_both, same. 409 if the facts changed meanwhile."""
    async with services.sessions.begin() as session:
        decision = await resolve(
            session,
            workspace,
            memory_id,
            body.answer,
            body.reason,
            body.version,
            get_settings().resolution,
            same_as=body.same_as,
        )
        [view] = await views.decision_views(session, workspace, [decision])
    return view


@router.post("/memories/{memory_id}/flag")
async def flag_memory(
    memory_id: UUID, body: FlagRequest, services: Shared, workspace: WriteWorkspace
) -> DecisionOut:
    """ "This is wrong": the fact goes to the conflicts inbox, where it can be rejected or
    restored. Nothing is deleted."""
    async with services.sessions.begin() as session:
        decision = await flag(session, workspace, memory_id, body.reason)
        [view] = await views.decision_views(session, workspace, [decision])
    return view


@router.get("/sources")
async def sources(session: Reader, workspace: Workspace) -> list[SourceOut]:
    return [SourceOut.model_validate(row) for row in await list_sources(session, workspace)]


@router.patch("/sources/{source_id}")
async def change_trust(
    source_id: UUID, body: TrustRequest, services: Shared, workspace: AdminWorkspace
) -> SourceOut:
    """Counts for new facts, ranking and alerts. Decisions of the past are not taken again."""
    async with services.sessions.begin() as session:
        source = await set_trust(session, workspace, source_id, body.trust_score)
        await refresh_after_trust(session, workspace, source_id)
        return SourceOut.model_validate(source)
