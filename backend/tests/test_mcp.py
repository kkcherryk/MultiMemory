"""The MCP server, with the API answered by fakes. Nothing here needs a database or an LLM."""

import json
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import pytest
from mcp import Client

from app.mcp_server import build_server

pytestmark = pytest.mark.anyio
Handler = Callable[[httpx.Request], httpx.Response]
SERVER_A = {"id": "a", "name": "Server A"}


def api(routes: Mapping[str, object], seen: list[httpx.Request] | None = None) -> Handler:
    """Answers "METHOD /path" with JSON, or with (status, JSON)."""

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        answer = routes.get(f"{request.method} {request.url.path}")
        if answer is None:
            return httpx.Response(404, json={"error": {"message": "Not Found"}})
        status, body = answer if isinstance(answer, tuple) else (200, answer)
        return httpx.Response(status, json=body)

    return handle


async def call(handler: Handler, tool: str, **arguments: Any) -> tuple[bool, str]:  # noqa: ANN401
    server = build_server(
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://api")
    )
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)
    return result.is_error, "\n".join(getattr(part, "text", "") for part in result.content)


async def test_tools_are_described_and_read_only_ones_say_so() -> None:
    server = build_server(httpx.AsyncClient)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {
        "remember",
        "ask",
        "what_is_true",
        "history",
        "conflicts",
        "flag_as_wrong",
    }
    assert all(tool.description for tool in tools.values())
    for name in ("ask", "what_is_true", "history", "conflicts"):
        annotations = tools[name].annotations
        assert annotations is not None and annotations.read_only_hint
    assert not (tools["remember"].annotations and tools["remember"].annotations.read_only_hint)


async def test_remember() -> None:
    seen: list[httpx.Request] = []
    fact = {
        "subject_name": "Server A",
        "predicate": "uses_python_version",
        "object_value": "3.12",
        "negated": False,
        "action": "REPLACE",
        "explanation": 'Replaced: "3.10" gave way to "3.12".',
    }
    routes = {"POST /ingest": (201, {"facts": [fact]})}
    error, text = await call(
        api(routes, seen), "remember", text="Server A uses 3.12", setting="work"
    )
    assert not error
    assert (
        text == '- Server A uses python version 3.12: REPLACE. Replaced: "3.10" gave way to "3.12".'
    )
    body = json.loads(seen[0].content)
    assert body == {
        "text": "Server A uses 3.12",
        "source": {"type": "api", "name": "mcp agent"},
        "context": {"setting": "work"},
    }


async def test_the_agent_says_what_kind_of_source_it_is() -> None:
    seen: list[httpx.Request] = []
    routes: dict[str, object] = {"POST /ingest": (201, {"facts": []})}
    await call(api(routes, seen), "remember", text="x", source_name="forum", source_type="web")
    assert json.loads(seen[0].content)["source"] == {"type": "web", "name": "forum"}
    error, _ = await call(api(routes), "remember", text="x", source_type="rumour")
    assert error


async def test_nothing_to_remember() -> None:
    _, text = await call(api({"POST /ingest": (201, {"facts": []})}), "remember", text="hello")
    assert text == "No fact was found in this text."


async def test_ask_shows_the_evidence() -> None:
    answer = {
        "text": "Server A uses Python 3.12 [1]. Previously 3.10 [2].",
        "notes": ["I took the change to mean: uses python version became 3.12."],
        "citations": [
            {
                "number": 1,
                "entity": "Server A",
                "predicate": "uses_python_version",
                "value": "3.12",
                "path": [],
                "source": "cron (system_log)",
                "start": "2026-11-14T00:00:00Z",
                "end": None,
            },
            {
                "number": 2,
                "entity": "Web Shop",
                "predicate": "affected_by",
                "value": "Server A",
                "path": ["Server A", "App X", "Web Shop"],
                "source": "",
                "start": "2026-11-20T00:00:00Z",
                "end": "2026-11-30T00:00:00Z",
            },
        ],
    }
    _, text = await call(api({"POST /query": answer}), "ask", question="Which Python?")
    assert text.splitlines() == [
        "Server A uses Python 3.12 [1]. Previously 3.10 [2].",
        "I took the change to mean: uses python version became 3.12.",
        "[1] Server A: uses python version 3.12 (cron (system_log), 2026-11-14)",
        "[2] Web Shop: Server A → App X → Web Shop (unknown source, 2026-11-20 to 2026-11-30)",
    ]


def entities(*names: str) -> dict[str, object]:
    return {"items": [{"id": n.lower(), "name": n} for n in names], "total": len(names)}


async def test_what_is_true() -> None:
    now = [
        {
            "predicate": "uses_python_version",
            "value": "3.12",
            "negated": False,
            "disputed": False,
            "certainty": "definite",
            "source": "cron (system_log)",
        },
        {
            "predicate": "located_in",
            "value": "Goa",
            "negated": False,
            "disputed": True,
            "certainty": "possible",
            "source": "forum (web)",
        },
    ]
    routes = {"GET /entities": entities("Server A", "Server AB"), "GET /entities/server a/now": now}
    _, text = await call(api(routes), "what_is_true", name="server a")
    assert text.splitlines() == [
        "True now about Server A:",
        "- uses python version 3.12, from cron (system_log)",
        "- located in Goa (disputed), from forum (web)",
    ]


@pytest.mark.parametrize(
    ("found", "message"),
    [
        (entities(), "Nothing is known about Server Q."),
        (entities("Server Q1", "Server Q2"), "Server Q could mean: Server Q1, Server Q2."),
    ],
)
async def test_unclear_names_are_not_guessed(found: dict[str, object], message: str) -> None:
    error, text = await call(api({"GET /entities": found}), "what_is_true", name="Server Q")
    assert error and message in text


async def test_history() -> None:
    timeline = {
        "timelines": [
            {
                "predicate": "uses_python_version",
                "periods": [
                    {
                        "value": "3.10",
                        "start": "2026-02-03T",
                        "end": "2026-06-14T",
                        "state": "past",
                    },
                    {"value": "3.12", "start": "2026-06-14T", "end": None, "state": "present"},
                ],
            }
        ]
    }
    routes = {"GET /entities": entities("Server A"), "GET /entities/server a/timeline": timeline}
    _, text = await call(api(routes), "history", name="Server A")
    assert text.splitlines() == [
        "History of Server A:",
        "uses python version:",
        "  - 3.10: 2026-02-03 to 2026-06-14 (past)",
        "  - 3.12: 2026-06-14 to now (present)",
    ]


async def test_conflicts() -> None:
    _, text = await call(api({"GET /conflicts": {"items": [], "total": 0}}), "conflicts")
    assert text == "No conflict is waiting."
    waiting = {
        "total": 1,
        "items": [
            {
                "memory": {
                    "entity": "Server A",
                    "predicate": "uses_python_version",
                    "value": "3.13",
                },
                "explanation": "Needs review: the judge was not sure.",
            }
        ],
    }
    _, text = await call(api({"GET /conflicts": waiting}), "conflicts")
    assert (
        text
        == "1 waiting:\n- Server A uses python version 3.13: Needs review: the judge was not sure."
    )


async def test_flag_as_wrong() -> None:
    seen: list[httpx.Request] = []
    key = "0b8f4d2e-1111-4a2b-8c3d-123456789abc"
    routes = {f"POST /memories/{key}/flag": {"action": "FLAG_FOR_REVIEW"}}
    error, text = await call(api(routes, seen), "flag_as_wrong", memory_id=key, reason="Moved")
    assert not error and text.startswith("Flagged.")
    assert json.loads(seen[0].content) == {"reason": "Moved"}
    error, _ = await call(api(routes), "flag_as_wrong", memory_id="../../sources", reason="x")
    assert error  # refused before any request is made


async def test_the_apis_message_reaches_the_agent() -> None:
    routes = {
        "POST /query": (503, {"error": {"message": "The AI model's usage limit is reached."}})
    }
    error, text = await call(api(routes), "ask", question="x")
    assert error and "usage limit is reached" in text


async def test_an_api_that_is_down() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    error, text = await call(down, "ask", question="x")
    assert error and "cannot be reached" in text


async def test_a_reply_that_is_not_json() -> None:
    error, text = await call(lambda r: httpx.Response(502, text="<html>"), "conflicts")
    assert error and "not JSON" in text
