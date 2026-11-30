"""Keeps impact alerts in step with what is known. Arrival order does not matter, because
everything that a change can touch is calculated again."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.models import Decision, Entity, Impact, Memory
from app.schemas.store import NewDecision
from app.services.dependencies.logic import (
    MAX_AFFECTED,
    Affected,
    Dependency,
    Retirement,
    Window,
    retirements,
    spread,
    without,
)
from app.services.store.graph import record_decision
from app.services.temporal.queries import load_states

RELEVANT = {"has_status", "depends_on"}


async def refresh_impacts(session: AsyncSession, workspace_id: UUID, changed: set[UUID]) -> None:
    """Call it in the transaction that changed a status or a dependency of these entities."""
    # One refresh at a time per workspace, or two could each miss the other's change.
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"impacts:{workspace_id}", 0)))
    )
    for root in sorted(await reachable(session, workspace_id, changed, upstream=True)):
        await _refresh_root(session, workspace_id, root)


async def reachable(
    session: AsyncSession, workspace_id: UUID, start: set[UUID], *, upstream: bool
) -> set[UUID]:
    """Follows depends_on in one direction. UNION drops repeats, so loops end."""
    source: InstrumentedAttribute[UUID] | InstrumentedAttribute[UUID | None]
    if upstream:
        source, target = Memory.subject_entity_id, Memory.object_entity_id
    else:
        source, target = Memory.object_entity_id, Memory.subject_entity_id
    found = (
        select(Entity.id)
        .where(Entity.workspace_id == workspace_id, Entity.id.in_(start))
        .cte("found", recursive=True)
    )
    found = found.union(
        select(target)
        .select_from(Memory)
        .join(found, source == found.c.id)
        .where(*is_dependency(workspace_id))
    )
    return set(await session.scalars(select(found.c.id)))


def is_dependency(workspace_id: UUID) -> list[ColumnElement[bool]]:
    return [
        Memory.workspace_id == workspace_id,
        Memory.predicate == "depends_on",
        Memory.object_entity_id.is_not(None),
        Memory.negated.is_(False),
        Memory.status.in_(("active", "historical")),
    ]


async def retired_windows(
    session: AsyncSession, workspace_id: UUID, entity_ids: set[UUID]
) -> dict[UUID, list[Retirement]]:
    """Only entities with a status can be retired, so only those are loaded."""
    rows = await session.execute(
        select(Entity.id, Entity.type)
        .where(
            Entity.workspace_id == workspace_id,
            Entity.id.in_(entity_ids),
            Entity.id.in_(
                select(Memory.subject_entity_id).where(
                    Memory.workspace_id == workspace_id, Memory.predicate == "has_status"
                )
            ),
        )
        .order_by(Entity.id)
    )
    found = {}
    for entity_id, entity_type in rows.all():
        states = await load_states(session, workspace_id, entity_id, None)
        found[entity_id] = retirements(states, entity_type)
    return found


async def load_dependencies(
    session: AsyncSession,
    workspace_id: UUID,
    entities: set[UUID],
    retired: dict[UUID, list[Retirement]],
) -> list[Dependency]:
    rows = await session.scalars(
        select(Memory).where(*is_dependency(workspace_id), Memory.object_entity_id.in_(entities))
    )
    edges = []
    for memory in rows:
        if memory.object_entity_id is None or memory.valid_to == memory.valid_from:
            continue
        # A retired entity no longer depends on anything.
        holes = [r.window for r in retired.get(memory.subject_entity_id, [])]
        windows = without(Window(memory.valid_from, memory.valid_to), holes)
        edges.append(
            Dependency(memory.id, memory.subject_entity_id, memory.object_entity_id, tuple(windows))
        )
    return edges


@dataclass
class Cause:
    memory: Memory
    name: str
    retirement: Retirement | None  # None if it no longer counts


async def _refresh_root(session: AsyncSession, workspace_id: UUID, root: UUID) -> None:
    """Brings the alerts of every retirement of one entity up to date."""
    own = (await retired_windows(session, workspace_id, {root})).get(root, [])
    logged = await session.scalars(
        select(Decision.new_memory_id)
        .join(Memory, Memory.id == Decision.new_memory_id)
        .where(
            Decision.workspace_id == workspace_id,
            Decision.action == "CASCADE",
            Memory.subject_entity_id == root,
        )
        .distinct()
    )
    current = {r.memory_id: r for r in own}
    cause_ids = sorted(set(logged) | set(current))
    if not cause_ids:
        return
    entities = await reachable(session, workspace_id, {root}, upstream=False)
    retired = await retired_windows(session, workspace_id, entities)
    edges = await load_dependencies(session, workspace_id, entities, retired)
    names = {
        entity_id: name
        for entity_id, name in (
            await session.execute(
                select(Entity.id, Entity.name).where(
                    Entity.workspace_id == workspace_id, Entity.id.in_(entities)
                )
            )
        ).all()
    }
    for cause_id in cause_ids:
        memory = await session.get_one(Memory, cause_id)
        cause = Cause(memory, names[root], current.get(cause_id))
        affected: list[Affected] = []
        cut = False
        if cause.retirement:
            affected, cut = spread(root, cause.retirement.window, edges)
        await _log_cascade(session, workspace_id, cause, cut)
        await _sync_impacts(session, workspace_id, cause, affected, names)


async def _log_cascade(session: AsyncSession, workspace_id: UUID, cause: Cause, cut: bool) -> None:
    retirement, memory = cause.retirement, cause.memory
    state: dict[str, str | bool | None] = {
        "state": "undone",
        "start": None,
        "end": None,
        "cut": cut,
    }
    if retirement:
        window = retirement.window
        state["state"] = "applied"
        state["start"] = window.start.isoformat()
        state["end"] = window.end.isoformat() if window.end else None
    last = await session.scalar(
        select(Decision)
        .where(Decision.new_memory_id == memory.id, Decision.action == "CASCADE")
        .order_by(Decision.created_at.desc())
        .limit(1)
    )
    if last and all(last.signals.get(key) == value for key, value in state.items()):
        return  # nothing new to tell
    ended: list[UUID] = []
    if retirement:
        ended = await _facts_in_force(session, workspace_id, memory, retirement)
        why = (
            f'{cause.name} is out of service ("{memory.object_value}") since '
            f"{day(retirement.window.start)}"
        )
        if retirement.window.end:
            why += f" until {day(retirement.window.end)}"
        why += f". {len(ended)} other fact{'s' if len(ended) != 1 else ''} about it ended with it."
        if cut:
            why += f" More than {MAX_AFFECTED} entities are affected, so the list was cut."
    else:
        why = (
            f'Undone: "{memory.object_value}" no longer counts for {cause.name}, '
            "so its other facts are valid again."
        )
    await record_decision(
        session,
        workspace_id,
        NewDecision(
            new_memory_id=memory.id,
            candidate_memory_ids=ended[:100],
            action="CASCADE",
            method="rule",
            explanation=why,
            signals={**state, "facts_ended": len(ended)},
        ),
    )


async def _facts_in_force(
    session: AsyncSession, workspace_id: UUID, cause: Memory, retirement: Retirement
) -> list[UUID]:
    start = retirement.window.start
    rows = await session.scalars(
        select(Memory.id)
        .where(
            Memory.workspace_id == workspace_id,
            Memory.subject_entity_id == cause.subject_entity_id,
            Memory.predicate != "has_status",
            Memory.status.in_(("active", "historical")),
            Memory.valid_from <= start,
            or_(Memory.valid_to.is_(None), Memory.valid_to > start),
        )
        .order_by(Memory.recorded_at, Memory.id)
    )
    return list(rows)


async def _sync_impacts(
    session: AsyncSession,
    workspace_id: UUID,
    cause: Cause,
    affected: list[Affected],
    names: dict[UUID, str],
) -> None:
    rows = await session.scalars(select(Impact).where(Impact.cause_memory_id == cause.memory.id))
    known = {row.entity_id: row for row in rows}
    for item in affected:
        # If an entity was affected twice, the alert covers the time from first to last.
        start, end = item.windows[0].start, item.windows[-1].end
        row = known.pop(item.entity_id, None)
        fresh = (item.path, item.memory_ids, start, end, "open")
        if row and (row.path, row.memory_ids, row.starts_at, row.ends_at, row.status) == fresh:
            continue
        if row is None:
            row = Impact(
                id=uuid4(),
                workspace_id=workspace_id,
                cause_memory_id=cause.memory.id,
                entity_id=item.entity_id,
            )
            session.add(row)
        row.path, row.memory_ids, row.starts_at, row.ends_at, row.status = fresh
        chain = " → ".join(names[entity] for entity in item.path)
        kind = "directly" if len(item.path) == 2 else "indirectly"
        why = (
            f"{names[item.entity_id]} may be affected {kind}, because {cause.name} is out of "
            f"service from {day(start)}{f' to {day(end)}' if end else ''}: {chain}."
        )
        await _log_impact(session, workspace_id, cause, item.memory_ids, why, "open")
    for entity_id, row in known.items():
        if row.status == "cleared":
            continue
        row.status = "cleared"
        name = names.get(entity_id) or await session.scalar(
            select(Entity.name).where(Entity.id == entity_id)
        )
        why = f"Cleared: {name} is no longer affected by the change to {cause.name}."
        await _log_impact(session, workspace_id, cause, row.memory_ids, why, "cleared")
    await session.flush()


async def _log_impact(
    session: AsyncSession,
    workspace_id: UUID,
    cause: Cause,
    memory_ids: list[UUID],
    why: str,
    state: str,
) -> None:
    await record_decision(
        session,
        workspace_id,
        NewDecision(
            new_memory_id=cause.memory.id,
            candidate_memory_ids=memory_ids,
            action="IMPACT",
            method="rule",
            explanation=why,
            signals={"state": state, "depth": len(memory_ids)},
        ),
    )


async def list_impacts(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    at: datetime | None = None,
    entity_id: UUID | None = None,
) -> list[Impact]:
    """Open alerts, earliest first. With `at`, only those in force at that time."""
    query = select(Impact).where(Impact.workspace_id == workspace_id, Impact.status == "open")
    if entity_id:
        query = query.where(Impact.entity_id == entity_id)
    if at:
        in_force = or_(Impact.ends_at.is_(None), Impact.ends_at > at)
        query = query.where(Impact.starts_at <= at, in_force)
    return list(await session.scalars(query.order_by(Impact.starts_at, Impact.created_at)))


def day(moment: datetime) -> str:
    return f"{moment:%d %b %Y}"
