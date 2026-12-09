"""Runs before every request. Besides the login (S1), it keeps other websites out.

A page on the internet can make your browser send requests to localhost. It cannot send JSON
without asking first (CORS), and its Origin or Host gives it away.
"""

import logging
import traceback
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_json

logger = logging.getLogger(__name__)
MAX_BODY = 1_000_000
BODY_TYPES = {"application/json", "text/csv"}


class Guard:
    def __init__(
        self, app: ASGIApp, hosts: set[str], origins: set[str] | None = None, https: bool = False
    ) -> None:
        self._app = app
        self._hosts = hosts
        self._origins = origins or set()  # websites allowed to call from a browser (CORS)
        self._https = https

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request_id = uuid4().hex[:12]
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def send_marked(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["x-request-id"] = request_id
                headers["x-content-type-options"] = "nosniff"
                headers["cache-control"] = "no-store"  # facts are private, so nobody keeps a copy
                headers["x-frame-options"] = "DENY"  # no page may show the API inside a frame
                headers["referrer-policy"] = "no-referrer"
                if self._https:  # browsers then refuse plain http to this host for a year
                    headers["strict-transport-security"] = "max-age=31536000"
            await send(message)

        async def refuse(status: int, code: str, message: str) -> None:
            response = error_json(status, code, message, request_id)
            await response(scope, receive, send_marked)

        headers = Headers(scope=scope)
        # Health checks of Docker and hosting platforms use their own host names. /health only
        # says whether the database answers, so it may be asked under any name.
        is_health = scope["method"] == "GET" and scope["path"] == "/health"
        if not is_health and (problem := self._problem(scope["method"], headers)):
            await refuse(*problem)
            return
        body = await read_body(receive)
        if body is None:
            await refuse(413, "too_large", f"The body may have at most {MAX_BODY} bytes.")
            return

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        try:
            await self._app(scope, replay, send_marked)
        except Exception as error:
            # Only the type and the place: messages of drivers can contain private text.
            frame = traceback.extract_tb(error.__traceback__)[-1]
            place = f"{Path(frame.filename).name}:{frame.lineno}"
            logger.error("Request %s failed: %s at %s", request_id, type(error).__name__, place)
            if not started:
                await refuse(500, "internal_error", "Something went wrong on our side.")

    def _problem(self, method: str, headers: Headers) -> tuple[int, str, str] | None:
        if host_of(f"//{headers.get('host', '')}") not in self._hosts:
            return 400, "unknown_host", "This host name is not allowed."
        origin = headers.get("origin")
        if (
            origin is not None
            and origin not in self._origins
            and host_of(origin) not in self._hosts
        ):
            return 403, "foreign_origin", "Requests from other websites are not allowed."
        if method in ("POST", "PUT", "PATCH"):
            kind = headers.get("content-type", "").split(";")[0].strip().lower()
            if kind not in BODY_TYPES:
                return 415, "unsupported_media_type", "Send application/json or text/csv."
        return None


def host_of(address: str) -> str | None:
    try:
        return urlsplit(address).hostname
    except ValueError:
        return None


async def read_body(receive: Receive) -> bytes | None:
    """None if it is too large. Counted here, because a Content-Length can lie."""
    parts = bytearray()
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return bytes(parts)
        parts += message.get("body", b"")
        if len(parts) > MAX_BODY:
            return None
        if not message.get("more_body", False):
            return bytes(parts)
