"""Plans, usage, rate limits and Razorpay payments. Razorpay is faked: no network, no money."""

import hashlib
import hmac
import json
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import deps
from app.core.config import get_settings
from app.main import app
from app.models import Subscription
from app.services.auth.secrets import utc_now
from app.services.billing.plans import PLANS
from app.services.billing.provider import Razorpay
from app.services.billing.ratelimit import MemoryLimiter
from app.services.billing.usage import add, metered, plan_of, used
from app.services.llm.provider import _count_tokens, counting_tokens, read_content
from tests.test_accounts import Person, client, code, sign_up  # noqa: F401  # client is a fixture

Sessions = async_sessionmaker[AsyncSession]
HOOK_SECRET = "whook_test"


# --- without a database ---


@pytest.mark.anyio
async def test_rate_limiter_counts_per_key() -> None:
    limiter = MemoryLimiter()
    verdicts = [await limiter.hit("a", 3, 60) for _ in range(4)]
    assert [v.allowed for v in verdicts] == [True, True, True, False]
    assert [v.remaining for v in verdicts] == [2, 1, 0, 0]
    assert 0 < verdicts[-1].retry_after <= 60
    assert (await limiter.hit("b", 3, 60)).allowed  # someone else has their own count


def test_llm_tokens_are_counted_for_the_running_request() -> None:
    reply = {"choices": [{"message": {"content": "{}"}}], "usage": {"total_tokens": 120}}
    with counting_tokens() as tokens:
        read_content(httpx.Response(200, json=reply))
        read_content(httpx.Response(200, json=reply))
    assert tokens == [120, 120]
    read_content(httpx.Response(200, json=reply))  # outside a request: nothing to count into


class FakeRazorpay:
    """Answers like Razorpay's REST API."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/v1/subscriptions":
            return httpx.Response(
                200,
                json={"id": "sub_123", "status": "created", "short_url": "https://rzp.io/i/abc"},
            )
        return httpx.Response(200, json={"id": "sub_123", "status": "active"})

    def provider(self) -> Razorpay:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return Razorpay(http, "rzp_test_key", "key_secret", HOOK_SECRET)


def event(kind: str, status: str, end: int | None = None, sub: str = "sub_123") -> bytes:
    entity = {"id": sub, "status": status, "plan_id": "plan_pro", "current_end": end}
    body = {"event": kind, "payload": {"subscription": {"entity": entity}}}
    return json.dumps(body).encode()


def signed(body: bytes, event_id: str = "evt_1") -> dict[str, str]:
    signature = hmac.new(HOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {
        "content-type": "application/json",
        "x-razorpay-signature": signature,
        "x-razorpay-event-id": event_id,
    }


@pytest.mark.anyio
async def test_razorpay_requests() -> None:
    fake = FakeRazorpay()
    provider = fake.provider()
    checkout = await provider.start("plan_pro", "ws-1", "pro")
    assert (checkout.subscription_id, checkout.url) == ("sub_123", "https://rzp.io/i/abc")
    first = fake.requests[0]
    assert first.headers["authorization"].startswith("Basic ")
    body = json.loads(first.content)
    assert body["plan_id"] == "plan_pro" and body["notes"]["workspace_id"] == "ws-1"
    await provider.cancel("sub_123")
    assert fake.requests[1].url.path == "/v1/subscriptions/sub_123/cancel"
    assert json.loads(fake.requests[1].content) == {"cancel_at_cycle_end": 1}


def test_razorpay_webhook_signature_and_reading() -> None:
    provider = FakeRazorpay().provider()
    body = event("subscription.activated", "active", end=1_800_000_000)
    update_ = provider.read_webhook(body, signed(body))
    assert update_ is not None
    assert (update_.subscription_id, update_.status) == ("sub_123", "active")
    assert update_.current_period_end is not None
    with pytest.raises(Exception, match="signature"):
        provider.read_webhook(body + b" ", signed(body))
    with pytest.raises(Exception, match="signature"):
        provider.read_webhook(body, {"x-razorpay-signature": "0" * 64})
    payment = json.dumps({"event": "payment.captured", "payload": {}}).encode()
    assert provider.read_webhook(payment, signed(payment)) is None
    paused = event("subscription.paused", "paused")
    found = provider.read_webhook(paused, signed(paused))
    assert found is not None and found.status == "halted"


# --- with a database ---


def services_of() -> deps.Services:
    found: deps.Services = app.dependency_overrides[deps.get_services]()
    return found


async def workspace_of(person: Person) -> UUID:
    return UUID((await person.me())["workspaces"][0]["id"])


@pytest.mark.db
@pytest.mark.anyio
async def test_monthly_limit_stops_teaching(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann = await sign_up(client, "ann@example.com")
    workspace = await workspace_of(ann)
    async with sessions.begin() as session:
        await add(session, workspace, "ingests", PLANS["free"].ingests or 0, utc_now())
    response = await ann.call("POST", "/ingest", {"text": "Server A uses Python 3.12"})
    assert code(response) == (402, "plan_limit")
    assert "Free plan allows 500 texts taught a month" in response.json()["error"]["message"]
    # Questions are counted apart, so asking still works up to its own limit.
    async with sessions.begin() as session:
        await add(session, workspace, "llm_tokens", PLANS["free"].llm_tokens or 0, utc_now())
    answer = await ann.call("POST", "/query", {"text": "Which Python?"})
    assert code(answer) == (402, "plan_limit")  # but not once the LLM tokens are used up


@pytest.mark.db
@pytest.mark.anyio
async def test_metering_counts_success_and_tokens(sessions: Sessions) -> None:
    workspace, now = uuid4(), utc_now()
    async with metered(sessions, workspace, "queries", 1, now):
        _count_tokens({"usage": {"total_tokens": 300}})
    with pytest.raises(RuntimeError):
        async with metered(sessions, workspace, "queries", 1, now):
            _count_tokens({"usage": {"total_tokens": 50}})
            raise RuntimeError("the LLM answered nonsense")
    async with sessions() as session:
        assert await used(session, workspace, now) == {"queries": 1, "llm_tokens": 350}
        # A new month starts at zero.
        assert await used(session, workspace, now + timedelta(days=32)) == {}


@pytest.mark.db
@pytest.mark.anyio
async def test_requests_per_minute(
    client: httpx.AsyncClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One fixed moment, so the minute cannot change halfway and start the count again.
    monkeypatch.setattr("app.services.billing.ratelimit.time.time", lambda: 1_800_000_030.0)
    ann = await sign_up(client, "ann@example.com")
    limit = PLANS["free"].per_minute
    for sent in range(1, limit + 1):
        response = await ann.call("GET", "/memories")
        assert response.status_code == 200
        assert response.headers["x-ratelimit-remaining"] == str(limit - sent)
    blocked = await ann.call("GET", "/memories")
    assert code(blocked) == (429, "rate_limited")
    assert 0 < int(blocked.headers["retry-after"]) <= 60
    bob = await sign_up(client, "bob@example.com")  # others are not affected
    assert (await bob.call("GET", "/memories")).status_code == 200


@pytest.mark.db
@pytest.mark.anyio
async def test_login_attempts_are_limited(client: httpx.AsyncClient) -> None:  # noqa: F811
    await sign_up(client, "ann@example.com")
    wrong = {"email": "ann@example.com", "password": "not the password"}
    for _ in range(10):
        assert (await client.post("/auth/login", json=wrong)).status_code == 401
    right = {"email": "ann@example.com", "password": "a long password"}
    # Even the right password waits now: the guesser must not learn that it was right.
    assert code(await client.post("/auth/login", json=right)) == (429, "rate_limited")


@pytest.mark.db
@pytest.mark.anyio
async def test_members_limit(client: httpx.AsyncClient) -> None:  # noqa: F811
    ann = await sign_up(client, "ann@example.com")
    for name in ("bob", "cat", "dan"):
        await sign_up(client, f"{name}@example.com")
    for name in ("bob", "cat"):
        added = await ann.call("POST", "/members", {"email": f"{name}@example.com"})
        assert added.status_code == 201
    full = await ann.call("POST", "/members", {"email": "dan@example.com"})
    assert code(full) == (402, "plan_limit")


@pytest.mark.db
@pytest.mark.anyio
async def test_billing_without_payments(client: httpx.AsyncClient) -> None:  # noqa: F811
    ann = await sign_up(client, "ann@example.com")
    shown = await ann.get("/billing")
    assert shown["plan"]["name"] == "free" and shown["payments_enabled"] is False
    assert {u["what"] for u in shown["usage"]} == {
        "ingests",
        "queries",
        "llm_tokens",
        "memories",
        "members",
    }
    assert [p["name"] for p in shown["plans"]] == ["free", "pro", "team"]
    response = await ann.call("POST", "/billing/checkout", {"plan": "pro"})
    assert code(response) == (503, "billing_unavailable")


@pytest.mark.db
@pytest.mark.anyio
async def test_paying_upgrades_only_when_razorpay_confirms(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeRazorpay()
    services_of().billing = fake.provider()
    monkeypatch.setattr(get_settings(), "razorpay_plan_pro", "plan_pro")
    ann = await sign_up(client, "ann@example.com")
    workspace = await workspace_of(ann)

    # A member may not pay.
    bob = await sign_up(client, "bob@example.com")
    await ann.call("POST", "/members", {"email": "bob@example.com"})
    bob.workspace = str(workspace)
    assert code(await bob.call("POST", "/billing/checkout", {"plan": "pro"})) == (
        403,
        "forbidden",
    )

    started = await ann.call("POST", "/billing/checkout", {"plan": "pro"})
    assert started.json() == {"url": "https://rzp.io/i/abc"}
    assert (await ann.get("/billing"))["plan"]["name"] == "free"  # not paid yet

    async def webhook(body: bytes, **headers: str) -> httpx.Response:
        return await client.post(
            "/billing/razorpay/webhook", content=body, headers={**signed(body), **headers}
        )

    end = int((utc_now() + timedelta(days=30)).timestamp())
    paid = event("subscription.activated", "active", end=end)
    assert (await webhook(paid)).json() == {"result": "active"}
    assert (await ann.get("/billing"))["plan"]["name"] == "pro"
    assert (await webhook(paid)).json() == {"result": "repeat"}  # the same event twice
    forged = await client.post(
        "/billing/razorpay/webhook",
        content=event("subscription.cancelled", "cancelled"),
        headers=signed(paid),  # a signature of another body
    )
    assert code(forged) == (400, "bad_signature")

    again = await ann.call("POST", "/billing/checkout", {"plan": "pro"})
    assert code(again) == (409, "billing_conflict")

    # Cancelled: the plan stays until the paid month ends.
    assert (await ann.call("POST", "/billing/cancel", {})).status_code == 202
    cancelled = event("subscription.cancelled", "cancelled", end=end)
    assert (await webhook(cancelled, **{"x-razorpay-event-id": "evt_2"})).json() == {
        "result": "cancelled"
    }
    assert (await ann.get("/billing"))["plan"]["name"] == "pro"
    async with sessions.begin() as session:
        await session.execute(
            update(Subscription).values(current_period_end=utc_now() - timedelta(seconds=1))
        )
    async with sessions() as session:
        assert (await plan_of(session, workspace, utc_now())).name == "free"
    unknown = event("subscription.activated", "active", sub="sub_other")
    result = await webhook(unknown, **{"x-razorpay-event-id": "evt_3"})
    assert result.json() == {"result": "unknown subscription"}


def test_plans_grow() -> None:
    free, pro, team = PLANS["free"], PLANS["pro"], PLANS["team"]
    for name in ("ingests", "queries", "llm_tokens", "memories", "members", "per_minute"):
        values: list[Any] = [getattr(p, name) for p in (free, pro, team)]
        assert values == sorted(values), name


def test_payments_need_all_three_razorpay_values() -> None:
    from pydantic import SecretStr

    from app.core.config import Settings

    base = Settings(jwt_secret=SecretStr("x" * 32))
    blank = base.model_copy(
        update={"razorpay_key_id": "rzp_test_1", "razorpay_key_secret": SecretStr("")}
    )
    assert deps.build_billing(blank, httpx.AsyncClient()) is None
    full = base.model_copy(
        update={
            "razorpay_key_id": "rzp_test_1",
            "razorpay_key_secret": SecretStr("s"),
            "razorpay_webhook_secret": SecretStr("w"),
        }
    )
    assert isinstance(deps.build_billing(full, httpx.AsyncClient()), Razorpay)


def test_landing_page_prices_match_the_plans() -> None:
    """The public pricing (frontend/src/lib/plans.json) must say what the API enforces."""
    from dataclasses import asdict
    from pathlib import Path

    shown = json.loads(
        (Path(__file__).parents[2] / "frontend" / "src" / "lib" / "plans.json").read_text()
    )
    assert shown == [asdict(plan) for plan in PLANS.values()]
