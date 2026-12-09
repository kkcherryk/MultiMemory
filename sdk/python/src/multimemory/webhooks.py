"""Checking that a webhook event really came from MultiMemory.

from multimemory.webhooks import verify

@app.post("/multimemory-events")
async def receive(request: Request):
    body = await request.body()          # the raw bytes, before any JSON parsing
    if not verify(body, request.headers.get("MultiMemory-Signature", ""), SECRET):
        return Response(status_code=400)
    event = json.loads(body)             # skip it if you have seen event["id"] before
"""

import hashlib
import hmac
import time

HEADER = "MultiMemory-Signature"
TOLERANCE = 300  # seconds


def verify(
    body: bytes, header: str, secret: str, *, tolerance: int = TOLERANCE, now: int | None = None
) -> bool:
    """True if `header` is MultiMemory's signature of `body` with your webhook's secret, made in the
    last `tolerance` seconds. A recorded event sent again later is refused."""
    parts = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError):
        return False
    if abs((now if now is not None else int(time.time())) - timestamp) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return hmac.compare_digest(expected.hexdigest(), parts.get("v1", ""))
