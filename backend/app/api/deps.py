"""What the endpoints share. Built once at startup, so requests do not pay for it."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.schemas.ingestion import DEFAULT_WORKSPACE_ID
from app.services.extraction.embeddings import Embedder, FastEmbedder
from app.services.extraction.ingestion import IngestionService
from app.services.llm.factory import create_provider
from app.services.llm.provider import LLMConfigError, LLMProvider
from app.services.resolution.judge import LLMJudge
from app.services.retrieval.service import QueryService
from app.services.store.service import MemoryService


@dataclass
class Services:
    sessions: async_sessionmaker[AsyncSession]
    memory: MemoryService | None  # None without an LLM: reading still works
    query: QueryService | None
    llm_problem: str = ""


def build_services(
    settings: Settings,
    engine: AsyncEngine,
    client: httpx.AsyncClient,
    *,
    provider: LLMProvider | None = None,
    embedder: Embedder | None = None,
) -> Services:
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        provider = provider or create_provider(settings, client)
    except LLMConfigError as error:
        return Services(sessions, None, None, str(error))
    embedder = embedder or FastEmbedder()
    memory = MemoryService(
        sessions,
        IngestionService(sessions, provider, embedder),
        embedder,
        settings.trust_defaults,
        LLMJudge(provider),
        settings.resolution,
    )
    return Services(
        sessions, memory, QueryService(sessions, provider, embedder, settings.retrieval)
    )


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


def get_workspace() -> UUID:
    """Never from the request, or anyone could read anyone's data. S1 takes it from the login."""
    return DEFAULT_WORKSPACE_ID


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
Reader = Annotated[AsyncSession, Depends(get_reader)]
Shared = Annotated[Services, Depends(get_services)]
