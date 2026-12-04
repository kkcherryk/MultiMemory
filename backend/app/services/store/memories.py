"""Save, read and retire memories. There is no delete: history must survive."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Memory
from app.schemas.ingestion import ExtractedFact
from app.schemas.store import IN_SERVICE, MemoryFilter, MemoryStatus
from app.services.store.errors import RecordNotFoundError


def memory_text(fact: ExtractedFact) -> str:
    """What we embed: the fact itself, because raw_text may hold several facts."""
    negation = "not " if fact.negated else ""
    text = f"{fact.subject_name} {negation}{fact.predicate.replace('_', ' ')} {fact.object_value}"
    if fact.context:
        pairs = ", ".join(f"{key}: {value}" for key, value in sorted(fact.context.items()))
        text += f" ({pairs})"
    return text


def valid_range(fact: ExtractedFact) -> tuple[datetime, datetime]:
    """The earliest and latest moment at which the fact may have begun."""
    if fact.event_time is None:
        ends = stated_end(fact)
        if ends is not None and ends <= fact.observed_at and fact.end_time is not None:
            # "Until April she lived in Jaipur", written in September: true in April at least.
            # When it began is unknown, so nothing earlier is claimed.
            return fact.end_time.start, fact.end_time.start
        return fact.observed_at, fact.observed_at
    start, latest = fact.event_time.start, fact.event_time.end
    # "This month" ends later, but what is already written down has already happened.
    if start <= fact.observed_at:
        latest = min(latest, fact.observed_at)
    return start, latest


def stated_end(fact: ExtractedFact) -> datetime | None:
    """ "Until Friday" means until Friday is over, so the end is the end of that period."""
    return fact.end_time.end if fact.end_time else None


async def save_memory(
    session: AsyncSession,
    fact: ExtractedFact,
    source_id: UUID,
    embedding: Sequence[float],
    *,
    memory_id: UUID | None = None,
) -> Memory:
    start, latest = valid_range(fact)
    memory = Memory(
        id=memory_id or uuid4(),
        workspace_id=fact.workspace_id,
        subject_entity_id=fact.subject_entity_id,
        predicate=fact.predicate,
        object_value=fact.object_value,
        object_entity_id=fact.object_entity_id,
        negated=fact.negated,
        raw_text=fact.raw_text,
        context=fact.context,
        valid_from=start,
        valid_from_latest=latest,
        valid_from_precision=fact.event_time.precision if fact.event_time else None,
        valid_from_basis="stated" if fact.event_time else "assumed",
        observed_at=fact.observed_at,
        valid_to=stated_end(fact),
        source_id=source_id,
        confidence=fact.confidence,
        embedding=list(embedding),
    )
    session.add(memory)
    await session.flush()
    await session.refresh(memory)  # loads the values that the database filled in
    return memory


async def get_memory(
    session: AsyncSession, workspace_id: UUID, memory_id: UUID, *, lock: bool = False
) -> Memory:
    query = select(Memory).where(Memory.workspace_id == workspace_id, Memory.id == memory_id)
    if lock:  # wait for other writers, then read the latest values instead of cached ones
        query = query.with_for_update().execution_options(populate_existing=True)
    memory: Memory | None = await session.scalar(query)
    if memory is None:
        raise RecordNotFoundError("memory not found")
    return memory


async def list_memories(
    session: AsyncSession, workspace_id: UUID, wanted: MemoryFilter | None = None
) -> tuple[list[Memory], int]:
    """One page, newest first, and how many match in total."""
    wanted = wanted or MemoryFilter()
    rules = [Memory.workspace_id == workspace_id]
    if wanted.subject_entity_id:
        rules.append(Memory.subject_entity_id == wanted.subject_entity_id)
    if wanted.predicate:
        rules.append(Memory.predicate == wanted.predicate)
    if wanted.status:
        rules.append(Memory.status == wanted.status)
    if wanted.source_id:
        rules.append(Memory.source_id == wanted.source_id)
    total = await session.scalar(select(func.count()).select_from(Memory).where(*rules))
    page = (
        select(Memory)
        .where(*rules)
        # The id breaks ties, so no row is shown twice or skipped between pages.
        .order_by(Memory.recorded_at.desc(), Memory.id)
        .limit(wanted.limit)
        .offset(wanted.offset)
    )
    return list(await session.scalars(page)), total or 0


async def set_status(
    session: AsyncSession,
    workspace_id: UUID,
    memory_id: UUID,
    status: MemoryStatus,
    *,
    valid_to: datetime | None = None,
) -> Memory:
    """`valid_to` is when the fact stopped being true. Only a historical memory has one."""
    if (status == "historical") != (valid_to is not None):
        raise ValueError("valid_to is required for historical, and only for historical")
    if valid_to is not None and valid_to.tzinfo is None:
        raise ValueError("valid_to needs a timezone")
    memory = await get_memory(session, workspace_id, memory_id, lock=True)
    if valid_to is not None and valid_to < memory.valid_from:
        raise ValueError("a memory cannot end before it began")
    memory.status = status
    memory.valid_to = valid_to
    if status in IN_SERVICE:
        memory.invalidated_at = None
    elif memory.invalidated_at is None:
        memory.invalidated_at = await session.scalar(select(func.clock_timestamp()))
    await session.flush()
    return memory
