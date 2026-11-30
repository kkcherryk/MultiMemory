import asyncio
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import EMBEDDING_DIMENSIONS, Entity, Predicate
from app.services.extraction.entities import resolve_entity
from app.services.extraction.predicates import (
    Cardinality,
    ensure_starter_predicates,
    resolve_predicate,
)

pytestmark = [pytest.mark.anyio, pytest.mark.db]
Sessions = async_sessionmaker[AsyncSession]


class SameVector:
    """Worst case: claims that every name means the same thing."""

    async def embed(self, text: str) -> list[float]:
        return [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


class FarVector:
    async def embed(self, text: str) -> list[float]:
        return [0.0, 1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 2)


async def entity(
    sessions: Sessions,
    workspace: UUID,
    name: str,
    kind: str = "server",
    embedder: SameVector | FarVector | None = None,
) -> tuple[UUID, str]:
    async with sessions.begin() as session:
        found, method = await resolve_entity(
            session, embedder or SameVector(), workspace, name, kind
        )
        return found.id, method


async def predicate(
    sessions: Sessions, workspace: UUID, raw: str, cardinality: Cardinality = "single"
) -> tuple[Predicate, bool]:
    async with sessions.begin() as session:
        await ensure_starter_predicates(session, workspace)
        return await resolve_predicate(session, workspace, raw, cardinality)


async def test_exact_match_ignores_spelling(sessions: Sessions) -> None:
    workspace = uuid4()
    first, method = await entity(sessions, workspace, "Server A")
    assert method == "new"
    assert await entity(sessions, workspace, "server-a") == (first, "exact")


async def test_alias_match(sessions: Sessions) -> None:
    workspace = uuid4()
    first, _ = await entity(sessions, workspace, "Server A")
    async with sessions.begin() as session:
        row = await session.get_one(Entity, first)
        row.aliases = ["main box"]
    assert await entity(sessions, workspace, "Main Box") == (first, "alias")


async def test_shared_alias_matches_neither(sessions: Sessions) -> None:
    workspace = uuid4()
    for name in ("Server A", "Server B"):
        found, _ = await entity(sessions, workspace, name)
        async with sessions.begin() as session:
            (await session.get_one(Entity, found)).aliases = ["box"]
    assert (await entity(sessions, workspace, "box"))[1] == "new"


async def test_embedding_match_needs_both_signals(sessions: Sessions) -> None:
    workspace = uuid4()
    first, _ = await entity(sessions, workspace, "auth server")
    long_name = "authentication server"
    assert await entity(sessions, workspace, long_name) == (first, "embedding")
    assert (await entity(sessions, workspace, long_name, embedder=FarVector()))[1] == "new"


@pytest.mark.parametrize(
    ("left", "right"), [("Server A", "Server B"), ("inbound gateway", "outbound gateway")]
)
async def test_perfect_similarity_cannot_merge_different_names(
    sessions: Sessions, left: str, right: str
) -> None:
    workspace = uuid4()
    first, _ = await entity(sessions, workspace, left)
    second, method = await entity(sessions, workspace, right)
    assert method == "new"
    assert first != second


async def test_people_and_other_types_do_not_merge_by_similarity(sessions: Sessions) -> None:
    workspace = uuid4()
    await entity(sessions, workspace, "Sam", "person")
    assert (await entity(sessions, workspace, "Samuel", "person"))[1] == "new"
    await entity(sessions, workspace, "billing api", "application")
    assert (await entity(sessions, workspace, "billing apis", "server"))[1] == "new"


async def test_two_possible_matches_create_a_separate_entity(sessions: Sessions) -> None:
    workspace = uuid4()
    await entity(sessions, workspace, "auth server")
    await entity(sessions, workspace, "author server", embedder=FarVector())
    async with sessions.begin() as session:
        for row in await session.scalars(select(Entity)):
            row.embedding = await SameVector().embed("")
    # "auth server" fits, "author server" does not: still exactly one match.
    assert (await entity(sessions, workspace, "authentication server"))[1] == "embedding"
    await entity(sessions, workspace, "authen server", embedder=FarVector())
    async with sessions.begin() as session:
        for row in await session.scalars(select(Entity)):
            row.embedding = await SameVector().embed("")
    assert (await entity(sessions, workspace, "authentication server"))[1] == "new"


async def test_workspaces_are_isolated(sessions: Sessions) -> None:
    first, _ = await entity(sessions, uuid4(), "Server A")
    second, method = await entity(sessions, uuid4(), "Server A")
    assert method == "new"
    assert first != second


async def test_concurrent_inserts_create_one_row(sessions: Sessions) -> None:
    workspace = uuid4()
    results = await asyncio.gather(
        *[entity(sessions, workspace, name) for name in ["Server A", "server-a"] * 5]
    )
    assert len({found for found, _ in results}) == 1
    assert [method for _, method in results].count("new") == 1


async def test_concurrent_new_predicates_create_one_row(sessions: Sessions) -> None:
    workspace = uuid4()
    results = await asyncio.gather(
        *[predicate(sessions, workspace, "has_shape") for _ in range(10)]
    )
    assert len({row.id for row, _ in results}) == 1
    assert [is_new for _, is_new in results].count(True) == 1


@pytest.mark.parametrize("raw", ["uses_python_version", "Uses Python Version", "runs python"])
async def test_known_predicate_keeps_its_cardinality(sessions: Sessions, raw: str) -> None:
    found, is_new = await predicate(sessions, uuid4(), raw, "multi")  # a wrong LLM guess
    assert found.name == "uses_python_version"
    assert found.cardinality == "single"
    assert not is_new


async def test_new_predicate_is_marked_unreviewed(sessions: Sessions) -> None:
    found, is_new = await predicate(sessions, uuid4(), "collects", "multi")
    assert is_new
    assert found.cardinality == "multi"
    assert found.reviewed is False


async def test_starter_predicates_are_added_once(sessions: Sessions) -> None:
    workspace = uuid4()
    for _ in range(2):
        await predicate(sessions, workspace, "likes")
    async with sessions() as session:
        query = select(func.count()).where(Predicate.workspace_id == workspace)
        assert await session.scalar(query) == 16


def test_starter_synonyms_are_unambiguous() -> None:
    from app.services.extraction.predicates import STARTER_PREDICATES

    words = [word for name, _, synonyms in STARTER_PREDICATES for word in (name, *synonyms)]
    assert len(words) == len(set(words))
