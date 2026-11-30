"""Module 2's front door: text in, saved memories out."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.schemas.ingestion import ExtractedFact, IngestRequest
from app.schemas.store import TrustDefaults
from app.services.extraction.embeddings import Embedder
from app.services.extraction.ingestion import IngestionService
from app.services.store.memories import memory_text, save_memory
from app.services.store.sources import get_or_create_source


class MemoryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        ingestion: IngestionService,
        embedder: Embedder,
        trust: TrustDefaults,
    ) -> None:
        self._sessions = sessions
        self._ingestion = ingestion
        self._embedder = embedder
        self._trust = trust

    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]:
        facts = await self._ingestion.ingest(workspace_id, request)
        if not facts:
            return []
        # Embedding is slow, so it is finished before the transaction opens.
        embeddings = [await self._embedder.embed(memory_text(fact)) for fact in facts]
        saved = []
        # All or nothing: if one memory fails, none from this text are saved.
        async with self._sessions.begin() as session:
            source = await get_or_create_source(session, workspace_id, request.source, self._trust)
            for fact, embedding in zip(facts, embeddings, strict=True):
                memory = await save_memory(session, fact, source.id, embedding)
                saved.append(fact.model_copy(update={"memory_id": memory.id}))
        return saved
