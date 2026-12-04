"""Connects the planner to the database: load the candidates, plan, write everything."""

from collections.abc import Sequence
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Entity, Memory, MemoryEdge, Predicate, Source
from app.schemas.ingestion import Cardinality, ExtractedFact
from app.schemas.resolution import UNSURE, Claim, Plan, ResolutionLimits, Verdict
from app.schemas.store import NewDecision
from app.services.extraction.embeddings import Embedder
from app.services.resolution.compare import OPPOSITES, root
from app.services.resolution.planner import Planner
from app.services.store.graph import link_memories, record_decision
from app.services.store.memories import get_memory, save_memory, set_status, stated_end, valid_range

Key = tuple[object, ...]


class NeedsJudge(Exception):
    """Planning stopped, because this pair must be judged first (outside the transaction)."""

    def __init__(self, new: Claim, old: Claim) -> None:
        super().__init__("a verdict is needed")
        self.new, self.old = new, old

    @property
    def key(self) -> Key:
        return pair_key(self.new, self.old)


def pair_key(new: Claim, old: Claim) -> Key:
    """What the judge sees. If any of it changes meanwhile, the old verdict no longer counts."""

    def part(c: Claim) -> Key:
        context = tuple(sorted(c.context.items()))
        return (c.predicate, c.value, c.negated, context, c.start, c.latest, c.assumed, c.raw_text)

    return (*part(new), *part(old))


async def lock_entities(session: AsyncSession, workspace_id: UUID, ids: set[UUID]) -> None:
    """Facts about one entity are decided one request at a time. Sorted, to avoid deadlocks."""
    query = select(Entity.id).where(Entity.workspace_id == workspace_id, Entity.id.in_(ids))
    await session.execute(query.order_by(Entity.id).with_for_update(key_share=True))


async def resolve_fact(
    session: AsyncSession,
    fact: ExtractedFact,
    source: Source,
    embedding: Sequence[float],
    similar_predicates: set[str],
    limits: ResolutionLimits,
    verdicts: dict[Key, Verdict],
    *,
    may_ask: bool,
) -> tuple[Memory, Plan]:
    new = new_claim(fact, source)
    candidates = await load_candidates(session, fact, embedding, similar_predicates)

    def ask(old: Claim) -> Verdict:
        found = verdicts.get(pair_key(new, old))
        if found is None and may_ask:
            raise NeedsJudge(new, old)
        return found or UNSURE

    plan = Planner(new, candidates, limits, ask).plan()
    memory = await apply_plan(session, plan, new, fact, source, embedding, limits)
    return memory, plan


def new_claim(fact: ExtractedFact, source: Source) -> Claim:
    start, latest = valid_range(fact)
    return Claim(
        id=uuid4(),
        predicate=fact.predicate,
        cardinality=fact.cardinality,
        value=fact.object_value,
        object_entity_id=fact.object_entity_id,
        negated=fact.negated,
        context=fact.context,
        start=start,
        latest=latest,
        assumed=fact.event_time is None,
        valid_to=stated_end(fact),
        trust=source.trust_score,
        confidence=fact.confidence,
        source_id=source.id,
        source=label(source),
        raw_text=fact.raw_text,
        observed_at=fact.observed_at,
    )


def label(source: Source) -> str:
    return f"{source.name} ({source.type})"


async def load_candidates(
    session: AsyncSession, fact: ExtractedFact, embedding: Sequence[float], similar: set[str]
) -> list[Claim]:
    """Everything about this relation except rejected facts. History is needed for late facts."""
    predicates = {fact.predicate, *similar}
    if opposite := OPPOSITES.get(fact.predicate):
        predicates.add(opposite)
    return await load_related(
        session, fact.workspace_id, fact.subject_entity_id, predicates, embedding
    )


async def load_related(
    session: AsyncSession,
    workspace_id: UUID,
    entity_id: UUID,
    predicates: set[str] | None,  # None means all
    embedding: Sequence[float],
) -> list[Claim]:
    rules: list[ColumnElement[bool]] = [
        Memory.workspace_id == workspace_id,
        Memory.subject_entity_id == entity_id,
        Memory.status != "rejected",
    ]
    if predicates is not None:
        rules.append(Memory.predicate.in_(predicates))
    rows = (
        await session.execute(
            select(Memory, Source, Predicate.cardinality)
            .join(Source, Memory.source_id == Source.id)
            .join(
                Predicate,
                (Predicate.workspace_id == Memory.workspace_id)
                & (Predicate.name == Memory.predicate),
            )
            .where(*rules)
            .order_by(Memory.recorded_at, Memory.id)
            .execution_options(populate_existing=True)
        )
    ).all()
    ids = [memory.id for memory, _, _ in rows]
    edges = await session.scalars(
        select(MemoryEdge)
        .where(MemoryEdge.type == "duplicate_of", MemoryEdge.from_memory_id.in_(ids))
        .order_by(MemoryEdge.created_at)
    )
    merged_ids = {memory.id for memory, _, _ in rows if memory.status == "merged"}
    parents = {e.from_memory_id: e.to_memory_id for e in edges if e.from_memory_id in merged_ids}
    supporters: dict[UUID, set[UUID]] = {}
    for memory, source, _ in rows:
        supporters.setdefault(root(memory.id, parents), set()).add(source.id)
    return [
        Claim(
            id=memory.id,
            predicate=memory.predicate,
            cardinality=as_cardinality(cardinality),
            value=memory.object_value,
            object_entity_id=memory.object_entity_id,
            negated=memory.negated,
            context=memory.context,
            start=memory.valid_from,
            latest=memory.valid_from_latest,
            assumed=memory.valid_from_basis == "assumed",
            valid_to=memory.valid_to,
            status=memory.status,
            trust=source.trust_score,
            confidence=memory.confidence,
            source_id=source.id,
            source=label(source),
            supporters=supporters.get(memory.id, set()),
            merged_into=parents.get(memory.id),
            raw_text=memory.raw_text,
            observed_at=memory.observed_at,
            similarity=cosine(embedding, memory.embedding),
        )
        for memory, source, cardinality in rows
    ]


def as_cardinality(value: str) -> Cardinality:
    return "single" if value == "single" else "multi"


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    size = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return float(dot / size) if size else 0.0


async def apply_plan(
    session: AsyncSession,
    plan: Plan,
    new: Claim,
    fact: ExtractedFact,
    source: Source,
    embedding: Sequence[float],
    limits: ResolutionLimits,
) -> Memory:
    workspace = fact.workspace_id
    memory = await save_memory(session, fact, source.id, embedding, memory_id=new.id)
    if plan.absorbed:
        old = await set_status(session, workspace, plan.absorbed, "merged")
        memory.confidence = old.confidence  # repeating a fact is not new evidence by itself
    if plan.boost:
        target = await get_memory(session, workspace, plan.boost)
        doubt = 1 - target.confidence
        target.confidence += doubt * limits.merge_boost * new.trust * new.confidence
    if plan.status != "active":
        await set_status(session, workspace, memory.id, plan.status, valid_to=plan.valid_to)
    for ending in plan.endings:
        await set_status(
            session, workspace, ending.memory_id, "historical", valid_to=ending.valid_to
        )
    for back in plan.revived:
        await set_status(session, workspace, back.memory_id, back.status, valid_to=back.valid_to)
    for link in plan.links:
        await link_memories(session, workspace, link.start, link.end, link.type)
    await record_decision(
        session,
        workspace,
        NewDecision(
            new_memory_id=memory.id,
            candidate_memory_ids=plan.candidate_ids,
            action=plan.action,
            method=plan.method,
            explanation=plan.explanation,
            signals=plan.signals,
        ),
    )
    return memory


class PredicateFinder:
    """Finds predicates that may be another name for the same relation, such as has_home_in."""

    def __init__(self, embedder: Embedder, limits: ResolutionLimits) -> None:
        self._embedder = embedder
        self._limits = limits
        self._cache: dict[str, list[float]] = {}

    async def similar(self, session: AsyncSession, fact: ExtractedFact) -> set[str]:
        rows = (
            await session.execute(
                select(Predicate.name, Predicate.reviewed).where(
                    Predicate.workspace_id == fact.workspace_id,
                    Predicate.name.in_(
                        select(Memory.predicate).where(
                            Memory.workspace_id == fact.workspace_id,
                            Memory.subject_entity_id == fact.subject_entity_id,
                            Memory.status.in_(("active", "disputed")),
                        )
                    )
                    | (Predicate.name == fact.predicate),
                )
            )
        ).all()
        reviewed = {name: is_reviewed for name, is_reviewed in rows}
        found = set()
        for name, is_reviewed in reviewed.items():
            # Two predicates that a human has reviewed are different on purpose.
            if name == fact.predicate or (is_reviewed and reviewed.get(fact.predicate)):
                continue
            score = cosine(await self._embed(fact.predicate), await self._embed(name))
            if score >= self._limits.ask_predicate_similarity:
                found.add(name)
        return found

    async def _embed(self, predicate: str) -> list[float]:
        if predicate not in self._cache:
            if len(self._cache) > 5000:
                self._cache.clear()
            self._cache[predicate] = await self._embedder.embed(predicate.replace("_", " "))
        return self._cache[predicate]
