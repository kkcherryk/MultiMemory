"""Login, workspaces, members, API keys, and above all: no workspace sees another's data."""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api import deps
from app.api.deps import build_services
from app.core.config import Settings, get_settings
from app.main import app
from app.models import ApiKey, RefreshToken
from app.schemas.ingestion import DEFAULT_WORKSPACE_ID
from app.services.auth.secrets import make_access_token, utc_now
from tests.fakes import FakeEmbedder, FakeLLM, fact, reply
from tests.test_dependencies import World

Sessions = async_sessionmaker[AsyncSession]
pytestmark = [pytest.mark.db, pytest.mark.anyio]
PASSWORD = "a long password"


class Person:
    def __init__(self, client: httpx.AsyncClient, tokens: dict[str, Any]) -> None:
        self.client = client
        self.access = tokens["access_token"]
        self.refresh = tokens["refresh_token"]
        self.workspace: str | None = None

    def headers(self) -> dict[str, str]:
        found = {"authorization": f"Bearer {self.access}"}
        if self.workspace:
            found["x-workspace-id"] = self.workspace
        return found

    async def call(self, method: str, path: str, body: object = None) -> httpx.Response:
        return await self.client.request(
            method, path, json=body if method != "GET" else None, headers=self.headers()
        )

    async def get(self, path: str) -> Any:  # noqa: ANN401
        response = await self.call("GET", path)
        assert response.status_code == 200, response.text
        return response.json()

    async def me(self) -> Any:  # noqa: ANN401
        return await self.get("/auth/me")


@pytest.fixture
async def client(sessions: Sessions) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as found:
        engine = sessions.kw["bind"]
        assert isinstance(engine, AsyncEngine)
        services = build_services(
            Settings(), engine, found, provider=FakeLLM(), embedder=FakeEmbedder()
        )
        app.dependency_overrides[deps.get_services] = lambda: services
        yield found
    app.dependency_overrides.clear()


def code(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def sign_up(client: httpx.AsyncClient, email: str, name: str = "Someone") -> Person:
    body = {"email": email, "password": PASSWORD, "name": name}
    response = await client.post("/auth/signup", json=body)
    assert response.status_code == 201, response.text
    return Person(client, response.json())


async def log_in(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> Person:
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return Person(client, response.json())


# --- signing up and logging in ---


async def test_first_person_owns_the_existing_workspace(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com", "Ann")
    bob = await sign_up(client, "bob@example.com", "Bob")
    [first] = (await ann.me())["workspaces"]
    [second] = (await bob.me())["workspaces"]
    assert (first["id"], first["role"]) == (str(DEFAULT_WORKSPACE_ID), "owner")
    assert second["id"] != first["id"] and second["role"] == "owner"
    assert (await ann.me())["user"]["email"] == "ann@example.com"


async def test_one_account_per_email(client: httpx.AsyncClient) -> None:
    await sign_up(client, "ann@example.com")
    body = {"email": "ANN@example.com", "password": PASSWORD, "name": "Ann"}
    assert code(await client.post("/auth/signup", json=body)) == (409, "account_problem")


async def test_signup_can_be_closed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "signup_open", False)
    body = {"email": "ann@example.com", "password": PASSWORD, "name": "Ann"}
    assert code(await client.post("/auth/signup", json=body)) == (403, "forbidden")


async def test_wrong_password_and_unknown_email_look_the_same(client: httpx.AsyncClient) -> None:
    await sign_up(client, "ann@example.com")
    answers = []
    for email, password in (("ann@example.com", "wrong password"), ("nobody@x.com", PASSWORD)):
        response = await client.post("/auth/login", json={"email": email, "password": password})
        answers.append((response.status_code, response.json()["error"]["message"]))
    assert answers[0] == answers[1] == (401, "The email or password is wrong.")
    assert (await (await log_in(client, "Ann@Example.com")).me())["user"]["name"] == "Someone"


async def test_expired_or_forged_access_tokens_are_refused(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com")
    user = UUID((await ann.me())["user"]["id"])
    secret = Settings().jwt_secret.get_secret_value()
    ann.access = make_access_token(user, secret, 15, utc_now() - timedelta(hours=1))
    assert code(await ann.call("GET", "/memories")) == (401, "unauthorized")
    ann.access = make_access_token(user, "x" * 40, 15, utc_now())
    assert code(await ann.call("GET", "/memories")) == (401, "unauthorized")


# --- refresh tokens ---


async def test_refresh_gives_new_tokens_once(client: httpx.AsyncClient, sessions: Sessions) -> None:
    ann = await sign_up(client, "ann@example.com")
    first = ann.refresh
    response = await client.post("/auth/refresh", json={"refresh_token": first})
    assert response.status_code == 200
    second = response.json()["refresh_token"]
    assert second != first
    # Several requests of one page refresh at once: that is fine.
    again = await client.post("/auth/refresh", json={"refresh_token": first})
    assert again.status_code == 200
    async with sessions.begin() as session:
        await session.execute(
            update(RefreshToken).values(used_at=RefreshToken.used_at - timedelta(seconds=11))
        )
    # The old one again: someone copied it. The whole login ends, the new token too.
    stolen = await client.post("/auth/refresh", json={"refresh_token": first})
    assert code(stolen) == (401, "unauthorized")
    assert code(await client.post("/auth/refresh", json={"refresh_token": second})) == (
        401,
        "unauthorized",
    )


async def test_other_logins_survive_a_stolen_token(
    client: httpx.AsyncClient, sessions: Sessions
) -> None:
    phone = await sign_up(client, "ann@example.com")
    laptop = await log_in(client, "ann@example.com")
    await client.post("/auth/refresh", json={"refresh_token": phone.refresh})
    async with sessions.begin() as session:
        await session.execute(
            update(RefreshToken).values(used_at=RefreshToken.used_at - timedelta(minutes=1))
        )
    stolen = await client.post("/auth/refresh", json={"refresh_token": phone.refresh})
    assert code(stolen) == (401, "unauthorized")
    response = await client.post("/auth/refresh", json={"refresh_token": laptop.refresh})
    assert response.status_code == 200


async def test_logout_and_expiry_end_the_refresh_token(
    client: httpx.AsyncClient, sessions: Sessions
) -> None:
    ann = await sign_up(client, "ann@example.com")
    response = await client.post("/auth/logout", json={"refresh_token": ann.refresh})
    assert response.status_code == 204
    gone = await client.post("/auth/refresh", json={"refresh_token": ann.refresh})
    assert code(gone) == (401, "unauthorized")

    bob = await sign_up(client, "bob@example.com")
    async with sessions.begin() as session:
        await session.execute(update(RefreshToken).values(expires_at=utc_now()))
    old = await client.post("/auth/refresh", json={"refresh_token": bob.refresh})
    assert code(old) == (401, "unauthorized")
    junk = await client.post("/auth/refresh", json={"refresh_token": "made-up"})
    assert code(junk) == (401, "unauthorized")


async def test_tokens_are_stored_only_as_hashes(
    client: httpx.AsyncClient, sessions: Sessions
) -> None:
    ann = await sign_up(client, "ann@example.com")
    key = (await ann.call("POST", "/api-keys", {"name": "agent"})).json()["key"]
    async with sessions() as session:
        stored = [*(await session.scalars(select(RefreshToken.token_hash)))]
        stored += [*(await session.scalars(select(ApiKey.key_hash)))]
    for secret in (ann.refresh, key):
        assert all(secret.encode() not in value for value in stored)


# --- workspaces, members and roles ---


async def test_members_and_the_workspace_header(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com")
    bob = await sign_up(client, "bob@example.com")
    home = (await ann.me())["workspaces"][0]["id"]
    bobs = (await bob.me())["workspaces"][0]["id"]
    added = await ann.call("POST", "/members", {"email": "BOB@example.com", "role": "member"})
    assert added.status_code == 201 and added.json()["role"] == "member"
    assert [w["id"] for w in (await bob.me())["workspaces"]] == [bobs, home]

    bob.workspace = home
    assert [m["email"] for m in await bob.get("/members")] == [
        "ann@example.com",
        "bob@example.com",
    ]
    ann.workspace = bobs  # Ann is not in Bob's workspace
    assert code(await ann.call("GET", "/memories")) == (403, "forbidden")
    ann.workspace = str(uuid4())  # nor in one that does not exist: the same answer
    assert code(await ann.call("GET", "/memories")) == (403, "forbidden")


async def test_roles(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com")
    bob = await sign_up(client, "bob@example.com")
    cat = await sign_up(client, "cat@example.com")
    home = (await ann.me())["workspaces"][0]["id"]
    bob_id = (await bob.me())["user"]["id"]
    ann_id = (await ann.me())["user"]["id"]
    await ann.call("POST", "/members", {"email": "bob@example.com"})
    bob.workspace = cat.workspace = home

    # A member cannot add people, change trust or make keys.
    assert code(await bob.call("POST", "/members", {"email": "cat@example.com"})) == (
        403,
        "forbidden",
    )
    assert code(await bob.call("PATCH", f"/sources/{uuid4()}", {"trust_score": 0.1})) == (
        403,
        "forbidden",
    )
    assert code(await bob.call("POST", "/api-keys", {"name": "k"})) == (403, "forbidden")

    # An admin can add members, but cannot make owners or touch them.
    await ann.call("PATCH", f"/members/{bob_id}", {"role": "admin"})
    assert (await bob.call("POST", "/members", {"email": "cat@example.com"})).status_code == 201
    assert code(await bob.call("PATCH", f"/members/{bob_id}", {"role": "owner"})) == (
        403,
        "forbidden",
    )
    assert code(await bob.call("DELETE", f"/members/{ann_id}")) == (403, "forbidden")

    # The last owner can neither leave nor step down.
    assert code(await ann.call("DELETE", f"/members/{ann_id}")) == (409, "account_problem")
    assert code(await ann.call("PATCH", f"/members/{ann_id}", {"role": "member"})) == (
        409,
        "account_problem",
    )
    # Anyone can leave; then the workspace is closed to them.
    cat_id = (await cat.me())["user"]["id"]
    assert (await cat.call("DELETE", f"/members/{cat_id}")).status_code == 204
    assert code(await cat.call("GET", "/memories")) == (403, "forbidden")
    unknown = await ann.call("POST", "/members", {"email": "nobody@example.com"})
    assert code(unknown) == (409, "account_problem")


async def test_new_workspace_starts_empty(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com")
    made = await ann.call("POST", "/workspaces", {"name": "Side project"})
    assert made.status_code == 201 and made.json()["role"] == "owner"
    assert len((await ann.me())["workspaces"]) == 2
    ann.workspace = made.json()["id"]
    assert (await ann.get("/memories"))["total"] == 0


# --- API keys ---


async def test_api_keys(client: httpx.AsyncClient) -> None:
    ann = await sign_up(client, "ann@example.com")
    bob = await sign_up(client, "bob@example.com")
    made = (await ann.call("POST", "/api-keys", {"name": "reader", "scope": "read"})).json()
    assert made["key"].startswith("mmk_") and made["prefix"] == made["key"][:12]
    listed = await ann.get("/api-keys")
    assert [k["name"] for k in listed] == ["reader"] and "key" not in listed[0]

    reader = Person(client, {"access_token": made["key"], "refresh_token": ""})
    assert (await reader.get("/memories"))["total"] == 0
    write = await reader.call("POST", "/ingest", {"text": "Server A uses Python 3.12"})
    assert code(write) == (403, "forbidden")
    assert code(await reader.call("GET", "/auth/me")) == (403, "forbidden")
    reader.workspace = (await bob.me())["workspaces"][0]["id"]
    assert code(await reader.call("GET", "/memories")) == (403, "forbidden")
    reader.workspace = None
    assert (await ann.get("/api-keys"))[0]["last_used_at"] is not None

    # Bob cannot revoke Ann's key; Ann can, and then it stops working.
    assert code(await bob.call("DELETE", f"/api-keys/{made['id']}")) == (409, "account_problem")
    assert (await ann.call("DELETE", f"/api-keys/{made['id']}")).json()["revoked_at"]
    assert code(await reader.call("GET", "/memories")) == (401, "unauthorized")
    fake = Person(client, {"access_token": "mmk_made-up", "refresh_token": ""})
    assert code(await fake.call("GET", "/memories")) == (401, "unauthorized")


# --- tenant isolation: the most important test of S1 ---


async def test_no_workspace_sees_or_changes_another(
    client: httpx.AsyncClient, sessions: Sessions
) -> None:
    ann = await sign_up(client, "ann@example.com")
    eve = await sign_up(client, "eve@example.com")
    world = World(sessions)
    world.workspace = UUID((await ann.me())["workspaces"][0]["id"])
    await world.tell(fact(object="3.10"), day=0)
    await world.tell(fact(object="3.14", confidence=0.5), day=5)  # goes to the inbox
    memory = (await world.memories())[0]

    as_ann = await ann.get("/memories")
    assert as_ann["total"] == 2
    entity = (await ann.get("/entities"))["items"][0]["id"]
    [source] = await ann.get("/sources")
    [conflict] = (await ann.get("/conflicts"))["items"]

    # Eve, logged in, with and without asking for Ann's workspace.
    for workspace in (None, str(world.workspace)):
        eve.workspace = workspace
        expected = 200 if workspace is None else 403
        for path in ("/memories", "/entities", "/decisions", "/conflicts", "/graph"):
            response = await eve.call("GET", path)
            assert response.status_code == expected, path
            if expected == 200:
                body = response.json()
                assert body.get("total", 0) == 0 and not body.get("memories"), path
        for path in (
            f"/memories/{memory.id}",
            f"/entities/{entity}",
            f"/entities/{entity}/timeline",
            f"/entities/{entity}/now",
        ):
            assert (await eve.call("GET", path)).status_code in (403, 404), path
        changes = [
            ("PATCH", f"/sources/{source['id']}", {"trust_score": 0.0}),
            ("POST", f"/memories/{memory.id}/flag", {"reason": "mine now"}),
            (
                "POST",
                f"/conflicts/{conflict['memory']['id']}/resolve",
                {"answer": "reject", "reason": "x", "version": conflict["version"]},
            ),
        ]
        for method, path, body in changes:
            assert (await eve.call(method, path, body)).status_code in (403, 404), path
        ann_id = (await ann.me())["user"]["id"]
        assert (await eve.call("DELETE", f"/members/{ann_id}")).status_code in (403, 409)

    # And nothing of Ann's changed.
    assert await ann.get("/memories") == as_ann
    assert (await ann.get("/sources"))[0]["trust_score"] == source["trust_score"]
    assert len((await ann.get("/conflicts"))["items"]) == 1


async def test_writing_goes_to_the_callers_workspace(
    client: httpx.AsyncClient, sessions: Sessions
) -> None:
    ann = await sign_up(client, "ann@example.com")
    eve = await sign_up(client, "eve@example.com")
    engine = sessions.kw["bind"]
    assert isinstance(engine, AsyncEngine)
    services = build_services(
        Settings(),
        engine,
        client,
        provider=FakeLLM(reply(fact(object="3.12"))),
        embedder=FakeEmbedder(),
    )
    app.dependency_overrides[deps.get_services] = lambda: services
    eve.workspace = (await ann.me())["workspaces"][0]["id"]
    body = {"text": "Server A uses Python 3.12"}
    assert code(await eve.call("POST", "/ingest", body)) == (403, "forbidden")
    eve.workspace = None
    response = await eve.call("POST", "/ingest", body)
    assert response.status_code == 201, response.text
    assert (await eve.get("/memories"))["total"] == 1
    assert (await ann.get("/memories"))["total"] == 0
