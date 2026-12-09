"""Alembic entry point. Run from backend/: `alembic upgrade head`."""

import asyncio

from alembic import context
from sqlalchemy import Connection, text

from app.core.config import get_settings
from app.core.db import Base, create_engine


def run_migrations(connection: Connection) -> None:
    import app.models  # noqa: F401  registers the tables

    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


# Any fixed number: all copies of the app agree on it.
MIGRATION_LOCK = 72_011_001


async def run_online() -> None:
    engine = create_engine(get_settings())
    async with engine.connect() as connection:
        # When several copies of the API start at once, each runs migrations on start. The lock
        # makes the others wait; they then find nothing left to do.
        await connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK})
        await connection.run_sync(run_migrations)
        await connection.commit()
        await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK})
        await connection.commit()
    await engine.dispose()


if context.is_offline_mode():
    # `alembic upgrade head --sql` prints the SQL without needing a database.
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
