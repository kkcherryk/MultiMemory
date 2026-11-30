"""Time questions on a real database, with facts that went through the contradiction engine."""

import random
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Predicate
from app.schemas.temporal import FactAt, Timeline
from app.services.extraction.predicates import HALF_LIFE_DAYS, STARTER_PREDICATES
from app.services.store.errors import RecordNotFoundError
from app.services.temporal.queries import as_of, timeline
from tests.fakes import fact
from tests.test_engine import T0, World

Sessions = async_sessionmaker[AsyncSession]
pytestmark = [pytest.mark.db, pytest.mark.anyio]


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


async def entity(world: World) -> UUID:
    return (await world.memories())[0].subject_entity_id


async def ask(world: World, day: float, known_at: datetime | None = None) -> list[FactAt]:
    async with world.sessions() as session:
        return await as_of(
            session, world.workspace, await entity(world), at(day), known_at=known_at
        )


async def values(world: World, day: float, known_at: datetime | None = None) -> list[str]:
    return [found.value for found in await ask(world, day, known_at)]


async def lines(world: World, day: float = 1000) -> list[Timeline]:
    async with world.sessions() as session:
        return await timeline(session, world.workspace, await entity(world), at(day))


async def clock(world: World) -> datetime:
    async with world.sessions() as session:
        moment = await session.scalar(select(func.clock_timestamp()))
    assert isinstance(moment, datetime)
    return moment


async def test_supersession_chain(sessions: Sessions) -> None:
    world = World(sessions)
    for value, day in (("3.8", 0), ("3.10", 10), ("3.12", 20)):
        await world.version(value, day)
    expected = {-1: [], 0: ["3.8"], 10: ["3.10"], 19.9: ["3.10"], 20: ["3.12"], 900: ["3.12"]}
    assert {day: await values(world, day) for day in expected} == expected
    [line] = await lines(world)
    assert [p.value for p in line.periods] == ["3.8", "3.10", "3.12"]
    ids = [p.memory_id for p in line.periods]
    assert [p.replaced_by for p in line.periods] == [[ids[1]], [ids[2]], []]


async def test_late_fact_changes_the_truth_but_not_the_past_belief(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.8", 0)
    await world.version("3.12", 20)
    before = await clock(world)
    await world.version("3.10", 10)
    assert await values(world, 15) == ["3.10"]
    assert await values(world, 15, known_at=before) == ["3.8"]


async def test_nothing_was_known_before_the_first_text(sessions: Sessions) -> None:
    world = World(sessions)
    before = await clock(world)
    await world.version("3.8", 0)
    assert await values(world, 5, known_at=before) == []


@pytest.mark.parametrize("seed", range(4))
async def test_past_beliefs_match_snapshots_taken_at_the_time(
    sessions: Sessions, seed: int
) -> None:
    """Random facts in random order, with repeats, denials and weak sources."""
    rng = random.Random(seed)
    world = World(sessions)
    days = (5, 15, 25, 35, 45)
    snapshots = []
    moments = rng.sample(range(50), 14)
    for moment in moments:
        weak = rng.random() < 0.2
        await world.version(
            rng.choice(["3.10", "3.11", "3.12"]),
            moment,
            negated=rng.random() < 0.2,
            source="web" if weak else "system_log",
            name=rng.choice(["a", "b"]),
        )
        snapshots.append((await clock(world), [await ask(world, day) for day in days]))
    for known_at, seen in snapshots:
        assert [await ask(world, day, known_at) for day in days] == seen


async def test_one_transaction_is_seen_completely_or_not_at_all(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.8", 0)
    await world.version("3.10", 10)
    async with sessions() as session:
        moments = list(
            await session.scalars(text("SELECT DISTINCT changed_at FROM memory_versions"))
        )
    tiny = timedelta(microseconds=1)
    for moment in moments:
        for known_at in (moment - tiny, moment, moment + tiny):
            assert len(await values(world, 15, known_at)) <= 1


async def test_change_in_a_month_is_possible_for_both(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", -60)
    october = fact(
        object="3.12",
        event_time="2026-10-05",
        time_precision="month",
        time_expression="in October",
    )
    await world.tell(october, day=20, text="moved to 3.12 in October")
    found = await ask(world, -20)  # 12 October
    assert {(f.value, f.certainty) for f in found} == {("3.10", "possible"), ("3.12", "possible")}
    assert [(f.value, f.certainty) for f in await ask(world, 5)] == [("3.12", "definite")]


async def test_planned_change(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    planned = fact(
        object="3.13",
        event_time="2026-12-10",
        time_precision="day",
        time_expression="10 December",
    )
    await world.tell(planned, day=1, text="moves to 3.13 on 10 December")
    assert await values(world, 5) == ["3.12"]
    assert await values(world, 60) == ["3.13"]


async def test_denial(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", 0)
    await world.version("3.10", 10, negated=True)
    assert [(f.value, f.negated) for f in await ask(world, 5)] == [("3.10", False)]
    assert [(f.value, f.negated) for f in await ask(world, 15)] == [("3.10", True)]


async def test_rejected_and_merged_are_hidden(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    await world.version("3.12", 5)
    await world.version("2.7", 6, source="web", name="blog")
    [line] = await lines(world)
    assert [p.value for p in line.periods] == ["3.12"]


async def test_filters(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", 0, context={"env": "staging"})
    await world.version("3.12", 0, context={"env": "production"})
    await world.tell(fact(predicate="runs_os", object="Ubuntu 24"))
    key = await entity(world)

    async def found(**how: object) -> set[str]:
        async with sessions() as session:
            rows = await as_of(session, world.workspace, key, at(1), **how)  # type: ignore[arg-type]
            full = await timeline(session, world.workspace, key, at(1), **how)  # type: ignore[arg-type]
        assert {p.value for line in full for p in line.periods} == {row.value for row in rows}
        return {row.value for row in rows}

    assert await found() == {"3.10", "3.12", "Ubuntu 24"}
    assert await found(predicate="runs_os") == {"Ubuntu 24"}
    assert await found(predicate="nothing") == set()
    assert await found(context={"ENV": "Staging"}) == {"3.10"}
    assert await found(context={}) == {"Ubuntu 24"}


async def test_asking_about_likes_shows_dislikes(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(subject="user", predicate="likes", object="tea"), day=0)
    await world.tell(fact(subject="user", predicate="dislikes", object="tea"), day=5)
    async with sessions() as session:
        rows = await as_of(session, world.workspace, await entity(world), at(9), predicate="likes")
    assert [(row.predicate, row.value) for row in rows] == [("dislikes", "tea")]


async def test_other_workspaces_and_unknown_entities(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    key = await entity(world)
    async with sessions() as session:
        for workspace, wanted in ((uuid4(), key), (world.workspace, uuid4())):
            with pytest.raises(RecordNotFoundError):
                await as_of(session, workspace, wanted, at(1))
            with pytest.raises(RecordNotFoundError):
                await timeline(session, workspace, wanted, at(1))


async def test_times_need_a_timezone(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    naive = datetime(2026, 11, 5)
    async with sessions() as session:
        with pytest.raises(ValueError, match="timezone"):
            await as_of(session, world.workspace, await entity(world), naive)
        with pytest.raises(ValueError, match="timezone"):
            await as_of(session, world.workspace, await entity(world), known_at=naive)


# --- Decay ---


async def confidence(world: World, day: float) -> float:
    [found] = await ask(world, day)
    return found.current_confidence


async def test_status_decays_and_a_confirmation_restarts_it(sessions: Sessions) -> None:
    world = World(sessions)

    async def status(day: float, **how: str) -> None:
        await world.tell(fact(predicate="has_status", object="running"), day=day, **how)  # type: ignore[arg-type]

    await status(0)
    assert await confidence(world, 30) == pytest.approx(0.45)
    await status(20, source="web", name="blog")  # too weak to restart the clock
    stored = (await ask(world, 30))[0].confidence  # the second source raised it a little
    assert await confidence(world, 30) == pytest.approx(stored / 2)
    await status(30)
    assert await confidence(world, 30) == pytest.approx(stored)


async def test_decay_never_changes_stored_data(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(predicate="has_status", object="running"))
    await confidence(world, 9999)
    assert (await world.memories())[0].confidence == 0.9


async def test_birthdays_never_decay(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(subject="user", predicate="born_on", object="1 May 2005"))
    assert await confidence(world, 9999) == 0.9


async def test_half_life_must_be_positive(sessions: Sessions) -> None:
    with pytest.raises(IntegrityError, match="ck_predicates_decay"):
        async with sessions.begin() as session:
            session.add(
                Predicate(workspace_id=uuid4(), name="x", cardinality="single", default_decay=0)
            )


async def test_starter_half_lives(sessions: Sessions) -> None:
    assert set(HALF_LIFE_DAYS) <= {name for name, _, _ in STARTER_PREDICATES}
    world = World(sessions)
    await world.version("3.12", 0)
    async with sessions() as session:
        rows = await session.execute(
            select(Predicate.name, Predicate.default_decay).where(
                Predicate.workspace_id == world.workspace
            )
        )
        found = {name: decay for name, decay in rows if decay is not None}
    assert found == HALF_LIFE_DAYS


def test_fixed_time() -> None:
    assert T0 == datetime(2026, 11, 1, 12, tzinfo=UTC)
