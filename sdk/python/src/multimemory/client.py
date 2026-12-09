"""The MultiMemory client: `Client` for normal code, `AsyncClient` for asyncio code.

Both have the same methods. Every method is one or two HTTP calls to the REST API, and returns the
API's JSON as Python dicts and lists, exactly as documented in docs/API.md.
"""

import os
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx

from multimemory.errors import KINDS, MultiMemoryError, RateLimitError

DEFAULT_URL = "http://127.0.0.1:8000"
JSON = dict[str, Any]


def _settings(api_key: str | None, base_url: str | None) -> tuple[str, str]:
    key = api_key or os.environ.get("MULTIMEMORY_API_KEY", "")
    if not key:
        raise MultiMemoryError(
            "No API key. Pass api_key=... or set MULTIMEMORY_API_KEY. "
            "Make one in the dashboard: Settings, API keys."
        )
    url = (base_url or os.environ.get("MULTIMEMORY_API_URL") or DEFAULT_URL).rstrip("/")
    return key, url


def _headers(key: str, workspace: str | None) -> dict[str, str]:
    headers = {"authorization": f"Bearer {key}", "user-agent": "multimemory-python/0.1.0"}
    if workspace:
        headers["x-workspace-id"] = workspace
    return headers


def _moment(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise MultiMemoryError("Give times with a timezone, such as datetime.now(timezone.utc).")
    return value.isoformat()


def _text_body(
    text: str,
    *,
    source_type: str | None,
    source_name: str | None,
    at: datetime | None,
    timezone_name: str | None,
    context: dict[str, str] | None,
) -> JSON:
    body: JSON = {"text": text, "timestamp": _moment(at or datetime.now(timezone.utc))}
    if source_type or source_name:
        body["source"] = {"type": source_type or "api", "name": source_name or "sdk"}
    if timezone_name:
        body["timezone"] = timezone_name
    if context:
        body["context"] = context
    return body


def _clean(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if v is not None}


def _result(response: httpx.Response) -> Any:  # noqa: ANN401
    if response.status_code == 204:
        return None
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.is_success:
        return data
    error = (data or {}).get("error", {}) if isinstance(data, dict) else {}
    message = error.get("message") or f"MultiMemory answered {response.status_code}."
    if error.get("details"):
        message += " " + "; ".join(error["details"])
    kind = KINDS.get(response.status_code, MultiMemoryError)
    problem = kind(
        message, response.status_code, error.get("code", ""), error.get("request_id", "")
    )
    if isinstance(problem, RateLimitError):
        wait = response.headers.get("retry-after", "")
        problem.retry_after = int(wait) if wait.isdigit() else 60
    raise problem


def _is_id(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _pick_entity(page: JSON, name: str) -> JSON:
    """The entity called exactly `name`, or the only one found."""
    items: list[JSON] = page.get("items", [])
    exact = [e for e in items if name.lower() in [n.lower() for n in [e["name"], *e["aliases"]]]]
    if len(exact) == 1 or (not exact and len(items) == 1):
        return (exact or items)[0]
    if not items:
        raise MultiMemoryError(f"MultiMemory knows nothing called {name!r}.", 404, "not_found")
    names = ", ".join(e["name"] for e in items[:5])
    raise MultiMemoryError(f"{name!r} could mean: {names}. Pass the entity's id.", 409)


def _version_of(conflicts: JSON, memory_id: str) -> str:
    for item in conflicts.get("items", []):
        if item["memory"]["id"] == memory_id:
            return str(item["version"])
    raise MultiMemoryError("This fact is not waiting in the conflicts inbox.", 404, "not_found")


class Client:
    """
    >>> from multimemory import Client
    >>> memory = Client()   # reads MULTIMEMORY_API_KEY and MULTIMEMORY_API_URL
    >>> memory.add("Server A was migrated to Python 3.12", source_type="system_log")
    >>> memory.query("Which Python does Server A use?")["text"]
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        workspace: str | None = None,
        timeout: float = 120.0,
        http: httpx.Client | None = None,
    ) -> None:
        key, url = _settings(api_key, base_url)
        self._http = http or httpx.Client(timeout=timeout)
        self._url = url
        self._headers = _headers(key, workspace)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _call(self, method: str, path: str, *, params: JSON | None = None, body: Any = None) -> Any:  # noqa: ANN401
        try:
            response = self._http.request(
                method,
                self._url + path,
                params=_clean(params or {}),
                json=body,
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            message = f"MultiMemory cannot be reached at {self._url} ({type(error).__name__})."
            raise MultiMemoryError(message) from error
        return _result(response)

    # --- teaching ---

    def add(
        self,
        text: str,
        *,
        source_type: str | None = None,
        source_name: str | None = None,
        at: datetime | None = None,
        timezone: str | None = None,
        context: dict[str, str] | None = None,
    ) -> list[JSON]:
        """Reads the facts in `text` and decides what each does to what is known.

        Returns one result per fact: what was done (REPLACE, COEXIST, ...) and why.
        `source_type` is one of user_chat, document, system_log, api, web; it sets the trust.
        """
        body = _text_body(
            text,
            source_type=source_type,
            source_name=source_name,
            at=at,
            timezone_name=timezone,
            context=context,
        )
        return list(self._call("POST", "/ingest", body=body)["facts"])

    def add_batch(self, items: list[JSON]) -> JSON:
        """Up to 50 texts, each a dict like the body of POST /ingest. A bad row does not stop the
        others."""
        return dict(self._call("POST", "/ingest/batch", body=items))

    # --- asking ---

    def query(
        self,
        question: str,
        *,
        at: datetime | None = None,
        timezone: str | None = None,
        context: dict[str, str] | None = None,
    ) -> JSON:
        """An answer with numbered evidence. `at` is when the question is asked."""
        body = _text_body(
            question,
            source_type=None,
            source_name=None,
            at=at,
            timezone_name=timezone,
            context=context,
        )
        return dict(self._call("POST", "/query", body=body))

    def entity(self, name_or_id: str) -> JSON:
        if _is_id(name_or_id):
            return dict(self._call("GET", f"/entities/{name_or_id}"))
        page = self._call("GET", "/entities", params={"search": name_or_id, "limit": 20})
        return _pick_entity(page, name_or_id)

    def what_is_true(self, entity: str) -> list[JSON]:
        """Everything true about an entity now, without an LLM."""
        found = self.entity(entity)
        return list(self._call("GET", f"/entities/{found['id']}/now"))

    def timeline(self, entity: str, predicate: str | None = None) -> JSON:
        """Every value of every relation over time, such as each Python version and its dates."""
        found = self.entity(entity)
        params = {"predicate": predicate}
        return dict(self._call("GET", f"/entities/{found['id']}/timeline", params=params))

    def memories(self, **filters: Any) -> JSON:  # noqa: ANN401
        """A page of stored facts. Filters are those of GET /memories, such as status="active"."""
        return dict(self._call("GET", "/memories", params=filters))

    # --- the conflicts inbox ---

    def conflicts(self, limit: int = 20, offset: int = 0) -> JSON:
        return dict(self._call("GET", "/conflicts", params={"limit": limit, "offset": offset}))

    def resolve(self, memory_id: str, answer: str, reason: str, version: str | None = None) -> JSON:
        """Settles a waiting fact. `answer` is replace, correct, older, reject, keep_both, same or
        restore. Without `version`, the current one is looked up."""
        version = version or _version_of(self.conflicts(limit=100), memory_id)
        body = {"answer": answer, "reason": reason, "version": version}
        return dict(self._call("POST", f"/conflicts/{memory_id}/resolve", body=body))

    def flag(self, memory_id: str, reason: str) -> JSON:
        """Sends a fact you think is wrong to the conflicts inbox. Nothing is deleted."""
        return dict(self._call("POST", f"/memories/{memory_id}/flag", body={"reason": reason}))


class AsyncClient:
    """The same as Client, for asyncio code: `await memory.add(...)`."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        workspace: str | None = None,
        timeout: float = 120.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        key, url = _settings(api_key, base_url)
        self._http = http or httpx.AsyncClient(timeout=timeout)
        self._url = url
        self._headers = _headers(key, workspace)

    async def close(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: JSON | None = None,
        body: Any = None,  # noqa: ANN401
    ) -> Any:  # noqa: ANN401
        try:
            response = await self._http.request(
                method,
                self._url + path,
                params=_clean(params or {}),
                json=body,
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            message = f"MultiMemory cannot be reached at {self._url} ({type(error).__name__})."
            raise MultiMemoryError(message) from error
        return _result(response)

    async def add(
        self,
        text: str,
        *,
        source_type: str | None = None,
        source_name: str | None = None,
        at: datetime | None = None,
        timezone: str | None = None,
        context: dict[str, str] | None = None,
    ) -> list[JSON]:
        body = _text_body(
            text,
            source_type=source_type,
            source_name=source_name,
            at=at,
            timezone_name=timezone,
            context=context,
        )
        return list((await self._call("POST", "/ingest", body=body))["facts"])

    async def add_batch(self, items: list[JSON]) -> JSON:
        return dict(await self._call("POST", "/ingest/batch", body=items))

    async def query(
        self,
        question: str,
        *,
        at: datetime | None = None,
        timezone: str | None = None,
        context: dict[str, str] | None = None,
    ) -> JSON:
        body = _text_body(
            question,
            source_type=None,
            source_name=None,
            at=at,
            timezone_name=timezone,
            context=context,
        )
        return dict(await self._call("POST", "/query", body=body))

    async def entity(self, name_or_id: str) -> JSON:
        if _is_id(name_or_id):
            return dict(await self._call("GET", f"/entities/{name_or_id}"))
        page = await self._call("GET", "/entities", params={"search": name_or_id, "limit": 20})
        return _pick_entity(page, name_or_id)

    async def what_is_true(self, entity: str) -> list[JSON]:
        found = await self.entity(entity)
        return list(await self._call("GET", f"/entities/{found['id']}/now"))

    async def timeline(self, entity: str, predicate: str | None = None) -> JSON:
        found = await self.entity(entity)
        params = {"predicate": predicate}
        return dict(await self._call("GET", f"/entities/{found['id']}/timeline", params=params))

    async def memories(self, **filters: Any) -> JSON:  # noqa: ANN401
        return dict(await self._call("GET", "/memories", params=filters))

    async def conflicts(self, limit: int = 20, offset: int = 0) -> JSON:
        params = {"limit": limit, "offset": offset}
        return dict(await self._call("GET", "/conflicts", params=params))

    async def resolve(
        self, memory_id: str, answer: str, reason: str, version: str | None = None
    ) -> JSON:
        version = version or _version_of(await self.conflicts(limit=100), memory_id)
        body = {"answer": answer, "reason": reason, "version": version}
        return dict(await self._call("POST", f"/conflicts/{memory_id}/resolve", body=body))

    async def flag(self, memory_id: str, reason: str) -> JSON:
        body = {"reason": reason}
        return dict(await self._call("POST", f"/memories/{memory_id}/flag", body=body))
