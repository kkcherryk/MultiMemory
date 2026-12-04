import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import EMBEDDING_DIMENSIONS, Memory, Source
from app.schemas.ingestion import EventTime, ExtractedFact, IngestRequest, SourceInfo
from app.schemas.store import MemoryFilter, MemoryStatus
from app.services.extraction.batch import ingest_batch, parse_json
from app.services.extraction.ingestion import IngestionService
from app.services.resolution.judge import LLMJudge
from app.services.store.errors import RecordNotFoundError
from app.services.store.memories import (
    get_memory,
    list_memories,
    memory_text,
    save_memory,
    set_status,
)
from app.services.store.service import MemoryService
from tests.factories import NOW, VECTOR, Ids, seed, stored_memory
from tests.fakes import FakeEmbedder, FakeLLM, fact, reply

Sessions = async_sessionmaker[AsyncSession]


def extracted(ids: Ids | None = None, **changes: object) -> ExtractedFact:
    values: dict[str, object] = {
        "workspace_id": ids.workspace if ids else uuid4(),
        "subject_entity_id": ids.entity if ids else uuid4(),
        "subject_name": "Server A",
        "entity_match": "exact",
        "predicate": "uses_python_version",
        "cardinality": "single",
        "predicate_is_new": False,
        "object_value": "3.12",
        "context": {},
        "negated": False,
        "event_time": None,
        "observed_at": NOW,
        "confidence": 0.9,
        "raw_text": "Server A uses Python 3.12",
        "source": SourceInfo(type="system_log", name="cron"),
    }
    return ExtractedFact.model_validate({**values, **changes})


def test_memory_text() -> None:
    assert memory_text(extracted()) == "Server A uses python version 3.12"
    changed = extracted(negated=True, context={"setting": "work", "env": "prod"})
    assert (
        memory_text(changed) == "Server A not uses python version 3.12 (env: prod, setting: work)"
    )


@pytest.mark.parametrize("bad", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"status": "x"}])
def test_bad_filter(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MemoryFilter.model_validate(bad)


@pytest.mark.parametrize("bad", [{"text": "a\x00b"}, {"text": "a", "context": {"k": "\x00"}}])
def test_text_postgres_cannot_store_is_rejected_early(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="NUL"):
        IngestRequest.model_validate(bad)


async def save(sessions: Sessions, ids: Ids, **changes: object) -> Memory:
    async with sessions.begin() as session:
        return await save_memory(session, extracted(ids, **changes), ids.source, VECTOR)


@pytest.mark.db
@pytest.mark.anyio
async def test_unknown_time_is_marked_assumed(sessions: Sessions) -> None:
    memory = await save(sessions, await seed(sessions))
    assert (memory.valid_from, memory.valid_from_latest) == (NOW, NOW)
    assert (memory.valid_from_basis, memory.valid_from_precision) == ("assumed", None)
    assert memory.valid_to is None
    assert memory.status == "active"


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize(
    ("start", "end", "latest"),
    [
        (datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC), None),
        # "this month" cannot have begun after it was written down
        (datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC), NOW),
        # a plan for the future keeps its whole period
        (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC), None),
    ],
)
async def test_stated_time_keeps_its_range(
    sessions: Sessions, start: datetime, end: datetime, latest: datetime | None
) -> None:
    when = EventTime(start=start, end=end, precision="month")
    memory = await save(sessions, await seed(sessions), event_time=when)
    assert (memory.valid_from, memory.valid_from_latest) == (start, latest or end)
    assert (memory.valid_from_basis, memory.valid_from_precision) == ("stated", "month")


@pytest.mark.db
@pytest.mark.anyio
async def test_negation_and_context_are_saved(sessions: Sessions) -> None:
    ids = await seed(sessions)
    saved = await save(sessions, ids, negated=True, context={"setting": "work"})
    async with sessions() as session:
        found = await get_memory(session, ids.workspace, saved.id)
    assert found.negated
    assert found.context == {"setting": "work"}


@pytest.mark.db
@pytest.mark.anyio
async def test_other_workspaces_see_nothing(sessions: Sessions) -> None:
    ids = await seed(sessions)
    memory = await save(sessions, ids)
    async with sessions() as session:
        assert await list_memories(session, uuid4()) == ([], 0)
        with pytest.raises(RecordNotFoundError):
            await get_memory(session, uuid4(), memory.id)
        with pytest.raises(RecordNotFoundError):
            await set_status(session, uuid4(), memory.id, "rejected")


@pytest.mark.db
@pytest.mark.anyio
async def test_filters(sessions: Sessions) -> None:
    ids = await seed(sessions)
    active = await save(sessions, ids)
    rejected = await save(sessions, ids)
    async with sessions.begin() as session:
        await set_status(session, ids.workspace, rejected.id, "rejected")

    async def find(**wanted: object) -> set[UUID]:
        async with sessions() as session:
            chosen = MemoryFilter.model_validate(wanted)
            rows, total = await list_memories(session, ids.workspace, chosen)
        assert len(rows) == total
        return {row.id for row in rows}

    both = {active.id, rejected.id}
    assert await find() == both
    assert await find(status="active") == {active.id}
    assert await find(subject_entity_id=ids.entity, source_id=ids.source) == both
    assert await find(predicate="uses_python_version") == both
    assert await find(predicate="lives_in") == set()
    assert await find(subject_entity_id=uuid4()) == set()
    assert await find(source_id=uuid4()) == set()


@pytest.mark.db
@pytest.mark.anyio
async def test_pages_show_every_row_once_even_with_equal_times(sessions: Sessions) -> None:
    ids = await seed(sessions)
    async with sessions.begin() as session:
        session.add_all([stored_memory(ids, recorded_at=NOW) for _ in range(5)])
    seen: list[UUID] = []
    async with sessions() as session:
        for offset in (0, 2, 4):
            page = MemoryFilter(limit=2, offset=offset)
            rows, total = await list_memories(session, ids.workspace, page)
            assert total == 5
            seen += [row.id for row in rows]
    assert len(seen) == len(set(seen)) == 5


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize("status", ["rejected", "merged"])
async def test_retiring_records_when_and_can_be_undone(
    sessions: Sessions, status: MemoryStatus
) -> None:
    ids = await seed(sessions)
    memory = await save(sessions, ids)
    async with sessions.begin() as session:
        retired = await set_status(session, ids.workspace, memory.id, status)
        first = retired.invalidated_at
        assert first is not None
        assert first > retired.recorded_at
        again = await set_status(session, ids.workspace, memory.id, "historical", valid_to=NOW)
        assert again.invalidated_at == first  # still the first time we stopped using it
        back = await set_status(session, ids.workspace, memory.id, "active")
        assert (back.invalidated_at, back.valid_to) == (None, None)


@pytest.mark.db
@pytest.mark.anyio
async def test_disputed_stays_in_service(sessions: Sessions) -> None:
    ids = await seed(sessions)
    memory = await save(sessions, ids)
    async with sessions.begin() as session:
        changed = await set_status(session, ids.workspace, memory.id, "disputed")
    assert changed.invalidated_at is None


@pytest.mark.db
@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "valid_to"),
    [
        ("historical", None),
        ("active", NOW),
        ("historical", NOW - timedelta(days=1)),
        ("historical", NOW.replace(tzinfo=None)),
    ],
)
async def test_bad_status_change(
    sessions: Sessions, status: MemoryStatus, valid_to: datetime | None
) -> None:
    ids = await seed(sessions)
    memory = await save(sessions, ids)
    async with sessions() as session:
        with pytest.raises(ValueError, match=r"valid_to|before it began"):
            await set_status(session, ids.workspace, memory.id, status, valid_to=valid_to)


@pytest.mark.db
@pytest.mark.anyio
async def test_second_writer_waits_and_sees_the_first_change(sessions: Sessions) -> None:
    ids = await seed(sessions)
    memory = await save(sessions, ids)
    async with sessions() as first, sessions() as second:
        stale = await get_memory(second, ids.workspace, memory.id)
        await set_status(first, ids.workspace, memory.id, "rejected")
        waiting = asyncio.create_task(get_memory(second, ids.workspace, memory.id, lock=True))
        await asyncio.sleep(0.2)
        assert not waiting.done()
        await first.commit()
        assert (await waiting).status == "rejected"
        assert stale.status == "rejected"


def service(sessions: Sessions, llm: FakeLLM, fail_on: str | None = None) -> MemoryService:
    embedder = FakeEmbedder(fail_on)
    ingestion = IngestionService(sessions, llm, embedder)
    settings = Settings()
    return MemoryService(
        sessions, ingestion, embedder, settings.trust_defaults, LLMJudge(llm), settings.resolution
    )


async def count(sessions: Sessions, model: type[Memory] | type[Source]) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


@pytest.mark.db
@pytest.mark.anyio
async def test_text_becomes_saved_memories(sessions: Sessions) -> None:
    workspace = uuid4()
    llm = FakeLLM(reply(fact(), fact(subject="user", predicate="likes", object="tea")))
    request = IngestRequest(text="x", source=SourceInfo(type="system_log", name="cron"))
    facts = await service(sessions, llm).ingest(workspace, request)
    async with sessions() as session:
        rows, total = await list_memories(session, workspace)
        source = (await session.scalars(select(Source))).one()
    assert total == 2
    assert {row.id for row in rows} == {item.memory_id for item in facts}
    assert {row.source_id for row in rows} == {source.id}
    assert source.trust_score == 0.9
    assert len(rows[0].embedding) == EMBEDDING_DIMENSIONS


@pytest.mark.db
@pytest.mark.anyio
async def test_no_facts_saves_nothing(sessions: Sessions) -> None:
    assert await service(sessions, FakeLLM(reply())).ingest(uuid4(), IngestRequest(text="x")) == []
    assert await count(sessions, Source) == 0


@pytest.mark.db
@pytest.mark.anyio
async def test_embedding_failure_saves_no_memory(sessions: Sessions) -> None:
    llm = FakeLLM(reply(fact(), fact(object="3.13")))
    broken = service(sessions, llm, fail_on="Server A uses python version 3.13")
    with pytest.raises(RuntimeError):
        await broken.ingest(uuid4(), IngestRequest(text="x"))
    assert await count(sessions, Memory) == 0


@pytest.mark.db
@pytest.mark.anyio
async def test_save_failure_halfway_rolls_everything_back(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def fail_second(*args: object, **more: object) -> Memory:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("disk full")
        return await save_memory(*args, **more)  # type: ignore[arg-type]

    monkeypatch.setattr("app.services.resolution.engine.save_memory", fail_second)
    llm = FakeLLM(reply(fact(), fact(object="3.13")))
    with pytest.raises(RuntimeError):
        await service(sessions, llm).ingest(uuid4(), IngestRequest(text="x"))
    assert calls == 2
    assert await count(sessions, Memory) == 0
    assert await count(sessions, Source) == 0


@pytest.mark.db
@pytest.mark.anyio
async def test_batch_saves_memories_too(sessions: Sessions) -> None:
    llm = FakeLLM(reply(fact()), reply(fact(object="3.13")))
    rows = parse_json('[{"text": "a"}, {"text": ""}, {"text": "b"}]')
    result = await ingest_batch(service(sessions, llm), uuid4(), rows)
    assert result.failed == 1
    assert await count(sessions, Memory) == 2


def test_an_end_in_the_past_without_a_start() -> None:
    from app.schemas.ingestion import EventTime
    from app.services.store.memories import stated_end, valid_range

    april = EventTime(start=NOW.replace(month=4), end=NOW.replace(month=5), precision="month")
    told = extracted().model_copy(update={"end_time": april, "event_time": None})
    assert valid_range(told) == (april.start, april.start)
    assert stated_end(told) == april.end
    later = told.model_copy(
        update={"end_time": april.model_copy(update={"end": NOW.replace(year=2027)})}
    )
    assert valid_range(later) == (later.observed_at, later.observed_at)
