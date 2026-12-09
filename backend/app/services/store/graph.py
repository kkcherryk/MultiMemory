"""Edges of the graph, and the log of decisions. M3 decides what to write here."""

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Memory, MemoryEdge
from app.schemas.store import MemoryEdgeType, NewDecision
from app.services.store.errors import RecordNotFoundError
from app.services.webhooks.events import queue_for_decision


async def link_memories(
    session: AsyncSession, workspace_id: UUID, start: UUID, end: UUID, edge_type: MemoryEdgeType
) -> bool:
    """Read it as a sentence: `start` supersedes `end`. False if the edge already existed."""
    created = await session.scalar(
        insert(MemoryEdge)
        .values(workspace_id=workspace_id, from_memory_id=start, to_memory_id=end, type=edge_type)
        .on_conflict_do_nothing()
        .returning(MemoryEdge.id)
    )
    return created is not None


async def list_memory_edges(
    session: AsyncSession, workspace_id: UUID, memory_id: UUID
) -> list[MemoryEdge]:
    """Edges in both directions."""
    query = select(MemoryEdge).where(
        MemoryEdge.workspace_id == workspace_id,
        or_(MemoryEdge.from_memory_id == memory_id, MemoryEdge.to_memory_id == memory_id),
    )
    return list(await session.scalars(query.order_by(MemoryEdge.created_at, MemoryEdge.id)))


async def record_decision(session: AsyncSession, workspace_id: UUID, new: NewDecision) -> Decision:
    """Decisions are only ever added, so there is no update or delete here."""
    needed = {new.new_memory_id, *new.candidate_memory_ids}
    found = await session.scalar(
        select(func.count())
        .select_from(Memory)
        .where(Memory.workspace_id == workspace_id, Memory.id.in_(needed))
    )
    if found != len(needed):
        raise RecordNotFoundError("a memory in this decision was not found")
    decision = Decision(workspace_id=workspace_id, **new.model_dump())
    session.add(decision)
    await session.flush()
    await session.refresh(decision)
    # Webhook events go into the same transaction: sent only if this decision is saved.
    await queue_for_decision(session, decision)
    return decision


async def list_decisions(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    memory_id: UUID | None = None,
    action: str | None = None,
    method: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Decision], int]:
    """Newest first. With memory_id, those where it was the new fact or a candidate."""
    rules = [Decision.workspace_id == workspace_id]
    if memory_id:
        rules.append(
            or_(
                Decision.new_memory_id == memory_id,
                Decision.candidate_memory_ids.contains([memory_id]),
            )
        )
    if action:
        rules.append(Decision.action == action)
    if method:
        rules.append(Decision.method == method)
    total = await session.scalar(select(func.count()).select_from(Decision).where(*rules))
    page = (
        select(Decision)
        .where(*rules)
        .order_by(Decision.created_at.desc(), Decision.id)
        .limit(limit)
        .offset(offset)
    )
    return list(await session.scalars(page)), total or 0
