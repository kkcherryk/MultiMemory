"""Module 1's front door: text in, resolved facts out."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.schemas.ingestion import ExtractedFact, IngestRequest, ProposedFact, ProposedFacts
from app.services.extraction.embeddings import Embedder
from app.services.extraction.entities import resolve_entity
from app.services.extraction.extractor import extract_facts
from app.services.extraction.names import normalize_name, normalize_predicate
from app.services.extraction.predicates import (
    ensure_starter_predicates,
    list_predicates,
    resolve_predicate,
)
from app.services.extraction.times import resolve_time
from app.services.llm.provider import LLMProvider


class IngestionService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        provider: LLMProvider,
        embedder: Embedder,
    ) -> None:
        self._sessions = sessions
        self._provider = provider
        self._embedder = embedder

    async def ingest(self, workspace_id: UUID, request: IngestRequest) -> list[ExtractedFact]:
        async with self._sessions.begin() as session:
            await ensure_starter_predicates(session, workspace_id)
            known = {
                predicate.name: predicate.cardinality
                for predicate in await list_predicates(session, workspace_id)
            }
        # The LLM call is slow, so no database transaction is open while we wait for it.
        proposed = await extract_facts(self._provider, request, known)
        # All or nothing: if one fact fails, none of its entities or predicates are saved.
        async with self._sessions.begin() as session:
            return await self._resolve(session, workspace_id, request, proposed)

    async def _resolve(
        self,
        session: AsyncSession,
        workspace_id: UUID,
        request: IngestRequest,
        proposed: ProposedFacts,
    ) -> list[ExtractedFact]:
        # Sorted, so two requests never wait for each other's rows in opposite order (deadlock).
        predicates = {}
        for key, fact in first_by(proposed, lambda f: normalize_predicate(f.predicate)):
            predicates[key] = await resolve_predicate(
                session, workspace_id, fact.predicate, fact.cardinality
            )
        entities = {}
        for key, fact in first_by(proposed, lambda f: normalize_name(f.subject)):
            entities[key] = await resolve_entity(
                session, self._embedder, workspace_id, fact.subject, fact.subject_type
            )

        results = []
        for fact in proposed.facts:
            predicate, is_new = predicates[normalize_predicate(fact.predicate)]
            entity, match = entities[normalize_name(fact.subject)]
            results.append(
                ExtractedFact(
                    workspace_id=workspace_id,
                    subject_entity_id=entity.id,
                    subject_name=entity.name,
                    entity_match=match,
                    predicate=predicate.name,
                    cardinality="single" if predicate.cardinality == "single" else "multi",
                    predicate_is_new=is_new,
                    object_value=fact.object,
                    # What the caller told us wins over what the LLM inferred.
                    context={item.key: item.value for item in fact.context} | request.context,
                    negated=fact.negated,
                    event_time=resolve_time(fact, request.local_timestamp, request.text),
                    observed_at=request.timestamp,
                    confidence=fact.confidence,
                    raw_text=request.text,
                    source=request.source,
                )
            )
        return results


def first_by(
    proposed: ProposedFacts, key: Callable[[ProposedFact], str]
) -> list[tuple[str, ProposedFact]]:
    """The first fact for each distinct key, in sorted key order."""
    found: dict[str, ProposedFact] = {}
    for fact in proposed.facts:
        found.setdefault(key(fact), fact)
    return sorted(found.items(), key=lambda pair: pair[0])
