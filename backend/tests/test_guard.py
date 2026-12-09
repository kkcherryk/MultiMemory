"""Safety rules of the API that need no database."""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import nullcontext
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.api import deps
from app.api.guard import MAX_BODY
from app.main import app
from app.services.auth.accounts import Caller
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError
from app.services.store.errors import RecordNotFoundError

pytestmark = pytest.mark.anyio
JSON = {"content-type": "application/json"}
CALLER = Caller(uuid4(), "write", user_id=uuid4(), role="owner")


class Service:
    """Stands in for the ingest and the query service."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.workspaces: list[object] = []

    async def ingest(self, workspace: object, request: object) -> list[object]:
        self.workspaces.append(workspace)
        if self.error:
            raise self.error
        return []


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    app.dependency_overrides[deps.get_caller] = lambda: CALLER
    # Plans and rate limits need the database; they have their own tests (test_billing.py).
    app.dependency_overrides[deps.rate_limit] = lambda: None
    app.dependency_overrides[deps.get_meter] = lambda: lambda *_: nullcontext()
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as found:
        yield found
    app.dependency_overrides.clear()


def use(service: Service) -> Service:
    app.dependency_overrides[deps.get_memory_service] = lambda: service
    return service


async def send(client: httpx.AsyncClient, **changes: Any) -> httpx.Response:  # noqa: ANN401
    values: dict[str, Any] = {"content": json.dumps({"text": "hello"}), "headers": JSON}
    return await client.post("/ingest", **{**values, **changes})


def code(response: httpx.Response) -> str:
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert response.headers["x-request-id"] == error["request_id"]
    return str(error["code"])


async def test_good_request(client: httpx.AsyncClient) -> None:
    use(Service())
    response = await send(client)
    assert (response.status_code, response.json()) == (201, {"facts": []})
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://localhost:3000"},
        {"origin": "http://127.0.0.1:8001"},
        {"host": "127.0.0.1:8001"},
        {"host": "backend:8000"},
        {"content-type": "application/json; charset=utf-8"},
    ],
)
async def test_allowed_callers(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    use(Service())
    assert (await send(client, headers={**JSON, **headers})).status_code == 201


@pytest.mark.parametrize(
    ("headers", "status", "expected"),
    [
        ({"host": "evil.example"}, 400, "unknown_host"),
        ({"host": "localhost.evil.example"}, 400, "unknown_host"),
        ({"host": "evil.example@x"}, 400, "unknown_host"),
        ({"host": "["}, 400, "unknown_host"),
        ({"origin": "https://evil.example"}, 403, "foreign_origin"),
        ({"origin": "http://localhost.evil.example"}, 403, "foreign_origin"),
        ({"origin": "null"}, 403, "foreign_origin"),
        ({"content-type": "text/plain"}, 415, "unsupported_media_type"),
        ({"content-type": "application/x-www-form-urlencoded"}, 415, "unsupported_media_type"),
        ({"content-type": ""}, 415, "unsupported_media_type"),
    ],
)
async def test_refused_callers(
    client: httpx.AsyncClient, headers: dict[str, str], status: int, expected: str
) -> None:
    service = use(Service())
    response = await send(client, headers={**JSON, **headers})
    assert (response.status_code, code(response)) == (status, expected)
    assert service.workspaces == []


async def test_other_websites_get_no_permission(client: httpx.AsyncClient) -> None:
    for origin in ("https://evil.example", "http://localhost:3000"):
        headers = {"origin": origin, "access-control-request-method": "POST"}
        response = await client.options("/ingest", headers=headers)
        assert "access-control-allow-origin" not in response.headers


async def test_body_limit(client: httpx.AsyncClient) -> None:
    service = use(Service())

    async def pieces() -> AsyncIterator[bytes]:  # without a Content-Length
        for _ in range(MAX_BODY // 1000 + 1):
            yield b"x" * 1000

    for content in (b"x" * (MAX_BODY + 1), pieces()):
        response = await send(client, content=content)
        assert (response.status_code, code(response)) == (413, "too_large")
    assert service.workspaces == []
    assert (await send(client, content=b" " * MAX_BODY)).status_code == 422


async def test_the_caller_cannot_choose_the_workspace(client: httpx.AsyncClient) -> None:
    service = use(Service())
    other = str(uuid4())
    url = f"/ingest?workspace_id={other}&workspace={other}"
    response = await client.post(url, json={"text": "hello"}, headers={"x-workspace-id": other})
    assert response.status_code == 201
    assert service.workspaces == [CALLER.workspace_id]
    in_body = {"text": "hello", "workspace_id": other}
    assert (await client.post("/ingest", json=in_body)).status_code == 422


@pytest.mark.parametrize(
    ("error", "status", "expected"),
    [
        (LLMConfigError("Set GROQ_API_KEY in .env"), 503, "llm_not_configured"),
        (LLMUnavailableError("busy"), 503, "llm_unavailable"),
        (LLMOutputError("bad"), 502, "llm_bad_output"),
        (RecordNotFoundError("memory not found"), 404, "not_found"),
        (OperationalError("SELECT private", {}, Exception("private")), 503, "database_unavailable"),
        (ConnectionRefusedError("private"), 503, "database_unavailable"),
        (RuntimeError("private text"), 500, "internal_error"),
    ],
)
async def test_errors_have_one_format(
    client: httpx.AsyncClient, error: Exception, status: int, expected: str
) -> None:
    use(Service(error))
    response = await send(client)
    assert (response.status_code, code(response)) == (status, expected)
    assert "private" not in response.text


async def test_unexpected_errors_are_logged_without_private_text(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    use(Service(RuntimeError("private text")))
    with caplog.at_level(logging.ERROR):
        response = await send(client)
    assert response.json()["error"]["request_id"] in caplog.text
    assert "RuntimeError" in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize(
    "content",
    ['{"text": "my secret", "timestamp": "yesterday my secret"}', '{"text": my secret}', "", "[]"],
)
async def test_invalid_input_is_not_repeated(client: httpx.AsyncClient, content: str) -> None:
    use(Service())
    response = await send(client, content=content)
    assert (response.status_code, code(response)) == (422, "invalid_request")
    assert "secret" not in response.text and response.json()["error"]["details"]


async def test_unknown_paths_and_methods(client: httpx.AsyncClient) -> None:
    response = await client.get("/nothing")
    assert (response.status_code, code(response)) == (404, "not_found")
    response = await client.delete("/ingest")
    assert (response.status_code, code(response)) == (405, "method_not_allowed")
    assert response.headers["allow"] == "POST"


async def batch(
    client: httpx.AsyncClient, content: bytes, kind: str = "application/json"
) -> httpx.Response:
    return await client.post("/ingest/batch", content=content, headers={"content-type": kind})


async def test_batch(client: httpx.AsyncClient) -> None:
    service = use(Service())
    response = await batch(client, b'[{"text": "a"}, {"bad": 1}]')
    assert response.status_code == 200
    errors = [row["error"] for row in response.json()["results"]]
    assert errors[0] is None and "text" in errors[1]
    response = await batch(client, b"text\nhello\nthere\n", "text/csv; charset=utf-8")
    assert [row["row"] for row in response.json()["results"]] == [1, 2]
    assert len(service.workspaces) == 3


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        (b"\xff\xfe", "text/csv"),
        (b"{}", "application/json"),
        (b"no json", "application/json"),
        (b"words\nhello\n", "text/csv"),
        (json.dumps([{"text": "a"}] * 51).encode(), "application/json"),
    ],
)
async def test_bad_files(client: httpx.AsyncClient, content: bytes, kind: str) -> None:
    service = use(Service())
    response = await batch(client, content, kind)
    assert (response.status_code, code(response)) == (400, "bad_file")
    assert service.workspaces == []


async def test_biggest_batch(client: httpx.AsyncClient) -> None:
    service = use(Service())
    await batch(client, json.dumps([{"text": "a"}] * 50).encode())
    assert len(service.workspaces) == 50


@pytest.mark.parametrize("path", ["/ingest", "/query"])
async def test_without_an_llm_key(client: httpx.AsyncClient, path: str) -> None:
    missing = deps.Services(None, None, None, "Set GROQ_API_KEY in .env")  # type: ignore[arg-type]
    app.dependency_overrides[deps.get_services] = lambda: missing
    response = await client.post(path, json={"text": "hello"})
    assert (response.status_code, code(response)) == (503, "llm_not_configured")


async def test_documentation_lists_every_endpoint(client: httpx.AsyncClient) -> None:
    paths = (await client.get("/openapi.json")).json()["paths"]
    found = {f"{method.upper()} {path}" for path, item in paths.items() for method in item}
    assert found == {
        "GET /health",
        "POST /ingest",
        "POST /ingest/batch",
        "POST /query",
        "GET /memories",
        "GET /memories/{memory_id}",
        "GET /entities",
        "GET /entities/{entity_id}",
        "GET /entities/{entity_id}/timeline",
        "GET /entities/{entity_id}/now",
        "GET /predicates",
        "GET /decisions",
        "GET /impacts",
        "GET /graph",
        "GET /conflicts",
        "POST /conflicts/{memory_id}/resolve",
        "POST /memories/{memory_id}/flag",
        "GET /sources",
        "PATCH /sources/{source_id}",
        "POST /auth/signup",
        "POST /auth/login",
        "POST /auth/refresh",
        "POST /auth/logout",
        "GET /auth/me",
        "POST /workspaces",
        "GET /members",
        "POST /members",
        "PATCH /members/{user_id}",
        "DELETE /members/{user_id}",
        "GET /api-keys",
        "POST /api-keys",
        "DELETE /api-keys/{key_id}",
        "GET /webhooks",
        "POST /webhooks",
        "DELETE /webhooks/{webhook_id}",
        "POST /webhooks/{webhook_id}/test",
        "GET /webhooks/{webhook_id}/deliveries",
        "GET /billing",
        "POST /billing/checkout",
        "POST /billing/cancel",
        "POST /ingest/batch/background",
        "GET /jobs",
        "GET /jobs/{job_id}",
    }


OPEN = {"/health", "/auth/signup", "/auth/login", "/auth/refresh", "/auth/logout"}


async def test_everything_else_needs_a_login(client: httpx.AsyncClient) -> None:
    """Without a token, every endpoint but the open ones answers 401, before touching data."""
    del app.dependency_overrides[deps.get_caller]
    nothing = deps.Services(None, None, None)  # type: ignore[arg-type]  # must not be used
    app.dependency_overrides[deps.get_services] = lambda: nothing
    paths = (await client.get("/openapi.json")).json()["paths"]
    some_id = str(uuid4())
    checked = 0
    for path, item in paths.items():
        if path in OPEN:
            continue
        url = path.replace("{", "").replace("}", "")
        for name in ("memory_id", "entity_id", "source_id", "user_id", "key_id", "webhook_id"):
            url = url.replace(name, some_id)
        for method in item:
            for headers in ({}, {"authorization": "Bearer not-a-token"}):
                response = await client.request(method, url, json={}, headers=headers)
                assert response.status_code == 401, (method, path, headers)
                assert code(response) == "unauthorized"
                assert response.headers["www-authenticate"] == "Bearer"
                checked += 1
    assert checked > 40
