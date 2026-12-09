"""Database engine and the base class every table model will inherit from."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings


class Base(DeclarativeBase):
    pass


def create_engine(settings: Settings) -> AsyncEngine:
    # Creating the engine does not connect yet; the first query does.
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        hide_parameters=True,  # values can be private, so errors must not show them
        connect_args={"timeout": 5, **({"ssl": ssl} if (ssl := settings.database_ssl) else {})},
    )
