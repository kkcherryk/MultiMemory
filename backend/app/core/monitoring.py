"""How the running service is doing: errors to Sentry, numbers for /metrics, a log per request.

Privacy first: facts people teach are private, so request bodies, query strings, headers and user
details never leave the server, not even to Sentry.
"""

import logging
import time
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings

logger = logging.getLogger("app.requests")

REQUESTS = Counter("multimemory_requests_total", "Requests answered", ["method", "route", "status"])
LATENCY = Histogram(
    "multimemory_request_seconds",
    "Time to answer",
    ["method", "route"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
METRICS_TYPE = CONTENT_TYPE_LATEST


def metrics_text() -> bytes:
    return generate_latest()


def _scrub(event: Any, hint: Any) -> Any:  # noqa: ANN401  Sentry's own types
    """Keeps the error type and stack; drops everything a person sent."""
    request = event.get("request")
    if isinstance(request, dict):
        event["request"] = {"method": request.get("method"), "url": request.get("url", "")}
        event["request"]["url"] = event["request"]["url"].split("?")[0]
    event.pop("user", None)
    for frame_list in (event.get("exception") or {}).get("values", []):
        for frame in (frame_list.get("stacktrace") or {}).get("frames", []):
            frame.pop("vars", None)  # local variables can hold facts or keys
    return event


def setup_sentry(settings: Settings, component: str) -> bool:
    if settings.sentry_dsn is None:
        return False
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.environment,
        server_name=component,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        traces_sample_rate=settings.sentry_traces_rate,
        before_send=_scrub,
    )
    return True


class Observe:
    """Counts and times every request, and writes one log line for it."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500

        async def watch(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, watch)
        finally:
            seconds = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", "unmatched")  # /memories/{id}, not the id
            method = scope["method"]
            REQUESTS.labels(method, route, str(status)).inc()
            LATENCY.labels(method, route).observe(seconds)
            if route not in ("/health", "/metrics"):
                logger.info(
                    "%s %s %s %.0fms",
                    method,
                    route,
                    status,
                    seconds * 1000,
                    extra={
                        "request_id": scope.get("state", {}).get("request_id"),
                        "status": status,
                        "ms": round(seconds * 1000),
                    },
                )
