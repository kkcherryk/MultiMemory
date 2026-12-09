"""Sends the events in the outbox, and tries again later when a receiver is down.

Each round claims a few due events, sends them, and writes down how it went. A claimed event gets a
new next_attempt_at at once, so a second worker (or a crash in the middle) cannot send it twice at
the same moment. Receivers should still use the event id to skip repeats: "at least once" is the
promise, as with every webhook system.
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.webhook import Webhook, WebhookDelivery
from app.services.auth.secrets import utc_now
from app.services.webhooks.addresses import WebhookError, check_host, pinned
from app.services.webhooks.signing import HEADER, sign

logger = logging.getLogger(__name__)
# Waits after the 1st, 2nd, ... failed attempt. After the last, the event is given up.
BACKOFF = [timedelta(minutes=m) for m in (1, 5, 30, 120, 720)]
LEASE = timedelta(minutes=2)  # how long a claimed event is left alone
TIMEOUT = 10.0
BATCH = 20


async def deliver_due(
    sessions: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
    *,
    allow_private: bool = False,
    now: datetime | None = None,
) -> int:
    """Sends what is due. Returns how many were tried."""
    now = now or utc_now()
    async with sessions.begin() as session:
        rows = await session.execute(
            select(WebhookDelivery, Webhook)
            .join(Webhook, Webhook.id == WebhookDelivery.webhook_id)
            .where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= now)
            .order_by(WebhookDelivery.next_attempt_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True, of=WebhookDelivery)
        )
        pairs = list(rows.tuples())
        claimed = [(d.id, w.url, w.secret, d.payload, d.event_type) for d, w in pairs]
        for delivery, _ in pairs:
            delivery.next_attempt_at = now + LEASE  # saved when this block ends, before sending

    for delivery_id, url, secret, body, event in claimed:
        code, error = await _send(client, url, secret, body, event, delivery_id, allow_private)
        async with sessions.begin() as session:
            row = await session.get(WebhookDelivery, delivery_id)
            if row is None:  # the webhook was deleted meanwhile
                continue
            row.attempts += 1
            row.last_status_code = code
            row.last_error = error
            if error is None:
                row.status = "delivered"
                row.delivered_at = now
            elif row.attempts > len(BACKOFF):
                row.status = "failed"  # given up; the deliveries list shows why
            else:
                row.next_attempt_at = now + BACKOFF[row.attempts - 1]
    return len(claimed)


async def _send(
    client: httpx.AsyncClient,
    url: str,
    secret: str,
    body: dict[str, object],
    event: str,
    delivery_id: object,
    allow_private: bool,
) -> tuple[int | None, str | None]:
    """The status code, and an error or None. Error texts are ours, never the receiver's."""
    data = json.dumps(body, separators=(",", ":")).encode()
    timestamp = int(utc_now().timestamp())
    try:
        ip = await check_host(url, allow_private)
        target, host, tls = pinned(url, ip) if ip else (url, {}, {})
        response = await client.post(
            target,
            content=data,
            extensions=tls,
            headers={
                **host,
                "content-type": "application/json",
                "user-agent": "MultiMemory-Webhooks/1",
                HEADER: sign(secret, data, timestamp),
                "MultiMemory-Event": event,
                "MultiMemory-Delivery": str(delivery_id),
            },
            timeout=TIMEOUT,
            follow_redirects=False,  # a redirect could lead to a private address
        )
    except WebhookError as error:
        return None, str(error)
    except httpx.TimeoutException:
        return None, "The receiver did not answer within 10 seconds."
    except httpx.HTTPError as error:
        return None, f"The receiver cannot be reached ({type(error).__name__})."
    if 200 <= response.status_code < 300:
        return response.status_code, None
    return response.status_code, f"The receiver answered {response.status_code}."


async def run_forever(
    sessions: async_sessionmaker[AsyncSession], allow_private: bool, every: float = 5.0
) -> None:
    """The background task started with the API. S4 moves this into a separate worker."""
    async with httpx.AsyncClient() as client:
        while True:
            try:
                while await deliver_due(sessions, client, allow_private=allow_private) == BATCH:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception as error:  # the database may be down for a moment
                logger.warning("Webhook round failed: %s", type(error).__name__)
            await asyncio.sleep(every)
