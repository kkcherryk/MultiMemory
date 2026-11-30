"""Answers questions about time from the database.

"Now" is decided by the dates of a fact, never by status = 'active': a plan for next month already
ends today's fact, but until then today's fact is still true.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Entity, Memory, MemoryEdge, MemoryVersion, Predicate, Source
from app.schemas.temporal import FactAt, FactState, Timeline
from app.services.dependencies.logic import end_facts, retirements
from app.services.resolution.compare import OPPOSITES, root, same_context
from app.services.store.errors import RecordNotFoundError
from app.services.temporal.logic import facts_at, timelines

SHOWN = ("active", "historical", "disputed")


async def as_of(
    session: AsyncSession,
    workspace_id: UUID,
    entity_id: UUID,
    at: datetime | None = None,
    *,
    known_at: datetime | None = None,
    predicate: str | None = None,
    context: dict[str, str] | None = None,
) -> list[FactAt]:
    """What was true at `at`, using only what the system believed at `known_at`."""
    at = check_time(at) or datetime.now(UTC)
    facts = await load_facts(session, workspace_id, entity_id, check_time(known_at), predicate)
    return facts_at([f for f in facts if in_context(f, context)], at)


async def timeline(
    session: AsyncSession,
    workspace_id: UUID,
    entity_id: UUID,
    at: datetime | None = None,
    *,
    known_at: datetime | None = None,
    predicate: str | None = None,
    context: dict[str, str] | None = None,
) -> list[Timeline]:
    """The full history. `at` only decides what counts as past, present and future."""
    at = check_time(at) or datetime.now(UTC)
    facts = await load_facts(session, workspace_id, entity_id, check_time(known_at), predicate)
    return timelines([f for f in facts if in_context(f, context)], at)


def check_time(moment: datetime | None) -> datetime | None:
    if moment is not None and moment.tzinfo is None:
        raise ValueError("a time needs a timezone")
    return moment


def in_context(fact: FactState, context: dict[str, str] | None) -> bool:
    return context is None or same_context(fact.context, context)


@dataclass
class Row:
    memory: Memory
    source: Source
    half_life: float | None
    status: str
    valid_to: datetime | None
    confidence: float


async def load_facts(
    session: AsyncSession,
    workspace_id: UUID,
    entity_id: UUID,
    known_at: datetime | None,
    predicate: str | None,
) -> list[FactState]:
    """Facts with everything taken into account, also that the entity may have been retired."""
    kind = await session.scalar(
        select(Entity.type).where(Entity.workspace_id == workspace_id, Entity.id == entity_id)
    )
    if kind is None:
        raise RecordNotFoundError("entity not found")
    states = await load_states(session, workspace_id, entity_id, known_at)
    wanted = {predicate, OPPOSITES.get(predicate, predicate)} if predicate else None
    chosen = [s for s in states if wanted is None or s.predicate in wanted]
    return end_facts(chosen, retirements(states, kind))


async def load_states(
    session: AsyncSession, workspace_id: UUID, entity_id: UUID, known_at: datetime | None
) -> list[FactState]:
    # Everything about the entity, because a fact can be replaced under another predicate name.
    rows = await load_rows(session, workspace_id, entity_id, known_at)
    edges = await session.scalars(
        select(MemoryEdge)
        .where(
            MemoryEdge.workspace_id == workspace_id,
            MemoryEdge.type.in_(("supersedes", "duplicate_of")),
            MemoryEdge.from_memory_id.in_(list(rows)),
        )
        .order_by(MemoryEdge.created_at)
    )
    successors: dict[UUID, list[Row]] = {}
    parents: dict[UUID, UUID] = {}
    for edge in edges:
        start, end = rows.get(edge.from_memory_id), rows.get(edge.to_memory_id)
        if start is None or end is None:
            continue
        # Edges are never removed, so they only count while the dates still agree with them.
        if edge.type == "duplicate_of" and start.status == "merged":
            parents[edge.from_memory_id] = edge.to_memory_id
        elif edge.type == "supersedes" and start.status in SHOWN and replaces(start, end):
            successors.setdefault(edge.to_memory_id, []).append(start)

    weak = get_settings().resolution.reject_max_trust
    confirmed: dict[UUID, list[datetime]] = {}
    for key, row in rows.items():
        if row.status == "merged" and row.source.trust_score > weak:
            confirmed.setdefault(root(key, parents), []).append(row.memory.observed_at)

    return [
        to_fact(
            row,
            successors.get(key, []),
            confirmed.get(key, []),
            trusted=row.source.trust_score > weak or key in confirmed,
        )
        for key, row in rows.items()
        if row.status in SHOWN
    ]


def replaces(new: Row, old: Row) -> bool:
    if old.valid_to is None:
        return False
    return new.memory.valid_from <= old.valid_to <= new.memory.valid_from_latest


async def load_rows(
    session: AsyncSession, workspace_id: UUID, entity_id: UUID, known_at: datetime | None
) -> dict[UUID, Row]:
    query = (
        select(Memory, Source, Predicate.default_decay)
        .join(Source, Memory.source_id == Source.id)
        .join(
            Predicate,
            (Predicate.workspace_id == Memory.workspace_id) & (Predicate.name == Memory.predicate),
        )
        .where(Memory.workspace_id == workspace_id, Memory.subject_entity_id == entity_id)
        .execution_options(populate_existing=True)
    )
    if known_at is None:
        return {
            memory.id: Row(memory, source, decay, memory.status, memory.valid_to, memory.confidence)
            for memory, source, decay in await session.execute(query)
        }
    latest = (
        select(MemoryVersion)
        .where(
            MemoryVersion.workspace_id == workspace_id,
            MemoryVersion.memory_id.in_(
                select(Memory.id).where(
                    Memory.workspace_id == workspace_id, Memory.subject_entity_id == entity_id
                )
            ),
            MemoryVersion.changed_at <= known_at,
        )
        .distinct(MemoryVersion.memory_id)
        .order_by(MemoryVersion.memory_id, MemoryVersion.id.desc())
    )
    versions = {version.memory_id: version for version in await session.scalars(latest)}
    return {
        memory.id: Row(
            memory,
            source,
            decay,
            versions[memory.id].status,
            versions[memory.id].valid_to,
            versions[memory.id].confidence,
        )
        for memory, source, decay in await session.execute(query)
        if memory.id in versions
    }


def to_fact(
    row: Row, successors: list[Row], confirmed: list[datetime], *, trusted: bool
) -> FactState:
    memory = row.memory
    return FactState.model_validate(
        {
            "memory_id": memory.id,
            "predicate": memory.predicate,
            "value": memory.object_value,
            "negated": memory.negated,
            "context": memory.context,
            "status": row.status,
            "start": memory.valid_from,
            "start_latest": memory.valid_from_latest,
            "precision": memory.valid_from_precision,
            "assumed": memory.valid_from_basis == "assumed",
            "end": row.valid_to,
            "end_latest": max((s.memory.valid_from_latest for s in successors), default=None),
            "replaced_by": [s.memory.id for s in successors],
            "trust": row.source.trust_score,
            "trusted": trusted,
            "confidence": row.confidence,
            "last_confirmed": [memory.observed_at, *confirmed],
            "half_life_days": row.half_life,
            "source": f"{row.source.name} ({row.source.type})",
            "raw_text": memory.raw_text,
        }
    )
