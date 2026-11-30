"""The front door of the memory system: text in, resolved memories out."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.schemas.ingestion import ExtractedFact, IngestRequest
from app.schemas.resolution import ResolutionLimits, Verdict
from app.schemas.store import TrustDefaults
from app.services.dependencies.service import RELEVANT, refresh_impacts
from app.services.extraction.embeddings import Embedder
from app.services.extraction.ingestion import IngestionService
from app.services.resolution.engine import (
    Key,
    NeedsJudge,
    PredicateFinder,
    lock_entities,
    resolve_fact,
)
from app.services.resolution.judge import Judge
from app.services.store.memories import memory_text
from app.services.store.sources import get_or_create_source

MAX_VERDICTS_PER_FACT = 4


class MemoryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        ingestion: IngestionService,
        embedder: Embedder,
        trust: TrustDefaults,
        judge: Judge,
        limits: ResolutionLimits,
    ) -> None:
        self._sessions = sessions
        self._ingestion = ingestion
        self._embedder = embedder
        self._trust = trust
        self._judge = judge
        self._limits = limits
        self._predicates = PredicateFinder(embedder, limits)

    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]:
        facts = await self._ingestion.ingest(workspace_id, request)
        if not facts:
            return []
        # Embedding is slow, so it is finished before the transaction opens.
        embeddings = [await self._embedder.embed(memory_text(fact)) for fact in facts]
        async with self._sessions() as session:
            similar = [await self._predicates.similar(session, fact) for fact in facts]

        # The judge is slow too. When the rules need it, the transaction is rolled back, the judge
        # is asked with no locks held, and everything is planned again on fresh data.
        verdicts: dict[Key, Verdict] = {}
        questions_left = MAX_VERDICTS_PER_FACT * len(facts)
        while True:
            try:
                return await self._resolve_all(
                    workspace_id,
                    request,
                    facts,
                    embeddings,
                    similar,
                    verdicts,
                    may_ask=questions_left > 0,
                )
            except NeedsJudge as need:
                verdicts[need.key] = await self._judge.compare(need.new, need.old)
                questions_left -= 1

    async def _resolve_all(
        self,
        workspace_id: UUID,
        request: IngestRequest,
        facts: list[ExtractedFact],
        embeddings: list[list[float]],
        similar: list[set[str]],
        verdicts: dict[Key, Verdict],
        *,
        may_ask: bool,
    ) -> list[ExtractedFact]:
        saved = []
        # All or nothing: memories, status changes, edges and decisions of this text together.
        async with self._sessions.begin() as session:
            source = await get_or_create_source(session, workspace_id, request.source, self._trust)
            await lock_entities(session, workspace_id, {fact.subject_entity_id for fact in facts})
            for fact, embedding, names in zip(facts, embeddings, similar, strict=True):
                memory, plan = await resolve_fact(
                    session,
                    fact,
                    source,
                    embedding,
                    names,
                    self._limits,
                    verdicts,
                    may_ask=may_ask,
                )
                saved.append(
                    fact.model_copy(
                        update={
                            "memory_id": memory.id,
                            "action": plan.action,
                            "explanation": plan.explanation,
                        }
                    )
                )
            # A status or a dependency can affect other entities. Same transaction, so an alert can
            # never be missing for a change that was saved.
            changed = {f.subject_entity_id for f in saved if f.predicate in RELEVANT}
            if changed:
                await refresh_impacts(session, workspace_id, changed)
        return saved
