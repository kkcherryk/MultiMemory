"""The SDK against a fake MultiMemory server: no network, no database."""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from multimemory import (
    AsyncClient,
    AuthenticationError,
    Client,
    MultiMemoryError,
    PermissionDeniedError,
    PlanLimitError,
    RateLimitError,
    ServiceUnavailableError,
    verify_webhook,
)

KEY = "mmk_test"
SERVER_A = {
    "id": "6f1c3d4e-0000-4000-8000-000000000001",
    "name": "Server A",
    "aliases": ["server-a"],
}


class FakeApi:
    """Answers like the real API and remembers what it was asked."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.fail: tuple[int, str] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            status, code = self.fail
            error = {"code": code, "message": "No.", "details": [], "request_id": "abc123"}
            return httpx.Response(status, json={"error": error})
        path = request.url.path
        if path == "/ingest":
            return httpx.Response(201, json={"facts": [{"action": "REPLACE"}]})
        if path == "/query":
            return httpx.Response(200, json={"text": "3.12", "status": "answered"})
        if path == "/entities":
            other = {
                "id": "6f1c3d4e-0000-4000-8000-000000000002",
                "name": "Server AB",
                "aliases": [],
            }
            return httpx.Response(200, json={"items": [SERVER_A, other], "total": 2})
        if path.endswith("/now"):
            return httpx.Response(200, json=[{"predicate": "uses_python_version"}])
        if path.endswith("/timeline"):
            return httpx.Response(200, json={"entity": SERVER_A, "timelines": []})
        if path == "/conflicts":
            item = {"memory": {"id": "m1"}, "version": "v7"}
            return httpx.Response(200, json={"items": [item], "total": 1})
        if path == "/memories":
            return httpx.Response(200, json={"items": [], "total": 0})
        if path.endswith("/resolve") or path.endswith("/flag"):
            return httpx.Response(200, json={"action": "REJECT"})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "Not Found"}})

    def body(self, index: int = -1) -> Any:  # noqa: ANN401
        return json.loads(self.requests[index].content)


@pytest.fixture
def api() -> FakeApi:
    return FakeApi()


@pytest.fixture
def memory(api: FakeApi) -> Client:
    http = httpx.Client(transport=httpx.MockTransport(api))
    return Client(KEY, "http://mm.test/", http=http)


def test_add_sends_the_key_text_and_source(api: FakeApi, memory: Client) -> None:
    at = datetime(2026, 11, 14, 12, tzinfo=timezone.utc)
    facts = memory.add(
        "Server A was migrated to Python 3.12",
        source_type="system_log",
        source_name="cron",
        at=at,
        timezone="Asia/Kolkata",
        context={"setting": "work"},
    )
    assert facts == [{"action": "REPLACE"}]
    request = api.requests[0]
    assert str(request.url) == "http://mm.test/ingest"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert api.body() == {
        "text": "Server A was migrated to Python 3.12",
        "timestamp": "2026-11-14T12:00:00+00:00",
        "source": {"type": "system_log", "name": "cron"},
        "timezone": "Asia/Kolkata",
        "context": {"setting": "work"},
    }


def test_times_without_a_timezone_are_refused(memory: Client) -> None:
    with pytest.raises(MultiMemoryError, match="timezone"):
        memory.add("x", at=datetime(2026, 1, 1))


def test_query_and_entity_by_name(api: FakeApi, memory: Client) -> None:
    assert memory.query("Which Python does Server A use?")["text"] == "3.12"
    assert "source" not in api.body()
    # "server-a" is an alias of exactly one of the two found.
    assert memory.what_is_true("server-a") == [{"predicate": "uses_python_version"}]
    assert api.requests[-1].url.path == f"/entities/{SERVER_A['id']}/now"
    memory.timeline("Server A", predicate="uses_python_version")
    assert api.requests[-1].url.params["predicate"] == "uses_python_version"
    with pytest.raises(MultiMemoryError, match="could mean"):
        memory.what_is_true("Server")


def test_resolve_looks_up_the_version(api: FakeApi, memory: Client) -> None:
    memory.resolve("m1", "reject", "Checked the server")
    assert api.body() == {"answer": "reject", "reason": "Checked the server", "version": "v7"}
    with pytest.raises(MultiMemoryError, match="not waiting"):
        memory.resolve("m2", "reject", "x")
    memory.flag("m1", "wrong")
    assert api.requests[-1].url.path == "/memories/m1/flag"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, AuthenticationError),
        (402, PlanLimitError),
        (403, PermissionDeniedError),
        (429, RateLimitError),
        (503, ServiceUnavailableError),
        (500, MultiMemoryError),
    ],
)
def test_errors_become_exceptions(
    api: FakeApi, memory: Client, status: int, kind: type[MultiMemoryError]
) -> None:
    api.fail = (status, "some_code")
    with pytest.raises(kind) as caught:
        memory.query("x")
    assert (caught.value.status, caught.value.code, caught.value.request_id) == (
        status,
        "some_code",
        "abc123",
    )


def test_unreachable_server() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    memory = Client(KEY, "http://mm.test", http=httpx.Client(transport=httpx.MockTransport(down)))
    with pytest.raises(MultiMemoryError, match="cannot be reached"):
        memory.memories()


def test_key_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MULTIMEMORY_API_KEY", raising=False)
    with pytest.raises(MultiMemoryError, match="No API key"):
        Client()
    monkeypatch.setenv("MULTIMEMORY_API_KEY", KEY)
    monkeypatch.setenv("MULTIMEMORY_API_URL", "http://elsewhere.test")
    with Client() as memory:
        assert memory._url == "http://elsewhere.test"


def test_workspace_header(api: FakeApi) -> None:
    http = httpx.Client(transport=httpx.MockTransport(api))
    Client(KEY, "http://mm.test", workspace="w1", http=http).memories(status="active")
    assert api.requests[0].headers["x-workspace-id"] == "w1"
    assert api.requests[0].url.params["status"] == "active"


@pytest.mark.anyio
async def test_async_client(api: FakeApi) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    async with AsyncClient(KEY, "http://mm.test", http=http) as memory:
        assert (await memory.add("Server A uses Python 3.12"))[0]["action"] == "REPLACE"
        assert (await memory.query("Which Python?"))["status"] == "answered"
        await memory.resolve("m1", "keep_both", "both true")
        assert api.body()["version"] == "v7"


def test_webhook_signature() -> None:
    secret, body, now = "whsec_x", b'{"type":"ping"}', 1_765_000_000
    digest = hmac.new(secret.encode(), f"{now}.".encode() + body, hashlib.sha256).hexdigest()
    header = f"t={now},v1={digest}"
    assert verify_webhook(body, header, secret, now=now + 10)
    assert not verify_webhook(body + b"x", header, secret, now=now)
    assert not verify_webhook(body, header, "whsec_other", now=now)
    assert not verify_webhook(body, header, secret, now=now + 301)
    assert not verify_webhook(body, "nonsense", secret, now=now)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_rate_limit_says_how_long_to_wait() -> None:
    def busy(request: httpx.Request) -> httpx.Response:
        body = {"error": {"code": "rate_limited", "message": "Too many requests."}}
        return httpx.Response(429, json=body, headers={"retry-after": "17"})

    memory = Client(KEY, "http://mm.test", http=httpx.Client(transport=httpx.MockTransport(busy)))
    with pytest.raises(RateLimitError) as caught:
        memory.memories()
    assert caught.value.retry_after == 17
