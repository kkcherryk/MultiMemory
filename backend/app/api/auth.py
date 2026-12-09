"""Signing up and logging in, workspaces, members and API keys.

Two tokens, because one cannot be both safe and convenient:
- the access token (a JWT) is sent with every request and works for 15 minutes. It is checked
  without the database, and a stolen one is useless soon.
- the refresh token works for 30 days but is only ever sent here, to get a new access token. It is
  stored as a hash, replaced at every use, and can be ended at once by logging out.
"""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.api.deps import Shared, Who
from app.core.config import get_settings
from app.models.account import User
from app.schemas.auth import (
    ApiKeyCreated,
    ApiKeyOut,
    LogIn,
    Me,
    MemberIn,
    MemberOut,
    NewApiKey,
    NewWorkspace,
    RefreshRequest,
    RoleChange,
    SignUp,
    Tokens,
    UserOut,
    WorkspaceOut,
)
from app.services.auth import accounts
from app.services.auth.accounts import ForbiddenError
from app.services.auth.secrets import make_access_token, utc_now
from app.services.billing.ratelimit import RateLimitedError
from app.services.billing.usage import check_members

# Password guessing: per email, and per network address for someone trying many emails.
LOGIN_TRIES = (("email", 10), ("ip", 50))
LOGIN_WINDOW = 15 * 60

router = APIRouter(tags=["accounts"])


def _tokens(user_id: UUID, refresh: str) -> Tokens:
    settings = get_settings()
    minutes = settings.access_token_minutes
    access = make_access_token(user_id, settings.jwt_secret.get_secret_value(), minutes, utc_now())
    return Tokens(access_token=access, refresh_token=refresh, expires_in=minutes * 60)


def _person(caller: accounts.Caller) -> UUID:
    if caller.user_id is None:
        raise ForbiddenError("API keys cannot manage accounts. Log in as a person.")
    return caller.user_id


@router.post("/auth/signup", status_code=201)
async def sign_up(body: SignUp, services: Shared) -> Tokens:
    settings = get_settings()
    if not settings.signup_open:
        raise ForbiddenError("Sign-up is closed on this server. Ask an admin to add you.")
    async with services.sessions.begin() as session:
        user = await accounts.sign_up(
            session, body.email, body.password, body.name, body.workspace_name
        )
        refresh = await accounts.start_login(
            session, user.id, settings.refresh_token_days, utc_now()
        )
    return _tokens(user.id, refresh)


@router.post("/auth/login")
async def log_in(body: LogIn, request: Request, services: Shared) -> Tokens:
    address = request.client.host if request.client else "unknown"
    for kind, limit in LOGIN_TRIES:
        who = body.email.lower() if kind == "email" else address
        verdict = await services.limiter.hit(f"login:{kind}:{who}", limit, LOGIN_WINDOW)
        if not verdict.allowed:
            raise RateLimitedError(
                "Too many login attempts. Wait 15 minutes and try again.", verdict.retry_after
            )
    async with services.sessions.begin() as session:
        user = await accounts.log_in(session, body.email, body.password)
        refresh = await accounts.start_login(
            session, user.id, get_settings().refresh_token_days, utc_now()
        )
    return _tokens(user.id, refresh)


@router.post("/auth/refresh")
async def refresh(body: RefreshRequest, services: Shared) -> Tokens:
    async with services.sessions() as session:
        user_id, token = await accounts.rotate(
            session, body.refresh_token, get_settings().refresh_token_days, utc_now()
        )
        await session.commit()
    return _tokens(user_id, token)


@router.post("/auth/logout", status_code=204)
async def log_out(body: RefreshRequest, services: Shared) -> Response:
    """Ends this login on every device that shares it. Access tokens run out within minutes."""
    async with services.sessions() as session:
        await accounts.log_out(session, body.refresh_token, utc_now())
    return Response(status_code=204)


@router.get("/auth/me")
async def me(caller: Who, services: Shared) -> Me:
    user_id = _person(caller)
    async with services.sessions() as session:
        user = await session.get(User, user_id)
        workspaces = await accounts.workspaces_of(session, user_id)
    return Me(user=UserOut.model_validate(user), workspaces=workspaces)


@router.post("/workspaces", status_code=201)
async def new_workspace(body: NewWorkspace, caller: Who, services: Shared) -> WorkspaceOut:
    async with services.sessions.begin() as session:
        return await accounts.create_workspace(session, _person(caller), body.name)


@router.get("/members")
async def list_members(caller: Who, services: Shared) -> list[MemberOut]:
    """The members of the workspace this request is in (see X-Workspace-Id)."""
    _person(caller)
    async with services.sessions() as session:
        return await accounts.members(session, caller.workspace_id)


@router.post("/members", status_code=201)
async def add_member(body: MemberIn, caller: Who, services: Shared) -> MemberOut:
    _person(caller)
    async with services.sessions.begin() as session:
        await check_members(session, caller.workspace_id, utc_now())
        return await accounts.add_member(session, caller, body.email, body.role)


@router.patch("/members/{user_id}")
async def change_role(user_id: UUID, body: RoleChange, caller: Who, services: Shared) -> MemberOut:
    _person(caller)
    async with services.sessions.begin() as session:
        return await accounts.change_role(session, caller, user_id, body.role)


@router.delete("/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, caller: Who, services: Shared) -> Response:
    _person(caller)
    async with services.sessions.begin() as session:
        await accounts.remove_member(session, caller, user_id)
    return Response(status_code=204)


@router.get("/api-keys")
async def list_keys(caller: Who, services: Shared) -> list[ApiKeyOut]:
    _person(caller)
    async with services.sessions() as session:
        return [ApiKeyOut.model_validate(row) for row in await accounts.list_keys(session, caller)]


@router.post("/api-keys", status_code=201)
async def create_key(body: NewApiKey, caller: Who, services: Shared) -> ApiKeyCreated:
    """The key is in this answer only. Store it now: it cannot be shown again."""
    _person(caller)
    async with services.sessions.begin() as session:
        row, key = await accounts.create_key(session, caller, body.name, body.scope)
        return ApiKeyCreated(**ApiKeyOut.model_validate(row).model_dump(), key=key)


@router.delete("/api-keys/{key_id}")
async def revoke_key(key_id: UUID, caller: Who, services: Shared) -> ApiKeyOut:
    _person(caller)
    async with services.sessions.begin() as session:
        row = await accounts.revoke_key(session, caller, key_id, utc_now())
        return ApiKeyOut.model_validate(row)
