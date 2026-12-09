"""The REST API on a real database."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api import deps
from app.api.deps import build_services, get_reader
from app.core.config import Settings
from app.main import app
from app.models import Memory
from app.services.auth.accounts import Caller
from app.services.llm.provider import LLMUnavailableError
from app.services.store.memories import set_status
from tests.fakes import FakeEmbedder, FakeLLM, fact, reply
from tests.test_dependencies import World, build_chain, depends, status
from tests.test_engine import T0
from tests.test_query import parsed

Sessions = async_sessionmaker[AsyncSession]
pytestmark = [pytest.mark.db, pytest.mark.anyio]


class Api:
    def __init__(self, sessions: Sessions, client: httpx.AsyncClient) -> None:
        self.sessions = sessions
        self.client = client
        self.world = World(sessions)
        app.dependency_overrides[deps.get_caller] = lambda: Caller(
            self.world.workspace, "write", user_id=uuid4(), role="owner"
        )

    def llm(self, *replies: str | Exception) -> None:
        engine = self.sessions.kw["bind"]
        assert isinstance(engine, AsyncEngine)
        services = build_services(
            Settings(),
            engine,
            self.client,
            provider=FakeLLM(*replies),
            embedder=FakeEmbedder(),
        )
        app.dependency_overrides[deps.get_services] = lambda: services

    async def get(self, path: str, expect: int = 200, **params: Any) -> Any:  # noqa: ANN401
        response = await self.client.get(path, params=params)
        assert response.status_code == expect, response.text
        return response.json()

    async def post(self, path: str, body: object, expect: int = 200) -> Any:  # noqa: ANN401
        response = await self.client.post(path, json=body)
        assert response.status_code == expect, response.text
        return response.json()

    async def code(self, method: str, path: str, **how: Any) -> tuple[int, str]:  # noqa: ANN401
        response = await self.client.request(method, path, **how)
        return response.status_code, response.json()["error"]["code"]

    async def state(self) -> list[tuple[str, str, int | None]]:
        """Value, status and the day on which it ended."""
        return [
            (m.object_value, m.status, None if m.valid_to is None else (m.valid_to - T0).days)
            for m in await self.world.memories()
        ]

    async def conflict(self) -> Any:  # noqa: ANN401
        [found] = (await self.get("/conflicts"))["items"]
        return found

    async def resolve(self, answer: str, expect: int = 200, **more: Any) -> Any:  # noqa: ANN401
        found = await self.conflict()
        body = {"answer": answer, "reason": "I checked", "version": found["version"], **more}
        return await self.post(f"/conflicts/{found['memory']['id']}/resolve", body, expect)


@pytest.fixture
async def api(sessions: Sessions) -> AsyncIterator[Api]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        made = Api(sessions, client)
        made.llm()
        yield made
    app.dependency_overrides.clear()


async def dispute(api: Api, value: str, day: float, **how: Any) -> None:  # noqa: ANN401
    """A fact whose text is not sure, so it goes to the inbox."""
    await api.world.tell(fact(object=value, confidence=0.5), day=day, **how)


# --- Ingest and query ---


async def test_ingest_tells_what_was_decided(api: Api) -> None:
    api.llm(reply(fact(object="3.10")), reply(fact(object="3.12")))
    first = {"text": "It uses 3.10", "timestamp": "2026-11-01T12:00:00Z"}
    assert (await api.post("/ingest", first, 201))["facts"][0]["action"] == "COEXIST"
    second = {
        "text": "It uses 3.12",
        "timestamp": "2026-11-14T12:00:00Z",
        "source": {"type": "system_log", "name": "cron"},
    }
    [made] = (await api.post("/ingest", second, 201))["facts"]
    assert made["action"] == "REPLACE" and made["explanation"].startswith("Replaced: ")
    assert await api.state() == [("3.10", "historical", 13), ("3.12", "active", None)]
    assert UUID(made["memory_id"]) == (await api.world.memories())[1].id


async def test_batch_keeps_good_rows(api: Api) -> None:
    api.llm(reply(fact(object="3.10")), LLMUnavailableError("busy"), reply(fact(object="3.12")))
    rows = [
        {"text": text, "timestamp": f"2026-11-0{day}T12:00:00Z"}
        for day, text in enumerate(["a", "b", "c"], start=1)
    ]
    result = await api.post("/ingest/batch", rows)
    assert [bool(row["error"]) for row in result["results"]] == [False, True, False]
    assert [v for v, _, _ in await api.state()] == ["3.10", "3.12"]


async def test_query_answers_and_changes_nothing(api: Api) -> None:
    await api.world.version("3.12", 0)
    api.llm(json.dumps(parsed()), LLMUnavailableError("busy"))
    before = await api.state()
    answer = await api.post(
        "/query", {"text": "Which Python does Server A use?", "timestamp": "2026-11-30T12:00:00Z"}
    )
    assert answer["status"] == "answered"
    [cited] = answer["citations"]
    assert cited["memory_ids"] == [str((await api.world.memories())[0].id)]
    assert await api.state() == before


async def test_readers_cannot_write(api: Api) -> None:
    await api.world.version("3.12", 0)
    engine = api.sessions.kw["bind"]
    services = build_services(Settings(), engine, api.client, provider=FakeLLM())
    reader = get_reader(services)
    session = await anext(reader)
    [memory] = await api.world.memories()
    with pytest.raises(DBAPIError, match="read-only"):
        await set_status(session, api.world.workspace, memory.id, "rejected")
    await session.rollback()
    await reader.aclose()


# --- Reading ---


async def migrated(api: Api) -> None:
    await api.world.version("3.10", 0)
    await api.world.version("3.12", 10)


async def test_memories(api: Api) -> None:
    await migrated(api)
    page = await api.get("/memories")
    assert (page["total"], page["limit"], page["offset"]) == (2, 50, 0)
    newest, oldest = page["items"]
    assert (newest["value"], newest["status"], newest["state"]) == ("3.12", "active", "current")
    assert (oldest["value"], oldest["status"], oldest["state"]) == ("3.10", "historical", "past")
    assert newest["entity"] == "Server A" and newest["source"]["name"] == "cron"
    assert "embedding" not in newest


@pytest.mark.parametrize(
    ("params", "values"),
    [
        ({"status": "historical"}, ["3.10"]),
        ({"predicate": "uses_python_version"}, ["3.12", "3.10"]),
        ({"predicate": "lives_in"}, []),
        ({"limit": 1}, ["3.12"]),
        ({"limit": 1, "offset": 1}, ["3.10"]),
        ({"entity_id": str(uuid4())}, []),
        ({"source_id": str(uuid4())}, []),
    ],
)
async def test_memory_filters(api: Api, params: dict[str, Any], values: list[str]) -> None:
    await migrated(api)
    page = await api.get("/memories", **params)
    assert [item["value"] for item in page["items"]] == values


@pytest.mark.parametrize(
    "path",
    [
        "/memories?limit=0",
        "/memories?limit=101",
        "/memories?offset=-1",
        "/memories?offset=99999999999999999999",
        "/memories?status=deleted",
        "/memories?entity_id=1",
        "/memories?predicate=%00",
        "/entities?search=%00",
        "/memories/1",
        "/decisions?action=DELETE",
        "/decisions?method=magic",
        "/impacts?at=2026-11-01T12:00:00",  # without a timezone
        "/graph?limit=201",
    ],
)
async def test_bad_parameters(api: Api, path: str) -> None:
    assert await api.code("GET", path) == (422, "invalid_request")


async def test_stored_status_is_not_the_state(api: Api) -> None:
    await migrated(api)
    await status(api.world, "Server A", "decommissioned", 15)
    by_value = {m["value"]: m for m in (await api.get("/memories"))["items"]}
    assert (by_value["3.12"]["status"], by_value["3.12"]["state"]) == ("active", "past")
    assert by_value["decommissioned"]["state"] == "current"


async def test_planned_state(api: Api) -> None:
    await api.world.version("3.14", 5000)
    [item] = (await api.get("/memories"))["items"]
    assert (item["status"], item["state"]) == ("active", "planned")


async def test_memory_detail(api: Api) -> None:
    await migrated(api)
    old, new = await api.world.memories()
    detail = await api.get(f"/memories/{old.id}")
    assert detail["memory"]["value"] == "3.10"
    [edge] = detail["edges"]
    assert (edge["from_memory_id"], edge["type"]) == (str(new.id), "supersedes")
    assert [d["action"] for d in detail["decisions"]] == ["REPLACE", "COEXIST"]
    assert detail["decisions"][0]["summary"] == "Server A uses python version 3.12"


async def test_entities(api: Api) -> None:
    await depends(api.world, "App_100%", "Server A", 0)
    names = [e["name"] for e in (await api.get("/entities"))["items"]]
    assert names == ["App_100%", "Server A"]
    for search, found in (("SERVER", 1), ("%", 1), ("_1", 1), ("e%A", 0), ("zzz", 0)):
        assert (await api.get("/entities", search=search))["total"] == found, search
    page = await api.get("/entities", limit=1, offset=1)
    assert page["items"][0]["name"] == "Server A" and page["total"] == 2
    key = page["items"][0]["id"]
    assert (await api.get(f"/entities/{key}"))["name"] == "Server A"


async def test_timeline(api: Api) -> None:
    await migrated(api)
    await depends(api.world, "Server A", "Database", 1)
    [memory, *_] = await api.world.memories()
    path = f"/entities/{memory.subject_entity_id}/timeline"
    full = await api.get(path)
    assert full["entity"]["name"] == "Server A"
    assert {t["predicate"] for t in full["timelines"]} == {"depends_on", "uses_python_version"}
    [python] = (await api.get(path, predicate="uses_python_version"))["timelines"]
    assert [p["state"] for p in python["periods"]] == ["past", "present"]
    early = (T0 + timedelta(days=5)).isoformat()
    [python] = (await api.get(path, predicate="uses_python_version", at=early))["timelines"]
    assert [p["state"] for p in python["periods"]] == ["present", "future"]
    before = await api.get(path, known_at=(memory.recorded_at - timedelta(days=1)).isoformat())
    assert before["timelines"] == []


async def test_predicates(api: Api) -> None:
    await api.world.version("3.12", 0)
    found = {p["name"]: p["cardinality"] for p in await api.get("/predicates")}
    assert found["uses_python_version"] == "single" and found["likes"] == "multi"


async def test_decisions(api: Api) -> None:
    await migrated(api)
    page = await api.get("/decisions")
    assert [d["action"] for d in page["items"]] == ["REPLACE", "COEXIST"]
    assert page["items"][0]["signals"]["cardinality"] == "single"
    assert (await api.get("/decisions", action="REPLACE"))["total"] == 1
    assert (await api.get("/decisions", method="human"))["total"] == 0
    old = (await api.world.memories())[0]
    assert (await api.get("/decisions", memory_id=str(old.id)))["total"] == 2
    page = await api.get("/decisions", limit=1, offset=1)
    assert [d["action"] for d in page["items"]] == ["COEXIST"] and page["total"] == 2


async def test_impacts(api: Api) -> None:
    await build_chain(api.world)
    await status(api.world, "Server A", "decommissioned", 10)
    found = await api.get("/impacts")
    assert [(i["entity"], i["path"]) for i in found] == [
        ("App X", ["Server A", "App X"]),
        ("Web Shop", ["Server A", "App X", "Web Shop"]),
    ]
    shop = found[1]["entity_id"]
    assert len(await api.get("/impacts", entity_id=shop)) == 1
    assert await api.get("/impacts", at=T0.isoformat()) == []


async def test_graph(api: Api) -> None:
    await build_chain(api.world)
    await status(api.world, "Server A", "decommissioned", 10)
    graph = await api.get("/graph")
    names = {e["id"]: e["name"] for e in graph["entities"]}
    marks = {e["name"]: (e["retired"], e["affected"]) for e in graph["entities"]}
    assert marks == {
        "App X": (False, True),
        "Server A": (True, False),
        "Web Shop": (False, True),
    }
    affects = {
        (names[e["source"]], names[e["target"]]) for e in graph["edges"] if e["type"] == "affects"
    }
    assert affects == {("Server A", "App X"), ("App X", "Web Shop")}
    kinds = [e["type"] for e in graph["edges"]]
    assert (kinds.count("about"), kinds.count("value")) == (3, 2)
    assert len(graph["memories"]) == 3 and not graph["truncated"]


async def test_graph_is_limited(api: Api) -> None:
    await migrated(api)
    graph = await api.get("/graph", limit=1)
    assert [m["value"] for m in graph["memories"]] == ["3.12"] and graph["truncated"]
    # The supersedes edge leads to a memory that is not shown.
    assert [e["type"] for e in graph["edges"]] == ["about"]
    both = await api.get("/graph", limit=2)
    assert not both["truncated"]
    assert "supersedes" in [e["type"] for e in both["edges"]]


async def test_graph_filters(api: Api) -> None:
    await migrated(api)
    await depends(api.world, "App X", "Server A", 1)
    await depends(api.world, "Blog", "Database", 1)
    server = (await api.world.memories())[0].subject_entity_id
    graph = await api.get("/graph", entity_id=str(server))
    assert {e["name"] for e in graph["entities"]} == {"Server A", "App X"}
    graph = await api.get("/graph", status="historical")
    assert [m["value"] for m in graph["memories"]] == ["3.10"]


async def test_unknown_ids(api: Api) -> None:
    missing = uuid4()
    for path in (
        f"/memories/{missing}",
        f"/entities/{missing}",
        f"/entities/{missing}/timeline",
        f"/graph?entity_id={missing}",
    ):
        assert await api.code("GET", path) == (404, "not_found")
    body = {"answer": "reject", "reason": "x", "version": "x"}
    path = f"/conflicts/{missing}/resolve"
    assert await api.code("POST", path, json=body) == (404, "not_found")
    path = f"/sources/{missing}"
    assert await api.code("PATCH", path, json={"trust_score": 0.5}) == (404, "not_found")


async def test_other_workspaces_are_invisible(api: Api) -> None:
    await migrated(api)
    await status(api.world, "Server A", "decommissioned", 12)
    await dispute(api, "3.14", 11)
    memory = (await api.world.memories())[0]
    [conflict] = (await api.get("/conflicts"))["items"]
    [source] = await api.get("/sources")
    app.dependency_overrides[deps.get_caller] = lambda: Caller(uuid4(), "write", role="owner")
    for path in ("/memories", "/entities", "/decisions", "/conflicts"):
        assert (await api.get(path))["total"] == 0, path
    for path in ("/sources", "/predicates", "/impacts"):
        assert await api.get(path) == [], path
    assert await api.get("/graph") == {
        "entities": [],
        "memories": [],
        "edges": [],
        "truncated": False,
    }
    for path in (
        f"/memories/{memory.id}",
        f"/entities/{memory.subject_entity_id}",
        f"/entities/{memory.subject_entity_id}/timeline",
        f"/graph?entity_id={memory.subject_entity_id}",
    ):
        assert await api.code("GET", path) == (404, "not_found")
    body = {"answer": "reject", "reason": "x", "version": conflict["version"]}
    path = f"/conflicts/{conflict['memory']['id']}/resolve"
    assert await api.code("POST", path, json=body) == (404, "not_found")
    path = f"/sources/{source['id']}"
    assert await api.code("PATCH", path, json={"trust_score": 0.1}) == (404, "not_found")


# --- Conflicts ---


async def test_conflict_shows_both_sides(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    found = await api.conflict()
    assert found["memory"]["value"] == "3.12" and found["memory"]["state"] == "disputed"
    assert [m["value"] for m in found["existing"]] == ["3.10"]
    assert found["explanation"].startswith("Needs review: ")


@pytest.mark.parametrize(
    ("answer", "expected", "action"),
    [
        ("replace", [("3.10", "historical", 10), ("3.12", "active", None)], "REPLACE"),
        ("correct", [("3.10", "rejected", None), ("3.12", "active", None)], "REPLACE"),
        ("reject", [("3.10", "active", None), ("3.12", "rejected", None)], "REJECT"),
        ("keep_both", [("3.10", "active", None), ("3.12", "active", None)], "COEXIST"),
        ("same", [("3.10", "active", None), ("3.12", "merged", None)], "MERGE"),
    ],
)
async def test_answers(api: Api, answer: str, expected: list[Any], action: str) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    made = await api.resolve(answer)
    assert (made["action"], made["method"]) == (action, "human")
    assert made["explanation"].endswith("Reason: I checked")
    assert await api.state() == expected
    assert (await api.get("/conflicts"))["total"] == 0
    assert (await api.get("/decisions", method="human"))["total"] == 1


async def links(api: Api) -> set[tuple[str, str, str]]:
    names = {str(m.id): m.object_value for m in await api.world.memories()}
    edges = (await api.get("/graph"))["edges"]
    return {
        (names[e["source"]], e["type"], names[e["target"]])
        for e in edges
        if e["source"] in names and e["target"] in names
    }


@pytest.mark.parametrize(
    ("answer", "edge"),
    [
        ("replace", ("3.12", "supersedes", "3.10")),
        ("keep_both", ("3.12", "coexists_with", "3.10")),
        ("same", ("3.12", "duplicate_of", "3.10")),
    ],
)
async def test_answers_are_in_the_graph(api: Api, answer: str, edge: tuple[str, str, str]) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    await api.resolve(answer)
    assert edge in await links(api)


async def make_disputed(api: Api, value: str) -> None:
    [memory] = [m for m in await api.world.memories() if m.object_value == value]
    async with api.sessions.begin() as session:
        await set_status(session, api.world.workspace, memory.id, "disputed")


async def test_older(api: Api) -> None:
    # The dates alone say that 3.11 came between. The human confirms that it was an earlier state.
    await api.world.version("3.10", 0)
    await api.world.version("3.12", 10)
    await api.world.version("3.11", 5)
    await make_disputed(api, "3.11")
    old, new, between = await api.world.memories()
    async with api.sessions.begin() as session:
        session.add(contradicts(api, between, new))
    await api.resolve("older")
    assert await api.state() == [
        ("3.10", "historical", 5),
        ("3.12", "active", None),
        ("3.11", "historical", 10),
    ]
    assert ("3.12", "supersedes", "3.11") in await links(api)


def contradicts(api: Api, start: Memory, end: Memory) -> Any:  # noqa: ANN401
    from app.models import MemoryEdge

    return MemoryEdge(
        workspace_id=api.world.workspace,
        from_memory_id=start.id,
        to_memory_id=end.id,
        type="contradicts",
    )


@pytest.mark.parametrize("answer", ["older", "replace"])
async def test_answers_that_do_not_fit_the_dates(api: Api, answer: str) -> None:
    await api.world.version("3.10", 5)
    day = 10 if answer == "older" else 5
    await dispute(api, "3.12", day)
    before = await api.state()
    result = await api.resolve(answer, 422)
    assert result["error"]["code"] == "cannot_resolve"
    assert await api.state() == before
    assert (await api.get("/conflicts"))["total"] == 1


async def test_correct_extends_what_was_there_before(api: Api) -> None:
    await api.world.version("3.8", 0)
    await api.world.version("3.10", 5)
    await dispute(api, "3.12", 10)
    await api.resolve("correct")
    # 3.10 was never true, so 3.8 lasted until 3.12.
    assert await api.state() == [
        ("3.8", "historical", 10),
        ("3.10", "rejected", None),
        ("3.12", "active", None),
    ]


async def test_replace_ends_where_a_later_fact_begins(api: Api) -> None:
    for value, day in (("3.10", 0), ("3.12", 10), ("3.13", 20)):
        await api.world.version(value, day)
    await make_disputed(api, "3.12")
    old, doubtful, _ = await api.world.memories()
    async with api.sessions.begin() as session:
        session.add(contradicts(api, doubtful, old))
    await api.resolve("replace")
    assert await api.state() == [
        ("3.10", "historical", 10),
        ("3.12", "historical", 20),
        ("3.13", "active", None),
    ]


async def test_other_settings_are_not_touched(api: Api) -> None:
    await api.world.version("3.8", 0, context={"setting": "college"})
    await api.world.version("3.10", 1)
    await dispute(api, "3.12", 10)
    assert [m["value"] for m in (await api.conflict())["existing"]] == ["3.10"]
    await api.resolve("replace")
    assert (await api.state())[0] == ("3.8", "active", None)


async def test_same_raises_confidence_only_for_another_source(api: Api) -> None:
    await api.world.version("3.10", 0)
    for name, rises in (("cron", False), ("other", True)):
        before = (await api.world.memories())[0].confidence
        await dispute(api, f"3.12 {name}", 10, name=name)
        await api.resolve("same")
        after = (await api.world.memories())[0].confidence
        assert (after > before) == rises


async def test_same_needs_one_target(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    result = await api.resolve("same", 422, same_as=str(uuid4()))
    assert result["error"]["code"] == "cannot_resolve"
    await api.resolve("same", same_as=(await api.conflict())["existing"][0]["id"])


async def test_a_denial_is_never_the_same(api: Api) -> None:
    await api.world.version("3.10", 0)
    item = fact(object="3.10", negated=True, confidence=0.5)
    await api.world.tell(item, day=10)
    assert (await api.resolve("same", 422))["error"]["code"] == "cannot_resolve"


async def test_stale_page_is_refused(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    seen = await api.conflict()
    await api.world.version("3.11", 5)  # changes 3.10 after the page was opened
    body = {"answer": "replace", "reason": "x", "version": seen["version"]}
    path = f"/conflicts/{seen['memory']['id']}/resolve"
    assert await api.code("POST", path, json=body) == (409, "changed")
    assert (await api.state())[1][1] == "disputed"


async def test_two_people_at_once(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    seen = await api.conflict()
    path = f"/conflicts/{seen['memory']['id']}/resolve"
    body = {"reason": "x", "version": seen["version"]}
    responses = await asyncio.gather(
        *[api.client.post(path, json={**body, "answer": a}) for a in ("replace", "reject")]
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert (await api.get("/decisions", method="human"))["total"] == 1


async def test_what_it_contradicted_was_merged_since(api: Api) -> None:
    await api.world.version("3.10", 5)
    await dispute(api, "3.12", 10)
    await api.world.version("3.10", 2)  # proves an earlier start, so it takes the lead
    assert [s for _, s, _ in await api.state()] == ["merged", "disputed", "active"]
    await api.resolve("replace")
    assert await api.state() == [
        ("3.10", "merged", None),
        ("3.12", "active", None),
        ("3.10", "historical", 10),
    ]


async def test_human_answer_moves_alerts(api: Api) -> None:
    await depends(api.world, "App X", "Server A", 0)
    await status(api.world, "Server A", "running", 1)
    item = fact(predicate="has_status", object="decommissioned", confidence=0.5)
    await api.world.tell(item, day=10)
    assert await api.get("/impacts") == []
    await api.resolve("replace")
    assert [i["entity"] for i in await api.get("/impacts")] == ["App X"]


@pytest.mark.parametrize(
    "body",
    [
        {"answer": "maybe"},
        {"reason": ""},
        {"reason": "a\x00b"},
        {"version": ""},
        {"same_as": "x"},
        {"extra": 1},
    ],
)
async def test_bad_answers(api: Api, body: dict[str, Any]) -> None:
    good = {"answer": "reject", "reason": "x", "version": "x"}
    path = f"/conflicts/{uuid4()}/resolve"
    assert await api.code("POST", path, json=good | body) == (422, "invalid_request")


async def test_conflicts_wait_in_line(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    await dispute(api, "3.13", 11)
    page = await api.get("/conflicts", limit=1)
    assert page["total"] == 2 and page["items"][0]["memory"]["value"] == "3.12"
    page = await api.get("/conflicts", limit=1, offset=1)
    assert page["items"][0]["memory"]["value"] == "3.13"


# --- Trust ---


async def test_sources_and_trust(api: Api) -> None:
    await api.world.version("3.10", 0)
    [source] = await api.get("/sources")
    assert (source["name"], source["trust_score"]) == ("cron", 0.9)
    path = f"/sources/{source['id']}"
    response = await api.client.patch(path, json={"trust_score": 0.3})
    assert response.json()["trust_score"] == 0.3
    assert (await api.get("/sources"))[0]["trust_score"] == 0.3
    for bad in ({"trust_score": 1.1}, {"trust_score": "x"}, {}, {"trust_score": 0.5, "name": "y"}):
        assert await api.code("PATCH", path, json=bad) == (422, "invalid_request")


async def test_trust_moves_alerts(api: Api) -> None:
    await depends(api.world, "App X", "Server A", 0)
    await status(api.world, "Server A", "decommissioned", 10, name="monitor")
    assert len(await api.get("/impacts")) == 1
    [monitor] = [s for s in await api.get("/sources") if s["name"] == "monitor"]
    for trust, alerts in ((0.2, 0), (0.9, 1)):
        path = f"/sources/{monitor['id']}"
        assert (await api.client.patch(path, json={"trust_score": trust})).status_code == 200
        assert len(await api.get("/impacts")) == alerts
    actions = [d["explanation"] for d in (await api.get("/decisions", action="CASCADE"))["items"]]
    assert actions[1].startswith("Undone: ")


async def test_trust_of_a_confirmation_moves_alerts(api: Api) -> None:
    await depends(api.world, "App X", "Server A", 0)
    await status(api.world, "Server A", "decommissioned", 10, source="web", name="blog")
    assert await api.get("/impacts") == []
    await status(api.world, "Server A", "decommissioned", 11, name="monitor")
    assert len(await api.get("/impacts")) == 1
    [monitor] = [s for s in await api.get("/sources") if s["name"] == "monitor"]
    await api.client.patch(f"/sources/{monitor['id']}", json={"trust_score": 0.1})
    assert await api.get("/impacts") == []


# --- A dispute waits for a human, whatever arrives meanwhile ---


async def waiting_dispute(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    await api.world.version("3.13", 20)


async def test_newer_fact_leaves_the_dispute_open(api: Api) -> None:
    await waiting_dispute(api)
    assert await api.state() == [
        ("3.10", "historical", 20),
        ("3.12", "disputed", None),
        ("3.13", "active", None),
    ]
    assert (await api.conflict())["memory"]["value"] == "3.12"
    memory = (await api.world.memories())[0]
    path = f"/entities/{memory.subject_entity_id}/timeline"
    [python] = (await api.get(path, at=(T0 + timedelta(days=15)).isoformat()))["timelines"]
    states = {p["value"]: p["state"] for p in python["periods"]}
    assert states == {"3.10": "present", "3.12": "disputed", "3.13": "future"}


@pytest.mark.parametrize(
    ("answer", "old", "new"),
    [
        ("replace", ("historical", 10), ("historical", 20)),
        ("correct", ("rejected", None), ("historical", 20)),
        ("reject", ("historical", 20), ("rejected", None)),
        ("keep_both", ("historical", 20), ("historical", 20)),
        ("same", ("historical", 20), ("merged", None)),
    ],
)
async def test_late_answers(api: Api, answer: str, old: Any, new: Any) -> None:  # noqa: ANN401
    await waiting_dispute(api)
    await api.resolve(answer)
    assert await api.state() == [("3.10", *old), ("3.12", *new), ("3.13", "active", None)]


async def test_late_old_fact_is_not_ended_by_a_dispute(api: Api) -> None:
    await api.world.version("3.8", 0)
    await dispute(api, "3.12", 10)
    await api.world.version("3.10", 5)
    assert await api.state() == [
        ("3.8", "historical", 5),
        ("3.12", "disputed", None),
        ("3.10", "active", None),
    ]


async def test_merged_target_is_shown_as_what_it_was_merged_into(api: Api) -> None:
    await api.world.version("3.10", 5)
    await dispute(api, "3.12", 10)
    await api.world.version("3.10", 2)
    [_, _, leader] = await api.world.memories()
    assert [m["id"] for m in (await api.conflict())["existing"]] == [str(leader.id)]


async def test_facts_that_do_not_conflict_are_left_alone(api: Api) -> None:
    for value, day in (("coffee", 0), ("tea", 10)):
        item = fact(predicate="likes", object=value, cardinality="multi")
        await api.world.tell(item, day=day)
    await make_disputed(api, "tea")
    await api.resolve("correct")
    assert await api.state() == [("coffee", "active", None), ("tea", "active", None)]


async def test_the_second_answer_is_told_that_it_is_settled(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    seen = await api.conflict()
    await api.resolve("keep_both")
    path = f"/conflicts/{seen['memory']['id']}/resolve"
    body = {"answer": "replace", "reason": "x", "version": seen["version"]}
    response = await api.client.post(path, json=body)
    assert response.status_code == 409
    assert response.json()["error"]["message"] == "This conflict is already resolved."


# --- Found by breaking the code on purpose ---


async def test_older_needs_something_that_came_later(api: Api) -> None:
    await api.world.version("3.10", 0)
    await make_disputed(api, "3.10")
    assert (await api.resolve("older", 422))["error"]["code"] == "cannot_resolve"


async def test_history_that_ended_earlier_keeps_its_end(api: Api) -> None:
    await api.world.version("3.8", 0)
    await api.world.version("3.10", 3)
    await dispute(api, "3.12", 10)
    await api.resolve("replace")
    assert await api.state() == [
        ("3.8", "historical", 3),
        ("3.10", "historical", 10),
        ("3.12", "active", None),
    ]


async def test_same_as_one_of_two_must_say_which(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.11", 5)
    await api.resolve("keep_both")
    await dispute(api, "3.12", 10)
    existing = (await api.conflict())["existing"]
    assert [m["value"] for m in existing] == ["3.10", "3.11"]
    assert (await api.resolve("same", 422))["error"]["code"] == "cannot_resolve"
    await api.resolve("same", same_as=existing[1]["id"])
    assert ("3.12", "duplicate_of", "3.11") in await links(api)


async def test_it_ends_at_the_first_later_fact(api: Api) -> None:
    await waiting_dispute(api)
    await api.world.version("3.14", 30)
    await api.resolve("replace")
    assert (await api.state())[1] == ("3.12", "historical", 20)


async def test_merged_state(api: Api) -> None:
    await api.world.version("3.12", 0)
    await api.world.version("3.12", 5)
    states = [m["state"] for m in (await api.get("/memories"))["items"]]
    assert states == ["merged", "current"]


# --- "This is wrong" ---


async def flag(api: Api, memory: Memory, expect: int = 200) -> Any:  # noqa: ANN401
    return await api.post(f"/memories/{memory.id}/flag", {"reason": "I checked"}, expect)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("reject", [("3.10", "historical", 10), ("3.12", "rejected", None)]),
        ("restore", [("3.10", "historical", 10), ("3.12", "active", None)]),
    ],
)
async def test_flag_then_answer(api: Api, answer: str, expected: list[Any]) -> None:
    await migrated(api)
    [_, new] = await api.world.memories()
    made = await flag(api, new)
    assert (made["action"], made["method"]) == ("FLAG_FOR_REVIEW", "human")
    found = await api.conflict()
    assert found["flagged"] and found["explanation"].startswith("A human flagged")
    assert (await api.state())[1][1] == "disputed"
    await api.resolve(answer)
    assert await api.state() == expected
    assert (await api.get("/conflicts"))["total"] == 0


async def test_restore_brings_back_the_end(api: Api) -> None:
    await migrated(api)
    [old, _] = await api.world.memories()
    await flag(api, old)
    await api.resolve("restore")
    assert (await api.state())[0] == ("3.10", "historical", 10)


async def test_only_a_flagged_fact_can_be_restored(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    assert (await api.resolve("restore", 422))["error"]["code"] == "cannot_resolve"
    assert not (await api.conflict())["flagged"]


async def test_what_cannot_be_flagged(api: Api) -> None:
    await api.world.version("3.10", 0)
    await dispute(api, "3.12", 10)
    [_, doubtful] = await api.world.memories()
    assert (await flag(api, doubtful, 422))["error"]["code"] == "cannot_resolve"
    missing = Memory(id=uuid4())
    assert (await flag(api, missing, 404))["error"]["code"] == "not_found"
    path = f"/memories/{doubtful.id}/flag"
    assert await api.code("POST", path, json={"reason": ""}) == (422, "invalid_request")


async def test_a_flagged_retirement_stops_its_alerts(api: Api) -> None:
    await depends(api.world, "App X", "Server A", 0)
    await status(api.world, "Server A", "decommissioned", 10)
    assert len(await api.get("/impacts")) == 1
    retired = (await api.world.memories())[1]
    await flag(api, retired)
    assert await api.get("/impacts") == []
    await api.resolve("restore")
    assert len(await api.get("/impacts")) == 1


async def test_what_is_true_now(api: Api) -> None:
    await migrated(api)
    await status(api.world, "Server A", "running", 5)
    server = (await api.world.memories())[0].subject_entity_id
    now = await api.get(f"/entities/{server}/now")
    assert sorted(f["value"] for f in now) == ["3.12", "running"]
    assert await api.code("GET", f"/entities/{uuid4()}/now") == (404, "not_found")
