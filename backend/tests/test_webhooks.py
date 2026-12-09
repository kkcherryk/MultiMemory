"""Webhooks: who may add them, which events are queued, how they are signed and sent."""

import json
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Decision, Webhook, WebhookDelivery
from app.schemas.store import NewDecision
from app.services.auth.secrets import utc_now
from app.services.store.graph import record_decision
from app.services.webhooks.addresses import WebhookError, check_host, check_url, pinned
from app.services.webhooks.events import event_for
from app.services.webhooks.sender import BACKOFF, deliver_due
from app.services.webhooks.signing import HEADER, sign, verify
from tests.fakes import fact
from tests.test_accounts import Person, client, code, sign_up  # noqa: F401  # client is a fixture
from tests.test_dependencies import World

Sessions = async_sessionmaker[AsyncSession]
SECRET = "whsec_test"


# --- without a database ---


def test_signature_round_trip_and_tampering() -> None:
    body = b'{"type":"conflict.created"}'
    header = sign(SECRET, body, 1_000)
    assert verify(SECRET, body, header, now=1_100)
    assert not verify(SECRET, body + b" ", header, now=1_100)  # changed body
    assert not verify("whsec_other", body, header, now=1_100)  # someone else's secret
    assert not verify(SECRET, body, header, now=1_000 + 301)  # an old event sent again
    assert not verify(SECRET, body, header.replace("t=1000", "t=1200"), now=1_200)
    for broken in ("", "t=x,v1=y", "v1=abc", "garbage"):
        assert not verify(SECRET, body, broken, now=1_000)


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/x",  # not https
        "ftp://hooks.example.com/x",
        "https://user:pass@hooks.example.com/x",
        "https://127.0.0.1/x",
        "https://10.0.0.5/x",
        "https://192.168.1.1/x",
        "https://169.254.169.254/latest/meta-data",  # the cloud's secret metadata
        "https://[::1]/x",
        "https://[::ffff:127.0.0.1]/x",
        "https://localhost/x",
        "https://api.localhost/x",
        "https:///x",
    ],
)
def test_private_or_unsafe_urls_are_refused(url: str) -> None:
    with pytest.raises(WebhookError):
        check_url(url, allow_private=False)


def test_public_urls_pass_and_development_may_use_this_laptop() -> None:
    assert check_url("https://hooks.example.com/multimemory", allow_private=False)
    assert check_url("https://8.8.8.8/x", allow_private=False)
    assert check_url("http://127.0.0.1:9000/hook", allow_private=True)


@pytest.mark.anyio
async def test_names_are_checked_when_sending() -> None:
    with pytest.raises(WebhookError):
        await check_host("https://localhost/x", allow_private=False)
    await check_host("https://localhost/x", allow_private=True)


@pytest.mark.parametrize(
    ("action", "method", "event"),
    [
        ("FLAG_FOR_REVIEW", "rule", "conflict.created"),
        ("FLAG_FOR_REVIEW", "llm", "conflict.created"),
        ("FLAG_FOR_REVIEW", "human", "memory.flagged"),
        ("REPLACE", "human", "conflict.resolved"),
        ("RESTORE", "human", "conflict.resolved"),
        ("CASCADE", "rule", "dependency.changed"),
        ("IMPACT", "rule", "dependency.changed"),
        ("REPLACE", "rule", None),
        ("MERGE", "llm", None),
        ("COEXIST", "rule", None),
    ],
)
def test_which_decisions_are_events(action: str, method: str, event: str | None) -> None:
    assert event_for(Decision(action=action, method=method)) == event


# --- with a database ---


class Receiver:
    """Stands in for the customer's server."""

    def __init__(self, *answers: int) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.answers.pop(0) if self.answers else 200)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


async def owner_with_hook(client: httpx.AsyncClient, **body: Any) -> tuple[Person, dict[str, Any]]:  # noqa: ANN401, F811
    ann = await sign_up(client, "ann@example.com")
    made = await ann.call("POST", "/webhooks", {"url": "https://hooks.example.com/mm", **body})
    assert made.status_code == 201, made.text
    return ann, made.json()


async def deliveries(sessions: Sessions) -> list[WebhookDelivery]:
    async with sessions() as session:
        return list(await session.scalars(select(WebhookDelivery)))


@pytest.mark.db
@pytest.mark.anyio
async def test_only_admins_manage_webhooks(client: httpx.AsyncClient) -> None:  # noqa: F811
    ann, made = await owner_with_hook(client)
    assert made["secret"].startswith("whsec_")
    assert made["events"] == ["conflict.created", "conflict.resolved", "memory.flagged"]
    listed = await ann.get("/webhooks")
    assert [h["id"] for h in listed] == [made["id"]] and "secret" not in listed[0]

    bob = await sign_up(client, "bob@example.com")
    await ann.call("POST", "/members", {"email": "bob@example.com"})
    bob.workspace = (await ann.me())["workspaces"][0]["id"]
    assert code(await bob.call("GET", "/webhooks")) == (403, "forbidden")
    key = (await ann.call("POST", "/api-keys", {"name": "k"})).json()["key"]
    program = Person(client, {"access_token": key, "refresh_token": ""})
    assert code(await program.call("POST", "/webhooks", {"url": "https://x.example.com"})) == (
        403,
        "forbidden",
    )
    # Another workspace cannot see, test or delete it.
    bob.workspace = None
    for method, path in (
        ("GET", f"/webhooks/{made['id']}/deliveries"),
        ("POST", f"/webhooks/{made['id']}/test"),
        ("DELETE", f"/webhooks/{made['id']}"),
    ):
        assert (await bob.call(method, path, {})).status_code == 404, path
    bad = await ann.call("POST", "/webhooks", {"url": "https://169.254.169.254/x"})
    assert code(bad) == (422, "bad_webhook")
    unknown = await ann.call("POST", "/webhooks", {"url": "https://x.example.com", "events": ["x"]})
    assert code(unknown) == (422, "invalid_request")


@pytest.mark.db
@pytest.mark.anyio
async def test_a_dispute_is_sent_signed_once(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann, made = await owner_with_hook(client)
    world = World(sessions)
    world.workspace = UUID((await ann.me())["workspaces"][0]["id"])
    await world.tell(fact(object="3.10"), day=0)  # an ordinary decision: no event
    assert await deliveries(sessions) == []
    await world.tell(fact(object="3.14", confidence=0.5), day=5)  # to the inbox
    [queued] = await deliveries(sessions)
    assert (queued.event_type, queued.status) == ("conflict.created", "pending")

    receiver = Receiver(200)
    async with receiver.client() as http:
        assert await deliver_due(sessions, http, allow_private=True) == 1
        assert await deliver_due(sessions, http, allow_private=True) == 0  # nothing twice
    [request] = receiver.requests
    assert str(request.url) == "https://hooks.example.com/mm"
    assert request.headers["MultiMemory-Event"] == "conflict.created"
    now = int(utc_now().timestamp())
    assert verify(made["secret"], request.content, request.headers[HEADER], now=now)
    body = json.loads(request.content)
    assert body["type"] == "conflict.created" and body["id"] == str(queued.event_id)
    assert body["data"]["action"] == "FLAG_FOR_REVIEW"
    assert body["workspace_id"] == str(world.workspace)
    [sent] = await deliveries(sessions)
    assert (sent.status, sent.attempts, sent.last_status_code) == ("delivered", 1, 200)

    # Seen through the API too.
    [shown] = await ann.get(f"/webhooks/{made['id']}/deliveries")
    assert shown["status"] == "delivered"


@pytest.mark.db
@pytest.mark.anyio
async def test_retries_then_gives_up(client: httpx.AsyncClient, sessions: Sessions) -> None:  # noqa: F811
    ann, made = await owner_with_hook(client)
    response = await ann.call("POST", f"/webhooks/{made['id']}/test", {})
    assert response.status_code == 202 and response.json()["event_type"] == "ping"

    receiver = Receiver(*[500] * 10)
    now = utc_now()
    async with receiver.client() as http:
        assert await deliver_due(sessions, http, allow_private=True, now=now) == 1
        [row] = await deliveries(sessions)
        assert (row.status, row.attempts, row.last_error) == (
            "pending",
            1,
            "The receiver answered 500.",
        )
        assert row.next_attempt_at == now + BACKOFF[0]
        # Not due yet: nothing is sent.
        assert await deliver_due(sessions, http, allow_private=True, now=now) == 0
        for wait in BACKOFF:
            now += wait
            assert await deliver_due(sessions, http, allow_private=True, now=now) == 1
    [row] = await deliveries(sessions)
    assert (row.status, row.attempts) == ("failed", len(BACKOFF) + 1)
    assert len(receiver.requests) == len(BACKOFF) + 1


@pytest.mark.db
@pytest.mark.anyio
async def test_private_address_is_refused_when_sending(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann, made = await owner_with_hook(client)
    await ann.call("POST", f"/webhooks/{made['id']}/test", {})
    async with sessions.begin() as session:  # as if the name now pointed to this laptop
        row = (await session.scalars(select(WebhookDelivery))).one()
        hook = await session.get(Webhook, row.webhook_id)
        assert hook is not None
        hook.url = "https://localhost/mm"
    receiver = Receiver()
    async with receiver.client() as http:
        await deliver_due(sessions, http, allow_private=False)
    assert receiver.requests == []
    [row] = await deliveries(sessions)
    assert row.last_error == "A webhook URL must be a public address."


@pytest.mark.db
@pytest.mark.anyio
async def test_no_event_without_its_decision(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    """A decision that is rolled back takes its event with it."""
    ann, _ = await owner_with_hook(client)
    world = World(sessions)
    world.workspace = UUID((await ann.me())["workspaces"][0]["id"])
    await world.tell(fact(object="3.10"), day=0)
    memory = (await world.memories())[0]
    async with sessions() as session:
        await record_decision(
            session,
            world.workspace,
            NewDecision(
                new_memory_id=memory.id,
                action="FLAG_FOR_REVIEW",
                method="rule",
                explanation="test",
            ),
        )
        await session.rollback()
    assert await deliveries(sessions) == []


@pytest.mark.db
@pytest.mark.anyio
async def test_deleting_a_webhook_stops_its_events(
    client: httpx.AsyncClient,  # noqa: F811
    sessions: Sessions,
) -> None:
    ann, made = await owner_with_hook(client, events=["memory.flagged"])
    await ann.call("POST", f"/webhooks/{made['id']}/test", {})
    assert (await ann.call("DELETE", f"/webhooks/{made['id']}")).status_code == 204
    assert await deliveries(sessions) == []
    assert await ann.get("/webhooks") == []
    assert (await ann.call("GET", f"/webhooks/{uuid4()}/deliveries")).status_code == 404


def test_pinned_address_keeps_the_name_for_tls() -> None:
    url, host, tls = pinned("https://hooks.example.com/in?x=1", "93.184.216.34")
    assert url == "https://93.184.216.34/in?x=1"
    assert host == {"host": "hooks.example.com"}
    assert tls == {"sni_hostname": "hooks.example.com"}
    url, host, _ = pinned("https://hooks.example.com:8443/in", "2606:2800:220:1::1")
    assert url == "https://[2606:2800:220:1::1]:8443/in"
    assert host == {"host": "hooks.example.com:8443"}


@pytest.mark.anyio
async def test_the_checked_address_is_the_one_called(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that answers a public address for the check and a private one later (DNS
    rebinding) is still called at the checked, public address."""
    from app.services.webhooks import sender

    answers = iter(["93.184.216.34", "10.0.0.5"])

    async def lookup(url: str, allow_private: bool) -> str:
        return next(answers)

    monkeypatch.setattr(sender, "check_host", lookup)
    seen: list[httpx.Request] = []

    def receiver(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as http:
        code, error = await sender._send(
            http, "https://hooks.example.com/in", "whsec_x", {"a": 1}, "ping", "d1", False
        )
    assert (code, error) == (200, None)
    assert seen[0].url.host == "93.184.216.34"
    assert seen[0].headers["host"] == "hooks.example.com"
    assert seen[0].extensions["sni_hostname"] == "hooks.example.com"
