"""MultiMemory as tools for AI agents, over the Model Context Protocol (MCP).

An AI app such as a desktop assistant, Cursor or your own agent starts this program and talks to
it over stdin and stdout. Every tool calls the REST API, so the agent gets the same checks,
workspace and audit log as the dashboard. Run it with:

    python -m app.mcp_server            (the API must be running; see MULTIMEMORY_API_URL)

It needs an API key of the workspace (Settings in the dashboard, or POST /api-keys) in
MULTIMEMORY_API_KEY. A read-only key is enough for ask, what_is_true, history and conflicts.
"""

import os
from collections.abc import Callable
from typing import Annotated, Any, Literal

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

DEFAULT_API = "http://127.0.0.1:8000"
TIMEOUT = 180.0  # reading a text asks an LLM, sometimes more than once
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
INSTRUCTIONS = """\
MultiMemory is a memory that keeps track of time and of contradictions. Use remember for facts that
the user tells you, and ask before you answer from memory. Answers cite their facts and say what was
true before. A newer fact replaces an older one, a weak source cannot overrule a strong one, and
doubtful facts wait for a human in the conflicts inbox. Never claim more than the answer says.
"""

Short = Annotated[str, Field(min_length=1, max_length=200)]
Setting = Annotated[
    str | None, Field(max_length=100, description="A setting such as work, if it only holds there")
]


def build_server(client: Callable[[], httpx.AsyncClient]) -> MCPServer:
    """`client` makes the HTTP client, so that tests can answer in place of the API."""
    server = MCPServer("MultiMemory", version="0.1.0", instructions=INSTRUCTIONS)

    async def call(method: str, path: str, body: object | None = None) -> Any:  # noqa: ANN401
        try:
            async with client() as http:
                response = await http.request(method, path, json=body)
        except httpx.HTTPError as error:
            raise ToolError(
                f"MultiMemory cannot be reached. Is its API running? ({type(error).__name__})"
            ) from error
        try:
            data = response.json()
        except ValueError as error:
            raise ToolError(
                f"MultiMemory gave an answer that is not JSON ({response.status_code})"
            ) from error
        if response.status_code >= 400:
            # The API writes its errors for people and never repeats private input.
            message = (data.get("error") or {}).get("message") if isinstance(data, dict) else None
            raise ToolError(message or f"MultiMemory refused the request ({response.status_code})")
        return data

    async def find(name: str) -> dict[str, Any]:
        """The entity with this name. Several with similar names are listed, not guessed."""
        query = httpx.QueryParams({"search": name, "limit": 20})
        page = await call("GET", f"/entities?{query}")
        items: list[dict[str, Any]] = page["items"]
        same = [e for e in items if e["name"].casefold() == name.strip().casefold()]
        if len(same) == 1:
            return same[0]
        if len(items) == 1:
            return items[0]
        if not items:
            raise ToolError(f"Nothing is known about {name}.")
        names = ", ".join(e["name"] for e in items[:10])
        raise ToolError(f"{name} could mean: {names}. Please use the full name.")

    @server.tool(title="Remember a text")
    async def remember(
        text: Annotated[str, Field(min_length=1, max_length=8000)],
        source_name: Short = "mcp agent",
        source_type: Annotated[
            Literal["user_chat", "document", "system_log", "api", "web"],
            Field(description="Where the text comes from. web is trusted least, system_log most"),
        ] = "api",
        setting: Setting = None,
    ) -> str:
        """Reads the facts in a text and decides what each does to what is known: replace, add
        detail, keep both, merge, reject, or ask a human. Returns each decision with its reason."""
        body: dict[str, Any] = {"text": text, "source": {"type": source_type, "name": source_name}}
        if setting:
            body["context"] = {"setting": setting}
        made = await call("POST", "/ingest", body)
        if not made["facts"]:
            return "No fact was found in this text."
        return "\n".join(
            f"- {fact_line(f)}: {f.get('action') or 'stored'}. {f.get('explanation') or ''}".strip()
            for f in made["facts"]
        )

    @server.tool(title="Ask the memory", annotations=READ_ONLY)
    async def ask(
        question: Annotated[str, Field(min_length=1, max_length=1000)], setting: Setting = None
    ) -> str:
        """Answers from memory, with numbered evidence: where each fact comes from, and since when.
        Questions about the past ("last month", "before the migration") work too."""
        body: dict[str, Any] = {"text": question}
        if setting:
            body["context"] = {"setting": setting}
        answer = await call("POST", "/query", body)
        lines = [answer["text"], *answer.get("notes", [])]
        for c in answer["citations"]:
            what = (
                " → ".join(c["path"])
                if c["path"]
                else f"{c['predicate'].replace('_', ' ')} {c['value']}"
            )
            when = c["start"][:10] + (f" to {c['end'][:10]}" if c.get("end") else "")
            lines.append(
                f"[{c['number']}] {c['entity']}: {what} ({c['source'] or 'unknown source'}, {when})"
            )
        return "\n".join(lines)

    @server.tool(title="What is true now", annotations=READ_ONLY)
    async def what_is_true(name: Short) -> str:
        """Everything that is true about a thing now, worked out from the dates. No LLM is used."""
        entity = await find(name)
        facts = await call("GET", f"/entities/{entity['id']}/now")
        if not facts:
            return f"Nothing is known to be true about {entity['name']} now."
        lines = [f"True now about {entity['name']}:"]
        for f in facts:
            doubt = (
                " (disputed)"
                if f["disputed"]
                else " (possibly)"
                if f["certainty"] == "possible"
                else ""
            )
            lines.append(f"- {fact_line(f, subject=False)}{doubt}, from {f['source']}")
        return "\n".join(lines)

    @server.tool(title="History of a thing", annotations=READ_ONLY)
    async def history(name: Short) -> str:
        """Every value of every relation of a thing over time, oldest first."""
        entity = await find(name)
        found = await call("GET", f"/entities/{entity['id']}/timeline")
        lines = [f"History of {entity['name']}:"]
        for timeline in found["timelines"]:
            lines.append(f"{timeline['predicate'].replace('_', ' ')}:")
            for p in timeline["periods"]:
                end = p["end"][:10] if p["end"] else "now"
                lines.append(f"  - {p['value']}: {p['start'][:10]} to {end} ({p['state']})")
        return "\n".join(lines) if len(lines) > 1 else f"Nothing is known about {entity['name']}."

    @server.tool(title="Conflicts waiting for a human", annotations=READ_ONLY)
    async def conflicts() -> str:
        """Facts that the memory could not settle alone. A human answers them in the dashboard."""
        page = await call("GET", "/conflicts?limit=20")
        if not page["items"]:
            return "No conflict is waiting."
        lines = [f"{page['total']} waiting:"]
        for c in page["items"]:
            lines.append(f"- {fact_line(c['memory'])}: {c['explanation']}")
        return "\n".join(lines)

    @server.tool(
        title="Flag a fact as wrong",
        annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True),
    )
    async def flag_as_wrong(
        memory_id: Annotated[str, Field(pattern=r"^[0-9a-fA-F-]{36}$")], reason: Short
    ) -> str:
        """Sends a fact to the conflicts inbox, where a human rejects or restores it. Nothing is
        deleted. Use it when the user says that something you remembered is wrong."""
        await call("POST", f"/memories/{memory_id}/flag", {"reason": reason})
        return "Flagged. A human will decide in the conflicts inbox."

    return server


def fact_line(fact: dict[str, Any], *, subject: bool = True) -> str:
    who = fact.get("entity") or fact.get("subject_name") or ""
    relation = (fact.get("predicate") or "").replace("_", " ")
    value = fact.get("value") or fact.get("object_value") or ""
    text = f"{'not ' if fact.get('negated') else ''}{relation} {value}"
    return f"{who} {text}" if subject and who else text


def main() -> None:
    api = os.environ.get("MULTIMEMORY_API_URL", DEFAULT_API).rstrip("/")
    key = os.environ.get("MULTIMEMORY_API_KEY", "")
    if not key:
        raise SystemExit("Set MULTIMEMORY_API_KEY to an API key of your workspace.")
    headers = {"authorization": f"Bearer {key}"}
    server = build_server(lambda: httpx.AsyncClient(base_url=api, timeout=TIMEOUT, headers=headers))
    server.run("stdio")


if __name__ == "__main__":
    main()
