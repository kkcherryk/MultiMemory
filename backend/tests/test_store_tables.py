"""The database must refuse bad data even if the code above it has a bug."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    EMBEDDING_DIMENSIONS,
    Decision,
    Entity,
    EntityEdge,
    Memory,
    MemoryEdge,
    Predicate,
    Source,
)
from tests.factories import NOW, seed, stored_memory

Sessions = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.db


def test_migration_goes_down_and_up_again(migrated: None) -> None:
    config = Config("alembic.ini")
    command.downgrade(config, "0002")
    command.upgrade(config, "head")


async def refused(sessions: Sessions, *rows: object, rule: str) -> None:
    with pytest.raises(IntegrityError, match=rule):
        async with sessions.begin() as session:
            session.add_all(rows)


@pytest.mark.anyio
async def test_defaults(sessions: Sessions) -> None:
    ids = await seed(sessions)
    async with sessions.begin() as session:
        memory = stored_memory(ids)
        session.add(memory)
    async with sessions() as session:
        found = await session.get_one(Memory, memory.id)
    assert (found.status, found.negated, found.context) == ("active", False, {})
    assert found.recorded_at.tzinfo is not None
    assert found.invalidated_at is None
    assert len(found.embedding) == EMBEDDING_DIMENSIONS


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"status": "superseded", "invalidated_at": NOW}, "ck_memories_status"),
        ({"confidence": 1.1}, "ck_memories_confidence"),
        ({"valid_from_latest": NOW - timedelta(days=1)}, "ck_memories_valid_from_range"),
        ({"valid_to": NOW - timedelta(days=1)}, "ck_memories_valid_to"),
        ({"valid_from_precision": "hour"}, "ck_memories_precision"),
        ({"valid_from_precision": None}, "ck_memories_valid_from_basis"),
        ({"valid_from_basis": "guessed"}, "ck_memories_valid_from_basis"),
        ({"status": "historical", "invalidated_at": NOW}, "ck_memories_historical_ended"),
        ({"status": "rejected"}, "ck_memories_invalidated"),
        ({"invalidated_at": NOW}, "ck_memories_invalidated"),
        ({"predicate": "unregistered"}, "fk_memories_predicate"),
    ],
)
async def test_bad_memory(sessions: Sessions, changes: dict[str, object], rule: str) -> None:
    ids = await seed(sessions)
    await refused(sessions, stored_memory(ids, **changes), rule=rule)


@pytest.mark.anyio
@pytest.mark.parametrize("score", [-0.1, 1.1, float("nan")])
async def test_bad_trust(sessions: Sessions, score: float) -> None:
    source = Source(workspace_id=uuid4(), type="web", name="x", trust_score=score)
    await refused(sessions, source, rule="ck_sources_trust")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("field", "rule"),
    [
        ("subject_entity_id", "fk_memories_subject"),
        ("object_entity_id", "fk_memories_object"),
        ("source_id", "fk_memories_source"),
    ],
)
async def test_memory_cannot_use_another_workspaces_rows(
    sessions: Sessions, field: str, rule: str
) -> None:
    mine, theirs = await seed(sessions), await seed(sessions)
    stolen = theirs.source if field == "source_id" else theirs.entity
    await refused(sessions, stored_memory(mine, **{field: stolen}), rule=rule)


@pytest.mark.anyio
async def test_edges_and_decisions_cannot_cross_workspaces(sessions: Sessions) -> None:
    mine, theirs = await seed(sessions), await seed(sessions)
    a, b = stored_memory(mine), stored_memory(theirs)
    async with sessions.begin() as session:
        session.add_all([a, b])
    workspace = mine.workspace

    def edge(start: UUID, end: UUID) -> MemoryEdge:
        return MemoryEdge(
            workspace_id=workspace, from_memory_id=start, to_memory_id=end, type="refines"
        )

    await refused(sessions, edge(a.id, b.id), rule="fk_memory_edges_to")
    await refused(sessions, edge(b.id, a.id), rule="fk_memory_edges_from")
    await refused(sessions, edge(a.id, a.id), rule="ck_memory_edges_not_self")
    await refused(
        sessions,
        EntityEdge(
            workspace_id=workspace,
            from_entity_id=mine.entity,
            to_entity_id=theirs.entity,
            type="depends_on",
        ),
        rule="fk_entity_edges_to",
    )
    await refused(
        sessions,
        Decision(
            workspace_id=workspace,
            new_memory_id=b.id,
            candidate_memory_ids=[],
            action="MERGE",
            method="rule",
            explanation="x",
        ),
        rule="fk_decisions_new_memory",
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"action": "DELETE"}, "ck_decisions_action"),
        ({"method": "magic"}, "ck_decisions_method"),
        ({"explanation": " \n"}, "ck_decisions_explanation"),
    ],
)
async def test_bad_decision(sessions: Sessions, changes: dict[str, str], rule: str) -> None:
    ids = await seed(sessions)
    memory = stored_memory(ids)
    async with sessions.begin() as session:
        session.add(memory)
    values = {"action": "MERGE", "method": "rule", "explanation": "x"} | changes
    decision = Decision(
        workspace_id=ids.workspace, new_memory_id=memory.id, candidate_memory_ids=[], **values
    )
    await refused(sessions, decision, rule=rule)


@pytest.mark.anyio
async def test_used_rows_cannot_be_deleted(sessions: Sessions) -> None:
    ids = await seed(sessions)
    async with sessions.begin() as session:
        session.add(stored_memory(ids))
    for model, key in ((Entity, ids.entity), (Source, ids.source)):
        with pytest.raises(IntegrityError):
            async with sessions.begin() as session:
                await session.delete(await session.get_one(model, key))


@pytest.mark.anyio
async def test_predicate_is_per_workspace(sessions: Sessions) -> None:
    ids = await seed(sessions)
    async with sessions.begin() as session:
        session.add(Predicate(workspace_id=uuid4(), name="other", cardinality="multi"))
    await refused(sessions, stored_memory(ids, predicate="other"), rule="fk_memories_predicate")


def test_fixed_time_has_a_timezone() -> None:
    assert NOW == datetime(2026, 11, 30, 12, tzinfo=UTC)
