"""The front door for questions: understand, find, filter, rank, answer, verify."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select as sql_select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Entity, Impact, Memory
from app.schemas.retrieval import (
    Evidence,
    Moment,
    ParsedQuery,
    QueryAnswer,
    QueryRequest,
    RetrievalLimits,
)
from app.schemas.temporal import FactState
from app.services.dependencies.logic import Window, spread
from app.services.dependencies.service import (
    list_impacts,
    load_dependencies,
    reachable,
    retired_windows,
)
from app.services.extraction.embeddings import Embedder
from app.services.extraction.entities import entities_in_text, find_entity
from app.services.extraction.predicates import find_predicate, list_predicates
from app.services.llm.provider import LLMProvider
from app.services.resolution.compare import OPPOSITES
from app.services.retrieval.answer import join, write_answer
from app.services.retrieval.query import parse_question, simple_parse
from app.services.retrieval.search import search
from app.services.retrieval.select import Hit, Question, Selection, select
from app.services.retrieval.when import UnclearTimeError, change_moment, named_moment
from app.services.temporal.queries import load_facts

MAX_ENTITIES = 10  # when the question names none, at most this many are looked at
NO_TIME = "I could not work out which time you mean. Please write it as a date."


class QueryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        provider: LLMProvider,
        embedder: Embedder,
        limits: RetrievalLimits,
    ) -> None:
        self._sessions = sessions
        self._provider = provider
        self._embedder = embedder
        self._limits = limits

    async def ask(self, workspace_id: UUID, request: QueryRequest) -> QueryAnswer:
        async with self._sessions() as session:
            known = [p.name for p in await list_predicates(session, workspace_id)]
        parsed = await parse_question(self._provider, request, known)
        notes = []
        if parsed is None:
            notes.append("The language model could not help, so this lists what I know.")
            async with self._sessions() as session:
                found = await entities_in_text(session, workspace_id, request.text)
            parsed = simple_parse(request, [entity.name for entity in found])
        if parsed is None:
            return QueryAnswer(text=NO_TIME, status="unclear_time", method="none")

        embedding = await self._embedder.embed(request.text)
        async with self._sessions() as session:
            # Every query below sees the same snapshot, even if a fact is saved meanwhile.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            lookup = Lookup(session, workspace_id, request, parsed, self._embedder, self._limits)
            lookup.notes += notes
            try:
                result = await lookup.run(embedding)
            except UnclearTimeError as error:
                return QueryAnswer(
                    text=str(error),
                    status="unclear_time",
                    method="none",
                    unknown_entities=lookup.unknown,
                )
        # No transaction is open while the LLM writes.
        return await self._answer(request, lookup, result)

    async def _answer(
        self, request: QueryRequest, lookup: "Lookup", found: Selection
    ) -> QueryAnswer:
        base = QueryAnswer(
            text="I don't know.",
            status="unknown",
            method="none",
            asked_about=lookup.moment,
            notes=lookup.notes,
            unknown_entities=lookup.unknown,
        )
        if lookup.unknown and not lookup.entities:
            base.text = f"I know nothing about {' or '.join(lookup.unknown)}."
            return base
        base.text = lookup.dont_know()
        # Without evidence the LLM is not asked at all, so it cannot invent anything.
        if not found.evidence:
            return base
        zone = request.local_timestamp.tzinfo
        assert zone is not None  # the timestamp always has a timezone
        answer, method = await write_answer(
            self._provider,
            request.text,
            found.evidence,
            zone,
            asked_relation=bool(lookup.parsed.predicates) or lookup.kind != "value",
        )
        if answer is None:
            return base
        base.text, base.citations = join(answer, found.evidence)
        base.status, base.method = "answered", method
        if lookup.kind == "value" and not any(e.role == "answer" for e in found.evidence):
            when = "now" if lookup.moment and lookup.moment.is_now else "at that time"
            base.text = f"I know of nothing that holds {when}. {base.text}"
        if found.context_fallback:
            asked = ", ".join(lookup.context.values())
            base.notes.append(f'I know nothing specific to "{asked}", so this is the general fact.')
        if found.cut:
            base.notes.append("There is more, and only the most relevant is shown.")
        if lookup.unknown:
            base.notes.append(f"I know nothing about {' or '.join(lookup.unknown)}.")
        return base


class Lookup:
    """One question on one database snapshot."""

    def __init__(
        self,
        session: AsyncSession,
        workspace_id: UUID,
        request: QueryRequest,
        parsed: ParsedQuery,
        embedder: Embedder,
        limits: RetrievalLimits,
    ) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self.request = request
        self.parsed = parsed
        self.embedder = embedder
        self.limits = limits
        self.kind = parsed.kind
        self.now: datetime = request.timestamp
        # What the caller told us wins over what the LLM read, as in ingestion.
        self.context = {item.key: item.value for item in parsed.context} | request.context
        self.entities: list[Entity] = []
        self.unknown: list[str] = []
        self.notes: list[str] = []
        self.moment: Moment | None = None
        self.known: dict[str, list[str]] = {}  # the relations known about each named thing

    def dont_know(self) -> str:
        """Says what is known instead, so that the next question can be a better one. Written by
        code from stored names, so nothing can be invented here."""
        parts = [
            f"About {name}, I know: {', '.join(p.replace('_', ' ') for p in relations[:8])}."
            for name, relations in self.known.items()
            if relations
        ]
        return " ".join(["I don't know.", *parts])

    async def run(self, embedding: list[float]) -> Selection:
        await self._find_entities()
        if self.unknown and not self.entities:
            return Selection([])
        predicates, single = await self._find_predicates()
        facts = {e.id: await self._facts(e.id) for e in self.entities}
        self.known = {
            e.name: sorted({f.predicate for f in facts[e.id] if f.status != "disputed"})
            for e in self.entities
        }
        self.moment = await self._find_moment([f for fs in facts.values() for f in fs], predicates)

        if self.kind in ("dependents", "affected"):
            found = await self._find_paths(self.moment)
            if found or self.kind == "dependents":
                return Selection(found)
            self.notes.append("No open alert says that it is affected.")
            predicates = {"depends_on"}

        ids = list(facts) or None
        hits = await search(
            self.session,
            self.workspace_id,
            self.request.text,
            embedding,
            self.limits.max_candidates,
            entity_ids=ids,
            # History needs old facts. A known entity has all of its facts loaded anyway.
            moment=None if ids or self.kind == "history" else self.moment,
        )
        if ids:
            named = [(e.name, fact) for e in self.entities for fact in facts[e.id]]
        else:
            named = await self._facts_of_hits(hits)
        question = Question(
            moment=self.moment,
            now=self.now,
            kind=self.kind,
            predicates=predicates,
            context=self.context,
            open=bool(ids) and not predicates and not self.parsed.predicates,
        )
        return select(named, question, hits, single, self.limits)

    async def _find_entities(self) -> None:
        for name in self.parsed.entities:
            entity = await find_entity(self.session, self.embedder, self.workspace_id, name)
            if entity is None:
                self.unknown.append(name)
            elif entity.id not in {e.id for e in self.entities}:
                self.entities.append(entity)
        if not self.parsed.entities:
            # The model may have missed a name that we know.
            found = await entities_in_text(self.session, self.workspace_id, self.request.text)
            self.entities = found[:5]

    async def _find_predicates(self) -> tuple[set[str], set[str]]:
        wanted = set()
        for name in self.parsed.predicates:
            if predicate := await find_predicate(self.session, self.workspace_id, name):
                wanted |= {predicate.name, OPPOSITES.get(predicate.name, predicate.name)}
        registry = await list_predicates(self.session, self.workspace_id)
        return wanted, {p.name for p in registry if p.cardinality == "single"}

    async def _facts(self, entity_id: UUID) -> list[FactState]:
        return await load_facts(self.session, self.workspace_id, entity_id, None, None)

    async def _find_moment(self, facts: list[FactState], predicates: set[str]) -> Moment:
        if self.kind == "history":
            return Moment(start=self.now, end=self.now, is_now=True)  # it shows every time
        moment = named_moment(self.parsed, self.request)
        if moment is not None:
            return moment
        changed = None
        if name := self.parsed.change_predicate:
            predicate = await find_predicate(self.session, self.workspace_id, name)
            if predicate is None:
                raise UnclearTimeError("I know no such change, so I cannot tell the time you mean.")
            changed = predicate.name
        moment, note = change_moment(self.parsed, facts, predicates, changed, self.now)
        self.notes.append(note)
        return moment

    async def _facts_of_hits(self, hits: dict[UUID, Hit]) -> list[tuple[str, FactState]]:
        """Only the facts that were found, but with everything that is known about their entity,
        because a status of the entity can end them."""
        rows = await self.session.execute(
            sql_select(Memory.id, Entity.id, Entity.name)
            .join(
                Entity,
                (Entity.workspace_id == Memory.workspace_id)
                & (Entity.id == Memory.subject_entity_id),
            )
            .where(Memory.workspace_id == self.workspace_id, Memory.id.in_(list(hits)))
        )
        owner = {memory_id: (entity_id, name) for memory_id, entity_id, name in rows.all()}

        def position(memory_id: UUID) -> int:
            hit = hits[memory_id]
            return min(r for r in (hit.vector_rank, hit.keyword_rank) if r is not None)

        names: dict[UUID, str] = {}
        for memory_id in sorted(owner, key=lambda m: (position(m), str(m))):
            entity_id, name = owner[memory_id]
            names.setdefault(entity_id, name)
        result = []
        for entity_id, name in list(names.items())[:MAX_ENTITIES]:
            facts = await self._facts(entity_id)
            result += [(name, fact) for fact in facts if fact.memory_id in hits]
        return result

    # --- Dependencies ---

    async def _find_paths(self, moment: Moment) -> list[Evidence]:
        alerts = await list_impacts(self.session, self.workspace_id, at=moment.start)
        if self.kind == "affected":
            wanted = {e.id for e in self.entities}
            # "Is X affected" and "what is affected by X" are both about X, and a model cannot
            # always tell them apart. So X may be at either end of the path.
            alerts = [
                a for a in alerts if not wanted or a.entity_id in wanted or a.path[0] in wanted
            ]
            return self._numbered(await self._alerts(alerts))
        found: list[Evidence] = []
        for entity in self.entities:
            own = [a for a in alerts if a.path[0] == entity.id]
            found += await self._alerts(own)
            found += await self._dependents(entity, moment, {a.entity_id for a in own})
        return self._numbered(found)

    async def _alerts(self, alerts: list[Impact]) -> list[Evidence]:
        names = await self._names({step for alert in alerts for step in alert.path})
        return [
            Evidence(
                memory_ids=[alert.cause_memory_id, *alert.memory_ids],
                entity=names[alert.path[-1]],
                predicate="affected_by",
                value=names[alert.path[0]],
                present=alert.starts_at <= self.now
                and (alert.ends_at is None or self.now < alert.ends_at),
                possible=True,  # it may have a backup that we do not know of
                start=alert.starts_at,
                end=alert.ends_at,
                path=[names[step] for step in alert.path],
            )
            for alert in alerts
        ]

    async def _dependents(self, entity: Entity, moment: Moment, skip: set[UUID]) -> list[Evidence]:
        entities = await reachable(self.session, self.workspace_id, {entity.id}, upstream=False)
        retired = await retired_windows(self.session, self.workspace_id, entities)
        edges = await load_dependencies(self.session, self.workspace_id, entities, retired)
        end = moment.start + timedelta(microseconds=1) if moment.instant else moment.end
        affected, _ = spread(entity.id, Window(moment.start, end), edges)
        names = await self._names(entities)
        return [
            Evidence(
                memory_ids=item.memory_ids,
                entity=names[item.entity_id],
                predicate="depends_on",
                value=names[entity.id],
                present=moment.start <= self.now <= moment.end,
                start=moment.start,
                path=[names[step] for step in item.path],
            )
            for item in affected
            if item.entity_id not in skip
        ]

    def _numbered(self, found: list[Evidence]) -> list[Evidence]:
        limit = 2 * self.limits.max_facts
        if len(found) > limit:
            self.notes.append(f"Only {limit} of {len(found)} are shown, the nearest first.")
            found = found[:limit]
        for number, item in enumerate(found, start=1):
            item.number = number
        return found

    async def _names(self, entity_ids: set[UUID]) -> dict[UUID, str]:
        rows = await self.session.execute(
            sql_select(Entity.id, Entity.name).where(
                Entity.workspace_id == self.workspace_id, Entity.id.in_(entity_ids)
            )
        )
        return {entity_id: name for entity_id, name in rows.all()}
