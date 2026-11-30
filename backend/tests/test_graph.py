from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Entity
from app.schemas.store import NewDecision
from app.services.store.errors import RecordNotFoundError
from app.services.store.graph import (
    add_dependency,
    link_memories,
    list_decisions,
    list_dependents,
    list_memory_edges,
    record_decision,
)
from tests.factories import VECTOR, Ids, seed, stored_memory

Sessions = async_sessionmaker[AsyncSession]


def decision(new: UUID, *candidates: UUID, **changes: object) -> NewDecision:
    values: dict[str, object] = {
        "new_memory_id": new,
        "candidate_memory_ids": list(candidates),
        "action": "REPLACE",
        "method": "rule",
        "explanation": "Replaced: the new fact is 40 days newer.",
        "signals": {"recency_days": 40, "trust": {"new": 0.9, "old": 0.6}},
    }
    return NewDecision.model_validate({**values, **changes})


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "DELETE"},
        {"method": "magic"},
        {"explanation": "  "},
        {"signals": {"x": object()}},
    ],
)
def test_bad_decision_shape(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        decision(uuid4(), **bad)


async def memories(sessions: Sessions, ids: Ids, count: int) -> list[UUID]:
    rows = [stored_memory(ids) for _ in range(count)]
    async with sessions.begin() as session:
        session.add_all(rows)
    return [row.id for row in rows]


@pytest.mark.db
@pytest.mark.anyio
async def test_edges_are_unique_and_seen_from_both_ends(sessions: Sessions) -> None:
    ids = await seed(sessions)
    old, new = await memories(sessions, ids, 2)
    async with sessions.begin() as session:
        assert await link_memories(session, ids.workspace, new, old, "supersedes")
        assert not await link_memories(session, ids.workspace, new, old, "supersedes")
        assert await link_memories(session, ids.workspace, new, old, "contradicts")
        for memory in (old, new):
            edges = await list_memory_edges(session, ids.workspace, memory)
            assert {edge.type for edge in edges} == {"supersedes", "contradicts"}
            assert {(edge.from_memory_id, edge.to_memory_id) for edge in edges} == {(new, old)}
        assert await list_memory_edges(session, uuid4(), old) == []


@pytest.mark.db
@pytest.mark.anyio
async def test_edge_to_another_workspace_is_refused(sessions: Sessions) -> None:
    mine, theirs = await seed(sessions), await seed(sessions)
    [a], [b] = await memories(sessions, mine, 1), await memories(sessions, theirs, 1)
    with pytest.raises(IntegrityError):
        async with sessions.begin() as session:
            await link_memories(session, mine.workspace, a, b, "refines")


@pytest.mark.db
@pytest.mark.anyio
async def test_dependencies(sessions: Sessions) -> None:
    ids = await seed(sessions)
    app = Entity(
        workspace_id=ids.workspace, name="App X", normalized_name="app x", embedding=VECTOR
    )
    async with sessions.begin() as session:
        session.add(app)
    async with sessions.begin() as session:
        assert await add_dependency(session, ids.workspace, app.id, ids.entity)
        assert not await add_dependency(session, ids.workspace, app.id, ids.entity)
        assert await list_dependents(session, ids.workspace, ids.entity) == [app.id]
        assert await list_dependents(session, ids.workspace, app.id) == []
        assert await list_dependents(session, uuid4(), ids.entity) == []


@pytest.mark.db
@pytest.mark.anyio
async def test_decisions_are_newest_first_and_found_by_any_memory(sessions: Sessions) -> None:
    ids = await seed(sessions)
    a, b, c = await memories(sessions, ids, 3)
    async with sessions.begin() as session:
        # Both in one transaction: the clock must still put them in order.
        first = await record_decision(session, ids.workspace, decision(b, a))
        second = await record_decision(session, ids.workspace, decision(c, b))
    async with sessions() as session:

        async def found(memory: UUID | None = None) -> list[UUID]:
            rows, total = await list_decisions(session, ids.workspace, memory_id=memory)
            assert total == len(rows)
            return [row.id for row in rows]

        assert await found() == [second.id, first.id]
        assert await found(a) == [first.id]
        assert await found(b) == [second.id, first.id]
        assert await found(c) == [second.id]
        rows, total = await list_decisions(session, ids.workspace, limit=1, offset=1)
        assert ([row.id for row in rows], total) == ([first.id], 2)
        assert rows[0].signals == {"recency_days": 40, "trust": {"new": 0.9, "old": 0.6}}
        assert await list_decisions(session, uuid4()) == ([], 0)


@pytest.mark.db
@pytest.mark.anyio
async def test_decision_cannot_mention_other_workspaces_or_missing_memories(
    sessions: Sessions,
) -> None:
    mine, theirs = await seed(sessions), await seed(sessions)
    [a], [b] = await memories(sessions, mine, 1), await memories(sessions, theirs, 1)
    for new, candidate in ((a, b), (b, a), (a, uuid4())):
        with pytest.raises(RecordNotFoundError):
            async with sessions.begin() as session:
                await record_decision(session, mine.workspace, decision(new, candidate))


@pytest.mark.db
@pytest.mark.anyio
async def test_decision_without_candidates(sessions: Sessions) -> None:
    ids = await seed(sessions)
    [a] = await memories(sessions, ids, 1)
    async with sessions.begin() as session:
        saved = await record_decision(session, ids.workspace, decision(a, action="COEXIST"))
    assert saved.candidate_memory_ids == []
