"""What the endpoints share. Built once at startup, so requests do not pay for it."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.services.auth.accounts import (
    AuthError,
    Caller,
    ForbiddenError,
    caller_for_key,
    caller_for_user,
)
from app.services.auth.secrets import KEY_PREFIX, read_access_token, utc_now
from app.services.billing.provider import BillingProvider, Razorpay
from app.services.billing.ratelimit import (
    MemoryLimiter,
    RateLimitedError,
    RateLimiter,
    make_limiter,
)
from app.services.billing.usage import Meter, plan_of
from app.services.extraction.embeddings import Embedder, FastEmbedder
from app.services.extraction.ingestion import IngestionService
from app.services.llm.factory import create_provider
from app.services.llm.provider import LLMConfigError, LLMProvider
from app.services.resolution.judge import LLMJudge
from app.services.retrieval.cache import AnswerCache
from app.services.retrieval.service import QueryService
from app.services.store.service import MemoryService


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    memory: MemoryService | None  # None without an LLM: reading still works
    query: QueryService | None
    llm_problem: str = ""
    limiter: RateLimiter = field(default_factory=MemoryLimiter)
    billing: BillingProvider | None = None  # None: payments are not set up
    answers: AnswerCache = field(default_factory=lambda: AnswerCache(0))  # off unless built


def build_billing(settings: Settings, client: httpx.AsyncClient) -> BillingProvider | None:
    key = settings.razorpay_key_id
    secret, hook = (
        value.get_secret_value() if value else ""
        for value in (settings.razorpay_key_secret, settings.razorpay_webhook_secret)
    )
    if not (key and secret and hook):
        return None  # a blank line in .env means "not set" too
    return Razorpay(client, key, secret, hook)


def build_services(
    settings: Settings,
    engine: AsyncEngine,
    client: httpx.AsyncClient,
    *,
    provider: LLMProvider | None = None,
    embedder: Embedder | None = None,
) -> Services:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    limiter = make_limiter(settings.redis_url)
    billing = build_billing(settings, client)
    try:
        provider = provider or create_provider(settings, client)
    except LLMConfigError as error:
        return Services(sessions, None, None, str(error), limiter, billing)
    embedder = embedder or FastEmbedder()
    memory = MemoryService(
        sessions,
        IngestionService(sessions, provider, embedder),
        embedder,
        settings.trust_defaults,
        LLMJudge(provider),
        settings.resolution,
    )
    query = QueryService(sessions, provider, embedder, settings.retrieval)
    answers = AnswerCache(settings.query_cache_seconds)
    return Services(sessions, memory, query, "", limiter, billing, answers)


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


# auto_error=False: a missing token gets our own 401 in the usual error format.
bearer = HTTPBearer(auto_error=False, description="An access token from /auth/login, or an API key")


async def get_caller(
    services: Annotated[Services, Depends(get_services)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    x_workspace_id: Annotated[UUID | None, Header()] = None,
) -> Caller:
    """Who is calling, and in which workspace. Checked against the database on every request.

    People may pick a workspace with the X-Workspace-Id header; it is refused unless they are a
    member. An API key belongs to one workspace and cannot pick another.
    """
    if credentials is None:
        raise AuthError("Log in, or send an API key, as: Authorization: Bearer <token>")
    token = credentials.credentials
    if token.startswith(KEY_PREFIX):
        async with services.sessions() as session:
            caller = await caller_for_key(session, token, utc_now())
        if x_workspace_id not in (None, caller.workspace_id):
            raise ForbiddenError("This API key belongs to another workspace.")
        return caller
    # Checked before the database: a forged or old token costs us nothing.
    user_id = read_access_token(token, get_settings().jwt_secret.get_secret_value())
    if user_id is None:
        raise AuthError("Your login has expired. Please log in again.")
    async with services.sessions() as session:
        return await caller_for_user(session, user_id, x_workspace_id)


Who = Annotated[Caller, Depends(get_caller)]


def get_meter(services: Annotated[Services, Depends(get_services)]) -> Meter:
    return Meter(services.sessions)


Metering = Annotated[Meter, Depends(get_meter)]


async def rate_limit(
    caller: Who, services: Annotated[Services, Depends(get_services)], response: Response
) -> None:
    """Requests per minute for each API key or person, by the workspace's plan."""
    async with services.sessions() as session:
        plan = await plan_of(session, caller.workspace_id, utc_now())
    who = f"key:{caller.key_id}" if caller.key_id else f"user:{caller.user_id}"
    verdict = await services.limiter.hit(who, plan.per_minute, 60)
    response.headers["x-ratelimit-limit"] = str(verdict.limit)
    response.headers["x-ratelimit-remaining"] = str(verdict.remaining)
    if not verdict.allowed:
        raise RateLimitedError(
            f"Too many requests: the {plan.title} plan allows {plan.per_minute} a minute.",
            verdict.retry_after,
        )


def get_workspace(caller: Who) -> UUID:
    """Never from the request body or path, or anyone could read anyone's data."""
    return caller.workspace_id


def get_write_workspace(caller: Who) -> UUID:
    if not caller.can_write:
        raise ForbiddenError("This API key may only read.")
    return caller.workspace_id


def get_admin_workspace(caller: Who) -> UUID:
    if not caller.at_least("admin"):
        raise ForbiddenError("Only owners and admins can do this.")
    return caller.workspace_id


def get_memory_service(services: Annotated[Services, Depends(get_services)]) -> MemoryService:
    if services.memory is None:
        raise LLMConfigError(services.llm_problem)
    return services.memory


def get_query_service(services: Annotated[Services, Depends(get_services)]) -> QueryService:
    if services.query is None:
        raise LLMConfigError(services.llm_problem)
    return services.query


async def get_reader(
    services: Annotated[Services, Depends(get_services)],
) -> AsyncGenerator[AsyncSession, None]:
    """For reading: the whole response shows one moment, and nothing can be written."""
    async with services.sessions() as session:
        await session.connection(
            execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
        )
        yield session


Workspace = Annotated[UUID, Depends(get_workspace)]
WriteWorkspace = Annotated[UUID, Depends(get_write_workspace)]
AdminWorkspace = Annotated[UUID, Depends(get_admin_workspace)]
Reader = Annotated[AsyncSession, Depends(get_reader)]
Shared = Annotated[Services, Depends(get_services)]
