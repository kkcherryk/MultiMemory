"""The contradiction engine on a real database."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import Decision, Memory, MemoryEdge
from app.schemas.ingestion import ExtractedFact, IngestRequest, SourceInfo, SourceType
from app.schemas.resolution import Claim, Verdict
from app.services.extraction.ingestion import IngestionService
from app.services.store.service import MemoryService
from tests.fakes import FakeEmbedder, FakeLLM, fact, reply

Sessions = async_sessionmaker[AsyncSession]
T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)


def verdict(relation: str, order: str = "unsure") -> Verdict:
    return Verdict.model_validate(
        {"relation": relation, "order": order, "confidence": 0.9, "reason": "Because."}
    )


class FakeJudge:
    def __init__(self, answer: Verdict | None = None) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []

    async def compare(self, new: Claim, old: Claim) -> Verdict:
        self.asked.append((new.value, old.value))
        assert self.answer, "the judge must not be asked here"
        return self.answer


class World:
    """One workspace, with short ways to tell it things and look at the result."""

    def __init__(self, sessions: Sessions, judge: FakeJudge | None = None) -> None:
        self.sessions = sessions
        self.workspace = uuid4()
        self.judge = judge or FakeJudge()

    async def tell(
        self,
        *facts: dict[str, object],
        day: float = 0,
        source: SourceType = "system_log",
        name: str = "cron",
        context: dict[str, str] | None = None,
        text: str = "text",
    ) -> list[ExtractedFact]:
        embedder = FakeEmbedder()
        ingestion = IngestionService(self.sessions, FakeLLM(reply(*facts)), embedder)
        settings = Settings()
        service = MemoryService(
            self.sessions,
            ingestion,
            embedder,
            settings.trust_defaults,
            self.judge,
            settings.resolution,
        )
        request = IngestRequest(
            text=text,
            timestamp=T0 + timedelta(days=day),
            source=SourceInfo(type=source, name=name),
            context=context or {},
        )
        return await service.ingest(self.workspace, request)

    async def version(self, value: str, day: float, **how: object) -> ExtractedFact:
        negated = bool(how.pop("negated", False))
        item = fact(object=value, negated=negated)
        return (await self.tell(item, day=day, **how))[0]  # type: ignore[arg-type]

    async def memories(self) -> list[Memory]:
        async with self.sessions() as session:
            return list(await session.scalars(select(Memory).order_by(Memory.recorded_at)))

    async def state(self) -> list[tuple[str, str]]:
        return [(m.object_value, m.status) for m in await self.memories()]

    async def decisions(self) -> list[Decision]:
        async with self.sessions() as session:
            return list(await session.scalars(select(Decision).order_by(Decision.created_at)))

    async def edges(self) -> set[tuple[UUID, UUID, str]]:
        async with self.sessions() as session:
            rows = await session.scalars(select(MemoryEdge))
            return {(e.from_memory_id, e.to_memory_id, e.type) for e in rows}


def test_limits_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESOLUTION__REJECT_MAX_TRUST", "0.3")
    limits = Settings().resolution
    assert (limits.reject_max_trust, limits.protect_min_trust) == (0.3, 0.8)
    monkeypatch.setenv("RESOLUTION__REJECT_MAX_TRUST", "3")
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.db
@pytest.mark.anyio
async def test_canonical_example(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", 0)
    result = await world.version("3.12", 14)
    old, new = await world.memories()
    assert (old.status, new.status) == ("historical", "active")
    assert old.valid_to == new.valid_from == T0 + timedelta(days=14)
    assert old.invalidated_at is not None
    assert await world.edges() == {(new.id, old.id, "supersedes")}
    assert result.action == "REPLACE"
    last = (await world.decisions())[-1]
    assert (last.action, last.method) == ("REPLACE", "rule")
    assert last.candidate_memory_ids == [old.id]
    assert last.explanation == result.explanation
    assert "14 days newer" in last.explanation


@pytest.mark.db
@pytest.mark.anyio
async def test_every_fact_gets_one_decision(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(), fact(subject="Server B"), fact(object="3.12"))
    assert [d.action for d in await world.decisions()] == ["COEXIST", "COEXIST", "MERGE"]


@pytest.mark.db
@pytest.mark.anyio
async def test_merge_raises_confidence_only_for_new_sources(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)

    async def confidence() -> float:
        return (await world.memories())[0].confidence

    assert await confidence() == pytest.approx(0.9)
    await world.version("Python 3.12", 1)
    assert await confidence() == pytest.approx(0.9)  # the same source again
    await world.version("3.12", 2, name="agent")
    raised = await confidence()
    assert 0.9 < raised < 1
    await world.version("3.12", 3, name="agent")  # already confirmed it once
    assert await confidence() == raised
    assert [s for _, s in await world.state()] == ["active", "merged", "merged", "merged"]


@pytest.mark.db
@pytest.mark.anyio
async def test_late_repeat_takes_the_lead(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", 0)
    await world.version("3.12", 20)
    await world.version("3.12", 10)
    first, late, lead = await world.memories()
    assert [first.status, late.status, lead.status] == ["historical", "merged", "active"]
    assert first.valid_to == lead.valid_from == T0 + timedelta(days=10)
    assert (late.id, lead.id, "duplicate_of") in await world.edges()


@pytest.mark.db
@pytest.mark.anyio
async def test_merged_value_returns_when_history_changes(sessions: Sessions) -> None:
    world = World(sessions)
    for value, day in (("3.10", 0), ("3.12", 10), ("3.12", 30), ("3.10", 20)):
        await world.version(value, day)
    active = [m for m in await world.memories() if m.status == "active"]
    assert [(m.object_value, m.valid_from) for m in active] == [("3.12", T0 + timedelta(days=30))]


@pytest.mark.db
@pytest.mark.anyio
async def test_reject_weak_source(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    result = await world.version("2.7", 5, source="web", name="blog")
    assert result.action == "REJECT"
    assert await world.state() == [("3.12", "active"), ("2.7", "rejected")]
    # Rejected facts take no part in later decisions.
    assert (await world.version("2.7", 6, source="web", name="blog")).action == "REJECT"


@pytest.mark.db
@pytest.mark.anyio
async def test_out_of_order(sessions: Sessions) -> None:
    world = World(sessions)
    for value, day in (("3.12", 20), ("3.8", 0), ("3.10", 10)):
        await world.version(value, day)
    found = {m.object_value: (m.status, m.valid_to) for m in await world.memories()}
    assert found == {
        "3.12": ("active", None),
        "3.10": ("historical", T0 + timedelta(days=20)),
        "3.8": ("historical", T0 + timedelta(days=10)),
    }


@pytest.mark.db
@pytest.mark.anyio
async def test_context_and_multi_value_coexist(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.10", 0, context={"env": "staging"})
    await world.version("3.12", 5, context={"env": "production"})
    await world.tell(
        fact(subject="user", predicate="likes", object="tea1"),
        fact(subject="user", predicate="likes", object="coffee2"),
    )
    assert {status for _, status in await world.state()} == {"active"}
    assert sum(kind == "coexists_with" for _, _, kind in await world.edges()) == 2


@pytest.mark.db
@pytest.mark.anyio
async def test_refine(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    assert (await world.version("3.12.1", 5)).action == "UPDATE"
    assert await world.state() == [("3.12", "active"), ("3.12.1", "active")]


@pytest.mark.db
@pytest.mark.anyio
async def test_denial_ends_the_fact(sessions: Sessions) -> None:
    world = World(sessions)
    await world.version("3.12", 0)
    await world.version("3.12", 5, negated=True)
    assert await world.state() == [("3.12", "historical"), ("3.12", "active")]


@pytest.mark.db
@pytest.mark.anyio
async def test_dislikes_ends_likes(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(subject="user", predicate="likes", object="tea"), day=0)
    await world.tell(fact(subject="user", predicate="dislikes", object="tea"), day=5)
    assert [s for _, s in await world.state()] == ["historical", "active"]


@pytest.mark.db
@pytest.mark.anyio
async def test_two_facts_at_the_same_time_are_flagged(sessions: Sessions) -> None:
    judge = FakeJudge(verdict("conflict"))
    world = World(sessions, judge)
    result = await world.tell(
        fact(object="3.10"), fact(object="3.12"), text="Server A now uses 3.10 and 3.12"
    )
    assert result[1].action == "FLAG_FOR_REVIEW"
    assert await world.state() == [("3.10", "active"), ("3.12", "disputed")]
    # The first try was rolled back to ask the judge, and left nothing behind.
    assert judge.asked == [("3.12", "3.10")]
    assert len(await world.decisions()) == 2
    assert (await world.decisions())[1].method == "llm"


@pytest.mark.db
@pytest.mark.anyio
async def test_judge_merges_a_paraphrase(sessions: Sessions) -> None:
    world = World(sessions, FakeJudge(verdict("same")))
    for city, day in (("Bangalore", 0), ("Bengaluru", 5)):
        await world.tell(fact(subject="user", predicate="lives_in", object=city), day=day)
    assert await world.state() == [("Bangalore", "active"), ("Bengaluru", "merged")]


@pytest.mark.db
@pytest.mark.anyio
async def test_similar_new_predicate_is_judged(sessions: Sessions) -> None:
    world = World(sessions, FakeJudge(verdict("conflict")))
    await world.tell(fact(subject="user", predicate="lives_in", object="Chennai"), day=0)
    await world.tell(fact(subject="user", predicate="has_home_in", object="Hyderabad"), day=5)
    assert await world.state() == [("Chennai", "historical"), ("Hyderabad", "active")]


@pytest.mark.db
@pytest.mark.anyio
async def test_reviewed_predicates_are_never_compared(sessions: Sessions) -> None:
    world = World(sessions)
    await world.tell(fact(subject="user", predicate="lives_in", object="Chennai"), day=0)
    await world.tell(fact(subject="user", predicate="works_at", object="Infosys"), day=5)
    assert world.judge.asked == []


@pytest.mark.db
@pytest.mark.anyio
async def test_questions_are_limited(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.store.service.MAX_VERDICTS_PER_FACT", 0)
    world = World(sessions)
    result = await world.tell(
        fact(object="3.10"), fact(object="3.12"), text="Server A now uses 3.10 and 3.12"
    )
    assert result[1].action == "FLAG_FOR_REVIEW"


@pytest.mark.db
@pytest.mark.anyio
async def test_data_that_changes_while_the_judge_thinks_is_planned_again(
    sessions: Sessions,
) -> None:
    world = World(sessions)
    await world.version("3.10", 0)

    class SlowJudge(FakeJudge):
        async def compare(self, new: Claim, old: Claim) -> Verdict:
            if not self.asked:  # meanwhile, another request replaces the old fact
                other = World(sessions)
                other.workspace = world.workspace
                await other.version("3.12", 10)
            return await super().compare(new, old)

    slow = World(sessions, SlowJudge(verdict("conflict", "new_replaces")))
    slow.workspace = world.workspace
    await slow.version("3.11", 0, text="Server A now uses 3.11")
    assert ("3.12", "active") in await world.state()
    assert ("3.11", "active") not in await world.state()


@pytest.mark.db
@pytest.mark.anyio
async def test_ten_requests_at_once_leave_one_active_value(sessions: Sessions) -> None:
    world = World(sessions)
    days = [7, 2, 9, 4, 0, 8, 1, 6, 3, 5]
    await asyncio.gather(*[world.version(f"3.{day}", day) for day in days])
    memories = sorted(await world.memories(), key=lambda m: m.valid_from)
    assert [m.status for m in memories] == ["historical"] * 9 + ["active"]
    for old, new in zip(memories, memories[1:], strict=False):
        assert old.valid_to == new.valid_from
    assert len(await world.decisions()) == 10


@pytest.mark.db
@pytest.mark.anyio
async def test_failure_halfway_undoes_status_changes_too(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(sessions)
    await world.version("3.10", 0)

    async def broken(*args: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr("app.services.resolution.engine.record_decision", broken)
    with pytest.raises(RuntimeError):
        await world.version("3.12", 5)
    assert await world.state() == [("3.10", "active")]
    assert await world.edges() == set()


@pytest.mark.db
@pytest.mark.anyio
async def test_workspaces_do_not_affect_each_other(sessions: Sessions) -> None:
    mine, theirs = World(sessions), World(sessions)
    await mine.version("3.10", 0)
    await theirs.version("3.12", 5)
    assert {s for _, s in await mine.state()} == {"active"}
