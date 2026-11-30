import asyncio
from typing import get_args
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.schemas.ingestion import SourceInfo, SourceType
from app.services.store.errors import RecordNotFoundError
from app.services.store.sources import get_or_create_source, list_sources, set_trust

Sessions = async_sessionmaker[AsyncSession]
LOG = SourceInfo(type="system_log", name="cron")
DEFAULTS = Settings().trust_defaults


async def create(sessions: Sessions, workspace: UUID, info: SourceInfo = LOG) -> UUID:
    async with sessions.begin() as session:
        return (await get_or_create_source(session, workspace, info, DEFAULTS)).id


def test_every_source_type_has_a_default() -> None:
    for source_type in get_args(SourceType):
        assert 0 <= DEFAULTS.for_type(source_type) <= 1


def test_defaults_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUST_WEB", "0.25")
    defaults = Settings().trust_defaults
    assert (defaults.web, defaults.system_log) == (0.25, 0.9)


def test_bad_default_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUST_WEB", "1.5")
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.db
@pytest.mark.anyio
async def test_same_source_is_reused(sessions: Sessions) -> None:
    workspace = uuid4()
    first = await create(sessions, workspace)
    assert await create(sessions, workspace) == first
    assert await create(sessions, workspace, SourceInfo(type="web", name="cron")) != first
    assert await create(sessions, uuid4()) != first
    async with sessions() as session:
        found = await list_sources(session, workspace)
    assert [(s.type, s.trust_score) for s in found] == [("system_log", 0.9), ("web", 0.4)]


@pytest.mark.db
@pytest.mark.anyio
async def test_edited_trust_survives_the_next_ingest(sessions: Sessions) -> None:
    workspace = uuid4()
    source = await create(sessions, workspace)
    async with sessions.begin() as session:
        await set_trust(session, workspace, source, 0.2)
    await create(sessions, workspace)
    async with sessions() as session:
        assert (await list_sources(session, workspace))[0].trust_score == 0.2


@pytest.mark.db
@pytest.mark.anyio
async def test_ten_requests_at_once_create_one_source(sessions: Sessions) -> None:
    workspace = uuid4()
    ids = await asyncio.gather(*[create(sessions, workspace) for _ in range(10)])
    assert len(set(ids)) == 1


@pytest.mark.db
@pytest.mark.anyio
async def test_trust_of_another_workspace_cannot_be_changed(sessions: Sessions) -> None:
    source = await create(sessions, uuid4())
    with pytest.raises(RecordNotFoundError):
        async with sessions.begin() as session:
            await set_trust(session, uuid4(), source, 0.2)


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize("score", [-0.1, 1.1, float("nan")])
async def test_bad_trust(sessions: Sessions, score: float) -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        async with sessions.begin() as session:
            await set_trust(session, uuid4(), uuid4(), score)
