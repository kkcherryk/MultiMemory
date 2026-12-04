"""Cascades on a real database."""

import asyncio
import random
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Entity, Impact, Memory
from app.services.dependencies.service import list_impacts, refresh_impacts
from app.services.store.memories import set_status
from app.services.temporal.queries import as_of, timeline
from tests.fakes import fact
from tests.test_engine import T0, FakeJudge, verdict
from tests.test_engine import World as EngineWorld

Sessions = async_sessionmaker[AsyncSession]
pytestmark = [pytest.mark.db, pytest.mark.anyio]


class World(EngineWorld):
    """The fake vectors are all equal, so two statuses always go to the judge."""

    def __init__(self, sessions: Sessions) -> None:
        super().__init__(sessions, FakeJudge(verdict("conflict", "new_replaces")))


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


async def depends(world: World, who: str, on: str, day: float, **how: Any) -> None:  # noqa: ANN401
    negated = bool(how.pop("negated", False))
    item = fact(
        subject=who,
        subject_type="application",
        predicate="depends_on",
        object=on,
        cardinality="multi",
        negated=negated,
    )
    await world.tell(item, day=day, **how)


async def status(world: World, who: str, value: str, day: float, **how: Any) -> None:  # noqa: ANN401
    negated = bool(how.pop("negated", False))
    item = fact(subject=who, predicate="has_status", object=value, negated=negated)
    await world.tell(item, day=day, **how)


async def names(sessions: Sessions) -> dict[UUID, str]:
    async with sessions() as session:
        return {e.id: e.name for e in await session.scalars(select(Entity))}


async def alerts(world: World, day: float | None = None) -> dict[str, list[str]]:
    known = await names(world.sessions)
    async with world.sessions() as session:
        moment = None if day is None else at(day)
        rows = await list_impacts(session, world.workspace, at=moment)
    return {known[row.entity_id]: [known[step] for step in row.path] for row in rows}


async def log(world: World, action: str) -> list[str]:
    return [d.explanation for d in await world.decisions() if d.action == action]


async def build_chain(world: World) -> None:
    await depends(world, "App X", "Server A", 0)
    await depends(world, "Web Shop", "App X", 1)


async def facts_of(world: World, name: str, day: float) -> list[str]:
    key = next(i for i, n in (await names(world.sessions)).items() if n == name)
    async with world.sessions() as session:
        return [f.value for f in await as_of(session, world.workspace, key, at(day))]


async def test_object_is_linked_to_the_real_entity(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    await depends(world, "App X", "server-a", 1)
    version, dependency = await world.memories()
    assert dependency.object_entity_id == version.subject_entity_id


async def test_other_predicates_are_not_linked(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    assert (await world.memories())[0].object_entity_id is None


async def test_two_spellings_are_one_dependency(sessions: Sessions) -> None:
    world = World(sessions)
    await depends(world, "App X", "Server A", 0)
    await depends(world, "App X", "server-a", 1)
    assert [s for _, s in await world.state()] == ["active", "merged"]
    await depends(world, "App X", "SERVER_A", 2, negated=True)
    assert [s for _, s in await world.state()] == ["historical", "merged", "active"]


async def test_object_without_letters_is_stored_without_a_link(sessions: Sessions) -> None:
    world = World(sessions)
    await depends(world, "App X", "???", 0)
    assert (await world.memories())[0].object_entity_id is None


async def test_chain(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await world.version("3.12", 2)
    await status(world, "Server A", "decommissioned", 20)
    assert await alerts(world) == {
        "App X": ["Server A", "App X"],
        "Web Shop": ["Server A", "App X", "Web Shop"],
    }
    assert await facts_of(world, "Server A", 19) == ["3.12"]
    assert await facts_of(world, "Server A", 20) == ["decommissioned"]
    [cascade] = await log(world, "CASCADE")
    assert "Server A is out of service" in cascade
    assert "1 other fact about it ended" in cascade
    direct, indirect = await log(world, "IMPACT")
    assert "App X may be affected directly" in direct
    assert "Web Shop may be affected indirectly" in indirect
    assert "Server A → App X → Web Shop" in indirect


async def test_stored_memories_are_not_changed(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    await status(world, "Server A", "decommissioned", 20)
    assert await world.state() == [("3.12", "active"), ("decommissioned", "active")]


async def test_timeline_shows_what_ended_it(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    await status(world, "Server A", "decommissioned", 20)
    version, cause = await world.memories()
    async with sessions() as session:
        [line] = await timeline(
            session,
            world.workspace,
            version.subject_entity_id,
            at(30),
            predicate="uses_python_version",
        )
    [period] = line.periods
    assert (period.state, period.end, period.ended_by) == ("past", at(20), cause.id)


@pytest.mark.parametrize("value", ["stopped", "offline", "scheduled to be decommissioned"])
async def test_temporary_states_do_not_cascade(sessions: Sessions, value: str) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", value, 20)
    assert await alerts(world) == {}
    assert await log(world, "CASCADE") == []


async def test_weak_source_cannot_start_a_cascade(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", "decommissioned", 20, source="web", name="blog")
    assert await alerts(world) == {}
    assert await facts_of(world, "App X", 30) == ["Server A"]
    # A trusted source that confirms it does.
    await status(world, "Server A", "decommissioned", 21)
    assert set(await alerts(world)) == {"App X", "Web Shop"}


async def test_rejected_claim_does_nothing(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", "running", 2)
    await status(world, "Server A", "decommissioned", 20, source="web", name="blog")
    assert await alerts(world) == {}


async def test_dependency_that_arrives_after_the_retirement(sessions: Sessions) -> None:
    world = World(sessions)
    await status(world, "Server A", "decommissioned", 20)
    await build_chain(world)
    assert set(await alerts(world)) == {"App X", "Web Shop"}


async def test_dropping_the_dependency_ends_the_alert(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", "decommissioned", 20)
    await depends(world, "App X", "Server A", 25, negated=True)
    assert set(await alerts(world, 24)) == {"App X", "Web Shop"}
    assert await alerts(world, 25) == {}


async def test_dependency_dropped_before_the_retirement(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await depends(world, "App X", "Server A", 10, negated=True)
    await status(world, "Server A", "decommissioned", 20)
    assert await alerts(world) == {}


async def test_loop(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await depends(world, "Server A", "Web Shop", 2)
    await depends(world, "Web Shop", "Web Shop", 3)
    await status(world, "Server A", "decommissioned", 20)
    assert set(await alerts(world)) == {"App X", "Web Shop"}


async def test_back_in_service(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await world.version("3.12", 2)
    await status(world, "Server A", "decommissioned", 20)
    await status(world, "Server A", "running", 25)
    assert set(await alerts(world, 22)) == {"App X", "Web Shop"}
    assert await alerts(world, 25) == {}
    assert await facts_of(world, "Server A", 22) == ["decommissioned"]
    assert await facts_of(world, "Server A", 26) == ["running", "3.12"]


async def test_undo_by_rejecting_the_cause(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await world.version("3.12", 2)
    await status(world, "Server A", "decommissioned", 20)
    cause = (await world.memories())[-1]
    async with sessions.begin() as session:
        await set_status(session, world.workspace, cause.id, "rejected")
        await refresh_impacts(session, world.workspace, {cause.subject_entity_id})
    assert await alerts(world) == {}
    assert await facts_of(world, "Server A", 30) == ["3.12"]
    assert "Undone" in (await log(world, "CASCADE"))[-1]
    assert sum("Cleared" in why for why in await log(world, "IMPACT")) == 2
    async with sessions.begin() as session:  # and back again
        await set_status(session, world.workspace, cause.id, "active")
        await refresh_impacts(session, world.workspace, {cause.subject_entity_id})
    assert set(await alerts(world)) == {"App X", "Web Shop"}


async def test_refreshing_again_logs_nothing_new(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", "decommissioned", 20)
    before = len(await world.decisions())
    async with sessions.begin() as session:
        everyone = set(await names(sessions))
        await refresh_impacts(session, world.workspace, everyone)
    assert len(await world.decisions()) == before


async def test_retired_dependent_is_not_alerted(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "App X", "retired", 10)
    await status(world, "Server A", "decommissioned", 20)
    assert await alerts(world, 30) == {"Web Shop": ["App X", "Web Shop"]}


async def test_planned_retirement(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    planned = fact(
        predicate="has_status",
        object="decommissioned",
        event_time="2026-12-10",
        time_precision="day",
        time_expression="10 December",
    )
    await world.tell(planned, day=2, text="decommissioned on 10 December")
    assert await alerts(world, 5) == {}
    assert set(await alerts(world, 60)) == {"App X", "Web Shop"}
    assert await facts_of(world, "App X", 5) == ["Server A"]


async def test_filter_by_entity(sessions: Sessions) -> None:
    world = World(sessions)
    await build_chain(world)
    await status(world, "Server A", "decommissioned", 20)
    key = next(i for i, n in (await names(sessions)).items() if n == "Web Shop")
    async with sessions() as session:
        [row] = await list_impacts(session, world.workspace, entity_id=key)
    assert row.entity_id == key


async def test_workspaces_are_separate(sessions: Sessions) -> None:
    mine, theirs = World(sessions), World(sessions)
    await build_chain(mine)
    await build_chain(theirs)
    await status(mine, "Server A", "decommissioned", 20)
    assert await alerts(theirs) == {}
    # Even a wrong call with another workspace's ids finds nothing.
    memory = (await mine.memories())[-1]
    async with sessions.begin() as session:
        await refresh_impacts(session, uuid4(), {memory.subject_entity_id})
    assert set(await alerts(mine)) == {"App X", "Web Shop"}


async def test_database_refuses_impacts_across_workspaces(sessions: Sessions) -> None:
    mine, theirs = World(sessions), World(sessions)
    await mine.version("3.12", 0)
    await theirs.version("3.12", 0)
    async with sessions() as session:
        rows = list(await session.scalars(select(Memory)))
    a = next(m for m in rows if m.workspace_id == mine.workspace)
    b = next(m for m in rows if m.workspace_id == theirs.workspace)
    for cause, entity, rule in (
        (b.id, a.subject_entity_id, "fk_impacts_cause"),
        (a.id, b.subject_entity_id, "fk_impacts_entity"),
    ):
        with pytest.raises(IntegrityError, match=rule):
            async with sessions.begin() as session:
                session.add(
                    Impact(
                        workspace_id=mine.workspace,
                        cause_memory_id=cause,
                        entity_id=entity,
                        path=[],
                        memory_ids=[],
                        starts_at=at(0),
                    )
                )


Step = tuple[str, str, str, float, bool]


async def play(world: World, steps: list[Step]) -> set[tuple[str, datetime, datetime | None]]:
    for kind, who, what, day, negated in steps:
        if kind == "depends":
            await depends(world, who, what, day, negated=negated)
        else:
            await status(world, who, what, day)
    known = await names(world.sessions)
    async with world.sessions() as session:
        rows = await list_impacts(session, world.workspace)
    return {(known[row.entity_id], row.starts_at, row.ends_at) for row in rows}


@pytest.mark.parametrize("seed", range(5))
async def test_arrival_order_does_not_matter(sessions: Sessions, seed: int) -> None:
    rng = random.Random(seed)
    nodes = ["Node A", "Node B", "Node C", "Node D"]
    days = iter(rng.sample(range(60), 20))
    steps: list[Step] = []
    for _ in range(6):
        who, what = rng.sample(nodes, 2)
        steps.append(("depends", who, what, next(days), False))
    who, what = steps[0][1], steps[0][2]
    steps.append(("depends", who, what, next(days), True))
    steps.append(("status", nodes[0], "decommissioned", next(days), False))
    steps.append(("status", nodes[1], "retired", next(days), False))
    steps.append(("status", nodes[0], "running", next(days), False))
    expected = await play(World(sessions), sorted(steps, key=lambda step: step[3]))
    for _ in range(3):
        shuffled = rng.sample(steps, len(steps))
        assert await play(World(sessions), shuffled) == expected, shuffled


async def test_dependency_and_retirement_at_the_same_moment(sessions: Sessions) -> None:
    for _ in range(5):
        world = World(sessions)
        await build_chain(world)
        await asyncio.gather(
            status(world, "Server A", "decommissioned", 20),
            depends(world, "Mail", "Web Shop", 3),
            depends(world, "Phone", "Server A", 3),
        )
        assert set(await alerts(world)) == {"App X", "Web Shop", "Mail", "Phone"}


async def test_a_fact_ends_by_itself(sessions: Sessions) -> None:
    world = World(sessions)
    await status(world, "Server A", "running", 0)
    until = {"end_time": "2026-11-06", "end_precision": "day", "end_expression": "until 6 November"}
    item = fact(predicate="has_status", object="maintenance", **until)
    await world.tell(item, day=2, text="Server A is in maintenance until 6 November")
    assert await facts_of(world, "Server A", 4) == ["maintenance"]
    # Nobody said that it is running again, so after the end nothing is known to be true.
    assert await facts_of(world, "Server A", 10) == []
    [_, maintenance] = await world.memories()
    assert maintenance.status == "active" and maintenance.valid_to is not None
    await status(world, "Server A", "running", 12)
    assert [s for _, s in await world.state()][1:] == ["active", "active"]
