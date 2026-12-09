"""S4: background jobs, the answer cache, /metrics, CORS and security headers."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import deps
from app.core.config import get_settings
from app.main import app
from app.models import Job
from app.schemas.ingestion import ExtractedFact, IngestRequest, SourceInfo
from app.schemas.retrieval import QueryAnswer, QueryRequest
from app.services import jobs
from app.services.auth.secrets import utc_now
from app.services.billing.usage import used
from app.services.retrieval.cache import AnswerCache, key
from app.services.store.sources import get_or_create_source, set_trust
from tests.test_accounts import Person, client, code, sign_up  # noqa: F401  # client is a fixture

Sessions = async_sessionmaker[AsyncSession]


# --- without a database ---


def answer(text: str) -> QueryAnswer:
    return QueryAnswer(text=text, status="answered", method="llm")


def test_cache_expires_and_forgets_the_oldest() -> None:
    cache = AnswerCache(seconds=60, max_entries=2)
    cache.put("a", answer("A"), now=0)
    cache.put("b", answer("B"), now=0)
    assert cache.get("a", now=30) == answer("A")  # a is now the most recently used
    cache.put("c", answer("C"), now=30)
    assert cache.get("b", now=30) is None  # b was the least recently used
    assert cache.get("a", now=61) is None  # expired
    assert not AnswerCache(seconds=0).enabled


def test_cache_key() -> None:
    workspace = uuid4()
    now = QueryRequest(text="Which Python?")
    assert key(workspace, "s1", now, 100) == key(workspace, "s1", now, 500)  # same 10 minutes
    assert key(workspace, "s1", now, 100) != key(workspace, "s1", now, 700)  # "now" moved on
    assert key(workspace, "s1", now, 100) != key(workspace, "s2", now, 100)  # something changed
    assert key(workspace, "s1", now, 100) != key(uuid4(), "s1", now, 100)
    work = QueryRequest(text="Which Python?", context={"setting": "work"})
    assert key(workspace, "s1", now, 100) != key(workspace, "s1", work, 100)
    fixed = QueryRequest(text="Which Python?", timestamp=utc_now())
    assert key(workspace, "s1", fixed, 100) == key(workspace, "s1", fixed, 9_999)


def test_job_rows_survive_the_database() -> None:
    rows: list[Any] = [IngestRequest(text="Server A uses Python 3.12"), "row 2: no text"]
    again = jobs.rows_from_payload(jobs.rows_to_payload(rows))
    assert again[1] == "row 2: no text"
    assert isinstance(again[0], IngestRequest) and again[0].text == rows[0].text
    assert again[0].timestamp == rows[0].timestamp  # when it was sent, not when it runs


@pytest.mark.anyio
async def test_metrics_need_their_token(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        assert (await http.get("/metrics")).status_code == 404  # off without METRICS_TOKEN
        monkeypatch.setattr(get_settings(), "metrics_token", SecretStr("m" * 20))
        assert (await http.get("/metrics")).status_code == 404
        wrong = await http.get("/metrics", headers={"authorization": "Bearer nope"})
        assert wrong.status_code == 404
        found = await http.get("/metrics", headers={"authorization": "Bearer " + "m" * 20})
    assert found.status_code == 200
    assert "multimemory_requests_total" in found.text
    assert 'route="/metrics"' in found.text  # routes by their pattern, never with ids


@pytest.mark.anyio
async def test_security_headers() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        response = await http.get("/memories")
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.anyio
async def test_cors_allows_only_listed_websites() -> None:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    from app.api.guard import Guard

    inner = FastAPI()

    @inner.get("/memories")
    async def memories() -> list[str]:
        return []

    inner.add_middleware(Guard, hosts={"localhost"}, origins={"https://app.example.com"})
    inner.add_middleware(
        CORSMiddleware, allow_origins=["https://app.example.com"], allow_methods=["GET"]
    )
    transport = httpx.ASGITransport(app=inner)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        listed = await http.get("/memories", headers={"origin": "https://app.example.com"})
        other = await http.get("/memories", headers={"origin": "https://evil.example"})
        preflight = await http.options(
            "/memories",
            headers={
                "origin": "https://app.example.com",
                "access-control-request-method": "GET",
            },
        )
    assert listed.status_code == 200
    assert listed.headers["access-control-allow-origin"] == "https://app.example.com"
    assert other.status_code == 403
    assert preflight.status_code == 200


# --- with a database ---


class FakeIngester:
    def __init__(self, fail: bool = False) -> None:
        self.texts: list[str] = []
        self.fail = fail

    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]:
        if self.fail:
            raise RuntimeError("the database went away")
        self.texts.append(request.text)
        return []


async def workspace_of(person: Person) -> UUID:
    return UUID((await person.me())["workspaces"][0]["id"])


@pytest.mark.db
@pytest.mark.anyio
async def test_background_batch(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann = await sign_up(client, "ann@example.com")
    rows = [{"text": f"Server {n} uses Python 3.12"} for n in range(120)]  # more than 50
    sent = await ann.call("POST", "/ingest/batch/background", rows)
    assert sent.status_code == 202, sent.text
    job = sent.json()
    assert (job["status"], job["rows"], job["result"]) == ("queued", 120, None)

    ingester = FakeIngester()
    assert await jobs.run_due(sessions, ingester) == 1
    assert len(ingester.texts) == 120 and ingester.texts[0] == "Server 0 uses Python 3.12"
    done = await ann.get(f"/jobs/{job['id']}")
    assert done["status"] == "done" and len(done["result"]["results"]) == 120
    assert [j["id"] for j in await ann.get("/jobs")] == [job["id"]]
    async with sessions() as session:
        counts = await used(session, await workspace_of(ann), utc_now())
    assert counts["ingests"] == 120

    bob = await sign_up(client, "bob@example.com")  # another workspace cannot see it
    assert code(await bob.call("GET", f"/jobs/{job['id']}")) == (404, "not_found")
    assert await bob.get("/jobs") == []


@pytest.mark.db
@pytest.mark.anyio
async def test_failed_jobs_are_tried_again_then_given_up(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann = await sign_up(client, "ann@example.com")
    job_id = (await ann.call("POST", "/ingest/batch/background", [{"text": "x"}])).json()["id"]
    broken = FakeIngester(fail=True)
    now = utc_now()
    for attempt in (1, 2, 3):
        job = await jobs.claim(sessions, now)
        assert job is not None and job.attempts == attempt
        await jobs.run(sessions, broken, job, now)
        now += timedelta(hours=1)
    final = await ann.get(f"/jobs/{job_id}")
    assert final["status"] == "failed" and "3 times" in final["error"]
    assert await jobs.claim(sessions, now) is None


@pytest.mark.db
@pytest.mark.anyio
async def test_a_job_whose_worker_died_is_taken_again(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann = await sign_up(client, "ann@example.com")
    await ann.call("POST", "/ingest/batch/background", [{"text": "x"}])
    now = utc_now()
    first = await jobs.claim(sessions, now)
    assert first is not None  # ...and then this worker dies
    assert await jobs.claim(sessions, now + timedelta(minutes=1)) is None  # leased
    again = await jobs.claim(sessions, now + jobs.LEASE + timedelta(seconds=1))
    assert again is not None and again.id == first.id and again.attempts == 2


@pytest.mark.db
@pytest.mark.anyio
async def test_plan_is_checked_before_queueing(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    from app.services.billing.usage import add

    ann = await sign_up(client, "ann@example.com")
    async with sessions.begin() as session:
        await add(session, await workspace_of(ann), "ingests", 450, utc_now())
    too_many = [{"text": f"fact {n}"} for n in range(51)]
    response = await ann.call("POST", "/ingest/batch/background", too_many)
    assert code(response) == (402, "plan_limit")
    async with sessions() as session:
        assert await session.get(Job, uuid4()) is None


@pytest.mark.db
@pytest.mark.anyio
async def test_answers_are_reused_until_something_changes(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services: deps.Services = app.dependency_overrides[deps.get_services]()
    services.answers = AnswerCache(seconds=600)
    asked: list[str] = []

    async def ask(workspace_id: UUID, request: QueryRequest) -> QueryAnswer:
        asked.append(request.text)
        return answer(f"answer {len(asked)}")

    assert services.query is not None
    monkeypatch.setattr(services.query, "ask", ask)
    ann = await sign_up(client, "ann@example.com")
    question = {"text": "Which Python does Server A use?"}
    first = (await ann.call("POST", "/query", question)).json()
    second = (await ann.call("POST", "/query", question)).json()
    assert first["text"] == second["text"] == "answer 1" and len(asked) == 1

    workspace = await workspace_of(ann)
    async with sessions.begin() as session:  # a trust change can change the ranking
        source = await get_or_create_source(
            session, workspace, SourceInfo(type="api", name="ops"), get_settings().trust_defaults
        )
    third = (await ann.call("POST", "/query", question)).json()
    assert third["text"] == "answer 2"
    async with sessions.begin() as session:
        await set_trust(session, workspace, source.id, 0.1)
    assert (await ann.call("POST", "/query", question)).json()["text"] == "answer 3"

    bob = await sign_up(client, "bob@example.com")  # never another workspace's answer
    assert (await bob.call("POST", "/query", question)).json()["text"] == "answer 4"
    async with sessions() as session:
        counts = await used(session, workspace, utc_now())
    assert counts["queries"] == 4  # a reused answer still counts as a question


@pytest.mark.anyio
async def test_health_answers_under_any_host_name() -> None:
    """Docker's and Render's health checks call it by addresses that ALLOWED_HOSTS lacks."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://10.0.0.7:8000") as http:
        health = await http.get("/health")
        other = await http.get("/memories")
    assert health.status_code != 400  # not refused for its host (no database here, so not 200)
    assert other.json()["error"]["code"] == "unknown_host"
