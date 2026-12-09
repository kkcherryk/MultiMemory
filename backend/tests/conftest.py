import os
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# Safe defaults so unit tests run without a .env file. CI overrides them.
os.environ.setdefault("POSTGRES_USER", "multimemory")
os.environ.setdefault("POSTGRES_PASSWORD", "test-only")
os.environ.setdefault("JWT_SECRET", "test-only-secret-that-is-long-enough-123")
# Forced, not defaulted: database tests wipe tables, so they may only touch a *_test database.
os.environ["POSTGRES_DB"] = "multimemory_test"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def migrated() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("set RUN_DB_TESTS=1 to run")
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture
async def sessions(
    migrated: None, anyio_backend: str
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    from app.core.config import get_settings
    from app.core.db import Base

    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()
