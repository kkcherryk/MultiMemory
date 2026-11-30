import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Memory, MemoryVersion
from app.services.store.memories import set_status
from tests.factories import NOW, Ids, seed, stored_memory

Sessions = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.db


async def add(sessions: Sessions) -> tuple[Ids, Memory]:
    ids = await seed(sessions)
    memory = stored_memory(ids)
    async with sessions.begin() as session:
        session.add(memory)
    return ids, memory


async def versions(sessions: Sessions) -> list[MemoryVersion]:
    async with sessions() as session:
        return list(await session.scalars(select(MemoryVersion).order_by(MemoryVersion.id)))


@pytest.mark.anyio
async def test_every_change_adds_a_version(sessions: Sessions) -> None:
    ids, memory = await add(sessions)
    async with sessions.begin() as session:
        await set_status(session, ids.workspace, memory.id, "historical", valid_to=NOW)
    async with sessions.begin() as session:
        await set_status(session, ids.workspace, memory.id, "active")
    found = await versions(sessions)
    assert [v.status for v in found] == ["active", "historical", "active"]
    assert [v.valid_to for v in found] == [None, NOW, None]
    assert found[0].changed_at < found[1].changed_at < found[2].changed_at


@pytest.mark.anyio
async def test_manual_sql_is_recorded_too(sessions: Sessions) -> None:
    await add(sessions)
    async with sessions.begin() as session:
        await session.execute(text("UPDATE memories SET confidence = 0.5"))
    assert [v.confidence for v in await versions(sessions)] == [0.9, 0.5]


@pytest.mark.anyio
async def test_irrelevant_changes_add_nothing(sessions: Sessions) -> None:
    await add(sessions)
    async with sessions.begin() as session:
        await session.execute(text("UPDATE memories SET raw_text = 'x', confidence = confidence"))
    assert len(await versions(sessions)) == 1


@pytest.mark.anyio
async def test_one_transaction_has_one_time(sessions: Sessions) -> None:
    ids, memory = await add(sessions)
    async with sessions.begin() as session:
        await set_status(session, ids.workspace, memory.id, "disputed")
        await set_status(session, ids.workspace, memory.id, "rejected")
    found = await versions(sessions)
    assert found[1].changed_at == found[2].changed_at > found[0].changed_at


@pytest.mark.anyio
async def test_times_are_not_shared_between_transactions_of_one_connection(
    sessions: Sessions,
) -> None:
    ids, memory = await add(sessions)
    async with sessions() as session:
        await session.connection()
        for status in ("disputed", "active"):
            await set_status(session, ids.workspace, memory.id, status)
            await session.commit()
    found = await versions(sessions)
    assert found[1].changed_at < found[2].changed_at


@pytest.mark.anyio
async def test_rollback_leaves_no_version(sessions: Sessions) -> None:
    ids, memory = await add(sessions)
    async with sessions() as session:
        await set_status(session, ids.workspace, memory.id, "rejected")
        await session.rollback()
    assert len(await versions(sessions)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "sql", ["UPDATE memory_versions SET confidence = 1", "DELETE FROM memory_versions"]
)
async def test_versions_are_append_only(sessions: Sessions, sql: str) -> None:
    await add(sessions)
    with pytest.raises(DBAPIError, match="append-only"):
        async with sessions.begin() as session:
            await session.execute(text(sql))


def test_existing_memories_get_a_first_version(migrated: None) -> None:
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.core.config import get_settings

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    config = Config("alembic.ini")

    async def wipe() -> None:
        async with sessions.begin() as session:
            await session.execute(text("TRUNCATE entities, predicate_registry, sources CASCADE"))

    asyncio.run(wipe())
    command.downgrade(config, "0003")
    _, memory = asyncio.run(add(sessions))
    command.upgrade(config, "head")
    found = asyncio.run(versions(sessions))
    assert [(v.memory_id, v.status) for v in found] == [(memory.id, "active")]
    assert found[0].changed_at == memory.recorded_at
