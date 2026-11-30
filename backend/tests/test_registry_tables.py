from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import Base
from app.models import EMBEDDING_DIMENSIONS, Entity, Predicate

pytestmark = [pytest.mark.anyio, pytest.mark.db]
Sessions = async_sessionmaker[AsyncSession]


def entity(workspace: object, name: str = "server a") -> Entity:
    return Entity(
        workspace_id=workspace,
        name=name,
        normalized_name=name,
        embedding=[0.5] * EMBEDDING_DIMENSIONS,
    )


async def test_migrations_match_models(sessions: Sessions) -> None:
    def diff(connection: Connection) -> list[object]:
        return list(compare_metadata(MigrationContext.configure(connection), Base.metadata))

    async with sessions() as session:
        assert await (await session.connection()).run_sync(diff) == []


async def test_same_name_is_unique_inside_a_workspace_only(sessions: Sessions) -> None:
    workspace = uuid4()
    async with sessions.begin() as session:
        session.add_all([entity(workspace), entity(uuid4())])
    with pytest.raises(IntegrityError):
        async with sessions.begin() as session:
            session.add(entity(workspace))


async def test_bad_cardinality_is_rejected_by_the_database(sessions: Sessions) -> None:
    with pytest.raises(IntegrityError):
        async with sessions.begin() as session:
            session.add(Predicate(workspace_id=uuid4(), name="x", cardinality="many"))
