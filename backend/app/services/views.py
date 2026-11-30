"""Puts stored rows together for the API. Reads only."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Entity, Impact, Memory, MemoryEdge, Source
from app.schemas.api import (
    DecisionOut,
    EdgeOut,
    Graph,
    GraphEdge,
    GraphEntity,
    ImpactOut,
    MemoryOut,
    SourceOut,
    State,
)
from app.schemas.temporal import FactState
from app.services.dependencies.logic import retirements
from app.services.dependencies.service import list_impacts
from app.services.store.errors import RecordNotFoundError
from app.services.temporal.logic import certainty
from app.services.temporal.queries import load_facts, load_states


def state_of(status: str, parts: Sequence[FactState], now: datetime) -> State:
    """A retirement can split one memory into several parts, so all of them are looked at."""
    if status == "rejected":
        return "rejected"
    if status == "merged":
        return "merged"
    if status == "disputed":
        return "disputed"
    sure = [(part, certainty(part, now)) for part in parts]
    valid = [(part, how) for part, how in sure if how is not None]
    if any(part.status == "disputed" for part, _ in valid):
        return "disputed"  # news about something that was retired
    if any(how == "definite" for _, how in valid):
        return "current"
    if valid:
        return "possible"
    return "planned" if parts and all(part.start > now for part in parts) else "past"


async def memory_views(
    session: AsyncSession, workspace_id: UUID, memories: Sequence[Memory], now: datetime
) -> list[MemoryOut]:
    entity_ids = {m.subject_entity_id for m in memories}
    entities = {
        e.id: e
        for e in await session.scalars(
            select(Entity).where(Entity.workspace_id == workspace_id, Entity.id.in_(entity_ids))
        )
    }
    sources = {
        s.id: s
        for s in await session.scalars(
            select(Source).where(
                Source.workspace_id == workspace_id, Source.id.in_({m.source_id for m in memories})
            )
        )
    }
    parts: dict[UUID, list[FactState]] = {}
    for entity_id in entity_ids:
        for fact in await load_facts(session, workspace_id, entity_id, None, None):
            parts.setdefault(fact.memory_id, []).append(fact)
    return [
        MemoryOut(
            id=m.id,
            entity_id=m.subject_entity_id,
            entity=entities[m.subject_entity_id].name,
            predicate=m.predicate,
            value=m.object_value,
            object_entity_id=m.object_entity_id,
            negated=m.negated,
            context=m.context,
            status=m.status,
            state=state_of(m.status, parts.get(m.id, []), now),
            valid_from=m.valid_from,
            valid_from_latest=m.valid_from_latest,
            precision=m.valid_from_precision,
            assumed_start=m.valid_from_basis == "assumed",
            valid_to=m.valid_to,
            recorded_at=m.recorded_at,
            confidence=m.confidence,
            source=SourceOut.model_validate(sources[m.source_id]),
            raw_text=m.raw_text,
        )
        for m in memories
    ]


def edge_view(edge: MemoryEdge) -> EdgeOut:
    return EdgeOut(
        from_memory_id=edge.from_memory_id,
        to_memory_id=edge.to_memory_id,
        type=edge.type,
        created_at=edge.created_at,
    )


async def decision_views(
    session: AsyncSession, workspace_id: UUID, decisions: Sequence[Decision]
) -> list[DecisionOut]:
    rows = await session.execute(
        select(Memory, Entity.name)
        .join(
            Entity,
            (Entity.workspace_id == Memory.workspace_id) & (Entity.id == Memory.subject_entity_id),
        )
        .where(
            Memory.workspace_id == workspace_id,
            Memory.id.in_({d.new_memory_id for d in decisions}),
        )
    )
    summaries = {
        memory.id: f"{name} {'not ' if memory.negated else ''}"
        f"{memory.predicate.replace('_', ' ')} {memory.object_value}"
        for memory, name in rows.all()
    }
    return [
        DecisionOut(
            id=d.id,
            memory_id=d.new_memory_id,
            summary=summaries[d.new_memory_id],
            candidate_memory_ids=d.candidate_memory_ids,
            action=d.action,
            method=d.method,
            explanation=d.explanation,
            signals=d.signals,
            created_at=d.created_at,
        )
        for d in decisions
    ]


async def get_entity(session: AsyncSession, workspace_id: UUID, entity_id: UUID) -> Entity:
    query = select(Entity).where(Entity.workspace_id == workspace_id, Entity.id == entity_id)
    entity: Entity | None = await session.scalar(query)
    if entity is None:
        raise RecordNotFoundError("entity not found")
    return entity


async def list_entities(
    session: AsyncSession, workspace_id: UUID, text: str | None, limit: int, offset: int
) -> tuple[list[Entity], int]:
    rules: list[ColumnElement[bool]] = [Entity.workspace_id == workspace_id]
    if text:
        # autoescape: a % in the text is a percent sign, not a wildcard.
        rules.append(func.lower(Entity.name).contains(text.lower(), autoescape=True))
    total = await session.scalar(select(func.count()).select_from(Entity).where(*rules))
    page = select(Entity).where(*rules).order_by(func.lower(Entity.name), Entity.id)
    return list(await session.scalars(page.limit(limit).offset(offset))), total or 0


async def impact_views(
    session: AsyncSession, workspace_id: UUID, impacts: Sequence[Impact]
) -> list[ImpactOut]:
    ids = {step for impact in impacts for step in impact.path}
    names = {
        entity_id: name
        for entity_id, name in (
            await session.execute(
                select(Entity.id, Entity.name).where(
                    Entity.workspace_id == workspace_id, Entity.id.in_(ids)
                )
            )
        ).all()
    }
    return [
        ImpactOut(
            id=i.id,
            entity_id=i.entity_id,
            entity=names[i.entity_id],
            path=[names[step] for step in i.path],
            memory_ids=i.memory_ids,
            cause_memory_id=i.cause_memory_id,
            starts_at=i.starts_at,
            ends_at=i.ends_at,
        )
        for i in impacts
    ]


async def build_graph(
    session: AsyncSession,
    workspace_id: UUID,
    now: datetime,
    *,
    entity_id: UUID | None,
    status: str | None,
    limit: int,
) -> Graph:
    rules: list[ColumnElement[bool]] = [Memory.workspace_id == workspace_id]
    if entity_id:
        await get_entity(session, workspace_id, entity_id)
        about = (Memory.subject_entity_id == entity_id) | (Memory.object_entity_id == entity_id)
        rules.append(about)
    if status:
        rules.append(Memory.status == status)
    newest = select(Memory).where(*rules).order_by(Memory.recorded_at.desc(), Memory.id)
    memories = list(await session.scalars(newest.limit(limit + 1)))
    truncated = len(memories) > limit
    memories = memories[:limit]

    shown = {m.id for m in memories}
    edges = [GraphEdge(source=m.id, target=m.subject_entity_id, type="about") for m in memories]
    edges += [
        GraphEdge(source=m.id, target=m.object_entity_id, type="value")
        for m in memories
        if m.object_entity_id
    ]
    # Only edges whose both ends are shown.
    links = await session.scalars(
        select(MemoryEdge)
        .where(
            MemoryEdge.workspace_id == workspace_id,
            MemoryEdge.from_memory_id.in_(shown),
            MemoryEdge.to_memory_id.in_(shown),
        )
        .order_by(MemoryEdge.created_at, MemoryEdge.id)
    )
    edges += [GraphEdge(source=e.from_memory_id, target=e.to_memory_id, type=e.type) for e in links]

    ids = {m.subject_entity_id for m in memories}
    ids |= {m.object_entity_id for m in memories if m.object_entity_id}
    if entity_id:
        ids.add(entity_id)
    alerts = await list_impacts(session, workspace_id, at=now)
    for alert in alerts:
        # The last step of the path: what it depends on directly.
        before, affected = alert.path[-2], alert.path[-1]
        edge = GraphEdge(source=before, target=affected, type="affects")
        if before in ids and affected in ids and edge not in edges:
            edges.append(edge)
    rows = await session.scalars(
        select(Entity)
        .where(Entity.workspace_id == workspace_id, Entity.id.in_(ids))
        .order_by(Entity.name, Entity.id)
    )
    affected_ids = {alert.entity_id for alert in alerts}
    entities = []
    for e in rows.all():
        states = await load_states(session, workspace_id, e.id, None)
        windows = [r.window for r in retirements(states, e.type)]
        entities.append(
            GraphEntity(
                id=e.id,
                name=e.name,
                type=e.type,
                retired=any(w.start <= now and (w.end is None or now < w.end) for w in windows),
                affected=e.id in affected_ids,
            )
        )
    return Graph(
        entities=entities,
        memories=await memory_views(session, workspace_id, memories, now),
        edges=edges,
        truncated=truncated,
    )
