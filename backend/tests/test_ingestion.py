import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import EMBEDDING_DIMENSIONS, Entity, Predicate
from app.schemas.ingestion import EventTime, IngestRequest
from app.services.extraction.ingestion import IngestionService
from app.services.llm.provider import LLMOutputError
from tests.fakes import FakeLLM, fact, reply

pytestmark = [pytest.mark.anyio, pytest.mark.db]
Sessions = async_sessionmaker[AsyncSession]


class FakeEmbedder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.fail_on = fail_on

    async def embed(self, text: str) -> list[float]:
        if text == self.fail_on:
            raise RuntimeError("embedding failed")
        return [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


async def test_two_spellings_resolve_to_one_entity_and_predicate(sessions: Sessions) -> None:
    llm = FakeLLM(
        reply(
            fact(subject="Server A", predicate="runs python", cardinality="multi"),
            fact(subject="server-a", predicate="uses_python_version", object="3.13"),
        )
    )
    service = IngestionService(sessions, llm, FakeEmbedder())
    first, second = await service.ingest(uuid4(), IngestRequest(text="anything"))
    assert first.subject_entity_id == second.subject_entity_id
    assert first.predicate == second.predicate == "uses_python_version"
    assert first.cardinality == "single"
    assert [first.object_value, second.object_value] == ["3.12", "3.13"]
    assert first.event_time is None


async def test_callers_context_wins(sessions: Sessions) -> None:
    items = [{"key": "setting", "value": "home"}, {"key": "season", "value": "summer"}]
    service = IngestionService(sessions, FakeLLM(reply(fact(context=items))), FakeEmbedder())
    request = IngestRequest(text="x", context={"setting": "work"})
    result = await service.ingest(uuid4(), request)
    assert result[0].context == {"setting": "work", "season": "summer"}


async def test_negation_and_local_day_reach_the_result(sessions: Sessions) -> None:
    item = fact(
        negated=True, event_time="2026-11-29", time_precision="day", time_expression="yesterday"
    )
    service = IngestionService(sessions, FakeLLM(reply(item)), FakeEmbedder())
    request = IngestRequest(
        text="not since yesterday",
        timestamp=datetime(2026, 11, 29, 20, 30, tzinfo=UTC),  # already the 30th in India
        timezone="Asia/Kolkata",
    )
    result = (await service.ingest(uuid4(), request))[0]
    assert result.negated
    assert result.event_time == EventTime(
        start=datetime(2026, 11, 28, 18, 30, tzinfo=UTC),
        end=datetime(2026, 11, 29, 18, 30, tzinfo=UTC),
        precision="day",
    )


async def count(sessions: Sessions, *, new_predicates: bool = False) -> int:
    query = select(func.count()).select_from(Entity)
    if new_predicates:
        query = select(func.count()).select_from(Predicate).where(Predicate.name == "has_colour")
    async with sessions() as session:
        return await session.scalar(query) or 0


async def test_bad_llm_output_saves_no_entities(sessions: Sessions) -> None:
    service = IngestionService(sessions, FakeLLM("x", "x", "x"), FakeEmbedder())
    with pytest.raises(LLMOutputError):
        await service.ingest(uuid4(), IngestRequest(text="x"))
    assert await count(sessions) == 0


async def test_failure_halfway_rolls_everything_back(sessions: Sessions) -> None:
    llm = FakeLLM(reply(fact(subject="Alpha", predicate="has_colour"), fact(subject="Beta")))
    service = IngestionService(sessions, llm, FakeEmbedder(fail_on="beta"))
    with pytest.raises(RuntimeError):
        await service.ingest(uuid4(), IngestRequest(text="x"))
    assert await count(sessions) == 0
    assert await count(sessions, new_predicates=True) == 0


async def test_opposite_orders_do_not_deadlock(sessions: Sessions) -> None:
    workspace = uuid4()
    facts = [
        fact(subject=name, predicate=f"has_{name}") for name in ("ant", "bee", "cat", "dog", "elk")
    ]
    services = [
        IngestionService(sessions, FakeLLM(reply(*order)), FakeEmbedder())
        for order in (facts, facts[::-1]) * 5
    ]
    results = await asyncio.gather(
        *[service.ingest(workspace, IngestRequest(text="x")) for service in services]
    )
    assert len({item.subject_entity_id for result in results for item in result}) == 5
    assert await count(sessions) == 5
