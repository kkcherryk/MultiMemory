import asyncio
import os
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.health import get_engine
from app.core.config import get_settings
from app.core.db import create_engine
from app.main import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client
    app.dependency_overrides.clear()


def fake_engine(*, has_vector: bool = True, error: Exception | None = None) -> MagicMock:
    connection = AsyncMock()
    connection.scalar.return_value = has_vector
    engine = MagicMock()
    engine.connect.return_value.__aenter__ = AsyncMock(return_value=connection, side_effect=error)
    engine.connect.return_value.__aexit__ = AsyncMock(return_value=False)
    return engine


@pytest.mark.parametrize(
    ("engine", "code", "database", "pgvector"),
    [
        (fake_engine(), 200, "up", "installed"),
        (fake_engine(has_vector=False), 503, "up", "missing"),
        (fake_engine(error=ConnectionRefusedError()), 503, "down", "unknown"),
        (fake_engine(error=TimeoutError()), 503, "down", "unknown"),
    ],
)
def test_health_states(
    client: TestClient, engine: MagicMock, code: int, database: str, pgvector: str
) -> None:
    app.dependency_overrides[get_engine] = lambda: engine
    response = client.get("/health")
    assert response.status_code == code
    assert response.json()["database"] == database
    assert response.json()["pgvector"] == pgvector


def test_real_connection_failure_returns_503(client: TestClient) -> None:
    """Uses the real driver against a closed port, not a mock."""
    settings = get_settings().model_copy(update={"postgres_host": "127.0.0.1", "postgres_port": 1})
    app.dependency_overrides[get_engine] = lambda: create_engine(settings)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] == "down"


# Opt-in on purpose: this test drops and re-creates the extension, so it must never
# run against a database you care about. CI sets RUN_DB_TESTS=1.
@pytest.mark.db
@pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run")
def test_migration_up_and_down_on_real_postgres(client: TestClient) -> None:
    config = Config("alembic.ini")

    async def distance() -> float:
        engine = create_engine(get_settings())
        async with engine.connect() as connection:
            value = await connection.scalar(text("SELECT '[1,2]'::vector <-> '[1,5]'::vector"))
        await engine.dispose()
        return float(value)

    command.upgrade(config, "head")
    assert client.get("/health").status_code == 200
    assert asyncio.run(distance()) == 3.0

    command.downgrade(config, "base")
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["pgvector"] == "missing"

    command.upgrade(config, "head")
    assert client.get("/health").status_code == 200
